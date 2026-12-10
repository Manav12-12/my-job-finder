import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from internship_finder.storage import Store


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
            self.assertEqual(store.saved_jobs(), [])
            self.assertTrue(store.jobs()[0]["applied"])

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
                {"url": URL, "applied": False, "saved": False},
            )
            self.assertIsNone(store.get_job_state("https://example.org/jobs/unknown"))

            # Marking an unsaved listing applied sets both applied and saved
            store.set_applied(tracked_url, True)
            self.assertEqual(
                store.get_job_state(tracked_url),
                {"url": URL, "applied": True, "saved": True},
            )
            saved, = store.saved_jobs()
            self.assertEqual(saved["url"], URL)
            self.assertTrue(saved["applied"])
            self.assertTrue(saved["saved"])

            # Undoing applied clears only applied and preserves saved
            store.set_applied(tracked_url, False)
            self.assertEqual(
                store.get_job_state(URL),
                {"url": URL, "applied": False, "saved": True},
            )
            saved, = store.saved_jobs()
            self.assertFalse(saved["applied"])
            self.assertTrue(saved["saved"])

            # Re-applying and then removing saved clears only saved and preserves applied
            store.set_applied(URL, True)
            store.set_saved(tracked_url, False)
            self.assertEqual(
                store.get_job_state(URL),
                {"url": URL, "applied": True, "saved": False},
            )
            self.assertEqual(store.saved_jobs(), [])
            self.assertTrue(store.jobs()[0]["applied"])
            self.assertFalse(store.jobs()[0]["saved"])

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
