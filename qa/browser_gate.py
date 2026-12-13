"""Browser release-gate scenarios for Internship Finder with individual JUnit cases."""

import json
import select
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import pytest
from playwright.sync_api import expect, sync_playwright

REPOSITORY = Path(__file__).resolve().parents[1]


class DeterministicFeed(BaseHTTPRequestHandler):
    title = "Machine Learning Intern"

    def do_GET(self):
        body = json.dumps([{
            "title": self.title,
            "url": "https://example.org/jobs/1",
            "company": "Example Labs",
            "location": "Remote - Worldwide",
            "description": "Required: Python, SQL\nPreferred: Docker",
        }]).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


class BrowserHarness:
    def __init__(self):
        self._tmpdir = TemporaryDirectory(prefix="internship-browser-gate-")
        self.root = Path(self._tmpdir.name)
        self.state = self.root / "state"
        self.config = self.root / "sources.json"
        self.feed = ThreadingHTTPServer(("127.0.0.1", 0), DeterministicFeed)
        self.config.write_text(json.dumps({"sources": [{
            "type": "json",
            "authorized": True,
            "url": f"http://127.0.0.1:{self.feed.server_port}/jobs",
        }]}), encoding="utf-8")
        self._feed_thread = Thread(target=self.feed.serve_forever, daemon=True)
        self._feed_thread.start()
        self.command = [
            sys.executable, "-m", "internship_finder",
            "--data-dir", str(self.state),
            "--config", str(self.config),
        ]
        subprocess.run([*self.command, "refresh"], cwd=REPOSITORY, check=True)
        self._pw = sync_playwright().start()
        self.browser = self._pw.chromium.launch(
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
        )
        self.page = self.browser.new_page(viewport={"width": 390, "height": 844})
        self.page.set_default_timeout(5000)
        self.server = None
        self.address = None
        self.start_server()

    def start_server(self):
        self.stop_server()
        self.server = subprocess.Popen(
            [*self.command, "serve", "--port", "0"],
            cwd=REPOSITORY,
            stdout=subprocess.PIPE,
            text=True,
        )
        ready, _, _ = select.select([self.server.stdout], [], [], 10)
        assert ready, "Catalog server did not announce its listening address"
        self.address = self.server.stdout.readline().split()[-1]

    def stop_server(self):
        if self.server is not None:
            self.server.terminate()
            self.server.wait(timeout=5)
            self.server = None

    def close(self):
        self.stop_server()
        self.browser.close()
        self._pw.stop()
        self.feed.shutdown()
        self.feed.server_close()
        self._tmpdir.cleanup()


@pytest.fixture(scope="module")
def harness():
    DeterministicFeed.title = "Machine Learning Intern"
    instance = BrowserHarness()
    try:
        yield instance
    finally:
        instance.close()


def test_catalog_renders_and_fits_mobile_viewport(harness):
    page = harness.page
    page.goto(harness.address)
    job = page.locator("#listing-results").get_by_role("article")
    expect(page.get_by_role("heading", name="Internship Finder")).to_be_visible()
    expect(job.get_by_role("link", name="Machine Learning Intern")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth"), "Horizontal overflow"


def test_search_and_reset_filter(harness):
    page = harness.page
    page.goto(harness.address)
    job = page.locator("#listing-results").get_by_role("article")
    page.get_by_label("Search listings").fill("no such job")
    page.get_by_role("button", name="Search", exact=True).click()
    expect(job).to_have_count(0)
    page.get_by_role("link", name="Reset").click()
    expect(job.get_by_role("link", name="Machine Learning Intern")).to_be_visible()


def test_resume_fit_distinguishes_missing_and_preferred_skills(harness):
    page = harness.page
    page.goto(harness.address)
    job = page.locator('#listing-results article[data-url="https://example.org/jobs/1"]')
    page.get_by_label("Resume text").fill("Python")
    page.get_by_role("button", name="Save resume").click()
    job.locator("summary").filter(has_text="Fit details").click()
    expect(job.get_by_text("sql", exact=True)).to_be_visible()
    expect(job.get_by_text("docker", exact=True)).to_be_visible()


def test_cross_origin_write_rejected(harness):
    result = harness.page.request.post(
        harness.address + "/resume",
        headers={"Origin": "https://example.org"},
        form={"resume": "forged"},
    )
    assert result.status == 403, f"Expected 403 for cross-origin POST, got {result.status}"


def test_application_tracking_persists_across_refresh_and_restart(harness):
    page = harness.page
    page.goto(harness.address)
    job = page.locator('#listing-results article[data-url="https://example.org/jobs/1"]')
    job.get_by_role("button", name="Mark applied").click()
    expect(job).to_have_count(0)
    expect(page.locator("#workspace-toast")).to_contain_text("Moved to Applied.")

    page.get_by_role("link", name="Applied", exact=True).click()
    expect(job.get_by_role("link", name="Machine Learning Intern")).to_be_visible()
    expect(job.get_by_role("button", name="Undo applied")).to_be_visible()

    DeterministicFeed.title = "Machine Learning Intern II"
    page.goto(harness.address)
    page.get_by_role("button", name="Refresh sources").click()
    expect(page.get_by_text("Sources refreshed.")).to_be_visible()
    expect(job).to_have_count(0)

    page.get_by_role("link", name="Applied", exact=True).click()
    expect(job.get_by_role("link", name="Machine Learning Intern II")).to_be_visible()
    expect(job.get_by_role("button", name="Undo applied")).to_be_visible()

    harness.start_server()
    page.goto(harness.address)
    job = page.locator('#listing-results article[data-url="https://example.org/jobs/1"]')
    expect(job).to_have_count(0)
    page.get_by_role("link", name="Applied", exact=True).click()
    expect(job.get_by_role("link", name="Machine Learning Intern II")).to_be_visible()
    expect(job.get_by_role("button", name="Undo applied")).to_be_visible()
    expect(page.get_by_label("Resume text")).to_have_value("Python")
