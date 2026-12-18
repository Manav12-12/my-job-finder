import json
import unittest
from pathlib import Path

from internship_finder.sources import ENDPOINTS, PUBLIC_FEEDS, WEWORKREMOTELY_FEEDS
from internship_finder.web import source_name


REGISTRY_PATH = Path(__file__).resolve().parents[1] / "sources.json"
VALID_PROVIDERS = {*ENDPOINTS, *PUBLIC_FEEDS, "json", "rss"}


class RegistryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        cls.enabled_sources = [
            entry for entry in cls.config.get("sources", [])
            if entry.get("enabled") is not False
        ]
        cls.enabled_names = [source_name(entry) for entry in cls.enabled_sources]

    def test_enabled_source_count_within_target_bounds(self):
        count = len(self.enabled_sources)
        self.assertGreaterEqual(count, 150)
        self.assertLessEqual(count, 300)
        self.assertGreaterEqual(count, 220)
        self.assertLessEqual(count, 260)

    def test_zero_duplicate_source_names(self):
        self.assertEqual(len(self.enabled_names), len(set(self.enabled_names)))

    def test_every_enabled_source_has_valid_schema(self):
        for entry in self.enabled_sources:
            provider = entry.get("type")
            self.assertIn(provider, VALID_PROVIDERS, f"Unsupported source type: {entry}")
            if provider in ENDPOINTS:
                board = entry.get("board", "")
                self.assertRegex(board, r"^[\w-]+$", f"Invalid board slug: {entry}")
            elif provider == "reddit":
                self.assertRegex(entry.get("subreddit", ""), r"^[A-Za-z0-9_]{2,32}$")
            elif provider == "mastodon":
                instance = entry.get("instance", "mastodon.social")
                tag = entry.get("tag", "hiring")
                self.assertRegex(instance, r"^[A-Za-z0-9.-]{3,128}$")
                self.assertNotIn("..", instance)
                self.assertRegex(tag, r"^[A-Za-z0-9_]{1,64}$")
            elif provider == "weworkremotely" and entry.get("feed"):
                self.assertIn(entry["feed"], WEWORKREMOTELY_FEEDS)
            elif provider == "remotive" and entry.get("category"):
                self.assertRegex(entry["category"], r"^[A-Za-z0-9_-]{1,64}$")
            elif provider == "jobicy":
                if entry.get("industry"):
                    self.assertRegex(entry["industry"], r"^[A-Za-z0-9_-]{1,64}$")
                if entry.get("tag"):
                    self.assertRegex(entry["tag"], r"^[A-Za-z0-9_.+-]{1,64}$")

    def test_broken_hachyderm_not_enabled_and_replacements_present(self):
        mastodon_instances = {
            entry.get("instance")
            for entry in self.enabled_sources
            if entry.get("type") == "mastodon"
        }
        self.assertNotIn("hachyderm.io", mastodon_instances)
        self.assertFalse(any("hachyderm.io" in name for name in self.enabled_names))
        self.assertTrue(
            {"fosstodon.org", "techhub.social", "sigmoid.social"}.issubset(mastodon_instances)
        )

    def test_spam_ats_boards_excluded(self):
        boards = {
            str(entry.get("board", "")).lower()
            for entry in self.enabled_sources
            if entry.get("board")
        }
        self.assertNotIn("mercor", boards)
        self.assertNotIn("turing", boards)

    def test_filters_max_age_days_and_source_concurrency(self):
        filters = self.config.get("filters", {})
        max_age_days = filters.get("max_age_days")
        self.assertIs(type(max_age_days), int)
        self.assertGreater(max_age_days, 0)

        concurrency = self.config.get("source_concurrency")
        self.assertIs(type(concurrency), int)
        self.assertGreaterEqual(concurrency, 12)
        self.assertLessEqual(concurrency, 32)

    def test_new_providers_and_expanded_feeds_configured(self):
        providers = {entry.get("type") for entry in self.enabled_sources}
        for provider in ("rippling", "jobscollider", "fossjobs", "nodesk", "cybersecurityjobsite"):
            self.assertIn(provider, providers)

        name_set = set(self.enabled_names)
        expected_feeds = {
            "rippling:rippling",
            "jobscollider:JobsCollider",
            "fossjobs:FOSSJobs",
            "nodesk:NoDesk",
            "cybersecurityjobsite:CyberSecurityJobsite",
            "weworkremotely:fullstack",
            "weworkremotely:backend",
            "weworkremotely:frontend",
            "weworkremotely:devops",
            "remotive:data",
            "remotive:software-dev",
            "remotive:devops",
            "jobicy:data-science",
            "jobicy:dev",
            "jobicy:engineering",
            "jobicy::ai",
            "jobicy::security",
            "jobicy::intern",
            "reddit:MLjobs",
            "reddit:CyberSecurityJobs",
            "reddit:PythonJobs",
            "reddit:remotepython",
            "reddit:datasciencejobs",
            "reddit:aijobs",
            "reddit:techjobs",
        }
        self.assertTrue(expected_feeds.issubset(name_set))

    def test_internshala_and_unstop_upgrades(self):
        internshala_entries = [
            entry for entry in self.enabled_sources if entry.get("type") == "internshala"
        ]
        self.assertGreaterEqual(len(internshala_entries), 2)
        all_categories = {
            slug for entry in internshala_entries for slug in entry.get("categories", [])
        }
        self.assertGreaterEqual(len(all_categories), 15)
        self.assertIn("work-from-home-machine-learning-internships", all_categories)
        self.assertIn("work-from-home-cyber-security-internships", all_categories)

        unstop = next(
            entry for entry in self.enabled_sources if entry.get("type") == "unstop"
        )
        expected_queries = {
            "machine learning",
            "artificial intelligence",
            "cybersecurity",
            "data science",
            "deep learning",
            "nlp",
            "computer vision",
            "information security",
            "software development",
            "web development",
            "full stack",
            "backend",
        }
        self.assertTrue(expected_queries.issubset(set(unstop.get("queries", []))))


if __name__ == "__main__":
    unittest.main()
