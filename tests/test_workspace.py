"""Workspace HTTP contracts and opt-in desktop/mobile Chromium scenarios."""

import io
import json
import os
import re
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
from html import unescape
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
from urllib.parse import urlencode

from internship_finder.web import CatalogHandler, CatalogServer, PAGE_SIZE, Product, form_destination


JOB = "https://example.org/jobs/"
HOST = "127.0.0.1:8765"


@contextmanager
def fixture():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        config = root / "sources.json"
        config.write_text(json.dumps({"sources": [{"type": "greenhouse", "board": "pending"}]}))
        product = Product(root / "state", config)
        empty_config = root / "empty.json"
        empty_config.write_text('{"sources": []}')
        Product(root / "state", empty_config).refresh()
        product.save_resume("Built services in Python.")
        with product.store() as store:
            jobs = [
                dict(url=f"{JOB}{index:02}", title=f"Python engineer {index:02}",
                     employment="contract", eligibility="india", category="machine-learning",
                     description="Required: Python, SQL\nPreferred: Docker",
                     published_at=f"2025-05-{(index // 2) + 1:02}T12:00:00Z" if index != 2
                     else "2025-05-01T16:00:00-05:00")
                for index in range(PAGE_SIZE + 3)
            ]
            jobs.extend([
                dict(url=JOB + "fallback", title="Python fallback", employment="contract", eligibility="india"),
                dict(url=JOB + "excluded", title="Python restricted", employment="contract", eligibility="restricted"),
                dict(url=JOB + "intern", title="Python internship", employment="internship",
                     description="Build and test machine learning models. " * 8 + "Full description ending."),
                dict(url=JOB + "apprentice", title="Python apprenticeship", employment="apprenticeship"),
                dict(url=JOB + "expired", title="Expired bookmark", employment="contract", expires_at=1),
            ])
            store.refresh("fixture", jobs)
            store.set_saved(JOB + "expired", True)
            store.record_failure("fixture", "<offline>")
        yield product


class MemoryRequest:
    """Run the real HTTP handler without opening an OS socket."""

    def __init__(self, data):
        self.input = io.BytesIO(data)
        self.output = bytearray()

    def settimeout(self, timeout):
        pass

    def makefile(self, mode, buffering):
        return self.input

    def sendall(self, data):
        self.output.extend(data)


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.product = self.enterContext(fixture())

    def request(self, path, form=None, origin=f"http://{HOST}", accept=None):
        method = "GET" if form is None else "POST"
        request = f"{method} {path} HTTP/1.0\r\nHost: {HOST}\r\n"
        if accept:
            request += f"Accept: {accept}\r\n"
        body = "" if form is None else urlencode(form)
        if form is not None:
            request += (f"Origin: {origin}\r\nContent-Length: {len(body)}\r\n"
                        "Content-Type: application/x-www-form-urlencoded\r\n")
        connection = MemoryRequest((request + "\r\n" + body).encode())
        CatalogHandler(connection, ("127.0.0.1", 12345),
                       SimpleNamespace(product=self.product, hosts={HOST}))
        headers, _, content = connection.output.decode().partition("\r\n\r\n")
        return int(headers.split()[1]), headers, content

    def page(self, path):
        status, _, html = self.request(path)
        self.assertEqual(status, 200)
        return html

    def test_legacy_unstop_listing_hidden_from_catalog_but_bookmark_retained(self):
        url = JOB + "unstop-legacy"
        with self.product.store() as store:
            store.refresh("unstop:Unstop", [{
                "url": url, "title": "Legacy Unstop listing", "employment": "internship",
            }])
            store.set_saved(url, True)
            store.set_applied(url, True)
        self.assertNotIn("Legacy Unstop listing", self.page("/internships"))
        self.assertIn("Legacy Unstop listing", self.page("/saved"))
        with self.product.store() as store:
            (saved,) = [job for job in store.saved_jobs() if job["url"] == url]
            self.assertTrue(saved["applied"])

    def test_routes_and_expired_saved_listing(self):
        html = self.page("/internships?employment=internship")
        self.assertIn('href="/internships" aria-current="page"', html)
        self.assertIn("Python internship", html)
        self.assertIn("Python apprenticeship", html)
        self.assertEqual(html.count('<article class="listing"'), 2)
        status, headers, _ = self.request("/apprenticeships?q=Python")
        self.assertEqual(status, 302)
        self.assertIn("Location: /internships?q=Python", headers)
        jobs = self.page("/jobs")
        self.assertNotIn("Expired bookmark", jobs)
        self.assertNotIn("Python apprenticeship", jobs)
        self.assertIn("Expired bookmark", self.page("/saved"))
        self.assertEqual(self.request("/unknown")[0], 404)

    def test_cursor_keeps_filters_order_and_page_limit(self):
        first = self.page("/jobs?q=Python&eligibility=india")
        # Listings with real published_at sort ahead of first_seen fallbacks.
        self.assertNotIn("Publication date unknown · First seen", first)
        link = unescape(re.search(r'id="load-more" href="([^"]+)"', first)[1])
        self.assertIn("q=Python&eligibility=india&after=", link)
        second = self.page(link)
        self.assertIn("Publication date unknown · First seen", second)
        self.assertIn("Python fallback", second)
        self.assertEqual(first.count('<article class="listing"'), PAGE_SIZE)
        self.assertEqual(second.count('<article class="listing"'), 4)
        self.assertNotIn("Python restricted", first + second)
        ids = re.findall(r"Python engineer (\d+)</a>", first + second)
        order = [*reversed(range(3, PAGE_SIZE + 3)), 2, 1, 0]
        self.assertEqual(ids, [f"{index:02}" for index in order])
        self.assertLess(second.index("Python engineer 00"), second.index("Python fallback"))
        self.assertNotIn('id="load-more"', second)
        self.assertEqual(self.request("/jobs?after=invalid")[0], 400)

    def test_local_save_and_application_are_independent(self):
        url = JOB + "14"
        target = "/jobs?q=Python&eligibility=india"
        status, headers, _ = self.request("/save", {"url": url, "saved": "1", "return_to": target})
        self.assertEqual(status, 303)
        self.assertIn(f"Location: {target}", headers)
        saved = self.page("/saved")
        self.assertIn("Python engineer 14", saved)
        self.assertIn("Not applied", saved)
        self.assertIn("Built services in Python.", saved)
        self.assertEqual(self.request("/applied", {"url": url, "applied": "1"})[0], 303)
        self.assertIn("Undo applied", self.page("/saved"))
        self.assertEqual(self.request("/save", {"url": url, "saved": "0"}, "https://example.org")[0], 403)
        self.assertEqual(self.request("/save", {"url": url, "saved": "0", "return_to": "//example.org"})[0], 400)
        self.assertEqual(self.request("/save", {"url": url, "saved": "0"})[0], 303)
        self.assertNotIn("Python engineer 14", self.page("/saved"))
        with self.product.store() as store:
            self.assertTrue(next(job["applied"] for job in store.jobs() if job["url"] == url))

    def test_dashboard_reports_outage_and_persisted_schedule(self):
        html = self.page("/sources")
        for value in ("Every 48 hours", "Last refresh", "Next due", "Source outage", "&lt;offline&gt;",
                      "Awaiting first refresh", "Latest successful yield", "Snapshot freshness",
                      "Missing publication dates", "Listings found on multiple sources"):
            self.assertIn(value, html)
        last, due = re.findall(r'<time datetime="([^"]+)"', html)[:2]
        self.assertEqual(datetime.fromisoformat(due) - datetime.fromisoformat(last), timedelta(hours=48))
        self.assertNotIn("Built services in Python.", html)

    def test_apply_link_opens_in_new_tab(self):
        with self.product.store() as store:
            store.refresh("fixture", [
                dict(url=JOB + "direct", title="Direct Apply Role",
                     apply_url="https://apply.example.org/role/1",
                     published_at="2025-06-10T12:00:00Z"),
                dict(url=JOB + "fallback-apply", title="Fallback Apply Role",
                     published_at="2025-06-09T12:00:00Z"),
            ])
        html = self.page("/jobs")
        self.assertIn(
            'href="https://apply.example.org/role/1" target="_blank" rel="noopener noreferrer">Apply on source</a>',
            html,
        )
        self.assertIn(
            f'href="{JOB}fallback-apply" target="_blank" rel="noopener noreferrer">Apply on source</a>',
            html,
        )

    def test_mark_applied_auto_saves_and_json_api_contract(self):
        url = JOB + "14"
        # JSON POST /applied sets both applied and saved
        status, headers, body = self.request(
            "/applied",
            {"url": url, "applied": "1", "return_to": "/jobs"},
            accept="application/json",
        )
        self.assertEqual(status, 200)
        self.assertIn("Content-Type: application/json", headers)
        self.assertEqual(json.loads(body), {"ok": True, "url": url, "applied": True, "saved": True})

        saved_html = self.page("/saved")
        self.assertIn('id="listings-section"', saved_html)
        self.assertIn(f'data-url="{url}" data-applied="1" data-saved="1"', saved_html)
        self.assertIn('<span class="applied-status current">Applied</span>', saved_html)
        self.assertIn("Remove saved listing", saved_html)
        self.assertIn("Undo applied", saved_html)

        # Undoing applied via JSON keeps saved intact
        status, _, body = self.request(
            "/applied",
            {"url": url, "applied": "0"},
            accept="application/json",
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True, "url": url, "applied": False, "saved": True})
        saved_html = self.page("/saved")
        self.assertIn(f'data-url="{url}" data-applied="0" data-saved="1"', saved_html)
        self.assertIn('<span class="applied-status">Not applied</span>', saved_html)

        # Removing saved via JSON clears saved
        status, _, body = self.request(
            "/save",
            {"url": url, "saved": "0"},
            accept="application/json",
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True, "url": url, "applied": False, "saved": False})
        self.assertNotIn("Python engineer 14", self.page("/saved"))

        # Unknown listing returns 404 JSON
        status, _, body = self.request(
            "/applied",
            {"url": JOB + "does-not-exist", "applied": "1"},
            accept="application/json",
        )
        self.assertEqual(status, 404)
        self.assertFalse(json.loads(body)["ok"])

        # Cross-origin JSON POST is still rejected with 403
        status, _, _ = self.request(
            "/applied",
            {"url": url, "applied": "1"},
            origin="https://evil.example.org",
            accept="application/json",
        )
        self.assertEqual(status, 403)

        # Standard non-JSON POST /applied still auto-saves and returns 303
        status, headers, _ = self.request("/applied", {"url": url, "applied": "1", "return_to": "/jobs"})
        self.assertEqual(status, 303)
        self.assertIn("Location: /jobs", headers)
        self.assertIn("Python engineer 14", self.page("/saved"))

    def test_resume_and_refresh_json_and_form_responses(self):
        # Resume JSON POST
        status, headers, body = self.request(
            "/resume",
            {"resume": "Python, SQL, Docker", "return_to": "/jobs"},
            accept="application/json",
        )
        self.assertEqual(status, 200)
        self.assertIn("Content-Type: application/json", headers)
        self.assertEqual(json.loads(body), {"ok": True})
        self.assertEqual(self.product.read_resume(), "Python, SQL, Docker")

        # Clearing resume shows fit prompt
        status, _, body = self.request("/resume", {"resume": ""}, accept="application/json")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True})
        self.assertIn('class="fit-prompt"', self.page("/jobs"))

        # Standard form POST /resume still returns 303
        status, headers, _ = self.request("/resume", {"resume": "Python", "return_to": "/jobs"})
        self.assertEqual(status, 303)
        self.assertIn("Location: /jobs#resume", headers)

        # Refresh JSON POST (set empty sources config so refresh completes cleanly offline)
        self.product.config.write_text('{"sources": []}')
        status, headers, body = self.request(
            "/refresh",
            {"return_to": "/"},
            accept="application/json",
        )
        self.assertEqual(status, 200)
        self.assertIn("Content-Type: application/json", headers)
        self.assertEqual(json.loads(body), {"ok": True, "outcome": "complete"})

        # Standard form POST /refresh still returns 303
        status, headers, _ = self.request("/refresh", {"return_to": "/"})
        self.assertEqual(status, 303)
        self.assertIn("Location: /?refresh=complete#sources", headers)

    def test_source_experience_pay_filters_badges_and_sorting(self):
        with self.product.store() as store:
            store.refresh("alpha:board-a", [
                dict(
                    url=JOB + "entry-paid",
                    title="Junior Python Developer",
                    employment="full-time",
                    description="Paid $45/hr entry-level Python role.",
                    published_at="2025-06-01T10:00:00Z",
                ),
                dict(
                    url=JOB + "unpaid-intern",
                    title="ML Research Intern",
                    employment="internship",
                    description="Unpaid summer research internship.",
                    published_at="2025-06-02T10:00:00Z",
                ),
            ])
            store.refresh("zeta:board-z", [
                dict(
                    url=JOB + "senior-high",
                    title="Senior Backend Engineer",
                    employment="full-time",
                    description="Compensation: $180k/yr base salary.",
                    published_at="2025-06-03T10:00:00Z",
                ),
                dict(
                    url=JOB + "mid-unspec",
                    title="Mid-level Systems Engineer",
                    employment="full-time",
                    description="Build distributed storage services.",
                    published_at="2025-06-04T10:00:00Z",
                ),
                dict(
                    url=JOB + "plain-role",
                    title="Software Engineer",
                    employment="full-time",
                    description="Build customer-facing tools.",
                    published_at="2025-06-05T10:00:00Z",
                ),
            ])

        # Filter controls & labels
        all_html = self.page("/")
        self.assertIn('<option value="alpha:board-a">alpha:board-a</option>', all_html)
        self.assertIn('<option value="zeta:board-z">zeta:board-z</option>', all_html)
        self.assertIn('<option value="non-entry">Not entry level</option>', all_html)
        self.assertIn('<select name="sort">', all_html)

        # Badges appear when not unspecified
        self.assertIn('<span class="experience">Entry level</span>', all_html)
        self.assertIn('<span class="experience">Senior</span>', all_html)
        self.assertIn('<span class="pay">$180k/yr</span>', all_html)
        self.assertIn('<span class="pay">$45/hr</span>', all_html)
        self.assertIn('<span class="pay attention">Unpaid</span>', all_html)

        # Unspecified experience/pay listing renders no experience/pay badge
        plain_page = self.page("/?q=customer-facing")
        self.assertIn("Software Engineer", plain_page)
        self.assertNotIn('class="experience"', plain_page)
        self.assertNotIn('class="pay', plain_page)

        # Filter by source
        alpha_page = self.page("/?source=alpha%3Aboard-a")
        self.assertIn("Junior Python Developer", alpha_page)
        self.assertIn("ML Research Intern", alpha_page)
        self.assertNotIn("Senior Backend Engineer", alpha_page)

        # Filter by experience (entry-level and non-entry)
        entry_page = self.page("/?source=alpha%3Aboard-a&experience=entry-level")
        self.assertIn("Junior Python Developer", entry_page)
        self.assertIn("ML Research Intern", entry_page)

        non_entry_page = self.page("/?source=zeta%3Aboard-z&experience=non-entry")
        self.assertIn("Senior Backend Engineer", non_entry_page)
        self.assertIn("Mid-level Systems Engineer", non_entry_page)
        self.assertIn("Software Engineer", non_entry_page)

        non_entry_alpha = self.page("/?source=alpha%3Aboard-a&experience=non-entry")
        self.assertNotIn("Junior Python Developer", non_entry_alpha)
        self.assertNotIn("ML Research Intern", non_entry_alpha)

        # Filter by pay
        paid_page = self.page("/?pay=paid")
        self.assertIn("Junior Python Developer", paid_page)
        self.assertIn("Senior Backend Engineer", paid_page)
        self.assertNotIn("ML Research Intern", paid_page)

        unpaid_page = self.page("/?pay=unpaid")
        self.assertIn("ML Research Intern", unpaid_page)
        self.assertNotIn("Senior Backend Engineer", unpaid_page)

        unspec_pay_page = self.page("/?source=zeta%3Aboard-z&pay=unspecified")
        self.assertIn("Mid-level Systems Engineer", unspec_pay_page)
        self.assertNotIn("Senior Backend Engineer", unspec_pay_page)

        # Sort by source A-Z and Z-A
        src_asc = self.page("/?sort=source&employment=full-time")
        self.assertIn('<p class="meta">Source (A-Z)</p>', src_asc)
        self.assertLess(src_asc.index("Junior Python Developer"), src_asc.index("Senior Backend Engineer"))

        src_desc = self.page("/?sort=source-desc&employment=full-time")
        self.assertIn('<p class="meta">Source (Z-A)</p>', src_desc)
        self.assertLess(src_desc.index("Senior Backend Engineer"), src_desc.index("Junior Python Developer"))

        # Sort by pay (highest first)
        pay_sorted = self.page("/?sort=pay-desc")
        self.assertIn('<p class="meta">Pay (highest first)</p>', pay_sorted)
        self.assertLess(pay_sorted.index("Senior Backend Engineer"), pay_sorted.index("Junior Python Developer"))

        # Sort by experience (entry level first vs senior first)
        exp_asc = self.page("/?sort=experience&source=zeta%3Aboard-z")
        self.assertIn('<p class="meta">Experience (entry level first)</p>', exp_asc)
        self.assertLess(exp_asc.index("Mid-level Systems Engineer"), exp_asc.index("Senior Backend Engineer"))
        self.assertLess(exp_asc.index("Senior Backend Engineer"), exp_asc.index("Software Engineer"))

        exp_desc = self.page("/?sort=experience-desc&source=zeta%3Aboard-z")
        self.assertIn('<p class="meta">Experience (senior first)</p>', exp_desc)
        self.assertLess(exp_desc.index("Senior Backend Engineer"), exp_desc.index("Mid-level Systems Engineer"))
        self.assertLess(exp_desc.index("Mid-level Systems Engineer"), exp_desc.index("Software Engineer"))

        # Sort by oldest first
        oldest = self.page("/?sort=oldest&source=zeta%3Aboard-z")
        self.assertIn('<p class="meta">Oldest first</p>', oldest)
        self.assertLess(oldest.index("Senior Backend Engineer"), oldest.index("Mid-level Systems Engineer"))
        self.assertLess(oldest.index("Mid-level Systems Engineer"), oldest.index("Software Engineer"))

        # Invalid sort mode returns 400
        self.assertEqual(self.request("/jobs?sort=bogus")[0], 400)

    def test_sort_pagination_and_form_destination(self):
        with self.product.store() as store:
            store.refresh("alpha:board", [
                dict(
                    url=f"{JOB}alpha-{index:02}",
                    title=f"Alpha Role {index:02}",
                    employment="full-time",
                    description=f"Salary: ${100 + index}k/yr.",
                    published_at=f"2025-07-{(index % 20) + 1:02}T10:00:00Z",
                )
                for index in range(8)
            ])
            store.refresh("beta:board", [
                dict(
                    url=f"{JOB}beta-{index:02}",
                    title=f"Beta Role {index:02}",
                    employment="full-time",
                    description=f"Salary: ${200 + index}k/yr.",
                    published_at=f"2025-08-{(index % 20) + 1:02}T10:00:00Z",
                )
                for index in range(8)
            ])

        # Paginate across sort=source
        p1 = self.page("/jobs?sort=source&q=Role")
        self.assertEqual(p1.count('<article class="listing"'), PAGE_SIZE)
        link = unescape(re.search(r'id="load-more" href="([^"]+)"', p1)[1])
        self.assertIn("sort=source", link)
        p2 = self.page(link)
        self.assertEqual(p2.count('<article class="listing"'), 4)
        titles = re.findall(r"(?:Alpha|Beta) Role \d+", p1 + p2)
        self.assertEqual(
            titles,
            [f"Alpha Role {i:02}" for i in reversed(range(8))]
            + [f"Beta Role {i:02}" for i in reversed(range(8))],
        )

        # Paginate across sort=pay-desc
        pay_p1 = self.page("/jobs?sort=pay-desc&q=Role")
        pay_link = unescape(re.search(r'id="load-more" href="([^"]+)"', pay_p1)[1])
        self.assertIn("sort=pay-desc", pay_link)
        pay_p2 = self.page(pay_link)
        pay_titles = re.findall(r"(?:Alpha|Beta) Role \d+", pay_p1 + pay_p2)
        self.assertEqual(
            pay_titles,
            [f"Beta Role {i:02}" for i in reversed(range(8))]
            + [f"Alpha Role {i:02}" for i in reversed(range(8))],
        )

        # Mismatched cursor shape for sort=pay-desc returns 400
        self.assertEqual(self.request('/jobs?sort=pay-desc&after=["2025-05-01","x"]')[0], 400)

        # form_destination preserves new filters and non-default sort, omits default sort=newest
        self.assertEqual(
            form_destination("/jobs?source=alpha%3Aboard&experience=non-entry&pay=paid&sort=pay-desc"),
            "/jobs?source=alpha%3Aboard&experience=non-entry&pay=paid&sort=pay-desc",
        )
        self.assertEqual(
            form_destination("/jobs?q=Python&sort=newest"),
            "/jobs?q=Python",
        )
        self.assertEqual(
            form_destination("/remote?experience=phd&sort=experience"),
            "/remote?experience=phd&sort=experience",
        )

    def test_remote_route_filters_sorts_paginates_and_nav_order(self):
        with self.product.store() as store:
            remote_jobs = [
                dict(
                    url=f"{JOB}remote-{index:02}",
                    title=f"Remote ML Engineer {index:02}",
                    employment="full-time",
                    eligibility="worldwide",
                    location="Remote - Worldwide",
                    description=f"Required: Python. Salary: ${120 + index}k/yr.",
                    published_at=f"2025-09-{(index % 20) + 1:02}T10:00:00Z",
                )
                for index in range(PAGE_SIZE + 2)
            ]
            remote_jobs.extend([
                dict(
                    url=JOB + "remote-intern",
                    title="Remote AI Intern",
                    employment="internship",
                    eligibility="india",
                    location="Remote, India",
                    description="Work from home AI internship.",
                    published_at="2025-09-25T10:00:00Z",
                ),
                dict(
                    url=JOB + "hybrid-role",
                    title="Bengaluru Hybrid ML Engineer",
                    employment="full-time",
                    eligibility="bengaluru-hybrid",
                    location="Bengaluru (Hybrid)",
                    description="Hybrid role 3 days in office.",
                    published_at="2025-09-26T10:00:00Z",
                ),
                dict(
                    url=JOB + "onsite-role",
                    title="Onsite Security Engineer",
                    employment="full-time",
                    eligibility="india-onsite",
                    location="Hyderabad, India",
                    description="On-site role in Hyderabad.",
                    published_at="2025-09-27T10:00:00Z",
                ),
            ])
            store.refresh("remote-feed", remote_jobs)

        html = self.page("/remote")
        # Navigation order: Jobs, Internships, Remote, Saved, Sources
        nav_labels = re.findall(r'<nav aria-label="Workspace">(.*?)</nav>', html)[0]
        self.assertEqual(
            re.findall(r">([^<]+)</a>", nav_labels),
            ["Jobs", "Internships", "Remote", "Saved", "Sources"],
        )
        self.assertIn('href="/remote" aria-current="page"', html)
        self.assertIn("Remote AI Intern", html)
        self.assertNotIn("Bengaluru Hybrid ML Engineer", html)
        self.assertNotIn("Onsite Security Engineer", html)
        self.assertIn('action="/remote"', html)
        self.assertIn("Built services in Python.", html)

        # Pagination keeps /remote route and filters
        p1 = self.page("/remote?q=Remote+ML&sort=pay-desc")
        self.assertEqual(p1.count('<article class="listing"'), PAGE_SIZE)
        next_link = unescape(re.search(r'id="load-more" href="([^"]+)"', p1)[1])
        self.assertTrue(next_link.startswith("/remote?"))
        self.assertIn("sort=pay-desc", next_link)
        p2 = self.page(next_link)
        self.assertEqual(p2.count('<article class="listing"'), 2)
        self.assertNotIn("Bengaluru Hybrid ML Engineer", p1 + p2)

        # Save action preserves return_to=/remote
        target = "/remote?q=Remote+AI"
        status, headers, _ = self.request(
            "/save",
            {"url": JOB + "remote-intern", "saved": "1", "return_to": target},
        )
        self.assertEqual(status, 303)
        self.assertIn(f"Location: {target}", headers)

    def test_phd_experience_filter_and_badge(self):
        with self.product.store() as store:
            store.refresh("research-feed", [
                dict(
                    url=JOB + "phd-research",
                    title="Research Scientist (PhD)",
                    employment="full-time",
                    eligibility="worldwide",
                    location="Remote",
                    description="PhD in machine learning required.",
                    published_at="2025-10-02T10:00:00Z",
                ),
                dict(
                    url=JOB + "junior-eng",
                    title="Junior ML Engineer",
                    employment="full-time",
                    eligibility="worldwide",
                    location="Remote",
                    description="Entry-level engineering role.",
                    published_at="2025-10-01T10:00:00Z",
                ),
            ])

        all_html = self.page("/remote")
        self.assertIn('<option value="phd">PhD / Doctoral</option>', all_html)
        self.assertIn('<span class="experience phd">PhD / Doctoral</span>', all_html)

        phd_only = self.page("/remote?experience=phd")
        self.assertIn("Research Scientist (PhD)", phd_only)
        self.assertNotIn("Junior ML Engineer", phd_only)

    def test_saved_and_applied_ssr_visual_cues(self):
        url = JOB + "14"
        unsaved_html = self.page("/jobs?q=Python+engineer+14")
        self.assertNotIn('<span class="saved-status saved">Saved</span>', unsaved_html)
        self.assertIn('<button name="saved" value="1" aria-pressed="false">Save listing</button>', unsaved_html)
        self.assertIn('<button name="applied" value="1" aria-pressed="false">Mark applied</button>', unsaved_html)

        self.assertEqual(self.request("/save", {"url": url, "saved": "1"})[0], 303)
        saved_html = self.page("/jobs?q=Python+engineer+14")
        self.assertIn(f'data-url="{url}" data-applied="0" data-saved="1"', saved_html)
        self.assertIn('<span class="saved-status saved">Saved</span>', saved_html)
        self.assertIn(
            '<button class="is-saved" name="saved" value="0" aria-pressed="true">Remove saved listing</button>',
            saved_html,
        )
        self.assertIn('<button name="applied" value="1" aria-pressed="false">Mark applied</button>', saved_html)

        self.assertEqual(self.request("/applied", {"url": url, "applied": "1"})[0], 303)
        applied_html = self.page("/jobs?q=Python+engineer+14")
        self.assertIn('<span class="applied-status current">Applied</span>', applied_html)
        self.assertIn('<span class="saved-status saved">Saved</span>', applied_html)
        self.assertIn(
            '<button class="is-applied" name="applied" value="0" aria-pressed="true">Undo applied</button>',
            applied_html,
        )
        self.assertIn(
            '<button class="is-saved" name="saved" value="0" aria-pressed="true">Remove saved listing</button>',
            applied_html,
        )


@unittest.skipUnless(os.environ.get("WORKSPACE_CHROMIUM") == "1", "opt in with WORKSPACE_CHROMIUM=1")
class ChromiumWorkspaceTests(unittest.TestCase):
    @contextmanager
    def browser_page(self, *, viewport, javascript):
        from playwright.sync_api import sync_playwright

        with fixture() as product, CatalogServer(product, 0) as server, sync_playwright() as playwright:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with playwright.chromium.launch() as browser:
                    page = browser.new_page(viewport=viewport, java_script_enabled=javascript)
                    page.set_default_timeout(5000)
                    yield page, f"http://127.0.0.1:{server.server_port}"
            finally:
                server.shutdown()
                worker.join(timeout=5)

    def test_desktop_keyboard_pagination_and_save(self):
        from playwright.sync_api import expect

        with self.browser_page(viewport={"width": 1440, "height": 900}, javascript=True) as (page, address):
            page.goto(address + "/jobs?q=Python&eligibility=india")
            cards = page.locator(".listing")
            expect(cards).to_have_count(PAGE_SIZE)
            load = page.get_by_role("link", name="Load more")
            load.focus()
            page.keyboard.press("Enter")
            expect(cards).to_have_count(PAGE_SIZE + 4)
            expect(cards.nth(PAGE_SIZE).get_by_role("heading")).to_be_focused()
            expect(page.get_by_role("combobox", name="Eligibility", exact=True)).to_have_value("india")
            expect(page.get_by_role("status")).to_have_text("4 more listings loaded.")
            page.locator(".listing").filter(has_text="Python engineer 00").get_by_role(
                "button", name="Save listing"
            ).click()
            expect(page.locator("#workspace-toast")).to_be_visible()
            page.get_by_role("link", name="Saved", exact=True).click()
            card = page.locator(".listing").filter(has_text="Python engineer 00")
            expect(card.get_by_text("Not applied", exact=True)).to_be_visible()
            card.get_by_text("Fit details", exact=False).click()
            expect(card.get_by_text("Built services in Python.")).to_be_visible()
            card.get_by_role("button", name="Mark applied").click()
            expect(card.get_by_role("button", name="Remove saved listing")).to_be_visible()
            expect(card.get_by_role("button", name="Undo applied")).to_be_visible()

    def test_mobile_navigation_with_scripts_disabled(self):
        from playwright.sync_api import expect

        with self.browser_page(viewport={"width": 390, "height": 844}, javascript=False) as (page, address):
            page.goto(address + "/jobs?q=Python&eligibility=india")
            page.get_by_role("link", name="Load more").click()
            self.assertIn("eligibility=india&after=", page.url)
            expect(page.locator(".listing")).to_have_count(4)
            for view, title in (("Internships", "Python internship"),
                                ("Remote", "Remote"),
                                ("Sources", "Source health")):
                page.get_by_role("link", name=view, exact=True).click()
                expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
                if view == "Internships":
                    expect(page.get_by_role("heading", name="Python apprenticeship", exact=True)).to_be_visible()
                    card = page.get_by_role("article").filter(has_text="Python internship")
                    expect(card.get_by_text("Full description ending.", exact=False)).to_be_hidden()
                    card.get_by_text("Read full description", exact=True).click()
                    expect(card.get_by_text("Full description ending.", exact=False)).to_be_visible()
                    card.get_by_text("Show less", exact=True).click()
                    expect(card.get_by_text("Full description ending.", exact=False)).to_be_hidden()
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            expect(page.get_by_text("Every 48 hours")).to_be_visible()
            expect(page.get_by_text("Source outage")).to_be_visible()

    def test_in_place_updates_without_full_reload_and_mobile_fit(self):
        from playwright.sync_api import expect

        with self.browser_page(viewport={"width": 390, "height": 844}, javascript=True) as (page, address):
            page.goto(address + "/jobs")
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth === window.innerWidth"))
            page.evaluate("window.__noReload = true")

            first_card = page.locator(".listing").first
            expect(first_card.get_by_role("link", name="Apply on source")).to_have_attribute("target", "_blank")
            expect(first_card.get_by_role("link", name="Apply on source")).to_have_attribute(
                "rel", "noopener noreferrer"
            )

            # Selecting a card marks it active and clears selection when another card is clicked
            second_card = page.locator(".listing").nth(1)
            first_card.click()
            expect(first_card).to_have_attribute("data-selected", "1")
            expect(first_card.locator(".selected-indicator")).to_have_text("Selected")
            second_card.click()
            expect(second_card).to_have_attribute("data-selected", "1")
            expect(first_card).not_to_have_attribute("data-selected", "1")

            # Mark applied updates both Applied and Saved visual cues & toast in-place without reload
            first_card.get_by_role("button", name="Mark applied").click()
            expect(first_card.get_by_role("button", name="Undo applied")).to_be_visible()
            expect(first_card.get_by_role("button", name="Undo applied")).to_have_attribute("aria-pressed", "true")
            expect(first_card.get_by_role("button", name="Remove saved listing")).to_be_visible()
            expect(first_card.get_by_role("button", name="Remove saved listing")).to_have_attribute(
                "aria-pressed", "true"
            )
            expect(first_card.locator(".applied-status")).to_have_text("Applied")
            expect(first_card.locator(".saved-status.saved")).to_have_text("Saved")
            expect(page.locator("#workspace-toast")).to_be_visible()
            self.assertTrue(page.evaluate("window.__noReload === true"))
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth === window.innerWidth"))

            # Changing sort select updates listings immediately in-place without clicking Search
            page.get_by_role("combobox", name="Sort by", exact=True).select_option("oldest")
            expect(page.locator("#listings-section .toolbar .meta")).to_have_text("Oldest first")
            self.assertIn("sort=oldest", page.url)
            self.assertTrue(page.evaluate("window.__noReload === true"))

            page.get_by_role("link", name="Reset").click()
            expect(page.locator("#listings-section .toolbar .meta")).to_have_text("Newest first")
            self.assertTrue(page.evaluate("window.__noReload === true"))

            # Resume update refreshes fit details in-place without reload
            page.get_by_label("Resume text").fill("Python, SQL, Docker")
            page.get_by_role("button", name="Save resume").click()
            expect(page.locator("#page-status")).to_have_text("Resume saved and fit details updated.")
            self.assertTrue(page.evaluate("window.__noReload === true"))
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth === window.innerWidth"))

            # Remote view fits mobile viewport with zero horizontal overflow
            page.get_by_role("link", name="Remote", exact=True).click()
            expect(page.get_by_role("heading", name="Remote", exact=True)).to_be_visible()
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth === window.innerWidth"))
