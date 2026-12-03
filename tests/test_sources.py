import json
import unittest
from io import BytesIO
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from internship_finder.sources import fetch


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
            <location>Remote</location></item></channel></rss>"""
        jobs, _ = self.fetch_rows("rss", [rss], url=URL, authorized=True)
        self.assertEqual([job["eligibility"] for job in jobs], ["india"])
        jobs, calls = self.fetch_rows("rss", [], url=URL)
        self.assertEqual((jobs, calls), ([], []))

    def test_json_import_filters_and_explicit_restrictions(self):
        base = {"title": TITLE, "url": URL, "location": "Remote"}
        rows = [
            {**base, "location": "Remote - Worldwide", "description": "Applicants must be based in the UK."},
            {**base, "description": "Work with our global team."},
            {**base, "title": "Marketing Intern", "description": "Use AI tools."},
            {**base, "title": "AI Engineer", "employment": "full-time"},
            {**base, "location": "Remote - Canada"},
            {**base, "location": "On-site in Bengaluru"},
            {**base, "location": "Remote - Worldwide (excluding India)"},
            {**base, "description": "Work from anywhere in the United States."},
        ]
        jobs, _ = self.fetch_rows("json", [rows], url=URL, authorized=True)
        self.assertEqual([job["eligibility"] for job in jobs], ["uncertain"])
        jobs, _ = self.fetch_rows(
            "json", [{"jobs": rows}], url=URL, authorized=True,
            filters={"eligibility": ["restricted"]},
        )
        self.assertEqual([job["eligibility"] for job in jobs], ["restricted"] * 5)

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
        }]}])
        self.assertEqual([(job["url"], job["company"], job["eligibility"]) for job in jobs],
                         [(url, "Example Labs", "worldwide")])

    def test_jobicy_distinguishes_explicit_worldwide_and_unknown(self):
        posting = {
            "jobTitle": "Cybersecurity Engineer", "url": "https://jobicy.com/jobs/123",
            "companyName": "Example Labs", "jobType": ["Part-Time"],
        }
        jobs, _ = self.fetch_rows("jobicy", [{"jobs": [
            {**posting, "jobGeo": "Anywhere"},
            {**posting, "jobGeo": "Remote"},
            {**posting, "jobGeo": "United States"},
        ]}])
        self.assertEqual([(job["employment"], job["eligibility"]) for job in jobs],
                         [("part-time", "worldwide"), ("part-time", "uncertain")])

    def test_himalayas_queries_and_preserves_application_url(self):
        url = "https://himalayas.app/companies/example/jobs/ml-intern"
        posting = {
            "title": TITLE, "guid": url, "companyName": "Example",
            "employmentType": "Intern", "expiryDate": 4_000_000_000,
            "applicationLink": url + "?utm_source=api",
        }
        jobs, calls = self.fetch_rows("himalayas", [{"jobs": [
            posting,
            {**posting, "timezoneRestrictions": [-5, -4]},
            {**posting, "expiryDate": 1},
        ]}], queries=["machine learning"])
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["eligibility"], "worldwide")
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


if __name__ == "__main__":
    unittest.main()
