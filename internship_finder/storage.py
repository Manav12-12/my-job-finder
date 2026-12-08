"""Persistent listing catalog and per-source refresh history."""

import json
import sqlite3
from collections.abc import Iterable, Mapping
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    source TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    error TEXT,
    last_attempt TEXT NOT NULL,
    last_success TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
    url TEXT PRIMARY KEY,
    details TEXT NOT NULL,
    applied INTEGER NOT NULL DEFAULT 0 CHECK (applied IN (0, 1)),
    saved INTEGER NOT NULL DEFAULT 0 CHECK (saved IN (0, 1)),
    first_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_sources (
    source TEXT NOT NULL REFERENCES sources(source),
    url TEXT NOT NULL REFERENCES jobs(url),
    stale INTEGER NOT NULL DEFAULT 0 CHECK (stale IN (0, 1)),
    PRIMARY KEY (source, url)
);
CREATE INDEX IF NOT EXISTS job_sources_by_url ON job_sources (url, source);
"""

_NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
_TRACKING_KEYS = {"fbclid", "gclid", "msclkid"}


def _canonical_url(url: str) -> str:
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("Expected an absolute HTTP or HTTPS listing URL")
    host = parts.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    port = parts.port
    if port is not None and port != {"http": 80, "https": 443}[scheme]:
        host = f"{host}:{port}"
    userinfo, separator, _ = parts.netloc.rpartition("@")
    netloc = f"{userinfo}{separator}{host}"
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in _TRACKING_KEYS
    ]
    query.sort(key=lambda item: item[0])
    return urlunsplit((scheme, netloc, parts.path.rstrip("/") or "/", urlencode(query), ""))


class Store:
    """Store jobs by canonical URL and track freshness separately for each source."""

    def __init__(self, path: str | Path) -> None:
        self._connection = sqlite3.connect(path)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA busy_timeout = 5000")
        self._connection.execute("PRAGMA journal_mode = WAL")
        self._connection.execute("PRAGMA synchronous = NORMAL")
        try:
            with self._connection as connection:
                connection.executescript(f"BEGIN IMMEDIATE;\n{_SCHEMA}")
                columns = {row["name"] for row in connection.execute("PRAGMA table_info(jobs)")}
                if "saved" not in columns:
                    connection.execute(
                        "ALTER TABLE jobs ADD COLUMN saved INTEGER NOT NULL DEFAULT 0 "
                        "CHECK (saved IN (0, 1))"
                    )
                if "first_seen" not in columns:
                    connection.execute("ALTER TABLE jobs ADD COLUMN first_seen TEXT")
                    connection.execute(f"UPDATE jobs SET first_seen = {_NOW}")
        except Exception:
            self._connection.close()
            raise

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def refresh(self, source: str, jobs: Iterable[Mapping[str, object]]) -> None:
        """Commit a successful snapshot, retaining listings absent from it as stale."""
        listings = {}
        for job in jobs:
            details = dict(job)
            url = details.pop("url")
            if not isinstance(url, str):
                raise TypeError("Listing URL must be a string")
            listings[_canonical_url(url)] = json.dumps(details)

        with self._connection as connection:
            connection.execute(
                f"""
                INSERT INTO sources (source, status, last_attempt, last_success)
                VALUES (?, 'ok', {_NOW}, {_NOW})
                ON CONFLICT (source) DO UPDATE SET
                    status = excluded.status,
                    error = NULL,
                    last_attempt = excluded.last_attempt,
                    last_success = excluded.last_success
                """,
                (source,),
            )
            connection.execute("UPDATE job_sources SET stale = 1 WHERE source = ?", (source,))
            connection.executemany(
                f"""
                INSERT INTO jobs (url, details, first_seen) VALUES (?, ?, {_NOW})
                ON CONFLICT (url) DO UPDATE SET details = excluded.details
                """,
                listings.items(),
            )
            connection.executemany(
                """
                INSERT INTO job_sources (source, url) VALUES (?, ?)
                ON CONFLICT (source, url) DO UPDATE SET stale = 0
                """,
                ((source, url) for url in listings),
            )

    def jobs(self) -> list[dict]:
        """Return all known listings with provenance and aggregate freshness."""
        return self._jobs(saved_only=False)

    def saved_jobs(self) -> list[dict]:
        """Return bookmarked listings, including stale and expired listings."""
        return self._jobs(saved_only=True)

    def _jobs(self, *, saved_only: bool) -> list[dict]:
        rows = self._connection.execute(
            """
            SELECT jobs.url, jobs.details, jobs.applied, jobs.saved, jobs.first_seen,
                   job_sources.source, job_sources.stale
            FROM jobs JOIN job_sources USING (url)
            WHERE NOT ? OR jobs.saved = 1
            ORDER BY jobs.url, job_sources.source
            """,
            (saved_only,),
        )
        listings = {}
        for row in rows:
            url = row["url"]
            if url not in listings:
                listings[url] = {
                    **json.loads(row["details"]),
                    "url": url,
                    "applied": bool(row["applied"]),
                    "saved": bool(row["saved"]),
                    "first_seen": row["first_seen"],
                    "sources": [],
                    "stale": True,
                }
            listing = listings[url]
            listing["sources"].append(row["source"])
            listing["stale"] = listing["stale"] and bool(row["stale"])
        return list(listings.values())

    def set_applied(self, url: str, applied: bool) -> None:
        """Update the manual application status of a known listing.

        Marking a listing applied also marks it saved; unmarking leaves saved intact.
        """
        canonical = _canonical_url(url)
        with self._connection as connection:
            if applied:
                connection.execute(
                    "UPDATE jobs SET applied = 1, saved = 1 WHERE url = ?",
                    (canonical,),
                )
            else:
                connection.execute(
                    "UPDATE jobs SET applied = 0 WHERE url = ?",
                    (canonical,),
                )

    def set_saved(self, url: str, saved: bool) -> None:
        """Update the bookmark status of a known listing."""
        with self._connection as connection:
            connection.execute(
                "UPDATE jobs SET saved = ? WHERE url = ?",
                (int(bool(saved)), _canonical_url(url)),
            )

    def get_job_state(self, url: str) -> dict | None:
        """Return canonical URL and applied/saved flags for a known listing, or None."""
        canonical = _canonical_url(url)
        row = self._connection.execute(
            "SELECT url, applied, saved FROM jobs WHERE url = ?",
            (canonical,),
        ).fetchone()
        if row is None:
            return None
        return {
            "url": row["url"],
            "applied": bool(row["applied"]),
            "saved": bool(row["saved"]),
        }

    def sources(self) -> list[dict]:
        """Return refresh outcomes and counts, with no count before a first success."""
        rows = self._connection.execute(
            """
            SELECT source, status, error, last_attempt, last_success,
                   CASE WHEN last_success IS NOT NULL THEN (
                       SELECT COUNT(*) FROM job_sources
                       WHERE job_sources.source = sources.source AND stale = 0
                   ) END AS count
            FROM sources
            ORDER BY source
            """
        )
        return [dict(row) for row in rows]

    def current_catalog_counts(self) -> dict:
        """Summarize listings in the latest successful source snapshots."""
        row = self._connection.execute(
            """
            SELECT COUNT(*) AS listings,
                   COALESCE(SUM(missing_date), 0) AS missing_dates,
                   COALESCE(SUM(source_count > 1), 0) AS multiple_sources
            FROM (
                SELECT COUNT(*) AS source_count,
                       json_extract(jobs.details, '$.published_at') IS NULL AS missing_date
                FROM jobs JOIN job_sources USING (url)
                WHERE job_sources.stale = 0
                  AND COALESCE(json_extract(jobs.details, '$.expires_at'), unixepoch() + 1) > unixepoch()
                GROUP BY jobs.url
            )
            """
        ).fetchone()
        return dict(row)

    def record_failure(self, source: str, message: str) -> None:
        """Record a failed attempt while preserving the last successful snapshot."""
        with self._connection as connection:
            connection.execute(
                f"""
                INSERT INTO sources (source, status, error, last_attempt)
                VALUES (?, 'error', ?, {_NOW})
                ON CONFLICT (source) DO UPDATE SET
                    status = excluded.status,
                    error = excluded.error,
                    last_attempt = excluded.last_attempt
                """,
                (source, message),
            )
