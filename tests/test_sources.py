import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from internship_finder.classify import pay_info
from internship_finder.sources import (
    INTERNSHALA_DEFAULT_CATEGORIES,
    _extract_project_budget,
    _is_low_quality,
    _read_himalayas,
    fetch,
)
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
            "simplify2026": "SimplifyJobs/Summer2026-Internships",
            "vanshb03": "vanshb03/Summer2026-Internships",
            "vanshb03_2027": "vanshb03/Summer2027-Internships",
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


    def test_remoteok_skips_metadata_maps_fields_salary_tags_and_apply_url(self):
        rows = [
            {"last_updated": 1_735_776_000, "legal": "Terms of service"},
            {"position": TITLE, "company": "Missing URL"},
            {"url": URL, "company": "Missing Position"},
            {
                "position": "Machine Learning Intern",
                "company": "Neural Labs",
                "description": "<p>Build <strong>LLM</strong> evaluation tools.</p>",
                "location": "Worldwide",
                "url": "https://remoteok.com/remote-jobs/ml-intern-1",
                "apply_url": "https://remoteok.com/l/ml-intern-1",
                "date": "2026-12-01T14:30:00+00:00",
                "salary_min": 80000,
                "salary_max": 120000,
                "tags": ["python", "intern", "ml"],
            },
            {
                "position": "Detection Engineer",
                "company": "Shield Ops",
                "description": "<p>Threat detection rules.</p>",
                "location": "",
                "url": "https://remoteok.com/remote-jobs/detection-2",
                "apply_url": "javascript:alert(1)",
                "date": "2026-12-02T05:30:00+05:30",
                "salary_min": 0,
                "salary_max": 0,
                "tags": ["contract", "security"],
            },
            {
                "position": "MLOps Engineer",
                "company": "Infra AI",
                "description": "GPU orchestration.",
                "location": "India",
                "url": "https://remoteok.com/remote-jobs/mlops-3",
                "date": "2026-12-03T10:00:00Z",
                "salary_min": 90000,
                "tags": ["python", "mlops"],
            },
            {
                "position": "Cybersecurity Engineer",
                "company": "US Only Corp",
                "location": "United States",
                "url": "https://remoteok.com/remote-jobs/us-only-4",
                "date": "2026-12-03T10:00:00Z",
                "tags": ["part_time"],
            },
        ]
        jobs, calls = self.fetch_rows("remoteok", [rows])
        self.assertEqual(calls[0].args[0].full_url, "https://remoteok.com/api")
        self.assertEqual(len(jobs), 3)
        self.assertEqual(jobs[0]["title"], "Machine Learning Intern")
        self.assertEqual(jobs[0]["company"], "Neural Labs")
        self.assertEqual(jobs[0]["description"], "Build LLM evaluation tools.")
        self.assertEqual(jobs[0]["eligibility"], "worldwide")
        self.assertEqual(jobs[0]["employment"], "internship")
        self.assertEqual(jobs[0]["category"], "machine-learning")
        self.assertEqual(jobs[0]["published_at"], "2026-12-01T14:30:00Z")
        self.assertEqual(jobs[0]["apply_url"], "https://remoteok.com/l/ml-intern-1")
        self.assertEqual(jobs[0]["salary"], "$80,000 - $120,000/yr")
        self.assertEqual(pay_info(jobs[0])["status"], "paid")
        self.assertNotIn("apply_url", jobs[1])
        self.assertNotIn("salary", jobs[1])
        self.assertEqual((jobs[1]["employment"], jobs[1]["eligibility"], jobs[1]["category"], jobs[1]["published_at"]),
                         ("contract", "uncertain", "cybersecurity", "2026-12-02T00:00:00Z"))
        self.assertEqual((jobs[2]["employment"], jobs[2]["eligibility"], jobs[2]["salary"]),
                         ("unspecified", "india", "$90,000/yr"))

    def test_workingnomads_parses_remote_listings_and_pub_date(self):
        rows = [
            {
                "title": "GenAI Research Intern",
                "company_name": "Nomad AI",
                "description": "<p>Fine-tune open models.</p>",
                "location": "Worldwide",
                "url": "https://www.workingnomads.com/jobs/genai-intern",
                "pub_date": "2026-12-02T17:30:00+05:30",
            },
            {
                "title": "DevSecOps Engineer",
                "company_name": "Cloud Guard",
                "description": "Harden CI pipelines.",
                "location": "India",
                "url": "https://www.workingnomads.com/jobs/devsecops",
                "pub_date": "2026-12-03T08:15:00Z",
            },
            {
                "title": "AI Engineer",
                "company_name": "US Shop",
                "description": "Remote in US only.",
                "location": "USA",
                "url": "https://www.workingnomads.com/jobs/us-ai",
                "pub_date": "2026-12-03T08:15:00Z",
            },
        ]
        jobs, calls = self.fetch_rows("workingnomads", [rows])
        self.assertEqual(calls[0].args[0].full_url, "https://www.workingnomads.com/api/exposed_jobs/")
        self.assertEqual(
            [(j["title"], j["company"], j["category"], j["eligibility"], j["published_at"]) for j in jobs],
            [
                ("GenAI Research Intern", "Nomad AI", "machine-learning", "worldwide", "2026-12-02T12:00:00Z"),
                ("DevSecOps Engineer", "Cloud Guard", "cybersecurity", "india", "2026-12-03T08:15:00Z"),
            ],
        )
        self.assertEqual(jobs[0]["description"], "Fine-tune open models.")

    def test_smartrecruiters_paginates_maps_fields_and_source_name(self):
        page_one = {"content": [{
            "id": "744000010001",
            "name": "Machine Learning Intern",
            "company": {"name": "Robert Bosch GmbH"},
            "location": {"fullLocation": "Bengaluru, India", "city": "Bengaluru", "country": "in", "hybrid": True},
            "typeOfEmployment": {"label": "Intern"},
            "experienceLevel": {"label": "Internship"},
            "releasedDate": "2026-12-01T09:15:00.000Z",
        }]}
        page_two = {"content": [{
            "id": "744000010002",
            "name": "Cybersecurity Analyst",
            "company": {"name": "Bosch"},
            "location": {"city": "Pune", "country": "in", "remote": True},
            "typeOfEmployment": {"label": "Contract"},
            "experienceLevel": {"label": "Entry Level"},
            "releasedDate": "2026-12-02T11:30:00+05:30",
        }]}
        page_three = {"content": []}
        jobs, calls = self.fetch_rows(
            "smartrecruiters", [page_one, page_two, page_three],
            board="BoschGroup", company="Bosch",
        )
        self.assertEqual(
            [(parse_qs(urlsplit(c.args[0].full_url).query)["limit"],
              parse_qs(urlsplit(c.args[0].full_url).query)["offset"]) for c in calls],
            [(["1"], ["0"]), (["1"], ["1"]), (["1"], ["2"])],
        )
        self.assertTrue(
            calls[0].args[0].full_url.startswith(
                "https://api.smartrecruiters.com/v1/companies/BoschGroup/postings?"
            )
        )
        self.assertEqual(
            [(j["url"], j["company"], j["location"], j["eligibility"], j["employment"], j["experience"], j["published_at"])
             for j in jobs],
            [
                ("https://jobs.smartrecruiters.com/BoschGroup/744000010001",
                 "Robert Bosch GmbH", "Bengaluru, India", "bengaluru-hybrid",
                 "internship", "Internship", "2026-12-01T09:15:00Z"),
                ("https://jobs.smartrecruiters.com/BoschGroup/744000010002",
                 "Bosch", "Pune, in", "india",
                 "contract", "Entry Level", "2026-12-02T06:00:00Z"),
            ],
        )
        onsite_page = {"content": [{
            "id": "744000010003",
            "name": "AI/ML Intern",
            "company": {"name": "Bosch"},
            "location": {"fullLocation": "Bengaluru, India", "country": "in"},
            "typeOfEmployment": {"label": "Intern"},
            "releasedDate": "2026-12-03T00:00:00Z",
        }]}
        onsite_jobs, _ = self.fetch_rows(
            "smartrecruiters", [onsite_page, {"content": []}],
            board="BoschGroup", company="Bosch", filters={"eligibility": ["india-onsite"]},
        )
        self.assertEqual([j["eligibility"] for j in onsite_jobs], ["india-onsite"])
        self.assertEqual(
            source_name({"type": "smartrecruiters", "board": "BoschGroup", "company": "Bosch"}),
            "smartrecruiters:BoschGroup",
        )

    def test_unstop_extracts_published_at_and_details_description(self):
        base = {
            "title": TITLE,
            "organisation": {"name": "Example Labs"},
            "end_date": "2099-01-01T00:00:00+05:30",
            "jobDetail": {"type": "wfh", "locations": ["India"]},
        }
        rows = [
            {
                **base,
                "seo_url": URL + "/approved",
                "approved_date": "2026-12-02 16:14:56 GMT+0530",
                "updated_at": "2026-12-03T00:00:00Z",
                "details": "<p>Build <b>deep learning</b> models.</p><p>Mentorship included.</p>",
            },
            {
                **base,
                "seo_url": URL + "/updated-fallback",
                "updated_at": "2026-12-03T18:00:00+05:30",
                "details": "<p>Applied ML internship.</p>",
            },
            {
                **base,
                "seo_url": URL + "/bad-approved-fallback",
                "approved_date": "not-a-date",
                "updated_at": "2026-12-04T09:00:00Z",
            },
        ]
        payload = {"data": {"data": rows}}
        jobs, _ = self.fetch_rows("unstop", [payload] * 5)
        self.assertEqual(
            [(j["url"], j["published_at"], j["description"]) for j in jobs],
            [
                (URL + "/approved", "2026-12-02T10:44:56Z", "Build deep learning models.\nMentorship included."),
                (URL + "/updated-fallback", "2026-12-03T12:30:00Z", "Applied ML internship."),
                (URL + "/bad-approved-fallback", "2026-12-04T09:00:00Z", ""),
            ],
        )

    def test_quality_guard_filters_low_quality_and_keeps_real_roles(self):
        spam_rows = [
            {"title": "Freelance AI Trainer (Python)", "company": "GigCo", "url": URL + "/1", "location": "Remote"},
            {"title": "AI Data Rater", "company": "RaterCo", "url": URL + "/2", "location": "Remote"},
            {"title": "Data Rater - Machine Learning", "company": "RaterCo", "url": URL + "/3", "location": "Remote"},
            {"title": "Data Annotator (AI/ML)", "company": "LabelGig", "url": URL + "/4", "location": "Remote"},
            {"title": "Prompt Writer - Generative AI", "company": "PromptCo", "url": URL + "/5", "location": "Remote"},
            {"title": "LLM Trainer", "company": "TrainCo", "url": URL + "/6", "location": "Remote"},
            {"title": "AI Content Writer", "company": "ContentCo", "url": URL + "/7", "location": "Remote"},
            {"title": "AI Data Specialist - English", "company": "LangCo", "url": URL + "/8", "location": "Remote"},
            {"title": "AI Campus Ambassador Intern", "company": "ClubCo", "url": URL + "/9", "location": "Remote"},
            {"title": "Machine Learning Intern", "company": "ScamEdu", "url": URL + "/10", "location": "Remote",
             "description": "A registration fee of INR 1999 is required to enroll."},
            {"title": "Cybersecurity Intern", "company": "FakeAcademy", "url": URL + "/11", "location": "Remote",
             "description": "Paid training program with a training fee before certification."},
            {"title": "Data Science Intern", "company": "PayIntern", "url": URL + "/12", "location": "Remote",
             "description": "Pay to intern program for college students."},
            {"title": "AI Engineer", "company": "DataAnnotation", "url": URL + "/13", "location": "Remote"},
        ]
        legit_rows = [
            {"title": "Machine Learning Intern", "company": "Anthropic", "url": URL + "/ok1", "location": "Remote",
             "description": "Work on foundation models and model training."},
            {"title": "Data Science Intern", "company": "Labelbox", "url": URL + "/ok2", "location": "Remote",
             "description": "Build workflows used by data annotators and ML engineers."},
            {"title": "Machine Learning Engineer Intern", "company": "Snorkel AI", "url": URL + "/ok3", "location": "Remote",
             "description": "Develop programmatic data annotation pipelines."},
            {"title": "Cybersecurity Intern", "company": "Chainguard", "url": URL + "/ok4", "location": "Remote",
             "description": "Vulnerability research and container security."},
            {"title": "Applied Scientist Intern", "company": "Perplexity", "url": URL + "/ok5", "location": "Remote",
             "description": "Paid internship with competitive stipend. No registration fee or training fee."},
            {"title": "Detection Engineer Intern", "company": "Semgrep", "url": URL + "/ok6", "location": "Remote",
             "description": "Paid training provided during onboarding."},
            {"title": "AI Safety Research Intern", "company": "Cohere", "url": URL + "/ok7", "location": "Remote",
             "description": "Evaluate red team findings on LLMs."},
        ]
        jobs, _ = self.fetch_rows("json", [spam_rows + legit_rows], url=URL, authorized=True)
        self.assertEqual([j["url"] for j in jobs], [row["url"] for row in legit_rows])
        self.assertTrue(_is_low_quality("AI Trainer", "Example", ""))
        self.assertTrue(_is_low_quality("AI QA Trainer – LLM Evaluation", "Example", ""))
        self.assertTrue(_is_low_quality("Trainer - Cyber Security (Freelance)", "Example", ""))
        self.assertFalse(_is_low_quality("Model Training Intern", "Together AI", "Optimize distributed training."))

    def test_broadened_role_patterns_and_generic_intern_fallback(self):
        rows = [
            {"title": "MLOps Intern", "url": URL + "/mlops", "location": "Remote"},
            {"title": "GenAI Intern", "url": URL + "/genai", "location": "Remote"},
            {"title": "Gen AI Engineer", "url": URL + "/gen-ai", "location": "Remote"},
            {"title": "AI/ML Intern", "url": URL + "/aiml", "location": "Remote"},
            {"title": "AI Safety Intern", "url": URL + "/safety", "location": "Remote"},
            {"title": "Research Scientist Intern", "url": URL + "/rs", "location": "Remote"},
            {"title": "Research Engineer Intern", "url": URL + "/re", "location": "Remote"},
            {"title": "DevSecOps Intern", "url": URL + "/devsecops", "location": "Remote"},
            {"title": "SecOps Intern", "url": URL + "/secops", "location": "Remote"},
            {"title": "Cyber Defense Intern", "url": URL + "/defense", "location": "Remote"},
            {"title": "Red Team Intern", "url": URL + "/redteam", "location": "Remote"},
            {"title": "Blue Team Intern", "url": URL + "/blueteam", "location": "Remote"},
            {"title": "Detection Engineer Intern", "url": URL + "/detect", "location": "Remote"},
            {"title": "Vulnerability Research Intern", "url": URL + "/vuln", "location": "Remote"},
            {"title": "Software Intern", "url": URL + "/sw", "location": "Remote",
             "description": "Build machine learning inference services."},
            {"title": "Summer Intern", "url": URL + "/summer", "location": "Remote",
             "description": "Support cloud security and threat detection."},
            {"title": "Data Intern", "url": URL + "/data", "location": "Remote",
             "description": "Work on deep learning datasets."},
            {"title": "Graduate Apprentice", "url": URL + "/grad", "location": "Remote",
             "description": "Assist with vulnerability research."},
            {"title": "Marketing Intern", "url": URL + "/mkt", "location": "Remote",
             "description": "Use AI tools."},
            {"title": "Sales Intern", "url": URL + "/sales", "location": "Remote",
             "description": "Sell cybersecurity products."},
        ]
        jobs, _ = self.fetch_rows("json", [rows], url=URL, authorized=True)
        matched = {j["url"]: j["category"] for j in jobs}
        for suffix in ("/mlops", "/genai", "/gen-ai", "/aiml", "/safety", "/rs", "/re", "/sw", "/data"):
            self.assertEqual(matched[URL + suffix], "machine-learning")
        for suffix in ("/devsecops", "/secops", "/defense", "/redteam", "/blueteam", "/detect", "/vuln", "/summer", "/grad"):
            self.assertEqual(matched[URL + suffix], "cybersecurity")
        self.assertNotIn(URL + "/mkt", matched)
        self.assertNotIn(URL + "/sales", matched)

    def test_sources_registry_contains_24_verified_additions_and_unspecified_employment(self):
        config = json.loads((Path(__file__).resolve().parents[1] / "sources.json").read_text())
        self.assertIn("unspecified", config["filters"]["employment"])
        for kind in ("internship", "apprenticeship", "part-time", "contract", "unspecified"):
            self.assertIn(kind, config["filters"]["employment"])
        enabled = [entry for entry in config["sources"] if entry.get("enabled") is not False]
        names = [source_name(entry) for entry in enabled]
        self.assertEqual(len(names), len(set(names)))
        expected_additions = {
            "simplify2026:SimplifyJobs Summer 2026",
            "vanshb03_2027:vanshb03 Summer 2027",
            "remoteok:RemoteOK",
            "workingnomads:Working Nomads",
            "greenhouse:chainguard",
            "greenhouse:tailscale",
            "greenhouse:labelbox",
            "greenhouse:snorkelai",
            "greenhouse:bishopfox",
            "ashby:cohere",
            "ashby:perplexity",
            "ashby:elevenlabs",
            "ashby:modal",
            "ashby:langchain",
            "ashby:sierra",
            "ashby:semgrep",
            "ashby:socket",
            "ashby:vanta",
            "ashby:supabase",
            "ashby:cognition",
            "ashby:deepgram",
            "ashby:writer",
            "lever:spotify",
            "smartrecruiters:BoschGroup",
        }
        self.assertEqual(len(expected_additions), 24)
        self.assertTrue(expected_additions.issubset(set(names)))
        self.assertIn("software", config["filters"]["categories"])
        expected_new_sources = {
            "freelancer:Freelancer",
            "reddit:forhire",
            "reddit:hiring",
            "reddit:jobbit",
            "reddit:remotejs",
            "reddit:webdevjobs",
            "reddit:RemoteJobs",
            "reddit:internships",
            "hackernews:hiring",
            "hackernews:freelancer",
            "mastodon:mastodon.social:hiring",
            "mastodon:mastodon.social:remotejobs",
            "mastodon:mastodon.social:freelance",
            "lobsters:Lobsters",
            "internshala:Internshala",
            "jobspresso:Jobspresso",
            "pythonorg:Python.org",
            "arbeitnow:Arbeitnow",
            "weworkremotely:programming",
            "simplify_newgrad:SimplifyJobs New Grad",
        }
        self.assertTrue(expected_new_sources.issubset(set(names)))
        mastodon_sources = [name for name in names if name.startswith("mastodon:")]
        self.assertGreaterEqual(len(mastodon_sources), 3)

    def test_freelancer_adapter_parses_software_projects_and_budgets(self):
        payload = {"status": "success", "result": {"projects": [
            {
                "id": 101,
                "title": "Build a FastAPI and React SaaS portal",
                "status": "active",
                "type": "fixed",
                "seo_url": "python/build-fastapi-react-saas",
                "description": "Need an experienced developer for a remote MVP.",
                "budget": {"minimum": 500, "maximum": 1200},
                "currency": {"code": "USD", "sign": "$"},
                "time_submitted": 1_796_557_200,
                "jobs": [{"name": "Python"}, {"name": "React"}],
            },
            {
                "id": 102,
                "title": "WordPress performance audit",
                "status": "active",
                "type": "hourly",
                "seo_url": "wordpress/performance-audit",
                "description": "Optimize checkout speed.",
                "budget": {"minimum": 25, "maximum": 45},
                "currency": {"code": "USD", "sign": "$"},
                "time_submitted": 1_796_557_300,
                "jobs": [{"name": "WordPress"}],
            },
            {
                "id": 103,
                "title": "Logo illustration for bakery",
                "status": "active",
                "type": "fixed",
                "seo_url": "design/logo-bakery",
                "description": "Draw a cartoon logo.",
                "budget": {"minimum": 50, "maximum": 100},
                "currency": {"code": "USD", "sign": "$"},
                "time_submitted": 1_796_557_400,
                "jobs": [{"name": "Graphic Design"}],
            },
        ]}}
        jobs, calls = self.fetch_rows("freelancer", [payload])
        self.assertIn("freelancer.com/api/projects/0.1/projects/active/", calls[0].args[0].full_url)
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0]["category"], "software")
        self.assertEqual(jobs[0]["employment"], "contract")
        self.assertEqual(jobs[0]["eligibility"], "worldwide")
        self.assertEqual(jobs[0]["project_budget"], "$500-$1,200")
        self.assertEqual(pay_info(jobs[0])["status"], "paid")
        self.assertEqual(jobs[1]["pay"], "$25-$45/hr")
        self.assertEqual(pay_info(jobs[1])["status"], "paid")

    def test_reddit_adapter_keeps_software_hiring_and_excludes_for_hire_and_upwork(self):
        payload = {"data": [
            {
                "subreddit": "forhire",
                "title": "[Hiring] Full-stack Python / React developer for automation tool - Budget: $600",
                "permalink": "/r/forhire/comments/abc1/hiring_python_react/",
                "selftext": "Remote worldwide project. Need FastAPI + React dashboard.",
                "link_flair_text": "Hiring",
                "author": "founder_dev",
                "created_utc": 1_796_550_000,
                "url": "https://www.reddit.com/r/forhire/comments/abc1/hiring_python_react/",
            },
            {
                "subreddit": "forhire",
                "title": "[For Hire] Senior React & Node.js Developer $30/hr",
                "permalink": "/r/forhire/comments/abc2/for_hire_react/",
                "selftext": "Available for freelance work.",
                "link_flair_text": "For Hire",
                "author": "seeker_dev",
                "created_utc": 1_796_550_100,
            },
            {
                "subreddit": "forhire",
                "title": "[Hiring] Need Python scraper - apply on Upwork",
                "permalink": "/r/forhire/comments/abc3/upwork_post/",
                "selftext": "Apply at https://www.upwork.com/jobs/12345",
                "link_flair_text": "Hiring",
                "author": "upwork_poster",
                "created_utc": 1_796_550_200,
                "url": "https://www.upwork.com/jobs/12345",
            },
            {
                "subreddit": "forhire",
                "title": "[Hiring] Video Editor for TikTok reels $50",
                "permalink": "/r/forhire/comments/abc4/video_editor/",
                "selftext": "Edit short form reels.",
                "link_flair_text": "Hiring",
                "author": "creator",
                "created_utc": 1_796_550_300,
            },
        ]}
        jobs, calls = self.fetch_rows("reddit", [payload], subreddit="forhire", company="Reddit r/forhire")
        self.assertIn("subreddit=forhire", calls[0].args[0].full_url)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["category"], "software")
        self.assertEqual(jobs[0]["employment"], "contract")
        self.assertEqual(jobs[0]["eligibility"], "worldwide")
        self.assertEqual(jobs[0]["project_budget"], "$600")
        self.assertEqual(jobs[0]["url"], "https://www.reddit.com/r/forhire/comments/abc1/hiring_python_react/")

    def test_hackernews_mastodon_lobsters_internshala_and_upwork_block(self):
        # Hacker News Who is Hiring
        hn_stories = {"hits": [{"objectID": "50716606", "title": "Ask HN: Who is hiring? (December 2026)"}]}
        hn_comments = {"hits": [
            {
                "objectID": "50779278",
                "parent_id": 50716606,
                "author": "startup_cto",
                "created_at": "2026-12-05T23:48:37Z",
                "comment_text": "<p>Acme AI | Freelance Full-Stack Engineer (React, Python) | Remote (Worldwide) | Contract | $75/hr</p><p>Build web apps. Apply at https://acme.example.org/apply</p>",
            },
            {
                "objectID": "50779279",
                "parent_id": 50779278,
                "author": "reply_user",
                "created_at": "2026-12-06T00:00:00Z",
                "comment_text": "<p>Reply comment should be skipped</p>",
            },
        ], "nbPages": 1}
        hn_jobs, _ = self.fetch_rows("hackernews", [hn_stories, hn_comments], mode="hiring")
        self.assertEqual(len(hn_jobs), 1)
        self.assertEqual(hn_jobs[0]["company"], "Acme AI")
        self.assertEqual(hn_jobs[0]["employment"], "contract")
        self.assertEqual(hn_jobs[0]["eligibility"], "worldwide")
        self.assertEqual(hn_jobs[0]["apply_url"], "https://acme.example.org/apply")

        # Mastodon tag timeline
        masto_rows = [
            {
                "url": "https://hachyderm.io/@acme/12345",
                "created_at": "2026-12-06T10:00:00Z",
                "in_reply_to_id": None,
                "reblog": None,
                "account": {"display_name": "Acme Eng", "acct": "acme"},
                "content": '<p>We are hiring a freelance Rust &amp; Python backend engineer! Remote worldwide, $80/hr. Apply: <a href="https://acme.example.org/rust">apply</a> #hiring</p>',
            },
            {
                "url": "https://hachyderm.io/@seeker/12346",
                "created_at": "2026-12-06T10:05:00Z",
                "in_reply_to_id": None,
                "reblog": None,
                "account": {"display_name": "Seeker", "acct": "seeker"},
                "content": "<p>Open to work! Looking for a React developer role. #opentowork #hiring</p>",
            },
        ]
        masto_jobs, _ = self.fetch_rows("mastodon", [masto_rows], instance="hachyderm.io", tag="hiring")
        self.assertEqual(len(masto_jobs), 1)
        self.assertEqual(masto_jobs[0]["category"], "software")
        self.assertEqual(masto_jobs[0]["employment"], "contract")
        self.assertEqual(masto_jobs[0]["apply_url"], "https://acme.example.org/rust")

        # Internshala HTML parser
        internshala_html = """
        <div class="container-fluid individual_internship" data-href="/internship/detail/wfh-web-dev-at-acme123">
          <h2 class="job-internship-name">
            <a class="job-title-href" href="/internship/detail/wfh-web-dev-at-acme123">Full Stack Development</a>
          </h2>
          <p class="company-name">Acme India</p>
          <div class="row-1-item locations"><span><a>Work from home</a></span></div>
          <div class="row-1-item"><span class="stipend">₹ 15,000 /month</span></div>
          <div class="about_job"><div class="text">Build React and FastAPI apps.</div></div>
          <div class="job_skills"><div class="job_skill">React</div><div class="job_skill">Python</div></div>
        </div>
        """
        ishala_jobs, _ = self.fetch_rows(
            "internshala", [internshala_html], categories=["work-from-home-web-development-internships"]
        )
        self.assertEqual(len(ishala_jobs), 1)
        self.assertEqual(ishala_jobs[0]["company"], "Acme India")
        self.assertEqual(ishala_jobs[0]["employment"], "internship")
        self.assertEqual(ishala_jobs[0]["eligibility"], "india")
        self.assertEqual(ishala_jobs[0]["category"], "software")
        self.assertEqual(pay_info(ishala_jobs[0])["label"], "₹15,000/mo")

        # Upwork URLs are blocked across any feed
        upwork_rows = [
            {"title": "Python Freelance Developer", "company": "Client", "url": "https://www.upwork.com/jobs/1", "location": "Worldwide"},
            {"title": "Python Freelance Developer", "company": "Client", "url": "https://example.org/jobs/direct", "location": "Worldwide"},
            {"title": "Work-from-anywhere jobs hiring this week: 424 remote roles", "company": "Digest", "url": "https://example.org/jobs/digest", "location": "Worldwide"},
        ]
        direct_only, _ = self.fetch_rows("json", [upwork_rows], url=URL, authorized=True)
        self.assertEqual([j["url"] for j in direct_only], ["https://example.org/jobs/direct"])

        # Gzip-compressed feeds decompress cleanly and respect max_bytes
        import gzip
        payload_bytes = gzip.compress(json.dumps([{
            "title": "Python Backend Contractor",
            "company": "CompressedCo",
            "url": "https://example.org/jobs/gzip-1",
            "location": "; ".join([f"Remote in Country{i}" for i in range(25)] + ["Remote in India"]),
        }]).encode())
        with patch("internship_finder.sources.urlopen", return_value=BytesIO(payload_bytes)):
            gz_jobs = list(fetch({
                "sources": [{"type": "json", "url": URL, "authorized": True}],
                "filters": {"categories": ["software"]},
            }))
        self.assertEqual(len(gz_jobs), 1)
        self.assertEqual(gz_jobs[0]["location"], "Worldwide remote (incl. India)")

    def test_reddit_rejects_misused_hiring_seekers_and_portfolio_self_promo(self):
        payload = {"data": [
            {
                "subreddit": "webdevjobs",
                "title": "[hiring]",
                "permalink": "/r/webdevjobs/comments/s1/bare/",
                "selftext": "Is Anyone hiring junior front end developers... Im teaching my self html,css & js",
                "link_flair_text": "Hiring",
                "author": "learner",
                "created_utc": 1_796_550_000,
            },
            {
                "subreddit": "webdevjobs",
                "title": "[Hiring] Web Developer - Webflow, WordPress & JavaScript | $15/hr",
                "permalink": "/r/webdevjobs/comments/s2/portfolio/",
                "selftext": "I turn Figma designs into responsive websites.\nPortfolio: https://example.dev/\nDM me your project details.",
                "link_flair_text": "Hiring",
                "author": "freelancer_promo",
                "created_utc": 1_796_550_100,
            },
            {
                "subreddit": "jobbit",
                "title": "Seeking full time Artificial Intelligence Engineer or Forward Deployed Engineer roles as a New Grad",
                "permalink": "/r/jobbit/comments/s3/newgrad/",
                "selftext": "Hi all, I am seeking full-time AI engineer roles. Attaching my resume and GitHub.",
                "link_flair_text": "",
                "author": "newgrad",
                "created_utc": 1_796_550_200,
            },
            {
                "subreddit": "remotejs",
                "title": "4th year CSE student looking for a remote internship",
                "permalink": "/r/remotejs/comments/s4/student/",
                "selftext": "Looking for a remote software/full-stack/backend internship.\nPortfolio: https://student.dev",
                "link_flair_text": "",
                "author": "student",
                "created_utc": 1_796_550_300,
            },
            {
                "subreddit": "webdevjobs",
                "title": "[Hiring] Looking for Shopify developer - Budget: $2,500",
                "permalink": "/r/webdevjobs/comments/s5/real_client/",
                "selftext": "Remote worldwide project. Send your portfolio, pricing and availability.",
                "link_flair_text": "Hiring",
                "author": "agency_client",
                "created_utc": 1_796_550_400,
            },
        ]}
        jobs, _ = self.fetch_rows("reddit", [payload], subreddit="webdevjobs", company="Reddit r/webdevjobs")
        self.assertEqual([j["title"] for j in jobs], ["[Hiring] Looking for Shopify developer - Budget: $2,500"])

    def test_category_classification_does_not_misclassify_non_ai_or_non_cyber_jobs(self):
        rows = [
            {
                "title": "Frontend Developer Intern",
                "url": URL + "/fe-intern",
                "location": "Remote",
                "description": "SixSense builds an AI platform. Build React and TypeScript UI components.",
            },
            {
                "title": "Full-stack Developer for Law Firm Website Redesign",
                "url": URL + "/law-web",
                "location": "Remote",
                "description": "Redesign our site so it appears in AI search results.",
            },
            {
                "title": "Optimisation appli Android (Kotlin)",
                "url": URL + "/android-fr",
                "location": "Remote",
                "description": "J'ai besoin d'optimiser mon application Android avec Kotlin.",
            },
            {
                "title": "AI Marketer",
                "url": URL + "/ai-mkt",
                "location": "Remote",
                "description": "Run growth campaigns.",
            },
            {
                "title": "Biotechnology Research Scientist - Genomics",
                "url": URL + "/bio",
                "location": "Remote",
                "description": "Wet lab sequencing workflows.",
            },
            {
                "title": "Retail Store Manager - 80 USD/hr",
                "url": URL + "/retail",
                "location": "Remote",
                "description": "Review AI answers about retail operations.",
            },
            {
                "title": "Machine Learning Engineer",
                "url": URL + "/ml-real",
                "location": "Remote",
                "description": "Train PyTorch models.",
            },
            {
                "title": "Application Security Engineer",
                "url": URL + "/appsec-real",
                "location": "Remote",
                "description": "Perform security reviews and vulnerability research.",
            },
        ]
        jobs, _ = self.fetch_rows("json", [rows], url=URL, authorized=True)
        by_url = {j["url"]: j["category"] for j in jobs}
        self.assertEqual(by_url[URL + "/fe-intern"], "software")
        self.assertEqual(by_url[URL + "/law-web"], "software")
        self.assertEqual(by_url[URL + "/android-fr"], "software")
        self.assertEqual(by_url[URL + "/ml-real"], "machine-learning")
        self.assertEqual(by_url[URL + "/appsec-real"], "cybersecurity")
        self.assertNotIn(URL + "/ai-mkt", by_url)
        self.assertNotIn(URL + "/bio", by_url)
        self.assertNotIn(URL + "/retail", by_url)

    def test_rippling_adapter_supports_list_items_and_jobs_payloads(self):
        list_payload = [
            {
                "name": "Machine Learning Intern",
                "url": "https://ats.rippling.com/acme/jobs/1",
                "workLocation": {"label": "Remote - India"},
                "department": {"label": "AI Research"},
                "publishedAt": "2026-12-10T08:00:00Z",
            },
            {
                "name": "Software Engineer",
                "url": "https://ats.rippling.com/acme/jobs/2",
                "workLocation": {"label": "Remote - India"},
                "department": {"label": "Platform"},
                "employmentType": "Full-Time",
            },
            {
                "name": "Software Engineer Intern",
                "url": "https://ats.rippling.com/acme/jobs/3",
                "workLocation": {"label": "Hybrid - Bengaluru"},
                "department": {"label": "Core Engineering"},
            },
        ]
        jobs, calls = self.fetch_rows("rippling", [list_payload], board="acme", company="Acme")
        self.assertEqual(
            calls[0].args[0].full_url,
            "https://api.rippling.com/platform/api/ats/v1/board/acme/jobs",
        )
        self.assertEqual(
            [(j["title"], j["company"], j["category"], j["eligibility"], j["employment"], j["description"], j["published_at"])
             for j in jobs],
            [
                ("Machine Learning Intern", "Acme", "machine-learning", "india", "internship", "Department: AI Research", "2026-12-10T08:00:00Z"),
                ("Software Engineer Intern", "Acme", "software", "bengaluru-hybrid", "internship", "Department: Core Engineering", None),
            ],
        )
        self.assertEqual(source_name({"type": "rippling", "board": "acme", "company": "Acme"}), "rippling:acme")

        items_payload = {"items": [{
            "name": "Application Security Intern",
            "url": "https://ats.rippling.com/acme/jobs/4",
            "workLocation": {"label": "Remote - Worldwide"},
            "description": "Audit web services.",
        }]}
        items_jobs, _ = self.fetch_rows("rippling", [items_payload], board="acme", company="Acme")
        self.assertEqual(len(items_jobs), 1)
        self.assertEqual(items_jobs[0]["category"], "cybersecurity")
        self.assertEqual(items_jobs[0]["eligibility"], "worldwide")
        self.assertEqual(items_jobs[0]["description"], "Audit web services.")

        jobs_payload = {"jobs": [{
            "name": "MLOps Contractor",
            "url": "https://ats.rippling.com/acme/jobs/5",
            "workLocation": {"label": "Remote"},
            "department": {"label": "Infrastructure"},
        }]}
        wrapped_jobs, _ = self.fetch_rows("rippling", [jobs_payload], board="acme", company="Acme")
        self.assertEqual(len(wrapped_jobs), 1)
        self.assertEqual(wrapped_jobs[0]["employment"], "contract")

    def test_new_rss_feeds_parse_titles_companies_and_pubdates(self):
        nodesk_rss = """<rss version="2.0"><channel><item>
            <title>Machine Learning Intern at NoDesk AI</title>
            <link>https://nodesk.co/remote-jobs/ml-intern</link>
            <description><![CDATA[<p>Work from anywhere in the world on NLP.</p>]]></description>
            <pubDate>Thu, 10 Dec 2026 12:00:00 +0000</pubDate>
        </item></channel></rss>"""
        nodesk_jobs, calls = self.fetch_rows("nodesk", [nodesk_rss])
        self.assertEqual(calls[0].args[0].full_url, "https://nodesk.co/remote-jobs/index.xml")
        self.assertEqual(
            [(j["title"], j["company"], j["category"], j["eligibility"], j["published_at"]) for j in nodesk_jobs],
            [("Machine Learning Intern", "NoDesk AI", "machine-learning", "worldwide", "2026-12-10T12:00:00Z")],
        )

        collider_rss = """<rss version="2.0"><channel><item>
            <title>Cybersecurity Analyst at Shield Labs</title>
            <link>https://jobscollider.com/jobs/sec-1</link>
            <description><![CDATA[<p>Threat detection role.</p>]]></description>
            <pubDate>Fri, 11 Dec 2026 09:30:00 +0000</pubDate>
            <location>Worldwide</location>
        </item></channel></rss>"""
        collider_jobs, calls = self.fetch_rows("jobscollider", [collider_rss])
        self.assertEqual(calls[0].args[0].full_url, "https://jobscollider.com/remote-jobs.rss")
        self.assertEqual(
            [(j["title"], j["company"], j["category"], j["eligibility"], j["published_at"]) for j in collider_jobs],
            [("Cybersecurity Analyst", "Shield Labs", "cybersecurity", "worldwide", "2026-12-11T09:30:00Z")],
        )

        cyber_rss = """<rss version="2.0"><channel>
            <item>
                <title>SecureCorp: Cloud Security Intern (Remote)</title>
                <link>https://www.cybersecurityjobsite.com/job/1</link>
                <description><![CDATA[<p>Work remotely from India on cloud security.</p>]]></description>
                <pubDate>Sat, 12 Dec 2026 15:00:00 +0000</pubDate>
            </item>
            <item>
                <title>BAE Systems: Cyber Security Engineer (SC CLEARED)</title>
                <link>https://www.cybersecurityjobsite.com/job/2</link>
                <description><![CDATA[<p>Remote role requiring SC clearance.</p>]]></description>
                <pubDate>Sat, 12 Dec 2026 16:00:00 +0000</pubDate>
            </item>
        </channel></rss>"""
        cyber_jobs, calls = self.fetch_rows("cybersecurityjobsite", [cyber_rss])
        self.assertEqual(calls[0].args[0].full_url, "https://www.cybersecurityjobsite.com/jobsrss/")
        self.assertEqual(
            [(j["title"], j["company"], j["category"], j["eligibility"], j["published_at"]) for j in cyber_jobs],
            [("Cloud Security Intern (Remote)", "SecureCorp", "cybersecurity", "india", "2026-12-12T15:00:00Z")],
        )

        foss_rss = """<rss version="2.0"><channel>
            <item>
                <title>[Contract] Python Security Engineer at OpenGuard</title>
                <link>https://www.fossjobs.net/jobs/1</link>
                <description><![CDATA[<p>Work from anywhere in the world on open-source AppSec.</p>]]></description>
                <pubDate>Sun, 13 Dec 2026 10:00:00 +0000</pubDate>
                <location>Remote</location>
            </item>
            <item>
                <title>[Full-time] Linux Kernel Developer at KernelOrg</title>
                <link>https://www.fossjobs.net/jobs/2</link>
                <description><![CDATA[<p>Work from anywhere in the world.</p>]]></description>
                <pubDate>Sun, 13 Dec 2026 11:00:00 +0000</pubDate>
                <location>Remote</location>
            </item>
        </channel></rss>"""
        foss_jobs, calls = self.fetch_rows("fossjobs", [foss_rss])
        self.assertEqual(calls[0].args[0].full_url, "https://www.fossjobs.net/rss/all/")
        self.assertEqual(
            [(j["title"], j["company"], j["employment"], j["category"], j["published_at"]) for j in foss_jobs],
            [("Python Security Engineer", "OpenGuard", "contract", "cybersecurity", "2026-12-13T10:00:00Z")],
        )

    def test_remotive_category_and_jobicy_industry_tag_params(self):
        remotive_payload = {"jobs": [{
            "title": TITLE,
            "url": "https://remotive.com/remote-jobs/data/ml-intern-99",
            "company_name": "DataLabs",
            "candidate_required_location": "Worldwide",
            "job_type": "internship",
            "publication_date": "2026-12-14T10:00:00",
        }]}
        remotive_jobs, remotive_calls = self.fetch_rows("remotive", [remotive_payload], category="data")
        self.assertEqual(len(remotive_jobs), 1)
        self.assertEqual(
            remotive_calls[0].args[0].full_url,
            "https://remotive.com/api/remote-jobs?category=data",
        )

        jobicy_payload = {"jobs": [{
            "jobTitle": "Cybersecurity Intern",
            "url": "https://jobicy.com/jobs/999",
            "companyName": "SecLabs",
            "jobGeo": "Anywhere",
            "jobType": ["Internship"],
            "pubDate": "2026-12-14T12:00:00Z",
        }]}
        jobicy_jobs, jobicy_calls = self.fetch_rows(
            "jobicy", [jobicy_payload], industry="data-science", tag="security"
        )
        self.assertEqual(len(jobicy_jobs), 1)
        parsed = urlsplit(jobicy_calls[0].args[0].full_url)
        query = parse_qs(parsed.query)
        self.assertEqual(query["count"], ["100"])
        self.assertEqual(query["industry"], ["data-science"])
        self.assertEqual(query["tag"], ["security"])

    def test_internshala_url_epoch_status_fallback_categories_and_pagination(self):
        self.assertEqual(len(INTERNSHALA_DEFAULT_CATEGORIES), 17)
        self.assertIn("work-from-home-machine-learning-internships", INTERNSHALA_DEFAULT_CATEGORIES)
        self.assertIn("work-from-home-devops-internships", INTERNSHALA_DEFAULT_CATEGORIES)

        page1_html = """
        <div class="container-fluid individual_internship" data-href="/internship/detail/work-from-home-machine-learning-internship-at-acme-india1796479033">
          <h2 class="job-internship-name">
            <a class="job-title-href" href="/internship/detail/work-from-home-machine-learning-internship-at-acme-india1796479033">Machine Learning</a>
          </h2>
          <p class="company-name">Acme AI</p>
          <div class="row-1-item locations"><span><a>Work from home</a></span></div>
          <div class="row-1-item"><span class="stipend">₹ 20,000 /month</span></div>
          <div class="status-info"><span>Actively hiring</span></div>
          <div class="status-success"><span>5 days ago</span></div>
          <div class="about_job"><div class="text">Train PyTorch models.</div></div>
          <div class="job_skills"><div class="job_skill">Python</div></div>
        </div>
        """
        page2_html = """
        <div class="container-fluid individual_internship" data-href="/internship/detail/work-from-home-ml-no-epoch-at-beta">
          <h2 class="job-internship-name">
            <a class="job-title-href" href="/internship/detail/work-from-home-ml-no-epoch-at-beta">Deep Learning</a>
          </h2>
          <p class="company-name">Beta Labs</p>
          <div class="row-1-item locations"><span><a>Work from home</a></span></div>
          <div class="row-1-item"><span class="stipend">₹ 12,000 /month</span></div>
          <div class="status-info"><span>Actively hiring</span></div>
          <div class="status-success"><span>2 days ago</span></div>
          <div class="about_job"><div class="text">Work on computer vision pipelines.</div></div>
        </div>
        """

        requested_urls = []

        def fake_urlopen(request, timeout=None):
            requested_urls.append(request.full_url)
            if request.full_url.endswith("/page-2/"):
                return BytesIO(page2_html.encode())
            return BytesIO(page1_html.encode())

        fixed_now = 1_797_000_000
        config = {
            "sources": [{
                "type": "internshala",
                "company": "Internshala",
                "categories": ["work-from-home-machine-learning-internships"],
                "max_pages": 2,
            }],
            "http": {"max_pages": 5},
        }
        with patch("internship_finder.sources.urlopen", side_effect=fake_urlopen):
            with patch("internship_finder.sources.time", return_value=fixed_now):
                jobs = list(fetch(config))

        self.assertEqual(
            set(requested_urls),
            {
                "https://internshala.com/internships/work-from-home-machine-learning-internships/",
                "https://internshala.com/internships/work-from-home-machine-learning-internships/page-2/",
            },
        )
        self.assertEqual(len(jobs), 2)
        # Card 1 uses exact UTC epoch 1796479033 from URL, NOT the '5 days ago' badge.
        self.assertEqual(jobs[0]["published_at"], "2026-12-05T13:57:13Z")
        # Card 2 has no URL epoch, so it falls back to the '2 days ago' status badge.
        self.assertEqual(jobs[1]["published_at"], "2026-12-09T14:40:00Z")

    def test_himalayas_429_retry_wait_capped_at_15_seconds(self):
        err_60 = HTTPError(URL, 429, "Too Many Requests", {"Retry-After": "60"}, None)
        with patch("internship_finder.sources._read", side_effect=err_60):
            with patch("internship_finder.sources.sleep") as mock_sleep:
                with self.assertRaises(HTTPError):
                    _read_himalayas(URL, 10, 1024)
        mock_sleep.assert_not_called()

        err_10 = HTTPError(URL, 429, "Too Many Requests", {"Retry-After": "10"}, None)
        with patch("internship_finder.sources._read", side_effect=[err_10, b'{"jobs": []}']):
            with patch("internship_finder.sources.sleep") as mock_sleep:
                body = _read_himalayas(URL, 10, 1024)
        self.assertEqual(body, b'{"jobs": []}')
        mock_sleep.assert_called_once_with(10)

        err_no_hdr = HTTPError(URL, 429, "Too Many Requests", {}, None)
        with patch("internship_finder.sources._read", side_effect=[err_no_hdr, b'{"jobs": []}']):
            with patch("internship_finder.sources.sleep") as mock_sleep:
                body = _read_himalayas(URL, 10, 1024)
        self.assertEqual(body, b'{"jobs": []}')
        mock_sleep.assert_called_once_with(15)

    def test_project_budget_regex_does_not_backtrack_hourly_rates(self):
        self.assertEqual(_extract_project_budget("Pay: $50 - $100/hr"), "")
        self.assertEqual(_extract_project_budget("Compensation: $50-$100 per hour"), "")
        self.assertEqual(_extract_project_budget("Paying $45/hr for React dev"), "")
        self.assertEqual(_extract_project_budget("Offering $50 - $100 hourly"), "")
        self.assertEqual(_extract_project_budget("$50 - $100/hr fixed"), "")
        self.assertEqual(_extract_project_budget("Pay: $2,500/month"), "")
        self.assertEqual(_extract_project_budget("Budget: $600"), "$600")
        self.assertEqual(_extract_project_budget("Budget: $500 - $1,200"), "$500-$1,200")
        self.assertEqual(_extract_project_budget("Budget: $1,500. Paid upon completion."), "$1,500")
        self.assertEqual(_extract_project_budget("$800 - $1,500 fixed project"), "$800-$1,500")

    def test_eligibility_blocks_title_geo_restrictions_clearance_and_itar(self):
        rows = [
            {
                "title": "Security Consultant (Remote in VA, MD, PA, NC, DE, NJ, or DC)",
                "company": "GuidePoint Security",
                "url": URL + "/gp-states",
                "location": "Remote",
                "description": "Provide cloud security consulting.",
            },
            {
                "title": "Detection Engineer (Anywhere in the U.S.)",
                "company": "GuidePoint Security",
                "url": URL + "/gp-us",
                "location": "Remote",
                "description": "Build threat detection rules.",
            },
            {
                "title": "SOC Analyst - Mid-Atlantic Region",
                "company": "GuidePoint Security",
                "url": URL + "/gp-region",
                "location": "Remote",
                "description": "Monitor security alerts.",
            },
            {
                "title": "Cyber Security Engineer (SC CLEARED)",
                "company": "BAE Systems",
                "url": URL + "/bae-sc",
                "location": "Remote",
                "description": "Protect critical infrastructure.",
            },
            {
                "title": "Machine Learning Intern",
                "company": "SpaceX",
                "url": URL + "/spacex-itar",
                "location": "Remote",
                "description": "To conform to ITAR export regulations, applicant must be a U.S. citizen or US person.",
            },
            {
                "title": "Machine Learning Intern (US Only)",
                "company": "USLabs",
                "url": URL + "/us-only",
                "location": "Remote",
                "description": "Build inference tools.",
            },
            {
                "title": "Machine Learning Intern",
                "company": "GlobalAI",
                "url": URL + "/global-ok",
                "location": "Remote - Worldwide",
                "description": "Work from anywhere in the world. Benefits include 401(k) match (US only). No security clearance required.",
            },
        ]
        default_jobs, _ = self.fetch_rows("json", [rows], url=URL, authorized=True)
        self.assertEqual([j["url"] for j in default_jobs], [URL + "/global-ok"])
        self.assertEqual(default_jobs[0]["eligibility"], "worldwide")

        restricted_jobs, _ = self.fetch_rows(
            "json", [rows], url=URL, authorized=True, filters={"eligibility": ["restricted"]}
        )
        self.assertEqual(
            {j["url"] for j in restricted_jobs},
            {
                URL + "/gp-states",
                URL + "/gp-us",
                URL + "/gp-region",
                URL + "/bae-sc",
                URL + "/spacex-itar",
                URL + "/us-only",
            },
        )

    def test_generic_swe_intern_with_incidental_ai_mentions_stays_software(self):
        rows = [
            {
                "title": "Software Engineer Intern",
                "url": URL + "/swe-about-ml",
                "location": "Remote",
                "description": "About us: Acme builds logistics tools using machine learning. You will build React dashboards and REST APIs.",
            },
            {
                "title": "Software Intern",
                "url": URL + "/swe-exposure",
                "location": "Remote",
                "description": "Write Python backend services. Exposure to artificial intelligence concepts and machine learning models is a plus.",
            },
            {
                "title": "Software Intern",
                "url": URL + "/swe-real-ml",
                "location": "Remote",
                "description": "Build machine learning inference services for production workloads.",
            },
        ]
        jobs, _ = self.fetch_rows("json", [rows], url=URL, authorized=True)
        by_url = {j["url"]: j["category"] for j in jobs}
        self.assertEqual(by_url[URL + "/swe-about-ml"], "software")
        self.assertEqual(by_url[URL + "/swe-exposure"], "software")
        self.assertEqual(by_url[URL + "/swe-real-ml"], "machine-learning")

    def test_hackernews_employment_ignores_prior_internship_mentions(self):
        hn_stories = {"hits": [{"objectID": "50900001", "title": "Ask HN: Who is hiring? (December 2026)"}]}
        hn_comments = {"hits": [
            {
                "objectID": "50900010",
                "parent_id": 50900001,
                "author": "transcore_eng",
                "created_at": "2026-12-10T12:00:00Z",
                "comment_text": (
                    "<p>TransCore | Senior Software Engineer | Remote (Worldwide) | Full-time</p>"
                    "<p>Looking for 5+ years of Python experience (including co-ops and internships).</p>"
                ),
            },
            {
                "objectID": "50900011",
                "parent_id": 50900001,
                "author": "transcore_principal",
                "created_at": "2026-12-10T12:05:00Z",
                "comment_text": (
                    "<p>TransCore | Principal Security Engineer | Remote (Worldwide)</p>"
                    "<p>8+ years building cloud security systems, including co-ops and internships.</p>"
                ),
            },
            {
                "objectID": "50900012",
                "parent_id": 50900001,
                "author": "real_intern_host",
                "created_at": "2026-12-10T12:10:00Z",
                "comment_text": (
                    "<p>Acme ML | Applied AI Team | Remote (Worldwide)</p>"
                    "<p>We are offering a paid summer internship building ML inference pipelines.</p>"
                ),
            },
        ], "nbPages": 1}
        jobs, _ = self.fetch_rows(
            "hackernews", [hn_stories, hn_comments],
            mode="hiring",
            filters={"employment": ["internship", "full-time", "unspecified"]},
        )
        by_id = {j["url"].rsplit("=", 1)[-1]: j["employment"] for j in jobs}
        self.assertEqual(by_id["50900010"], "full-time")
        self.assertEqual(by_id["50900011"], "unspecified")
        self.assertEqual(by_id["50900012"], "internship")

    def test_low_quality_ingestion_filters_ngo_ai_video_campus_and_gig_factories(self):
        blocked_rows = [
            {
                "title": "Software Development Intern",
                "company": "InAmigos Foundation",
                "url": URL + "/ngo-1",
                "location": "Remote",
                "pay": "Unpaid",
                "description": "Help with community outreach and social media.",
            },
            {
                "title": "Python Intern",
                "company": "Hope Welfare Foundation",
                "url": URL + "/ngo-unpaid",
                "location": "Remote",
                "pay": "Unpaid",
                "description": "Build internal Python scripts.",
            },
            {
                "title": "Generative AI Video Intern",
                "company": "MediaGen",
                "url": URL + "/ai-video",
                "location": "Remote",
                "description": "Generate AI video reels.",
            },
            {
                "title": "Growth Hacker Intern",
                "company": "ViralCo",
                "url": URL + "/growth",
                "location": "Remote",
                "description": "Run AI growth experiments.",
            },
            {
                "title": "Course Developer Intern - Machine Learning",
                "company": "EduSite",
                "url": URL + "/course",
                "location": "Remote",
                "description": "Create ML curriculum.",
            },
            {
                "title": "AI Hackathon 2026",
                "company": "EventCo",
                "url": URL + "/hack",
                "location": "Remote",
                "description": "Win prizes building AI apps.",
            },
            {
                "title": "BITS Pilani Machine Learning Intern",
                "company": "CampusLab",
                "url": URL + "/bits",
                "location": "Remote",
                "description": "Research internship.",
            },
            {
                "title": "IIT Delhi Cybersecurity Intern",
                "company": "CampusLab",
                "url": URL + "/iit",
                "location": "Remote",
                "description": "Security research.",
            },
            {
                "title": "High School AI Intern",
                "company": "YouthLab",
                "url": URL + "/hs",
                "location": "Remote",
                "description": "Summer program.",
            },
            {"title": "Machine Learning Engineer", "company": "Micro1", "url": URL + "/micro1", "location": "Remote"},
            {"title": "AI Research Engineer", "company": "Mercor", "url": URL + "/mercor", "location": "Remote"},
            {"title": "AI Engineer", "company": "Outlier AI", "url": URL + "/outlier", "location": "Remote"},
            {"title": "LLM Engineer", "company": "Turing", "url": URL + "/turing", "location": "Remote"},
            {"title": "Cybersecurity Intern", "company": "Cloud Counselage", "url": URL + "/cc", "location": "Remote"},
        ]
        legit_rows = [
            {
                "title": "Machine Learning Intern",
                "company": "Linux Foundation",
                "url": URL + "/linux-ok",
                "location": "Remote - Worldwide",
                "pay": "$3,000/month",
                "description": "Build open-source ML pipelines in Python.",
            },
            {
                "title": "AI Research Intern",
                "company": "The Alan Turing Institute",
                "url": URL + "/alan-turing-ok",
                "location": "Remote - Worldwide",
                "description": "Research foundation models.",
            },
        ]
        jobs, _ = self.fetch_rows("json", [blocked_rows + legit_rows], url=URL, authorized=True)
        self.assertEqual([j["url"] for j in jobs], [URL + "/linux-ok", URL + "/alan-turing-ok"])

    def test_max_age_days_filters_stale_dated_listings_and_keeps_undated(self):
        rows = [
            {
                "title": "Machine Learning Intern",
                "url": URL + "/fresh",
                "location": "Remote",
                "published_at": "2026-12-15T00:00:00Z",
            },
            {
                "title": "Machine Learning Intern",
                "url": URL + "/stale",
                "location": "Remote",
                "published_at": "2026-10-01T00:00:00Z",
            },
            {
                "title": "Machine Learning Intern",
                "url": URL + "/undated",
                "location": "Remote",
            },
        ]
        # Default (no max_age_days) keeps all three including stale 2026-10-01 listing.
        all_jobs, _ = self.fetch_rows("json", [rows], url=URL, authorized=True)
        self.assertEqual([j["url"] for j in all_jobs], [URL + "/fresh", URL + "/stale", URL + "/undated"])

        # With max_age_days=30 at 2026-12-18T00:00:00Z (epoch 1797552000), stale dated listing is dropped.
        fixed_now = 1_797_552_000
        with patch("internship_finder.sources.time", return_value=fixed_now):
            fresh_jobs, _ = self.fetch_rows(
                "json", [rows], url=URL, authorized=True, filters={"max_age_days": 30}
            )
        self.assertEqual([j["url"] for j in fresh_jobs], [URL + "/fresh", URL + "/undated"])

        # Himalayas source_updated_at is also checked when published_at is None.
        hima_rows = [
            {
                "title": TITLE,
                "guid": URL + "/hima-fresh",
                "companyName": "FreshCo",
                "employmentType": "Intern",
                "expiryDate": fixed_now + 86400 * 30,
                "applicationLink": URL + "/hima-fresh",
                "pubDate": fixed_now - 86400 * 5,
                "locationRestrictions": [],
                "timezoneRestrictions": [],
            },
            {
                "title": TITLE,
                "guid": URL + "/hima-stale",
                "companyName": "StaleCo",
                "employmentType": "Intern",
                "expiryDate": fixed_now + 86400 * 30,
                "applicationLink": URL + "/hima-stale",
                "pubDate": fixed_now - 86400 * 60,
                "locationRestrictions": [],
                "timezoneRestrictions": [],
            },
        ]
        with patch("internship_finder.sources.time", return_value=fixed_now):
            hima_jobs, _ = self.fetch_rows(
                "himalayas", [{"jobs": hima_rows}, {"jobs": []}],
                queries=["machine learning"], filters={"max_age_days": 30},
            )
        self.assertEqual([j["url"] for j in hima_jobs], [URL + "/hima-fresh"])

        with self.assertRaisesRegex(ValueError, "max_age_days"):
            self.fetch_rows("json", [rows], url=URL, authorized=True, filters={"max_age_days": 0})


if __name__ == "__main__":
    unittest.main()
