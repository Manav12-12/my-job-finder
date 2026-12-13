"""Exercise real refresh, catalog, resume, and tracking through Chromium."""
import json
import subprocess
import select
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright


class Feed(BaseHTTPRequestHandler):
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


def main():
    repository = Path(sys.argv[1]).resolve()
    with TemporaryDirectory(prefix="internship-browser-trial-") as directory, \
            ThreadingHTTPServer(("127.0.0.1", 0), Feed) as feed, sync_playwright() as browser_api:
        root = Path(directory)
        config = root / "sources.json"
        state = root / "state"
        config.write_text(json.dumps({"sources": [{
            "type": "json", "authorized": True, "url": f"http://127.0.0.1:{feed.server_port}/jobs",
        }]}))
        Thread(target=feed.serve_forever, daemon=True).start()
        command = [sys.executable, "-m", "internship_finder", "--data-dir", str(state), "--config", str(config)]
        subprocess.run([*command, "refresh"], cwd=repository, check=True)
        browser = browser_api.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_default_timeout(5000)
        for restart in (False, True):
            with subprocess.Popen([*command, "serve", "--port", "0"], cwd=repository, stdout=subprocess.PIPE,
                                  text=True) as server:
                try:
                    ready, _, _ = select.select([server.stdout], [], [], 10)
                    assert ready, "Catalog server did not announce its listening address"
                    address = server.stdout.readline().split()[-1]
                    page.goto(address)
                    job = page.locator('#listing-results article[data-url="https://example.org/jobs/1"]')
                    if restart:
                        expect(job).to_have_count(0)
                        page.get_by_role("link", name="Applied", exact=True).click()
                        expect(job.get_by_role("link", name="Machine Learning Intern II")).to_be_visible()
                        expect(job.get_by_role("button", name="Undo applied")).to_be_visible()
                        expect(page.get_by_label("Resume text")).to_have_value("Python")
                        continue
                    expect(page.get_by_role("heading", name="Internship Finder")).to_be_visible()
                    expect(job.get_by_role("link", name=Feed.title)).to_be_visible()
                    assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth"), "Horizontal overflow"
                    page.get_by_label("Search listings").fill("no such job")
                    page.get_by_role("button", name="Search", exact=True).click()
                    expect(job).to_have_count(0)
                    page.get_by_role("link", name="Reset").click()
                    page.get_by_label("Resume text").fill("Python")
                    page.get_by_role("button", name="Save resume").click()
                    job.locator("summary").filter(has_text="Fit details").click()
                    expect(job.get_by_text("sql", exact=True)).to_be_visible()
                    expect(job.get_by_text("docker", exact=True)).to_be_visible()
                    job.get_by_role("button", name="Mark applied").click()
                    expect(job).to_have_count(0)
                    expect(page.locator("#workspace-toast")).to_contain_text("Moved to Applied.")
                    result = page.request.post(address + "/resume", headers={"Origin": "https://example.org"},
                                               form={"resume": "forged"})
                    assert result.status == 403, result.status
                    Feed.title = "Machine Learning Intern II"
                    page.get_by_role("button", name="Refresh sources").click()
                    expect(page.get_by_text("Sources refreshed.")).to_be_visible()
                    expect(job).to_have_count(0)
                    page.get_by_role("link", name="Applied", exact=True).click()
                    expect(job.get_by_role("link", name=Feed.title)).to_be_visible()
                    expect(job.get_by_role("button", name="Undo applied")).to_be_visible()
                    if len(sys.argv) > 2:
                        page.screenshot(path=sys.argv[2], full_page=True)
                finally:
                    server.terminate()
                    server.wait(timeout=5)
        browser.close()
        feed.shutdown()
    print("PASS: Chromium search, fit, application tracking, refresh, restart, mobile width, and cross-origin rejection")


if __name__ == "__main__":
    main()
