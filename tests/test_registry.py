"""Contract tests for the live-verified curated sources.json registry and local-only setup."""

import json
import unittest
from pathlib import Path

from internship_finder.sources import ENDPOINTS, PUBLIC_FEEDS, WEWORKREMOTELY_FEEDS
from internship_finder.web import source_name


ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = ROOT / "sources.json"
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

    def test_curated_source_count_and_no_bloat(self):
        count = len(self.enabled_sources)
        self.assertGreaterEqual(count, 40)
        self.assertLessEqual(count, 120)

    def test_zero_duplicate_source_names(self):
        self.assertEqual(len(self.enabled_names), len(set(self.enabled_names)))

    def test_every_enabled_source_has_valid_schema(self):
        for entry in self.enabled_sources:
            provider = entry.get("type")
            self.assertIn(provider, VALID_PROVIDERS, f"Unsupported source type: {entry}")
            if provider in ENDPOINTS:
                board = entry.get("board", "")
                self.assertRegex(board, r"^[\w-]+$", f"Invalid board slug: {entry}")
            elif provider == "weworkremotely" and entry.get("feed"):
                self.assertIn(entry["feed"], WEWORKREMOTELY_FEEDS)
            elif provider == "jobicy":
                if entry.get("industry"):
                    self.assertRegex(entry["industry"], r"^[A-Za-z0-9_-]{1,64}$")
                if entry.get("tag"):
                    self.assertRegex(entry["tag"], r"^[A-Za-z0-9_.+-]{1,64}$")
                if entry.get("geo"):
                    self.assertRegex(entry["geo"], r"^[A-Za-z0-9_-]{1,64}$")
            if "max_listings" in entry:
                self.assertIs(type(entry["max_listings"]), int)
                self.assertGreaterEqual(entry["max_listings"], 1)

    def test_broken_reddit_mastodon_freelancer_and_spam_boards_excluded(self):
        providers = {entry.get("type") for entry in self.enabled_sources}
        self.assertNotIn("reddit", providers)
        self.assertNotIn("mastodon", providers)
        self.assertNotIn("freelancer", providers)

        boards = {
            str(entry.get("board", "")).lower()
            for entry in self.enabled_sources
            if entry.get("board")
        }
        self.assertNotIn("mercor", boards)
        self.assertNotIn("turing", boards)

    def test_internshala_is_consolidated_and_capped_at_30(self):
        internshala_entries = [
            entry for entry in self.enabled_sources if entry.get("type") == "internshala"
        ]
        self.assertEqual(len(internshala_entries), 1)
        cap = internshala_entries[0].get("max_listings")
        self.assertIs(type(cap), int)
        self.assertLessEqual(cap, 30)
        self.assertGreater(cap, 0)

    def test_filters_cover_all_four_tracks_full_time_and_india_plus_worldwide_remote(self):
        filters = self.config.get("filters", {})
        self.assertEqual(
            set(filters.get("categories", [])),
            {"ai-agents", "cybersecurity", "llm-eval-rl", "software"},
        )
        self.assertTrue(
            {"full-time", "internship", "apprenticeship", "part-time", "contract", "unspecified"}.issubset(
                set(filters.get("employment", []))
            )
        )
        self.assertEqual(
            set(filters.get("eligibility", [])),
            {"worldwide", "india", "bengaluru-hybrid", "india-hybrid", "india-onsite", "uncertain"},
        )
        max_age_days = filters.get("max_age_days")
        self.assertIs(type(max_age_days), int)
        self.assertGreater(max_age_days, 0)

        concurrency = self.config.get("source_concurrency")
        self.assertIs(type(concurrency), int)
        self.assertGreaterEqual(concurrency, 8)
        self.assertLessEqual(concurrency, 32)

    def test_curated_high_signal_sources_configured(self):
        name_set = set(self.enabled_names)
        for required in (
            "eightythousandhours:80,000 Hours",
            "himalayas:Himalayas",
            "internscan:InternScan",
            "unstop:Unstop",
            "internshala:Internshala",
            "jobicy:anywhere",
            "jobicy:india",
            "greenhouse:zscaler",
            "greenhouse:cloudsek",
            "ashby:sarvam",
        ):
            self.assertIn(required, name_set)

    def test_public_github_pages_workflow_removed_for_local_only_privacy(self):
        self.assertFalse((ROOT / ".github" / "workflows" / "pages.yml").exists())
        self.assertFalse((ROOT / "internship_finder" / "static_export.py").exists())
        self.assertFalse((ROOT / "internship_finder" / "paid_work.py").exists())


if __name__ == "__main__":
    unittest.main()
