import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from internship_finder.storage import Store, dedupe_listings, listing_fingerprint


URL = "https://example.org/jobs/1"
JOB = {"url": URL, "title": "Machine Learning Intern"}


class StorageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "catalog.sqlite3"

    @contextmanager
    def open_store(self):
        store = Store(self.path)
        with closing(store._connection):
            yield store

    def test_legacy_catalog_preserves_application_and_source_history(self):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.executescript("""
                CREATE TABLE sources (
                    source TEXT PRIMARY KEY, status TEXT NOT NULL, error TEXT,
                    last_attempt TEXT NOT NULL, last_success TEXT
                );
                CREATE TABLE jobs (
                    url TEXT PRIMARY KEY, details TEXT NOT NULL,
                    applied INTEGER NOT NULL DEFAULT 0 CHECK (applied IN (0, 1))
                );
                CREATE TABLE job_sources (
                    source TEXT NOT NULL REFERENCES sources(source),
                    url TEXT NOT NULL REFERENCES jobs(url),
                    stale INTEGER NOT NULL DEFAULT 0 CHECK (stale IN (0, 1)),
                    PRIMARY KEY (source, url)
                );
                INSERT INTO sources VALUES (
                    'example', 'error', 'Timeout', '2025-01-02', '2025-01-01'
                );
            """)
            connection.execute(
                "INSERT INTO jobs VALUES (?, ?, 1)", (URL, json.dumps({"title": JOB["title"]}))
            )
            connection.execute("INSERT INTO job_sources VALUES ('example', ?, 0)", (URL,))

        with self.open_store() as store:
            first_seen = store.jobs()[0]["first_seen"]
            self.assertTrue(first_seen)
            self.assertTrue(store.jobs()[0]["applied"])
            self.assertFalse(store.jobs()[0]["saved"])
            self.assertFalse(store.jobs()[0]["dismissed"])
            self.assertEqual(store.sources(), [{
                "source": "example", "status": "error", "error": "Timeout",
                "last_attempt": "2025-01-02", "last_success": "2025-01-01", "count": 1,
            }])
            store.set_saved(URL, True)

        with self.open_store() as store:
            store.refresh("example", [])
            saved, = store.saved_jobs()
            self.assertTrue(saved["applied"])
            self.assertTrue(saved["stale"])
            self.assertEqual(saved["first_seen"], first_seen)

    def test_bookmark_survives_refresh_expiration_disappearance_and_restart(self):
        with self.open_store() as store:
            store.refresh("example", [JOB])
            store.set_saved(f"{URL}/?utm_source=feed", True)
            store.refresh("example", [{**JOB, "title": "Updated", "expires_at": 1}])
            saved, = store.saved_jobs()
            self.assertFalse(saved["applied"])
            self.assertEqual(saved["expires_at"], 1)
            store.refresh("example", [])

        with self.open_store() as store:
            saved, = store.saved_jobs()
            self.assertEqual(saved["title"], "Updated")
            self.assertTrue(saved["stale"])
            store.set_applied(URL, True)
            store.set_saved(URL, False)
            applied_only, = store.saved_jobs()
            self.assertEqual(applied_only["url"], URL)
            self.assertTrue(applied_only["applied"])
            self.assertFalse(applied_only["saved"])
            self.assertFalse(applied_only["dismissed"])
            self.assertTrue(store.jobs()[0]["applied"])
            store.set_applied(URL, False)
            self.assertEqual(store.saved_jobs(), [])

    def test_first_seen_and_latest_successful_counts(self):
        with self.open_store() as store:
            first_seen = "2026-01-01T00:00:00.000Z"
            with patch("internship_finder.storage._NOW", f"'{first_seen}'"):
                store.refresh("one", [JOB, {**JOB, "url": f"{URL}?utm_medium=email"}])
            self.assertEqual(store.jobs()[0]["first_seen"], first_seen)
            store.refresh("two", [JOB, {**JOB, "url": "https://example.org/jobs/2"}])
            store.record_failure("one", "Timeout")
            store.record_failure("three", "Never succeeded")
            self.assertEqual({row["source"]: row["count"] for row in store.sources()},
                             {"one": 1, "three": None, "two": 2})
            store.refresh("one", [])
            self.assertEqual(store.sources()[0]["count"], 0)
            store.refresh("one", [{**JOB, "title": "Reappeared"}])
            self.assertEqual(store.jobs()[0]["first_seen"], first_seen)

        with self.open_store() as store:
            self.assertEqual(store.jobs()[0]["first_seen"], first_seen)
            self.assertEqual({row["source"]: row["count"] for row in store.sources()},
                             {"one": 1, "three": None, "two": 2})

    def test_set_applied_auto_saves_and_preserves_independent_unsets(self):
        with self.open_store() as store:
            store.refresh("example", [JOB])
            tracked_url = f"{URL}/?utm_source=feed"

            self.assertEqual(
                store.get_job_state(tracked_url),
                {"url": URL, "applied": False, "saved": False, "dismissed": False},
            )
            self.assertIsNone(store.get_job_state("https://example.org/jobs/unknown"))

            # Marking an unsaved listing applied sets both applied and saved
            store.set_applied(tracked_url, True)
            self.assertEqual(
                store.get_job_state(tracked_url),
                {"url": URL, "applied": True, "saved": True, "dismissed": False},
            )
            saved, = store.saved_jobs()
            self.assertEqual(saved["url"], URL)
            self.assertTrue(saved["applied"])
            self.assertTrue(saved["saved"])
            self.assertFalse(saved["dismissed"])

            # Undoing applied clears only applied and preserves saved
            store.set_applied(tracked_url, False)
            self.assertEqual(
                store.get_job_state(URL),
                {"url": URL, "applied": False, "saved": True, "dismissed": False},
            )
            saved, = store.saved_jobs()
            self.assertFalse(saved["applied"])
            self.assertTrue(saved["saved"])

            # Re-applying and then removing saved clears only saved and preserves applied,
            # while keeping the applied listing in saved_jobs()
            store.set_applied(URL, True)
            store.set_saved(tracked_url, False)
            self.assertEqual(
                store.get_job_state(URL),
                {"url": URL, "applied": True, "saved": False, "dismissed": False},
            )
            applied_only, = store.saved_jobs()
            self.assertEqual(applied_only["url"], URL)
            self.assertTrue(applied_only["applied"])
            self.assertFalse(applied_only["saved"])
            self.assertTrue(store.jobs()[0]["applied"])
            self.assertFalse(store.jobs()[0]["saved"])

            # Clearing applied too removes it from saved_jobs()
            store.set_applied(URL, False)
            self.assertEqual(store.saved_jobs(), [])

    def test_deduplicates_reposts_and_preserves_earliest_timestamp_for_latest_sort(self):
        with self.open_store() as store:
            with patch("internship_finder.storage._NOW", "'2026-12-01T08:00:00.000Z'"):
                store.refresh("source_a", [{
                    "url": "https://board-a.example/jobs/101",
                    "title": "ML Research Intern",
                    "company": "Acme Inc.",
                    "published_at": "2026-12-01T07:00:00Z",
                    "description": "Short description.",
                }])
            store.set_saved("https://board-a.example/jobs/101", True)

            # Repost on a new URL with bumped published_at and "(Repost)" suffix + a genuinely newer job
            with patch("internship_finder.storage._NOW", "'2026-12-10T09:00:00.000Z'"):
                store.refresh("source_b", [
                    {
                        "url": "https://board-b.example/jobs/999",
                        "title": "ML Research Intern (Repost)",
                        "company": "Acme",
                        "published_at": "2026-12-10T08:30:00Z",
                        "description": "Much longer description with full requirements and details.",
                        "location": "Remote",
                    },
                    {
                        "url": "https://board-b.example/jobs/1000",
                        "title": "Security Engineer Intern",
                        "company": "Beta Labs",
                        "published_at": "2026-12-09T12:00:00Z",
                    },
                ])

            jobs = {job["title"]: job for job in store.jobs()}
            self.assertEqual(len(jobs), 2)
            acme = jobs["ML Research Intern"]
            self.assertEqual(acme["url"], "https://board-a.example/jobs/101")
            self.assertEqual(acme["sources"], ["source_a", "source_b"])
            self.assertEqual(acme["published_at"], "2026-12-01T07:00:00Z")
            self.assertEqual(acme["first_seen"], "2026-12-01T08:00:00.000Z")
            self.assertTrue(acme["saved"])
            self.assertEqual(acme["location"], "Remote")
            self.assertIn("Much longer description", acme["description"])
            self.assertEqual(store.current_catalog_counts()["multiple_sources"], 1)

    def test_same_url_reseen_with_bumped_timestamp_never_advances_latest_date(self):
        with self.open_store() as store:
            with patch("internship_finder.storage._NOW", "'2026-12-01T08:00:00.000Z'"):
                store.refresh("board", [
                    {
                        "url": "https://board.example/jobs/1",
                        "title": "AI Engineer",
                        "company": "Alpha",
                        "published_at": "2026-12-01T07:00:00Z",
                    },
                    {
                        "url": "https://board.example/jobs/2",
                        "title": "Undated Role",
                        "company": "Gamma",
                    },
                ])

            with patch("internship_finder.storage._NOW", "'2026-12-10T08:00:00.000Z'"):
                store.refresh("board", [
                    {
                        "url": "https://board.example/jobs/1",
                        "title": "AI Engineer",
                        "company": "Alpha",
                        "published_at": "2026-12-10T07:59:00Z",
                    },
                    {
                        "url": "https://board.example/jobs/2",
                        "title": "Undated Role",
                        "company": "Gamma",
                        "published_at": "2026-12-10T07:59:00Z",
                    },
                ])

            by_url = {job["url"]: job for job in store.jobs()}
            self.assertEqual(by_url["https://board.example/jobs/1"]["published_at"], "2026-12-01T07:00:00Z")
            self.assertNotIn("published_at", by_url["https://board.example/jobs/2"])
            self.assertEqual(by_url["https://board.example/jobs/2"]["first_seen"], "2026-12-01T08:00:00.000Z")

    def test_deduplicates_same_specific_apply_url_and_legacy_db_duplicates(self):
        with self.open_store() as store:
            store.refresh("agg1", [{
                "url": "https://agg1.example/post/1",
                "apply_url": "https://boards.greenhouse.io/acme/jobs/777?utm_source=agg1",
                "title": "Backend Intern",
                "company": "Agg One",
                "published_at": "2026-12-02T10:00:00Z",
            }])
            store.refresh("agg2", [{
                "url": "https://agg2.example/post/2",
                "apply_url": "https://boards.greenhouse.io/acme/jobs/777?utm_source=agg2",
                "title": "Backend Engineering Intern",
                "company": "Agg Two",
                "published_at": "2026-12-08T10:00:00Z",
            }])
            jobs = store.jobs()
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0]["sources"], ["agg1", "agg2"])
            self.assertEqual(jobs[0]["published_at"], "2026-12-02T10:00:00Z")

        # Verify legacy database with pre-existing duplicate rows consolidates cleanly on open
        legacy_path = self.path.with_name("legacy-dups.sqlite3")
        with closing(sqlite3.connect(legacy_path)) as conn, conn:
            conn.executescript("""
                CREATE TABLE sources (
                    source TEXT PRIMARY KEY, status TEXT NOT NULL, error TEXT,
                    last_attempt TEXT NOT NULL, last_success TEXT
                );
                CREATE TABLE jobs (
                    url TEXT PRIMARY KEY, details TEXT NOT NULL,
                    applied INTEGER NOT NULL DEFAULT 0, saved INTEGER NOT NULL DEFAULT 0,
                    first_seen TEXT NOT NULL
                );
                CREATE TABLE job_sources (
                    source TEXT NOT NULL, url TEXT NOT NULL, stale INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (source, url)
                );
                INSERT INTO sources VALUES ('s1', 'ok', NULL, '2026-12-01', '2026-12-01');
                INSERT INTO sources VALUES ('s2', 'ok', NULL, '2026-12-05', '2026-12-05');
            """)
            conn.execute(
                "INSERT INTO jobs VALUES (?, ?, 0, 1, ?)",
                ("https://mercor.example/1", json.dumps({"title": "AI Tutor", "company": "Mercor", "published_at": "2026-12-01T00:00:00Z"}), "2026-12-01T00:00:00Z"),
            )
            conn.execute(
                "INSERT INTO jobs VALUES (?, ?, 1, 0, ?)",
                ("https://mercor.example/2", json.dumps({"title": "AI Tutor", "company": "Mercor", "published_at": "2026-12-05T00:00:00Z"}), "2026-12-05T00:00:00Z"),
            )
            conn.execute("INSERT INTO job_sources VALUES ('s1', 'https://mercor.example/1', 0)")
            conn.execute("INSERT INTO job_sources VALUES ('s2', 'https://mercor.example/2', 0)")

        with Store(legacy_path) as migrated:
            jobs = migrated.jobs()
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0]["url"], "https://mercor.example/1")
            self.assertEqual(jobs[0]["published_at"], "2026-12-01T00:00:00Z")
            self.assertEqual(jobs[0]["sources"], ["s1", "s2"])
            self.assertTrue(jobs[0]["saved"])
            self.assertTrue(jobs[0]["applied"])
            self.assertFalse(jobs[0]["dismissed"])

    def test_dismissed_persists_across_refresh_repost_dedupe_and_restart(self):
        original_url = "https://board-a.example/jobs/101"
        other_url = "https://board-a.example/jobs/202"
        with self.open_store() as store:
            store.refresh("source_a", [
                {
                    "url": original_url,
                    "apply_url": "https://boards.greenhouse.io/acme/jobs/555",
                    "title": "ML Research Intern",
                    "company": "Acme Inc.",
                    "published_at": "2026-12-01T07:00:00Z",
                },
                {
                    "url": other_url,
                    "title": "Security Intern",
                    "company": "Beta Labs",
                    "published_at": "2026-12-02T07:00:00Z",
                },
            ])
            store.set_dismissed(f"{original_url}/?utm_source=feed", True)

            self.assertEqual([job["url"] for job in store.jobs()], [other_url])
            all_jobs = {job["url"]: job for job in store.jobs(include_dismissed=True)}
            self.assertEqual(set(all_jobs), {original_url, other_url})
            self.assertTrue(all_jobs[original_url]["dismissed"])
            self.assertFalse(all_jobs[other_url]["dismissed"])

            # Re-scraping the same URL, a repost matching by fingerprint, and a repost
            # matching by apply_url must all preserve dismissed=True
            store.refresh("source_a", [
                {
                    "url": original_url,
                    "apply_url": "https://boards.greenhouse.io/acme/jobs/555",
                    "title": "ML Research Intern",
                    "company": "Acme Inc.",
                    "description": "Updated details",
                },
                {
                    "url": other_url,
                    "title": "Security Intern",
                    "company": "Beta Labs",
                },
            ])
            store.refresh("source_b", [
                {
                    "url": "https://board-b.example/jobs/999",
                    "title": "ML Research Intern (Repost)",
                    "company": "Acme",
                    "published_at": "2026-12-10T08:00:00Z",
                },
                {
                    "url": "https://board-c.example/post/777",
                    "apply_url": "https://boards.greenhouse.io/acme/jobs/555?utm_medium=agg",
                    "title": "Different Title Same Apply URL",
                    "company": "Aggregator Co",
                    "published_at": "2026-12-11T08:00:00Z",
                },
            ])

            self.assertEqual([job["url"] for job in store.jobs()], [other_url])
            self.assertEqual(store.dismissed_urls(), [original_url])
            all_jobs = {job["url"]: job for job in store.jobs(include_dismissed=True)}
            self.assertEqual(set(all_jobs), {original_url, other_url})
            self.assertTrue(all_jobs[original_url]["dismissed"])
            self.assertEqual(all_jobs[original_url]["sources"], ["source_a", "source_b"])

        # Reopening the store preserves dismissed state
        with self.open_store() as store:
            self.assertEqual([job["url"] for job in store.jobs()], [other_url])
            self.assertEqual(store.dismissed_urls(), [original_url])
            self.assertEqual(
                store.get_job_state(original_url),
                {"url": original_url, "applied": False, "saved": False, "dismissed": True},
            )

    def test_dismiss_and_undo_preserve_saved_and_applied_flags(self):
        with self.open_store() as store:
            store.refresh("example", [JOB])
            tracked_url = f"{URL}?utm_campaign=weekly"
            store.set_applied(tracked_url, True)
            self.assertEqual(
                store.get_job_state(URL),
                {"url": URL, "applied": True, "saved": True, "dismissed": False},
            )

            # Dismissing hides the listing from default queries without clearing saved/applied
            store.set_dismissed(tracked_url, True)
            self.assertEqual(
                store.get_job_state(URL),
                {"url": URL, "applied": True, "saved": True, "dismissed": True},
            )
            self.assertEqual(store.jobs(), [])
            self.assertEqual(store.saved_jobs(), [])
            self.assertEqual(store.dismissed_urls(), [URL])

            included, = store.saved_jobs(include_dismissed=True)
            self.assertTrue(included["applied"])
            self.assertTrue(included["saved"])
            self.assertTrue(included["dismissed"])

            # Undoing dismiss restores the listing with applied and saved intact
            store.set_dismissed(tracked_url, False)
            self.assertEqual(
                store.get_job_state(URL),
                {"url": URL, "applied": True, "saved": True, "dismissed": False},
            )
            self.assertEqual(store.dismissed_urls(), [])
            restored, = store.saved_jobs()
            self.assertEqual(restored["url"], URL)
            self.assertTrue(restored["applied"])
            self.assertTrue(restored["saved"])
            self.assertFalse(restored["dismissed"])

    def test_saved_jobs_returns_saved_or_applied_and_excludes_dismissed(self):
        u_saved = "https://example.org/jobs/1-saved"
        u_applied = "https://example.org/jobs/2-applied"
        u_dismissed_saved = "https://example.org/jobs/3-dismissed-saved"
        u_dismissed_applied = "https://example.org/jobs/4-dismissed-applied"
        u_plain = "https://example.org/jobs/5-plain"

        with self.open_store() as store:
            store.refresh("example", [
                {"url": u_saved, "title": "Saved Only"},
                {"url": u_applied, "title": "Applied Only"},
                {"url": u_dismissed_saved, "title": "Dismissed Saved"},
                {"url": u_dismissed_applied, "title": "Dismissed Applied"},
                {"url": u_plain, "title": "Plain"},
            ])
            store.set_saved(u_saved, True)

            store.set_applied(u_applied, True)
            store.set_saved(u_applied, False)

            store.set_saved(u_dismissed_saved, True)
            store.set_dismissed(u_dismissed_saved, True)

            store.set_applied(u_dismissed_applied, True)
            store.set_saved(u_dismissed_applied, False)
            store.set_dismissed(u_dismissed_applied, True)

            self.assertEqual(
                [job["url"] for job in store.saved_jobs()],
                [u_saved, u_applied],
            )
            self.assertEqual(
                [job["url"] for job in store.saved_jobs(include_dismissed=True)],
                [u_saved, u_applied, u_dismissed_saved, u_dismissed_applied],
            )
            self.assertEqual(
                store.dismissed_urls(),
                [u_dismissed_saved, u_dismissed_applied],
            )

    def test_dismissed_urls_are_sorted_and_catalog_counts_exclude_dismissed(self):
        u_c = "https://example.org/jobs/c"
        u_a = "https://example.org/jobs/a"
        u_b = "https://example.org/jobs/b"

        with self.open_store() as store:
            store.refresh("src1", [
                {"url": u_c, "title": "Role C", "company": "Co C", "published_at": "2026-12-01T00:00:00Z"},
                {"url": u_a, "title": "Role A", "company": "Co A"},
                {"url": u_b, "title": "Role B", "company": "Co B", "published_at": "2026-12-02T00:00:00Z"},
            ])
            store.refresh("src2", [
                {"url": u_b, "title": "Role B", "company": "Co B", "published_at": "2026-12-02T00:00:00Z"},
            ])
            self.assertEqual(
                store.current_catalog_counts(),
                {"listings": 3, "missing_dates": 1, "multiple_sources": 1},
            )

            store.set_dismissed(u_c, True)
            store.set_dismissed(u_a, True)
            self.assertEqual(store.dismissed_urls(), [u_a, u_c])
            self.assertEqual(
                store.current_catalog_counts(),
                {"listings": 1, "missing_dates": 0, "multiple_sources": 1},
            )

            store.set_dismissed(u_b, True)
            self.assertEqual(store.dismissed_urls(), [u_a, u_b, u_c])
            self.assertEqual(
                store.current_catalog_counts(),
                {"listings": 0, "missing_dates": 0, "multiple_sources": 0},
            )

            store.set_dismissed(u_b, False)
            self.assertEqual(store.dismissed_urls(), [u_a, u_c])
            self.assertEqual(
                store.current_catalog_counts(),
                {"listings": 1, "missing_dates": 0, "multiple_sources": 1},
            )

    def test_migration_adds_dismissed_idempotently_and_consolidates_dismissed_duplicates(self):
        legacy_path = self.path.with_name("no-dismissed-col.sqlite3")
        with closing(sqlite3.connect(legacy_path)) as conn, conn:
            conn.executescript("""
                CREATE TABLE sources (
                    source TEXT PRIMARY KEY, status TEXT NOT NULL, error TEXT,
                    last_attempt TEXT NOT NULL, last_success TEXT
                );
                CREATE TABLE jobs (
                    url TEXT PRIMARY KEY, details TEXT NOT NULL,
                    applied INTEGER NOT NULL DEFAULT 0 CHECK (applied IN (0, 1)),
                    saved INTEGER NOT NULL DEFAULT 0 CHECK (saved IN (0, 1)),
                    first_seen TEXT NOT NULL,
                    fingerprint TEXT
                );
                CREATE TABLE job_sources (
                    source TEXT NOT NULL, url TEXT NOT NULL, stale INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (source, url)
                );
                INSERT INTO sources VALUES ('s1', 'ok', NULL, '2026-12-01', '2026-12-01');
            """)
            conn.execute(
                "INSERT INTO jobs VALUES (?, ?, 0, 1, ?, ?)",
                (URL, json.dumps({"title": "ML Intern", "company": "Acme"}), "2026-12-01T00:00:00Z", "acme|ml intern"),
            )
            conn.execute("INSERT INTO job_sources VALUES ('s1', ?, 0)", (URL,))

        # First open runs ALTER TABLE migration; second open verifies idempotency
        with Store(legacy_path) as store:
            self.assertEqual(
                store.get_job_state(URL),
                {"url": URL, "applied": False, "saved": True, "dismissed": False},
            )
            store.set_dismissed(URL, True)
        with Store(legacy_path) as store:
            self.assertEqual(
                store.get_job_state(URL),
                {"url": URL, "applied": False, "saved": True, "dismissed": True},
            )

        # Verify _backfill_and_consolidate OR-merges dismissed across duplicate rows
        dup_path = self.path.with_name("dismissed-dups.sqlite3")
        with closing(sqlite3.connect(dup_path)) as conn, conn:
            conn.executescript("""
                CREATE TABLE sources (
                    source TEXT PRIMARY KEY, status TEXT NOT NULL, error TEXT,
                    last_attempt TEXT NOT NULL, last_success TEXT
                );
                CREATE TABLE jobs (
                    url TEXT PRIMARY KEY, details TEXT NOT NULL,
                    applied INTEGER NOT NULL DEFAULT 0 CHECK (applied IN (0, 1)),
                    saved INTEGER NOT NULL DEFAULT 0 CHECK (saved IN (0, 1)),
                    dismissed INTEGER NOT NULL DEFAULT 0 CHECK (dismissed IN (0, 1)),
                    first_seen TEXT NOT NULL,
                    fingerprint TEXT
                );
                CREATE TABLE job_sources (
                    source TEXT NOT NULL, url TEXT NOT NULL, stale INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (source, url)
                );
                INSERT INTO sources VALUES ('s1', 'ok', NULL, '2026-12-01', '2026-12-01');
                INSERT INTO sources VALUES ('s2', 'ok', NULL, '2026-12-05', '2026-12-05');
            """)
            # Pair 1: earlier row not dismissed, later duplicate dismissed
            conn.execute(
                "INSERT INTO jobs VALUES (?, ?, 0, 1, 0, ?, NULL)",
                ("https://dup.example/a1", json.dumps({"title": "AI Intern", "company": "Acme"}), "2026-12-01T00:00:00Z"),
            )
            conn.execute(
                "INSERT INTO jobs VALUES (?, ?, 1, 0, 1, ?, NULL)",
                ("https://dup.example/a2", json.dumps({"title": "AI Intern", "company": "Acme"}), "2026-12-05T00:00:00Z"),
            )
            conn.execute("INSERT INTO job_sources VALUES ('s1', 'https://dup.example/a1', 0)")
            conn.execute("INSERT INTO job_sources VALUES ('s2', 'https://dup.example/a2', 0)")
            # Pair 2: earlier row dismissed, later duplicate not dismissed
            conn.execute(
                "INSERT INTO jobs VALUES (?, ?, 0, 0, 1, ?, NULL)",
                ("https://dup.example/b1", json.dumps({"title": "Sec Intern", "company": "Beta"}), "2026-12-01T00:00:00Z"),
            )
            conn.execute(
                "INSERT INTO jobs VALUES (?, ?, 0, 1, 0, ?, NULL)",
                ("https://dup.example/b2", json.dumps({"title": "Sec Intern", "company": "Beta"}), "2026-12-05T00:00:00Z"),
            )
            conn.execute("INSERT INTO job_sources VALUES ('s1', 'https://dup.example/b1', 0)")
            conn.execute("INSERT INTO job_sources VALUES ('s2', 'https://dup.example/b2', 0)")

        with Store(dup_path) as store:
            self.assertEqual(store.jobs(), [])
            self.assertEqual(store.dismissed_urls(), ["https://dup.example/a1", "https://dup.example/b1"])
            all_jobs = {job["url"]: job for job in store.jobs(include_dismissed=True)}
            self.assertEqual(set(all_jobs), {"https://dup.example/a1", "https://dup.example/b1"})
            self.assertTrue(all_jobs["https://dup.example/a1"]["dismissed"])
            self.assertTrue(all_jobs["https://dup.example/a1"]["saved"])
            self.assertTrue(all_jobs["https://dup.example/a1"]["applied"])
            self.assertTrue(all_jobs["https://dup.example/b1"]["dismissed"])
            self.assertTrue(all_jobs["https://dup.example/b1"]["saved"])
            self.assertFalse(all_jobs["https://dup.example/b1"]["applied"])

    def test_dedupe_listings_preserves_dismissed_with_logical_or(self):
        merged = dedupe_listings([
            {
                "url": "https://a.example/1",
                "title": "ML Intern",
                "company": "Acme",
                "published_at": "2026-12-01T00:00:00Z",
                "applied": False,
                "saved": True,
                "dismissed": False,
                "sources": ["s1"],
            },
            {
                "url": "https://b.example/2",
                "title": "ML Intern (Repost)",
                "company": "Acme Inc.",
                "published_at": "2026-12-05T00:00:00Z",
                "applied": True,
                "saved": False,
                "dismissed": True,
                "sources": ["s2"],
            },
            {
                "url": "https://a.example/3",
                "title": "Sec Intern",
                "company": "Beta",
                "published_at": "2026-12-01T00:00:00Z",
                "dismissed": True,
                "sources": ["s1"],
            },
            {
                "url": "https://b.example/4",
                "title": "Sec Intern",
                "company": "Beta",
                "published_at": "2026-12-06T00:00:00Z",
                "dismissed": False,
                "sources": ["s2"],
            },
            {
                "url": "https://a.example/5",
                "title": "Web Intern",
                "company": "Gamma",
                "published_at": "2026-12-01T00:00:00Z",
                "dismissed": False,
                "sources": ["s1"],
            },
            {
                "url": "https://b.example/6",
                "title": "Web Intern",
                "company": "Gamma",
                "published_at": "2026-12-06T00:00:00Z",
                "dismissed": False,
                "sources": ["s2"],
            },
        ])
        by_url = {job["url"]: job for job in merged}
        self.assertEqual(set(by_url), {"https://a.example/1", "https://a.example/3", "https://a.example/5"})
        self.assertTrue(by_url["https://a.example/1"]["dismissed"])
        self.assertTrue(by_url["https://a.example/1"]["saved"])
        self.assertTrue(by_url["https://a.example/1"]["applied"])
        self.assertTrue(by_url["https://a.example/3"]["dismissed"])
        self.assertFalse(by_url["https://a.example/5"]["dismissed"])

    def test_multi_source_sequential_refreshes_reuse_cached_index_and_preserve_state(self):
        # Pre-seed an existing catalog so reopening exercises _backfill_and_consolidate -> cache handoff
        with self.open_store() as seed_store:
            with patch("internship_finder.storage._NOW", "'2026-12-01T08:00:00.000Z'"):
                seed_store.refresh("seed_src", [
                    {
                        "url": "https://seed.example/jobs/1",
                        "apply_url": "https://boards.greenhouse.io/acme/jobs/42",
                        "title": "ML Research Intern",
                        "company": "Acme Inc.",
                        "published_at": "2026-12-01T06:00:00Z",
                        "description": "Initial summary.",
                    },
                    {
                        "url": "https://seed.example/jobs/2",
                        "title": "Undated Security Intern",
                        "company": "Beta Labs",
                    },
                    {
                        "url": "https://seed.example/jobs/3",
                        "title": "Dismissed AI Intern",
                        "company": "Gamma Corp",
                        "published_at": "2026-12-01T05:00:00Z",
                    },
                ])
            seed_store.set_applied("https://seed.example/jobs/1", True)
            seed_store.set_saved("https://seed.example/jobs/2", True)
            seed_store.set_dismissed("https://seed.example/jobs/3", True)

        with self.open_store() as store:
            self.assertIsNotNone(store._index_by_url)
            self.assertIsNotNone(store._index_by_fp)
            self.assertIsNotNone(store._index_by_apply)

            full_job_scans: list[str] = []

            def trace(sql: str) -> None:
                normalized = " ".join(sql.split()).upper()
                if normalized.startswith("SELECT ") and " FROM JOBS" in normalized:
                    full_job_scans.append(normalized)

            store._connection.set_trace_callback(trace)

            # Refresh 250 distinct sources on the same Store instance without rescanning jobs
            with patch("internship_finder.storage._NOW", "'2026-12-05T10:00:00.000Z'"):
                for i in range(250):
                    batch = [
                        {
                            "url": f"https://src-{i}.example/jobs/{i}",
                            "title": f"Role {i}",
                            "company": f"Company {i}",
                            "published_at": "2026-12-05T09:00:00Z",
                        }
                    ]
                    if i == 0:
                        # Repost matching by fingerprint with bumped published_at and richer description
                        batch.append({
                            "url": "https://src-0.example/repost/ml",
                            "title": "ML Research Intern (Remote)",
                            "company": "Acme",
                            "published_at": "2026-12-05T09:30:00Z",
                            "description": "Much richer description from repost source.",
                        })
                    elif i == 1:
                        # Repost matching by apply_url
                        batch.append({
                            "url": "https://src-1.example/agg/ml",
                            "apply_url": "https://boards.greenhouse.io/acme/jobs/42?utm_source=agg",
                            "title": "Machine Learning Intern Role",
                            "company": "Aggregator",
                            "published_at": "2026-12-05T09:45:00Z",
                        })
                    elif i == 2:
                        # Same URL undated listing reseen with later published_at (> first_seen)
                        batch.append({
                            "url": "https://seed.example/jobs/2",
                            "title": "Undated Security Intern",
                            "company": "Beta Labs",
                            "published_at": "2026-12-05T09:00:00Z",
                        })
                    elif i == 3:
                        # Repost of dismissed listing
                        batch.append({
                            "url": "https://src-3.example/repost/dismissed",
                            "title": "Dismissed AI Intern - India",
                            "company": "Gamma",
                            "published_at": "2026-12-05T09:15:00Z",
                        })
                    elif i == 10:
                        # Repost of Role 0 introduced earlier in this same Store lifecycle
                        batch.append({
                            "url": "https://src-10.example/repost/role0",
                            "title": "Role 0 [Remote]",
                            "company": "Company 0",
                            "published_at": "2026-12-05T09:50:00Z",
                        })
                    store.refresh(f"src_{i}", batch)

            # Full jobs table must not have been scanned during the 250 refreshes
            self.assertEqual(full_job_scans, [])

            # Also verify lazy load scans at most once when starting from an invalidated index
            store._invalidate_index()
            for i in range(5):
                store.refresh(f"lazy_src_{i}", [{
                    "url": f"https://lazy-{i}.example/jobs/{i}",
                    "title": f"Lazy Role {i}",
                    "company": f"Lazy Co {i}",
                }])
            self.assertEqual(len(full_job_scans), 1)
            store._connection.set_trace_callback(None)

            all_jobs = {job["url"]: job for job in store.jobs(include_dismissed=True)}
            # 3 seed jobs + 250 src jobs + 5 lazy jobs = 258 unique canonical URLs
            self.assertEqual(len(all_jobs), 258)

            ml = all_jobs["https://seed.example/jobs/1"]
            self.assertEqual(ml["sources"], ["seed_src", "src_0", "src_1"])
            self.assertEqual(ml["published_at"], "2026-12-01T06:00:00Z")
            self.assertEqual(ml["first_seen"], "2026-12-01T08:00:00.000Z")
            self.assertTrue(ml["applied"])
            self.assertTrue(ml["saved"])
            self.assertFalse(ml["dismissed"])
            self.assertIn("Much richer description", ml["description"])

            undated = all_jobs["https://seed.example/jobs/2"]
            self.assertNotIn("published_at", undated)
            self.assertEqual(undated["first_seen"], "2026-12-01T08:00:00.000Z")
            self.assertTrue(undated["saved"])
            self.assertFalse(undated["applied"])
            self.assertEqual(undated["sources"], ["seed_src", "src_2"])

            dismissed = all_jobs["https://seed.example/jobs/3"]
            self.assertTrue(dismissed["dismissed"])
            self.assertEqual(dismissed["sources"], ["seed_src", "src_3"])
            self.assertEqual(dismissed["published_at"], "2026-12-01T05:00:00Z")

            role0 = all_jobs["https://src-0.example/jobs/0"]
            self.assertEqual(role0["sources"], ["src_0", "src_10"])
            self.assertEqual(role0["published_at"], "2026-12-05T09:00:00Z")
            self.assertEqual(role0["first_seen"], "2026-12-05T10:00:00.000Z")

    def test_refresh_rollback_invalidates_cached_index_and_reloads_cleanly(self):
        with self.open_store() as store:
            with patch("internship_finder.storage._NOW", "'2026-12-01T08:00:00.000Z'"):
                store.refresh("source_a", [{
                    "url": "https://a.example/jobs/1",
                    "title": "ML Intern",
                    "company": "Acme",
                    "published_at": "2026-12-01T07:00:00Z",
                    "description": "Committed description",
                }])

            # Trigger an exception mid-transaction after in-memory index mutations:
            # job/1 is mutated in-memory and job/2 is staged for insert, then json.dumps fails.
            with self.assertRaises(TypeError):
                store.refresh("source_b", [
                    {
                        "url": "https://a.example/jobs/1",
                        "title": "ML Intern",
                        "company": "Acme",
                        "description": "Uncommitted description that must roll back",
                    },
                    {
                        "url": "https://b.example/jobs/2",
                        "title": "Ghost Role",
                        "company": "Ghost Co",
                        "unserializable": object(),
                    },
                ])

            # Cache must be invalidated on rollback
            self.assertIsNone(store._index_by_url)
            self.assertIsNone(store._index_by_fp)
            self.assertIsNone(store._index_by_apply)

            # Database must contain only the committed state
            jobs_after_rollback = store.jobs()
            self.assertEqual(len(jobs_after_rollback), 1)
            self.assertEqual(jobs_after_rollback[0]["url"], "https://a.example/jobs/1")
            self.assertEqual(jobs_after_rollback[0]["description"], "Committed description")
            self.assertEqual(jobs_after_rollback[0]["sources"], ["source_a"])

            # Subsequent refresh reloads cache cleanly and does not see Ghost Role
            with patch("internship_finder.storage._NOW", "'2026-12-02T09:00:00.000Z'"):
                store.refresh("source_c", [{
                    "url": "https://c.example/jobs/2-real",
                    "title": "Ghost Role",
                    "company": "Ghost Co",
                    "published_at": "2026-12-02T08:00:00Z",
                }])

            self.assertIsNotNone(store._index_by_url)
            by_url = {job["url"]: job for job in store.jobs()}
            self.assertEqual(set(by_url), {"https://a.example/jobs/1", "https://c.example/jobs/2-real"})
            self.assertEqual(by_url["https://a.example/jobs/1"]["description"], "Committed description")
            self.assertEqual(by_url["https://c.example/jobs/2-real"]["first_seen"], "2026-12-02T09:00:00.000Z")

            # Also verify rollback on a SQLite error (e.g. trigger aborting insert)
            store._connection.execute(
                """
                CREATE TEMP TRIGGER abort_bad_job
                BEFORE INSERT ON jobs
                WHEN NEW.url = 'https://bad.example/abort'
                BEGIN
                    SELECT RAISE(ABORT, 'simulated db failure');
                END;
                """
            )
            with self.assertRaises(sqlite3.IntegrityError):
                store.refresh("source_d", [
                    {
                        "url": "https://d.example/jobs/transient",
                        "title": "Transient Role",
                        "company": "Temp Co",
                    },
                    {
                        "url": "https://bad.example/abort",
                        "title": "Trigger Role",
                        "company": "Fail Co",
                    },
                ])

            self.assertIsNone(store._index_by_url)
            self.assertIsNone(store._index_by_fp)
            self.assertIsNone(store._index_by_apply)
            self.assertEqual(
                {job["url"] for job in store.jobs()},
                {"https://a.example/jobs/1", "https://c.example/jobs/2-real"},
            )

    def test_listing_fingerprint_collapses_trailing_workplace_and_location_noise(self):
        base = listing_fingerprint({"company": "Acme Inc.", "title": "ML Research Intern"})
        self.assertEqual(base, "acme|ml research intern")

        variants = [
            "ML Research Intern (Remote)",
            "ML Research Intern [Remote]",
            "ML Research Intern - Remote",
            "ML Research Intern | Remote",
            "ML Research Intern, Remote",
            "ML Research Intern (100% Remote)",
            "ML Research Intern (Fully Remote)",
            "ML Research Intern (WFH)",
            "ML Research Intern [WFH]",
            "ML Research Intern - WFH",
            "ML Research Intern (Work From Home)",
            "ML Research Intern (India)",
            "ML Research Intern [India]",
            "ML Research Intern - India",
            "ML Research Intern (Remote, India)",
            "ML Research Intern (India - Remote)",
            "ML Research Intern (Remote) - India",
            "ML Research Intern - India (Remote)",
            "ML Research Intern (Remote) (Repost)",
            "ML Research Intern (Repost) - India",
            "ML Research Intern (Worldwide)",
        ]
        for title in variants:
            with self.subTest(title=title):
                self.assertEqual(
                    listing_fingerprint({"company": "Acme", "title": title}),
                    base,
                )

        # Distinct titles and non-noise suffixes must remain separate and non-empty
        self.assertNotEqual(
            listing_fingerprint({"company": "Acme", "title": "ML Research Intern (US Only)"}),
            base,
        )
        self.assertNotEqual(
            listing_fingerprint({"company": "Acme", "title": "ML Research Intern (Remote - US)"}),
            base,
        )
        self.assertNotEqual(
            listing_fingerprint({"company": "Acme", "title": "ML Research Intern (Summer 2027)"}),
            base,
        )
        self.assertEqual(
            listing_fingerprint({"company": "Acme", "title": "Remote ML Research Intern"}),
            "acme|remote ml research intern",
        )
        self.assertEqual(
            listing_fingerprint({"company": "Acme", "title": "(Remote)"}),
            "acme|remote",
        )

        # Verify end-to-end Store.refresh() collapses trailing (Remote) / - India reposts
        with self.open_store() as store:
            store.refresh("board_a", [{
                "url": "https://board-a.example/jobs/1",
                "title": "Security Analyst Intern",
                "company": "Shield Labs",
                "published_at": "2026-12-01T08:00:00Z",
            }])
            store.refresh("board_b", [{
                "url": "https://board-b.example/jobs/2",
                "title": "Security Analyst Intern (Remote)",
                "company": "Shield Labs",
                "published_at": "2026-12-05T08:00:00Z",
            }])
            store.refresh("board_c", [{
                "url": "https://board-c.example/jobs/3",
                "title": "Security Analyst Intern - India",
                "company": "Shield Labs Ltd.",
                "published_at": "2026-12-06T08:00:00Z",
            }])
            store.refresh("board_d", [{
                "url": "https://board-d.example/jobs/4",
                "title": "Security Analyst Intern (WFH)",
                "company": "Shield Labs",
                "published_at": "2026-12-07T08:00:00Z",
            }])

            jobs = store.jobs()
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0]["url"], "https://board-a.example/jobs/1")
            self.assertEqual(jobs[0]["sources"], ["board_a", "board_b", "board_c", "board_d"])
            self.assertEqual(jobs[0]["published_at"], "2026-12-01T08:00:00Z")
