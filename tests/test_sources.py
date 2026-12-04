import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from internship_finder.classify import pay_info
from internship_finder.sources import _is_low_quality, fetch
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


if __name__ == "__main__":
    unittest.main()
