import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from internship_finder.sources import fetch
from internship_finder.web import Product, source_name


URL = "https://example.org/jobs/1"
TITLE = "Machine Learning Intern"


class SourcesTest(unittest.TestCase):
    def fetch_rows(self, provider, payloads, *, filters=None, **source):
        config = {
            "sources": [{"type": provider, "board": "example", "company": "Example", **source}],
            "filters": filters or {},
            "http": {"page_size": 1, "max_pages": 3},
        }
        bodies = [
            BytesIO(payload.encode() if isinstance(payload, str) else json.dumps(payload).encode())
            for payload in payloads
        ]
        with patch("internship_finder.sources.urlopen", side_effect=bodies) as open_url:
            jobs = list(fetch(config))
        return jobs, open_url.call_args_list

    def test_greenhouse_contract_and_description(self):
        jobs, calls = self.fetch_rows("greenhouse", [{"jobs": [{
            "title": TITLE, "absolute_url": URL, "location": {"name": "Remote - Worldwide"},
            "content": "&lt;p&gt;Build models.&lt;/p&gt;&lt;p&gt;Required: Python&lt;/p&gt;",
        }]}])
        self.assertEqual(jobs, [{
            "url": URL, "title": TITLE, "company": "Example",
            "description": "Build models.\nRequired: Python", "location": "Remote - Worldwide",
            "eligibility": "worldwide", "employment": "internship", "category": "machine-learning",
            "published_at": None,
        }])
        self.assertTrue(calls[0].args[0].full_url.endswith("/example/jobs?content=true"))
        self.assertGreater(calls[0].kwargs["timeout"], 0)

    def test_lever_paginates_and_filters_restricted_geography(self):
        base = {"text": "Cybersecurity Intern", "hostedUrl": URL, "workplaceType": "remote"}
        jobs, calls = self.fetch_rows("lever", [
            [{**base, "categories": {"location": "United States"}}],
            [{**base, "categories": {"location": "Remote"}}],
            [],
        ])
        self.assertEqual([job["eligibility"] for job in jobs], ["uncertain"])
        self.assertEqual([job["category"] for job in jobs], ["cybersecurity"])
        self.assertEqual(
            [parse_qs(urlsplit(call.args[0].full_url).query)["skip"] for call in calls],
            [["0"], ["1"], ["2"]],
        )

    def test_ashby_secondary_locations_and_unlisted_posts(self):
        posting = {
            "title": "AI Research Intern", "jobUrl": URL, "descriptionPlain": "Research",
            "location": "London", "workplaceType": "Hybrid", "employmentType": "Intern",
            "secondaryLocations": [{"location": "Bangalore"}],
        }
        jobs, _ = self.fetch_rows("ashby", [{"jobs": [posting, {**posting, "isListed": False}]}])
        self.assertEqual([job["eligibility"] for job in jobs], ["bengaluru-hybrid"])

    def test_lever_page_cap_and_country_fallback(self):
        posting = {
            "text": TITLE, "hostedUrl": URL, "country": "IN",
            "categories": {"location": "Remote", "commitment": "Intern"},
        }
        jobs, calls = self.fetch_rows("lever", [[posting]] * 3, region="eu")
        self.assertEqual([job["eligibility"] for job in jobs], ["india"] * 3)
        self.assertEqual(len(calls), 3)
        self.assertEqual(urlsplit(calls[0].args[0].full_url).hostname, "api.eu.lever.co")

    def test_authorized_rss(self):
        rss = f"""<rss version="2.0"><channel><item>
            <title>Security Engineer (Part-time)</title><link>{URL}</link>
            <description><![CDATA[<p>Work remotely from India.</p>]]></description>
            <pubDate>Thu, 02 Jan 2025 05:30:00 +0530</pubDate>
            <location>Remote</location></item></channel></rss>"""
        jobs, _ = self.fetch_rows("rss", [rss], url=URL, authorized=True)
        self.assertEqual([job["eligibility"] for job in jobs], ["india"])
        self.assertEqual(jobs[0]["published_at"], "2025-01-02T00:00:00Z")
        jobs, calls = self.fetch_rows("rss", [], url=URL)
        self.assertEqual((jobs, calls), ([], []))

    def test_json_import_filters_and_explicit_restrictions(self):
        base = {"title": TITLE, "url": URL, "location": "Remote"}
        rows = [
            {**base, "location": "Remote - Worldwide", "description": "Applicants must be based in the UK."},
            {**base, "description": "Work with our global team."},
            {**base, "location": "Remote - APAC"},
            {**base, "title": "Marketing Intern", "description": "Use AI tools."},
            {**base, "title": "AI Engineer", "employment": "full-time"},
            {**base, "location": "Remote - Canada"},
            {**base, "location": "On-site in Bengaluru"},
            {**base, "location": "Remote - Worldwide (excluding India)"},
            {**base, "description": "Work from anywhere in the United States."},
        ]
        jobs, _ = self.fetch_rows("json", [rows], url=URL, authorized=True)
        self.assertEqual([job["eligibility"] for job in jobs], ["uncertain", "uncertain"])
        jobs, _ = self.fetch_rows(
            "json", [{"jobs": rows}], url=URL, authorized=True,
            filters={"eligibility": ["restricted"]},
        )
        self.assertEqual([job["eligibility"] for job in jobs], ["restricted"] * 4)

    def test_indian_office_location_does_not_imply_remote(self):
        posting = {"title": TITLE, "absolute_url": URL, "content": "Work at our office."}
        labels = ["Bengaluru, India", "Remote - India", "Hybrid - Bengaluru"]
        jobs, _ = self.fetch_rows("greenhouse", [{"jobs": [
            {**posting, "location": {"name": label}} for label in labels
        ]}])
        self.assertEqual([job["eligibility"] for job in jobs], ["india", "bengaluru-hybrid"])

    def test_remotive_retains_listing_url_and_employer(self):
        url = "https://remotive.com/remote-jobs/machine-learning-intern-1"
        jobs, _ = self.fetch_rows("remotive", [{"jobs": [{
            "title": TITLE, "url": url, "company_name": "Example Labs",
            "candidate_required_location": "Worldwide", "job_type": "part_time",
            "description": "<p>Build models.</p>",
            "publication_date": "2025-01-02T00:00:00",
        }]}])
        self.assertEqual([(job["url"], job["company"], job["eligibility"]) for job in jobs],
                         [(url, "Example Labs", "worldwide")])
        self.assertEqual(jobs[0]["published_at"], "2025-01-02T00:00:00")

    def test_jobicy_distinguishes_explicit_worldwide_and_unknown(self):
        posting = {
            "jobTitle": "Cybersecurity Engineer", "url": "https://jobicy.com/jobs/123",
            "companyName": "Example Labs", "jobType": ["Part-Time"],
            "pubDate": "2025-01-02T05:30:00+05:30",
        }
        jobs, _ = self.fetch_rows("jobicy", [{"jobs": [
            {**posting, "jobGeo": "Anywhere"},
            {**posting, "jobGeo": "Remote"},
            {**posting, "jobGeo": "United States"},
        ]}])
        self.assertEqual([(job["employment"], job["eligibility"]) for job in jobs],
                         [("part-time", "worldwide"), ("part-time", "uncertain")])
        self.assertEqual(jobs[0]["published_at"], "2025-01-02T00:00:00Z")

    def test_himalayas_queries_and_preserves_application_url(self):
        url = "https://himalayas.app/companies/example/jobs/ml-intern"
        posting = {
            "title": TITLE, "guid": url, "companyName": "Example",
            "employmentType": "Intern", "expiryDate": 4_000_000_000,
            "applicationLink": url + "?utm_source=api",
            "pubDate": 1_735_776_000,
        }
        jobs, calls = self.fetch_rows("himalayas", [{"jobs": [
            posting,
            {**posting, "locationRestrictions": [], "timezoneRestrictions": []},
            {**posting, "locationRestrictions": ["IN"], "timezoneRestrictions": []},
            {**posting, "timezoneRestrictions": [-5, -4]},
            {**posting, "expiryDate": 1},
        ]}, {"jobs": []}], queries=["machine learning"])
        self.assertEqual([job["eligibility"] for job in jobs], ["uncertain", "worldwide", "india"])
        self.assertIsNone(jobs[0]["published_at"])
        self.assertEqual(jobs[0]["source_updated_at"], "2025-01-02T00:00:00+00:00")
        self.assertEqual(jobs[0]["apply_url"], posting["applicationLink"])
        query = parse_qs(urlsplit(calls[0].args[0].full_url).query)
        self.assertEqual(query["country"], ["IN"])
        self.assertEqual(query["q"], ["machine learning"])

    def test_bounded_response(self):
        config = {
            "sources": [{"type": "json", "url": URL, "authorized": True}],
            "http": {"max_bytes": 10},
        }
        with patch("internship_finder.sources.urlopen", return_value=BytesIO(b"x" * 11)):
            with self.assertRaisesRegex(ValueError, "bytes"):
                list(fetch(config))

    def test_himalayas_internship_pass_is_separate_from_job_keywords(self):
        posting = {
            "title": TITLE, "guid": URL, "applicationLink": URL,
            "employmentType": "Intern", "expiryDate": 4_000_000_000,
            "locationRestrictions": [], "timezoneRestrictions": [],
        }
        page = {"jobs": [posting], "offset": 0, "totalCount": 1}
        empty = {"jobs": []}
        jobs, calls = self.fetch_rows(
            "himalayas", [page, page, *([empty] * 5)],
            queries=["machine learning"], internship_search=True,
        )
        self.assertEqual([job["url"] for job in jobs], [URL])
        queries = [parse_qs(urlsplit(call.args[0].full_url).query) for call in calls]
        self.assertTrue(all(query["page"] == ["1"] for query in queries))
        recent, *targeted, keyword = queries
        self.assertEqual(recent["employment_type"], ["Intern"])
        self.assertEqual(recent["sort"], ["recent"])
        self.assertNotIn("q", recent)
        self.assertEqual([query["q"][0] for query in targeted],
                         ["machine learning", "ai", "cybersecurity", "security", "research"])
        self.assertTrue(all(query["employment_type"] == ["Intern"] for query in targeted))
        self.assertEqual(keyword["q"], ["machine learning"])
        self.assertIn("Contractor", keyword["employment_type"][0])

    def test_unstop_searches_and_normalizes_work_arrangements(self):
        posting = {"title": TITLE, "organisation": {"name": "Example Labs"},
                   "end_date": "2099-01-01T00:00:00+05:30"}
        rows = [
            {**posting, "seo_url": URL, "jobDetail": {"type": "wfh", "locations": ["India"]}},
            {**posting, "title": "Cybersecurity Apprentice", "public_url": "/internships/hybrid",
             "jobDetail": {"type": "hybrid", "locations": ["Bengaluru", {"name": "Mysuru"}]}},
            {**posting, "title": "Hybrid Machine Learning Intern", "public_url": "internships/onsite",
             "jobDetail": {"type": "office", "locations": ["Bengaluru"]}},
        ]
        rows.extend([
            {**posting, "seo_url": URL + "uncertain", "jobDetail": {"type": "wfh"}},
            {**posting, "seo_url": URL + "us", "jobDetail": {"type": "wfh", "locations": ["United States"]}},
            {**rows[0], "seo_url": URL + "ended",
             "regnRequirements": {"reg_status": "FINISHED"}},
            {**rows[0], "seo_url": URL + "expired",
             "regnRequirements": {"end_regn_dt": "2000-01-01T00:00:00+05:30"}},
        ])
        payload = {"data": {"data": rows}}
        jobs, calls = self.fetch_rows("unstop", [payload] * 5)
        self.assertEqual(
            [(job["company"], job["url"], job["location"], job["eligibility"], job["employment"])
             for job in jobs],
            [("Example Labs", URL, "Remote - India", "india", "internship"),
             ("Example Labs", "https://unstop.com/internships/hybrid",
              "Hybrid - Bengaluru, Mysuru", "bengaluru-hybrid", "apprenticeship"),
             ("Example Labs", URL + "uncertain", "Remote", "uncertain", "internship")],
        )
        self.assertTrue(all(job["expires_at"] > 4_000_000_000 for job in jobs))
        queries = [parse_qs(urlsplit(call.args[0].full_url).query) for call in calls]
        self.assertEqual([query["searchTerm"][0] for query in queries],
                         ["machine learning", "artificial intelligence", "cybersecurity",
                          "data science", "deep learning"])
        self.assertTrue(all(query["opportunity"] == ["internships"] and query["per_page"] == ["50"]
                            for query in queries))
        onsite, _ = self.fetch_rows("unstop", [payload] * 5, filters={"eligibility": ["india-onsite"]})
        self.assertEqual([job["location"] for job in onsite], ["Onsite - Bengaluru"])

    def test_unstop_paginates_to_configured_limit(self):
        first = {"data": {"data": [{"id": 1}], "last_page": 50}}
        second = {"data": {"data": [{"id": 2}], "last_page": 50}}
        _, calls = self.fetch_rows("unstop", [first, second] * 5, max_pages=2)
        self.assertEqual([parse_qs(urlsplit(call.args[0].full_url).query)["page"]
                          for call in calls], [["1"], ["2"]] * 5)

    def test_github_feeds_keep_active_visible_rows_and_parse_epoch(self):
        posting = {
            "company_name": "Example Labs", "title": "Machine Learning Engineer", "url": URL,
            "locations": ["Remote - India", "Bengaluru"], "date_posted": 1_735_776_000,
            "active": True,
        }
        rows = [
            {**posting, "is_visible": True},
            {**posting, "url": URL + "/missing-visibility", "date_posted": 10**20},
            {**posting, "url": URL + "/inactive", "active": False},
            {**posting, "url": URL + "/hidden", "is_visible": False},
            {**posting, "url": URL + "/truthy", "active": 1},
            None,
        ]
        repositories = {
            "simplify": "SimplifyJobs/Summer2027-Internships",
            "vanshb03": "vanshb03/Summer2026-Internships",
        }
        for provider, repo in repositories.items():
            with self.subTest(provider=provider):
                jobs, calls = self.fetch_rows(provider, [rows])
                self.assertEqual(calls[0].args[0].full_url,
                                 f"https://raw.githubusercontent.com/{repo}/dev/.github/scripts/listings.json")
                self.assertEqual([job["url"] for job in jobs], [URL, URL + "/missing-visibility"])
                self.assertEqual([job["published_at"] for job in jobs], ["2025-01-02T00:00:00Z", None])
                self.assertEqual(jobs[0]["company"], "Example Labs")
                self.assertEqual(jobs[0]["location"], "Remote - India; Bengaluru")
                self.assertEqual(jobs[0]["employment"], "internship")

    def test_internscan_selects_feed_by_scope(self):
        payload = {"jobs": [{"title": TITLE, "url": URL, "locations": ["Worldwide"]}]}
        for options, path in (({}, "/in/api/active.json"), ({"scope": "global"}, "/api/active.json")):
            with self.subTest(options=options):
                jobs, calls = self.fetch_rows("internscan", [payload], **options)
                self.assertEqual(calls[0].args[0].full_url, "https://internscan.vercel.app" + path)
                self.assertEqual([job["eligibility"] for job in jobs], ["worldwide"])

    def test_recurring_office_days_are_hybrid_even_when_title_says_remote(self):
        description = "We require two days per week in our office in Bengaluru."
        jobs, _ = self.fetch_rows("json", [{
            "jobs": [{"title": TITLE, "url": URL, "location": "Remote - India", "description": description}]
        }], authorized=True, url=URL)
        self.assertEqual([job["eligibility"] for job in jobs], ["bengaluru-hybrid"])

    def test_atrisi_reads_structured_india_remote_internship(self):
        posting = {
            "@type": "JobPosting", "url": URL, "title": TITLE, "datePosted": "2026-12-01",
            "description": "Train models.", "hiringOrganization": {"name": "ATRISI"},
            "jobLocationType": "TELECOMMUTE", "employmentType": ["INTERN"],
            "applicantLocationRequirements": {"@type": "Country", "name": "India"},
            "jobLocation": {"address": {"addressLocality": "Bengaluru", "addressCountry": "IN"}},
        }
        html = f'<script type="application/ld+json">{json.dumps([posting])}</script>'
        jobs, _ = self.fetch_rows("atrisi", [html])
        self.assertEqual([(job["company"], job["eligibility"], job["published_at"]) for job in jobs],
                         [("ATRISI", "india", "2026-12-01T00:00:00Z")])

    def test_internscan_preserves_apprenticeship_and_excludes_onsite(self):
        posting = {
            "company": "Example", "title": "Cybersecurity Apprentice", "url": URL,
            "posted": "2026-12-01",
        }
        jobs, _ = self.fetch_rows("internscan", [{"jobs": [
            {**posting, "locations": ["Bengaluru, India"]},
            {**posting, "locations": ["Remote - India"]},
        ]}])
        self.assertEqual([(job["employment"], job["eligibility"]) for job in jobs],
                         [("apprenticeship", "india")])

    def test_registry_reports_health_for_every_enabled_source(self):
        config = Path(__file__).resolve().parents[1] / "sources.json"
        entries = json.loads(config.read_text())["sources"]
        names = [source_name(entry) for entry in entries if entry.get("enabled") is not False]
        self.assertEqual(len(names), len(set(names)))
        successful_source = "greenhouse:enterpret"
        successful_url = "https://boards-api.greenhouse.io/v1/boards/enterpret/jobs?content=true"
        snapshot = json.dumps({"jobs": [{
            "title": TITLE, "absolute_url": URL, "location": {"name": "Remote - India"},
        }]}).encode()

        def read(url, timeout, max_bytes):
            if url == successful_url:
                return snapshot
            raise TimeoutError("Feed timed out")

        with tempfile.TemporaryDirectory() as directory:
            product = Product(Path(directory), config)
            with patch("internship_finder.sources._read", side_effect=read):
                self.assertEqual(product.refresh(force=True), "errors")
            with product.store() as store:
                health = store.sources()
                jobs = store.jobs()
        self.assertEqual([row["source"] for row in health], sorted(names))
        self.assertTrue(all(row["last_attempt"] for row in health))
        self.assertEqual([row["source"] for row in health if row["status"] == "ok"], [successful_source])
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["sources"], [successful_source])
        self.assertEqual(jobs[0]["eligibility"], "india")
        self.assertIsNone(jobs[0]["published_at"])

    def test_greenhouse_early_career_classes_and_publication_date(self):
        common = {"absolute_url": URL, "location": {"name": "Remote"},
                  "updated_at": "2025-01-03T00:00:00Z"}
        jobs, _ = self.fetch_rows("greenhouse", [{"jobs": [
            {**common, "title": "Security Consultant Apprentice",
             "first_published": "2025-01-02T05:30:00+05:30"},
            {**common, "title": TITLE},
            {**common, "title": TITLE, "first_published": "invalid"},
        ]}])
        self.assertEqual([(j["employment"], j["published_at"], j["eligibility"]) for j in jobs], [
            ("apprenticeship", "2025-01-02T00:00:00Z", "uncertain"),
            ("internship", None, "uncertain"),
            ("internship", None, "uncertain"),
        ])

    def test_ashby_publication_and_india_office_opt_in(self):
        jobs, _ = self.fetch_rows("ashby", [{"jobs": [{
            "title": "AI Engineer", "jobUrl": URL, "location": "Bengaluru",
            "employmentType": "Apprenticeship", "workplaceType": "OnSite",
            "publishedAt": "2025-01-02T00:00:00.123Z",
        }]}], filters={"eligibility": ["india-onsite"]})
        self.assertEqual([(j["employment"], j["published_at"], j["eligibility"]) for j in jobs],
                         [("apprenticeship", "2025-01-02T00:00:00.123000Z", "india-onsite")])


if __name__ == "__main__":
    unittest.main()
