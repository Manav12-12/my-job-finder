import tempfile
import unittest
from pathlib import Path

from internship_finder.fit import assess
from internship_finder.storage import Store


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
