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

from internship_finder.web import CatalogHandler, CatalogServer, PAGE_SIZE, Product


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

    def request(self, path, form=None, origin=f"http://{HOST}"):
        method = "GET" if form is None else "POST"
        request = f"{method} {path} HTTP/1.0\r\nHost: {HOST}\r\n"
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
        self.assertEqual(html.count('<article class="listing">'), 2)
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
        self.assertIn("Publication date unknown · First seen", first)
        link = unescape(re.search(r'id="load-more" href="([^"]+)"', first)[1])
        self.assertIn("q=Python&eligibility=india&after=", link)
        second = self.page(link)
        self.assertEqual(first.count('<article class="listing">'), PAGE_SIZE)
        self.assertEqual(second.count('<article class="listing">'), 4)
        self.assertNotIn("Python restricted", first + second)
        ids = re.findall(r"Python engineer (\d+)</a>", first + second)
        order = [*reversed(range(3, PAGE_SIZE + 3)), 2, 1, 0]
        self.assertEqual(ids, [f"{index:02}" for index in order])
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
            cards.last.get_by_role("button", name="Save listing").click()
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
