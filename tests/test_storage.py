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
