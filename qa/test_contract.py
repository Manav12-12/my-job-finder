import http.client
import json
import tempfile
import unittest
from pathlib import Path
from threading import Barrier, Thread
from urllib.parse import urlencode
from unittest.mock import patch

from internship_finder.fit import assess
from internship_finder.storage import Store
from internship_finder.web import REFRESH_INTERVAL, CatalogServer, Product


class Acceptance(unittest.TestCase):
    def test_refresh_preserves_applied_status(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "catalog.sqlite3")
            job = {
                "url": "https://example.org/jobs/1",
                "title": "Machine Learning Intern",
                "company": "Example",
                "description": "Build ML tools.",
                "location": "Worldwide",
                "eligibility": "worldwide",
                "employment": "internship",
                "category": "machine-learning",
            }
            store.refresh("example", [job])
            store.set_applied(job["url"], True)
            store.refresh("example", [{**job, "description": "Updated"}])
            jobs = store.jobs()
            self.assertEqual(len(jobs), 1)
            self.assertTrue(jobs[0]["applied"])
            self.assertEqual(jobs[0]["description"], "Updated")

    def test_required_and_preferred_are_distinct(self):
        result = assess("Python", "Required: Python, SQL\nPreferred: Docker")
        self.assertIn("python", result["required_matches"])
        self.assertIn("sql", result["required_gaps"])
        self.assertIn("docker", result["preferred_gaps"])

    def test_browser_write_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "sources.json"
            config.write_text(json.dumps({"sources": []}))
            product = Product(root / "state", config)
            with CatalogServer(product, 0) as server:
                worker = Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                    self.addCleanup(client.close)
                    client.request("GET", "/")
                    response = client.getresponse()
                    self.assertEqual(response.status, 200)
                    # Chromium sends a null Origin on form submission under no-referrer.
                    self.assertEqual(response.getheader("Referrer-Policy"), "same-origin")
                    response.read()

                    payload = urlencode({"resume": "Python"})
                    for origin, status in (
                        ("https://example.org", 403),
                        ("null", 403),
                        (f"http://127.0.0.1:{server.server_port}", 303),
                    ):
                        client.request("POST", "/resume", payload, {
                            "Origin": origin,
                            "Content-Type": "application/x-www-form-urlencoded",
                        })
                        response = client.getresponse()
                        self.assertEqual(response.status, status)
                        response.read()
                        self.assertEqual(product.read_resume(), "Python" if status == 303 else "")
                finally:
                    server.shutdown()
                    worker.join(timeout=5)

    def test_refresh_catches_up_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "sources.json"
            config.write_text(json.dumps({"sources": []}))
            state = root / "state"
            with patch("internship_finder.web.time", return_value=1):
                self.assertEqual(Product(state, config).refresh(), "complete")
            with patch("internship_finder.web.time", return_value=REFRESH_INTERVAL):
                self.assertEqual(Product(state, config).refresh(), "current")
            with patch("internship_finder.web.time", return_value=1 + REFRESH_INTERVAL):
                self.assertEqual(Product(state, config).refresh(), "complete")

    def test_refresh_fetches_sources_concurrently_and_keeps_partial_success(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "sources.json"
            config.write_text(json.dumps({
                "source_concurrency": 2,
                "sources": [{"type": "greenhouse", "board": board} for board in ("one", "two")],
            }))
            product = Product(root / "state", config)
            both_fetching = Barrier(2, timeout=2)

            def fetch(config):
                both_fetching.wait()
                if config["sources"][0]["board"] == "two":
                    raise TimeoutError("Feed timed out")
                return []

            with patch("internship_finder.web.fetch", side_effect=fetch):
                self.assertEqual(product.refresh(), "errors")
            with product.store() as store:
                self.assertEqual([(row["source"], row["status"]) for row in store.sources()],
                                 [("greenhouse:one", "ok"), ("greenhouse:two", "error")])
