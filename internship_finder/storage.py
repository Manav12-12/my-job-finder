"""Persistent listing catalog and per-source refresh history."""

from datetime import datetime, timezone
import json
import re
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
    dismissed INTEGER NOT NULL DEFAULT 0 CHECK (dismissed IN (0, 1)),
    first_seen TEXT NOT NULL,
    fingerprint TEXT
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
_NON_ALNUM_RE = re.compile(r"[^a-z0-9+#]+")
_REPOST_SUFFIX_RE = re.compile(
    r"(?:\s*[\(\[\-:]\s*|\s+)(?:repost(?:ed)?|copy|duplicate|updated|new)\s*[\)\]]?\s*$",
    re.I,
)
_LOCATION_WORKPLACE_TAG = (
    r"(?:(?:100%\s+|fully\s+)?remote(?:[\s-]+(?:only|first|work))?"
    r"|wfh|work[\s-]+from[\s-]+home|india|worldwide|anywhere)"
)
_NOISE_TAG = rf"(?:{_LOCATION_WORKPLACE_TAG}|repost(?:ed)?|copy|duplicate|updated|new)"
_TRAILING_NOISE_RE = re.compile(
    rf"(?:"
    rf"\s*[\(\[]\s*{_NOISE_TAG}(?:\s*[,/\-\u2013|&]\s*{_NOISE_TAG})*\s*[\)\]]"
    rf"|\s*[\-\u2013|:,/]\s*{_NOISE_TAG}(?:\s*[,/\-\u2013|&]\s*{_NOISE_TAG})*"
    rf")\s*$",
    re.I,
)
_COMPANY_SUFFIX_RE = re.compile(
    r"(?:\s+(?:inc|llc|ltd|corp|corporation|co|gmbh|pvt|private|limited))+$",
    re.I,
)
_GENERIC_APPLY_PATH_RE = re.compile(
    r"^/(?:careers?|jobs?|apply|openings?|positions?|internships?)?$",
    re.I,
)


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


def _optional_specific_apply_url(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        canonical = _canonical_url(value)
    except ValueError:
        return None
    parts = urlsplit(canonical)
    if not parts.query and _GENERIC_APPLY_PATH_RE.fullmatch(parts.path or "/"):
        return None
    return canonical


def _normalize_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return _NON_ALNUM_RE.sub(" ", value.casefold()).strip()


def _strip_title_noise(raw_title: str) -> str:
    cleaned = raw_title.strip()
    while cleaned:
        updated = _TRAILING_NOISE_RE.sub("", cleaned).strip()
        if updated == cleaned:
            updated = _REPOST_SUFFIX_RE.sub("", cleaned).strip()
        if updated == cleaned or not _normalize_text(updated):
            break
        cleaned = updated
    return cleaned


def listing_fingerprint(details: Mapping[str, object]) -> str | None:
    """Return a normalized (company, title) identity key when both fields are present."""
    company = _normalize_text(details.get("company"))
    raw_title = details.get("title")
    if isinstance(raw_title, str):
        raw_title = _strip_title_noise(raw_title)
    title = _normalize_text(raw_title)
    if not company or not title:
        return None
    stripped_company = _COMPANY_SUFFIX_RE.sub("", company).strip()
    if stripped_company:
        company = stripped_company
    return f"{company}|{title}"


def _parse_iso_utc(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except (ValueError, OverflowError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _earliest_timestamp(
    existing: object,
    incoming: object,
    *,
    ceiling: object = None,
) -> str | None:
    existing_dt = _parse_iso_utc(existing)
    incoming_dt = _parse_iso_utc(incoming)
    ceiling_dt = _parse_iso_utc(ceiling)
    if existing_dt is not None and incoming_dt is not None:
        return str(incoming) if incoming_dt < existing_dt else str(existing)
    if existing_dt is not None:
        return str(existing)
    if incoming_dt is not None:
        if ceiling_dt is not None and incoming_dt > ceiling_dt:
            return None
        return str(incoming)
    return str(existing) if isinstance(existing, str) and existing else None


def _listing_sort_timestamp(details: Mapping[str, object], first_seen: object = None) -> tuple[int, str]:
    for key in ("published_at", "source_updated_at"):
        dt = _parse_iso_utc(details.get(key))
        if dt is not None:
            return (0, dt.isoformat())
    fs = _parse_iso_utc(first_seen)
    if fs is not None:
        return (1, fs.isoformat())
    return (2, "")


def _merge_details(
    existing: Mapping[str, object],
    incoming: Mapping[str, object],
    *,
    same_url: bool,
    first_seen: object = None,
) -> dict[str, object]:
    """Merge refreshed details into an existing listing without advancing its publication date."""
    if same_url:
        merged = dict(incoming)
    else:
        merged = dict(existing)
        for key, value in incoming.items():
            if key in {"published_at", "source_updated_at"}:
                continue
            current = merged.get(key)
            if current in (None, "", [], {}):
                if value not in (None, "", [], {}):
                    merged[key] = value
            elif key == "description" and isinstance(value, str) and isinstance(current, str):
                if len(value.strip()) > len(current.strip()):
                    merged[key] = value
            elif key == "expires_at" and isinstance(value, (int, float)) and isinstance(current, (int, float)):
                if value > current:
                    merged[key] = value

    for ts_key in ("published_at", "source_updated_at"):
        chosen = _earliest_timestamp(
            existing.get(ts_key),
            incoming.get(ts_key),
            ceiling=first_seen,
        )
        if chosen is not None:
            merged[ts_key] = chosen
        else:
            merged.pop(ts_key, None)

    return merged


def dedupe_listings(jobs: Iterable[Mapping[str, object]]) -> list[dict]:
    """Collapse duplicate listings by canonical URL, specific apply_url, or (company, title) fingerprint."""
    ordered = sorted(
        (dict(job) for job in jobs),
        key=lambda job: (_listing_sort_timestamp(job, job.get("first_seen")), str(job.get("url", ""))),
    )
    merged_list: list[dict] = []
    by_url: dict[str, int] = {}
    by_apply: dict[str, int] = {}
    by_fp: dict[str, int] = {}

    for job in ordered:
        raw_url = str(job.get("url", ""))
        try:
            canon_url = _canonical_url(raw_url)
        except ValueError:
            canon_url = raw_url
        apply_url = _optional_specific_apply_url(job.get("apply_url"))
        fp = listing_fingerprint(job)

        idx = by_url.get(canon_url)
        if idx is None and apply_url:
            idx = by_apply.get(apply_url)
        if idx is None and apply_url:
            idx = by_url.get(apply_url)
        if idx is None and canon_url in by_apply:
            idx = by_apply[canon_url]
        if idx is None and fp:
            idx = by_fp.get(fp)

        if idx is None:
            item = dict(job)
            item["sources"] = sorted({str(s) for s in job.get("sources", ()) if s})
            idx = len(merged_list)
            merged_list.append(item)
            by_url[canon_url] = idx
            if apply_url:
                by_apply[apply_url] = idx
            if fp:
                by_fp[fp] = idx
            continue

        existing = merged_list[idx]
        first_seen = _earliest_timestamp(existing.get("first_seen"), job.get("first_seen"))
        updated = _merge_details(existing, job, same_url=False, first_seen=first_seen)
        updated["url"] = existing["url"]
        if first_seen is not None:
            updated["first_seen"] = first_seen
        updated["applied"] = bool(existing.get("applied") or job.get("applied"))
        updated["saved"] = bool(existing.get("saved") or job.get("saved"))
        updated["dismissed"] = bool(existing.get("dismissed") or job.get("dismissed"))
        updated["stale"] = bool(existing.get("stale", False) and job.get("stale", False))
        updated["sources"] = sorted(
            {str(s) for s in existing.get("sources", ()) if s}
            | {str(s) for s in job.get("sources", ()) if s}
        )
        merged_list[idx] = updated
        by_url[canon_url] = idx
        if apply_url:
            by_apply[apply_url] = idx
        if fp:
            by_fp[fp] = idx

    return merged_list


class Store:
    """Store jobs by canonical URL and deduplicate reposts across refreshes and sources."""

    def __init__(self, path: str | Path) -> None:
        self._connection = sqlite3.connect(path)
        self._connection.row_factory = sqlite3.Row
        self._index_by_url: dict[str, dict] | None = None
        self._index_by_fp: dict[str, str] | None = None
        self._index_by_apply: dict[str, str] | None = None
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
                if "dismissed" not in columns:
                    connection.execute(
                        "ALTER TABLE jobs ADD COLUMN dismissed INTEGER NOT NULL DEFAULT 0 "
                        "CHECK (dismissed IN (0, 1))"
                    )
                if "first_seen" not in columns:
                    connection.execute("ALTER TABLE jobs ADD COLUMN first_seen TEXT")
                    connection.execute(f"UPDATE jobs SET first_seen = {_NOW}")
                if "fingerprint" not in columns:
                    connection.execute("ALTER TABLE jobs ADD COLUMN fingerprint TEXT")
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS jobs_by_fingerprint "
                    "ON jobs (fingerprint) WHERE fingerprint IS NOT NULL"
                )
                self._backfill_and_consolidate(connection)
        except Exception:
            self._invalidate_index()
            self._connection.close()
            raise

    def _invalidate_index(self) -> None:
        self._index_by_url = None
        self._index_by_fp = None
        self._index_by_apply = None

    def _ensure_index(
        self, connection: sqlite3.Connection
    ) -> tuple[dict[str, dict], dict[str, str], dict[str, str]]:
        if (
            self._index_by_url is None
            or self._index_by_fp is None
            or self._index_by_apply is None
        ):
            by_url: dict[str, dict] = {}
            by_fp: dict[str, str] = {}
            by_apply: dict[str, str] = {}
            for row in connection.execute(
                "SELECT url, details, first_seen, fingerprint "
                "FROM jobs ORDER BY first_seen ASC, url ASC"
            ):
                details = json.loads(row["details"])
                fp = row["fingerprint"] or listing_fingerprint(details)
                apply_url = _optional_specific_apply_url(details.get("apply_url"))
                by_url[row["url"]] = {
                    "details": details,
                    "first_seen": row["first_seen"],
                    "fingerprint": fp,
                    "apply_url": apply_url,
                }
                if fp and fp not in by_fp:
                    by_fp[fp] = row["url"]
                if apply_url and apply_url not in by_apply:
                    by_apply[apply_url] = row["url"]
            self._index_by_url = by_url
            self._index_by_fp = by_fp
            self._index_by_apply = by_apply
        return self._index_by_url, self._index_by_fp, self._index_by_apply

    def _backfill_and_consolidate(self, connection: sqlite3.Connection) -> None:
        try:
            rows = connection.execute(
                "SELECT url, details, applied, saved, dismissed, first_seen, fingerprint "
                "FROM jobs ORDER BY first_seen ASC, url ASC"
            ).fetchall()
            updates: list[tuple[str | None, str]] = []
            by_fp: dict[str, dict] = {}
            by_apply: dict[str, dict] = {}
            by_url: dict[str, dict] = {}
            merges: list[tuple[str, str, dict]] = []

            for row in rows:
                details = json.loads(row["details"])
                fp = row["fingerprint"]
                computed_fp = listing_fingerprint(details)
                if fp != computed_fp:
                    updates.append((computed_fp, row["url"]))
                    fp = computed_fp
                apply_url = _optional_specific_apply_url(details.get("apply_url"))
                record = {
                    "url": row["url"],
                    "details": details,
                    "applied": int(row["applied"]),
                    "saved": int(row["saved"]),
                    "dismissed": int(row["dismissed"]),
                    "first_seen": row["first_seen"],
                    "fingerprint": fp,
                    "apply_url": apply_url,
                }
                target = None
                if apply_url and apply_url in by_apply:
                    target = by_apply[apply_url]
                elif apply_url and apply_url in by_url:
                    target = by_url[apply_url]
                elif row["url"] in by_apply:
                    target = by_apply[row["url"]]
                elif fp and fp in by_fp:
                    target = by_fp[fp]

                if target is None:
                    by_url[row["url"]] = record
                    if fp:
                        by_fp[fp] = record
                    if apply_url:
                        by_apply[apply_url] = record
                else:
                    merges.append((target["url"], row["url"], record))
                    target["details"] = _merge_details(
                        target["details"],
                        details,
                        same_url=False,
                        first_seen=target["first_seen"],
                    )
                    target["applied"] = int(bool(target["applied"] or record["applied"]))
                    target["saved"] = int(bool(target["saved"] or record["saved"]))
                    target["dismissed"] = int(bool(target["dismissed"] or record["dismissed"]))
                    earliest_fs = _earliest_timestamp(target["first_seen"], record["first_seen"])
                    if earliest_fs:
                        target["first_seen"] = earliest_fs
                    if apply_url:
                        by_apply[apply_url] = target

            if updates:
                connection.executemany("UPDATE jobs SET fingerprint = ? WHERE url = ?", updates)

            if merges:
                updated_targets: set[str] = set()
                for target_url, dup_url, _ in merges:
                    updated_targets.add(target_url)
                    dup_sources = connection.execute(
                        "SELECT source, stale FROM job_sources WHERE url = ?",
                        (dup_url,),
                    ).fetchall()
                    for src_row in dup_sources:
                        connection.execute(
                            """
                            INSERT INTO job_sources (source, url, stale) VALUES (?, ?, ?)
                            ON CONFLICT (source, url) DO UPDATE SET
                                stale = MIN(job_sources.stale, excluded.stale)
                            """,
                            (src_row["source"], target_url, src_row["stale"]),
                        )
                    connection.execute("DELETE FROM job_sources WHERE url = ?", (dup_url,))
                    connection.execute("DELETE FROM jobs WHERE url = ?", (dup_url,))
                for target_url in updated_targets:
                    target = by_url[target_url]
                    target_fp = listing_fingerprint(target["details"])
                    target["fingerprint"] = target_fp
                    connection.execute(
                        """
                        UPDATE jobs
                        SET details = ?, applied = ?, saved = ?, dismissed = ?, first_seen = ?, fingerprint = ?
                        WHERE url = ?
                        """,
                        (
                            json.dumps(target["details"]),
                            target["applied"],
                            target["saved"],
                            target["dismissed"],
                            target["first_seen"],
                            target_fp,
                            target_url,
                        ),
                    )

            index_by_url: dict[str, dict] = {}
            index_by_fp: dict[str, str] = {}
            index_by_apply: dict[str, str] = {}
            for url, record in sorted(
                by_url.items(), key=lambda item: (item[1]["first_seen"] or "", item[0])
            ):
                details = record["details"]
                fp = record["fingerprint"]
                apply_url = _optional_specific_apply_url(details.get("apply_url"))
                index_by_url[url] = {
                    "details": details,
                    "first_seen": record["first_seen"],
                    "fingerprint": fp,
                    "apply_url": apply_url,
                }
                if fp and fp not in index_by_fp:
                    index_by_fp[fp] = url
                if apply_url and apply_url not in index_by_apply:
                    index_by_apply[apply_url] = url
            self._index_by_url = index_by_url
            self._index_by_fp = index_by_fp
            self._index_by_apply = index_by_apply
        except BaseException:
            self._invalidate_index()
            raise

    def close(self) -> None:
        self._invalidate_index()
        self._connection.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def refresh(
        self,
        source: str,
        jobs: Iterable[Mapping[str, object]],
        *,
        prune_stale: bool = False,
    ) -> None:
        """Commit a successful snapshot, deduplicating reposts and preserving first-seen timestamps."""
        incoming_items: list[tuple[str, dict[str, object]]] = []
        for job in jobs:
            details = dict(job)
            url = details.pop("url")
            if not isinstance(url, str):
                raise TypeError("Listing URL must be a string")
            incoming_items.append((_canonical_url(url), details))

        # Process earliest-dated items first so within-snapshot reposts collapse onto the original posting.
        incoming_items.sort(key=lambda item: (_listing_sort_timestamp(item[1]), item[0]))

        try:
            with self._connection as connection:
                now_ts = connection.execute(f"SELECT {_NOW}").fetchone()[0]
                connection.execute(
                    """
                    INSERT INTO sources (source, status, last_attempt, last_success)
                    VALUES (?, 'ok', ?, ?)
                    ON CONFLICT (source) DO UPDATE SET
                        status = excluded.status,
                        error = NULL,
                        last_attempt = excluded.last_attempt,
                        last_success = excluded.last_success
                    """,
                    (source, now_ts, now_ts),
                )
                connection.execute("UPDATE job_sources SET stale = 1 WHERE source = ?", (source,))

                if not incoming_items:
                    if prune_stale:
                        self._prune_stale_source_rows(connection, source)
                    return

                existing_by_url, existing_by_fp, existing_by_apply = self._ensure_index(connection)

                active_urls: set[str] = set()
                to_insert: dict[str, tuple[dict[str, object], str | None]] = {}
                to_update: dict[str, tuple[dict[str, object], str | None]] = {}

                for canon_url, details in incoming_items:
                    fp = listing_fingerprint(details)
                    apply_url = _optional_specific_apply_url(details.get("apply_url"))

                    matched_url: str | None = None
                    if canon_url in existing_by_url:
                        matched_url = canon_url
                    elif apply_url and apply_url in existing_by_apply:
                        matched_url = existing_by_apply[apply_url]
                    elif apply_url and apply_url in existing_by_url:
                        matched_url = apply_url
                    elif canon_url in existing_by_apply:
                        matched_url = existing_by_apply[canon_url]
                    elif fp and fp in existing_by_fp:
                        matched_url = existing_by_fp[fp]

                    if matched_url is not None:
                        existing = existing_by_url[matched_url]
                        old_fp = existing["fingerprint"]
                        old_apply = existing["apply_url"]
                        merged = _merge_details(
                            existing["details"],
                            details,
                            same_url=(matched_url == canon_url),
                            first_seen=existing["first_seen"],
                        )
                        merged_fp = listing_fingerprint(merged) or old_fp or fp
                        merged_apply = _optional_specific_apply_url(merged.get("apply_url"))
                        existing["details"] = merged
                        existing["fingerprint"] = merged_fp
                        existing["apply_url"] = merged_apply
                        if old_fp and old_fp != merged_fp and existing_by_fp.get(old_fp) == matched_url:
                            del existing_by_fp[old_fp]
                        if merged_fp and merged_fp not in existing_by_fp:
                            existing_by_fp[merged_fp] = matched_url
                        if old_apply and old_apply != merged_apply and existing_by_apply.get(old_apply) == matched_url:
                            del existing_by_apply[old_apply]
                        if merged_apply and merged_apply not in existing_by_apply:
                            existing_by_apply[merged_apply] = matched_url
                        if matched_url in to_insert:
                            to_insert[matched_url] = (merged, merged_fp)
                        else:
                            to_update[matched_url] = (merged, merged_fp)
                        active_urls.add(matched_url)
                    else:
                        existing_by_url[canon_url] = {
                            "details": details,
                            "first_seen": None,
                            "fingerprint": fp,
                            "apply_url": apply_url,
                        }
                        if fp and fp not in existing_by_fp:
                            existing_by_fp[fp] = canon_url
                        if apply_url and apply_url not in existing_by_apply:
                            existing_by_apply[apply_url] = canon_url
                        to_insert[canon_url] = (details, fp)
                        active_urls.add(canon_url)

                if to_insert:
                    connection.executemany(
                        """
                        INSERT INTO jobs (url, details, first_seen, fingerprint)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT (url) DO UPDATE SET
                            details = excluded.details,
                            fingerprint = excluded.fingerprint
                        """,
                        ((url, json.dumps(det), now_ts, fp) for url, (det, fp) in to_insert.items()),
                    )
                    for url in to_insert:
                        existing_by_url[url]["first_seen"] = now_ts
                if to_update:
                    connection.executemany(
                        "UPDATE jobs SET details = ?, fingerprint = ? WHERE url = ?",
                        ((json.dumps(det), fp, url) for url, (det, fp) in to_update.items()),
                    )
                if active_urls:
                    connection.executemany(
                        """
                        INSERT INTO job_sources (source, url) VALUES (?, ?)
                        ON CONFLICT (source, url) DO UPDATE SET stale = 0
                        """,
                        ((source, url) for url in sorted(active_urls)),
                    )
                if prune_stale:
                    self._prune_stale_source_rows(connection, source)
        except BaseException:
            self._invalidate_index()
            raise

    def _prune_stale_source_rows(self, connection: sqlite3.Connection, source: str) -> None:
        connection.execute(
            """
            DELETE FROM job_sources
            WHERE source = ? AND stale = 1
              AND url IN (
                  SELECT url FROM jobs
                  WHERE saved = 0 AND applied = 0 AND dismissed = 0
              )
            """,
            (source,),
        )
        connection.execute(
            """
            DELETE FROM jobs
            WHERE saved = 0 AND applied = 0 AND dismissed = 0
              AND url NOT IN (SELECT DISTINCT url FROM job_sources)
            """
        )
        self._invalidate_index()

    def jobs(self, *, include_dismissed: bool = False) -> list[dict]:
        """Return all known listings with provenance and aggregate freshness."""
        return self._jobs(saved_only=False, include_dismissed=include_dismissed)

    def saved_jobs(self, *, include_dismissed: bool = False) -> list[dict]:
        """Return bookmarked or applied listings, including stale and expired listings."""
        return self._jobs(saved_only=True, include_dismissed=include_dismissed)

    def _jobs(self, *, saved_only: bool, include_dismissed: bool = False) -> list[dict]:
        rows = self._connection.execute(
            """
            SELECT jobs.url, jobs.details, jobs.applied, jobs.saved, jobs.dismissed,
                   jobs.first_seen, job_sources.source, job_sources.stale
            FROM jobs JOIN job_sources USING (url)
            WHERE (NOT ? OR jobs.saved = 1 OR jobs.applied = 1)
              AND (? OR jobs.dismissed = 0)
            ORDER BY jobs.url, job_sources.source
            """,
            (int(bool(saved_only)), int(bool(include_dismissed))),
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
                    "dismissed": bool(row["dismissed"]),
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

    def set_dismissed(self, url: str, dismissed: bool) -> None:
        """Update the dismissed status of a known listing without clearing saved or applied."""
        with self._connection as connection:
            connection.execute(
                "UPDATE jobs SET dismissed = ? WHERE url = ?",
                (int(bool(dismissed)), _canonical_url(url)),
            )

    def dismissed_urls(self) -> list[str]:
        """Return canonical URLs of all dismissed listings in sorted order."""
        rows = self._connection.execute(
            "SELECT url FROM jobs WHERE dismissed = 1 ORDER BY url"
        )
        return [row["url"] for row in rows]

    def get_job_state(self, url: str) -> dict | None:
        """Return canonical URL and applied/saved/dismissed flags for a known listing, or None."""
        canonical = _canonical_url(url)
        row = self._connection.execute(
            "SELECT url, applied, saved, dismissed FROM jobs WHERE url = ?",
            (canonical,),
        ).fetchone()
        if row is None:
            return None
        return {
            "url": row["url"],
            "applied": bool(row["applied"]),
            "saved": bool(row["saved"]),
            "dismissed": bool(row["dismissed"]),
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
            WHERE status != 'retired'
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
                  AND jobs.dismissed = 0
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

    def retire_sources(self, active_sources: Iterable[str]) -> int:
        """Retire sources no longer in config while preserving saved and applied listings."""
        active = set(active_sources)
        with self._connection as connection:
            rows = connection.execute("SELECT source, status FROM sources").fetchall()
            retired = [row["source"] for row in rows if row["source"] not in active]
            newly_retired = sum(
                1 for row in rows if row["source"] not in active and row["status"] != "retired"
            )
            if not retired:
                return 0
            placeholders = ",".join("?" for _ in retired)
            connection.execute(
                f"UPDATE job_sources SET stale = 1 WHERE source IN ({placeholders})",
                retired,
            )
            connection.execute(
                f"""
                DELETE FROM job_sources
                WHERE source IN ({placeholders})
                  AND url IN (SELECT url FROM jobs WHERE saved = 0 AND applied = 0)
                """,
                retired,
            )
            connection.execute(
                """
                DELETE FROM jobs
                WHERE saved = 0 AND applied = 0
                  AND url NOT IN (SELECT DISTINCT url FROM job_sources)
                """
            )
            connection.execute(
                f"""
                DELETE FROM sources
                WHERE source IN ({placeholders})
                  AND source NOT IN (SELECT DISTINCT source FROM job_sources)
                """,
                retired,
            )
            connection.execute(
                f"""
                UPDATE sources
                SET status = 'retired', error = NULL
                WHERE source IN ({placeholders})
                """,
                retired,
            )
        self._invalidate_index()
        return newly_retired
