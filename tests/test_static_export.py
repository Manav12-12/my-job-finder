"""Tests for static site export, private backup export, and GitHub Pages workflow."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from internship_finder.__main__ import main as cli_main
from internship_finder.static_export import export_backup, export_static
from internship_finder.web import Product


class StaticExportTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.root = Path(self.tmpdir.name)
        self.config = self.root / "sources.json"
        self.config.write_text(json.dumps({"sources": [{"type": "greenhouse", "board": "pending"}]}), encoding="utf-8")
        self.state = self.root / "state"
        self.product = Product(self.state, self.config)
        self.product.save_resume("Built backend APIs in Python and PostgreSQL.")
        with self.product.store() as store:
            store.refresh("freelancer:Freelancer", [
                {
                    "url": "https://www.freelancer.com/projects/python/api-build",
                    "title": "Python FastAPI Backend",
                    "company": "Freelancer client",
                    "description": "Required: Python, SQL\nPreferred: Docker",
                    "location": "Worldwide remote",
                    "eligibility": "worldwide",
                    "employment": "contract",
                    "category": "software",
                    "project_budget": "$500",
                    "published_at": "2026-12-05T10:00:00Z",
                },
                {
                    "url": "https://www.upwork.com/jobs/should-be-excluded",
                    "title": "Upwork Python gig",
                    "company": "Upwork client",
                    "eligibility": "worldwide",
                    "employment": "contract",
                    "category": "software",
                },
                {
                    "url": "https://example.org/expired-job",
                    "title": "Expired Contract",
                    "company": "OldCo",
                    "eligibility": "worldwide",
                    "employment": "contract",
                    "category": "software",
                    "expires_at": 1,
                },
                {
                    "url": "https://www.reddit.com/r/webdevjobs/comments/bad1/portfolio/",
                    "title": "[Hiring] Web Developer | $15/hr",
                    "company": "Reddit r/webdevjobs",
                    "description": "I turn Figma designs into responsive websites.\nPortfolio: https://example.dev/",
                    "eligibility": "worldwide",
                    "employment": "contract",
                    "category": "software",
                },
                {
                    "url": "https://www.reddit.com/r/remotejs/comments/bad2/student/",
                    "title": "4th year CSE student looking for a remote internship",
                    "company": "Reddit r/remotejs",
                    "description": "Looking for a remote internship.",
                    "eligibility": "worldwide",
                    "employment": "internship",
                    "category": "machine-learning",
                },
            ])
            store.refresh("internshala:Internshala", [
                {
                    "url": "https://internshala.com/internship/detail/ml-intern-1",
                    "title": "Machine Learning Intern",
                    "company": "AI India",
                    "description": "Build PyTorch models.",
                    "location": "Remote - India",
                    "eligibility": "india",
                    "employment": "internship",
                    "category": "machine-learning",
                    "pay": "₹15,000 /month",
                    "published_at": "2026-12-06T08:00:00Z",
                },
            ])
            store.set_saved("https://www.freelancer.com/projects/python/api-build", True)
            store.set_applied("https://www.freelancer.com/projects/python/api-build", True)
            store.set_saved("https://example.org/expired-job", True)
            store.set_dismissed("https://internshala.com/internship/detail/ml-intern-1", True)

    def test_export_static_bundle_and_privacy_isolation(self):
        out = self.root / "dist"
        summary = export_static(self.product, out, repo="octocat/internship-finder")
        self.assertEqual(summary["listings"], 2)

        for rel in (
            ".nojekyll",
            "index.html",
            "404.html",
            "assets/workspace.css",
            "assets/static_app.js",
            "data/catalog.json",
            "data/sources.json",
        ):
            self.assertTrue((out / rel).is_file(), f"Missing static output: {rel}")

        catalog = json.loads((out / "data" / "catalog.json").read_text(encoding="utf-8"))
        self.assertEqual(catalog["count"], 2)
        urls = {job["url"] for job in catalog["jobs"]}
        self.assertEqual(
            urls,
            {
                "https://www.freelancer.com/projects/python/api-build",
                "https://internshala.com/internship/detail/ml-intern-1",
            },
        )
        # Static shell uses Applied nav label while keeping /saved route.
        index_html = (out / "index.html").read_text(encoding="utf-8")
        self.assertIn('<a href="#/saved" data-route="/saved">Applied</a>', index_html)
        self.assertNotIn('<a href="#/saved" data-route="/saved">Saved</a>', index_html)

        # No private state (resume, saved, applied, dismissed) may leak into public static files.
        raw_catalog = (out / "data" / "catalog.json").read_text(encoding="utf-8")
        self.assertNotIn("Built backend APIs in Python and PostgreSQL.", raw_catalog)
        for job in catalog["jobs"]:
            self.assertNotIn("saved", job)
            self.assertNotIn("applied", job)
            self.assertNotIn("dismissed", job)
            self.assertIn("experience", job)
            self.assertIn("pay", job)
            self.assertIn("is_remote", job)
            self.assertIn("pub_tier", job)

        sources = json.loads((out / "data" / "sources.json").read_text(encoding="utf-8"))
        self.assertEqual(sources["refresh_interval"], 10 * 60 * 60)
        self.assertEqual(
            sources["actions_url"],
            "https://github.com/octocat/internship-finder/actions/workflows/pages.yml",
        )

    def test_export_static_deduplicates_reposts_and_keeps_latest_order_stable(self):
        with self.product.store() as store:
            store.refresh("himalayas:Himalayas", [
                {
                    "url": "https://himalayas.app/jobs/ml-intern-repost",
                    "title": "Machine Learning Intern",
                    "company": "AI India",
                    "description": "Build PyTorch models and evaluation pipelines.",
                    "location": "Remote - India",
                    "eligibility": "india",
                    "employment": "internship",
                    "category": "machine-learning",
                    "published_at": "2026-12-09T12:00:00Z",
                },
                {
                    "url": "https://himalayas.app/jobs/fresh-ai-role",
                    "title": "LLM Evaluation Intern",
                    "company": "Fresh AI",
                    "description": "Evaluate LLM models.",
                    "location": "Worldwide remote",
                    "eligibility": "worldwide",
                    "employment": "internship",
                    "category": "machine-learning",
                    "published_at": "2026-12-08T12:00:00Z",
                },
            ])
        out = self.root / "dist-dedup"
        summary = export_static(self.product, out)
        self.assertEqual(summary["listings"], 3)
        catalog = json.loads((out / "data" / "catalog.json").read_text(encoding="utf-8"))
        ml_jobs = [job for job in catalog["jobs"] if job["title"] == "Machine Learning Intern"]
        self.assertEqual(len(ml_jobs), 1)
        self.assertEqual(ml_jobs[0]["sources"], ["himalayas:Himalayas", "internshala:Internshala"])
        self.assertEqual(ml_jobs[0]["pub_iso"], "2026-12-06T08:00:00+00:00")
        fresh_job = next(job for job in catalog["jobs"] if job["title"] == "LLM Evaluation Intern")
        self.assertGreater(fresh_job["pub_ms"], ml_jobs[0]["pub_ms"])

    def test_export_static_filters_low_quality_cached_listings(self):
        with self.product.store() as store:
            store.refresh("quality-static", [
                {
                    "url": "https://example.org/ngo-spam",
                    "title": "Software Intern",
                    "company": "InAmigos Foundation",
                    "description": "Unpaid community outreach internship.",
                    "eligibility": "india",
                    "employment": "internship",
                    "category": "machine-learning",
                    "published_at": "2026-12-09T10:00:00Z",
                },
                {
                    "url": "https://example.org/ai-video-spam",
                    "title": "AI Video Generation Intern",
                    "company": "MediaCorp",
                    "description": "Generate AI videos.",
                    "eligibility": "worldwide",
                    "employment": "internship",
                    "category": "machine-learning",
                    "published_at": "2026-12-09T11:00:00Z",
                },
                {
                    "url": "https://example.org/campus-spam",
                    "title": "BITS Pilani - Software Engineering Intern",
                    "company": "BigTech",
                    "description": "Campus exclusive internship.",
                    "eligibility": "india",
                    "employment": "internship",
                    "category": "machine-learning",
                    "published_at": "2026-12-09T12:00:00Z",
                },
                {
                    "url": "https://example.org/outlier-spam",
                    "title": "Python Developer",
                    "company": "Outlier AI",
                    "description": "Flexible remote coding.",
                    "eligibility": "worldwide",
                    "employment": "contract",
                    "category": "software",
                    "pay": "$35/hr",
                    "published_at": "2026-12-09T13:00:00Z",
                },
                {
                    "url": "https://example.org/legit-ai",
                    "title": "Applied ML Intern",
                    "company": "Anthropic",
                    "description": "Research and build evaluation tools in Python.",
                    "eligibility": "worldwide",
                    "employment": "internship",
                    "category": "machine-learning",
                    "pay": "$8,000/mo",
                    "published_at": "2026-12-09T14:00:00Z",
                },
            ])
        out = self.root / "dist-quality"
        export_static(self.product, out)
        catalog = json.loads((out / "data" / "catalog.json").read_text(encoding="utf-8"))
        urls = {job["url"] for job in catalog["jobs"]}
        self.assertIn("https://example.org/legit-ai", urls)
        for bad in (
            "https://example.org/ngo-spam",
            "https://example.org/ai-video-spam",
            "https://example.org/campus-spam",
            "https://example.org/outlier-spam",
        ):
            self.assertNotIn(bad, urls)

    def test_export_backup_includes_private_state_and_saved_snapshots(self):
        backup_path = self.root / "my-backup.json"
        summary = export_backup(self.product, backup_path)
        self.assertEqual(summary["saved"], 2)
        self.assertEqual(summary["applied"], 1)
        self.assertEqual(summary["dismissed"], 1)
        self.assertTrue(summary["has_resume"])
        self.assertEqual(backup_path.stat().st_mode & 0o077, 0)

        payload = json.loads(backup_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["resume"], "Built backend APIs in Python and PostgreSQL.")
        self.assertEqual(
            payload["saved"],
            [
                "https://example.org/expired-job",
                "https://www.freelancer.com/projects/python/api-build",
            ],
        )
        self.assertEqual(payload["applied"], ["https://www.freelancer.com/projects/python/api-build"])
        self.assertEqual(
            payload["dismissed"],
            ["https://internshala.com/internship/detail/ml-intern-1"],
        )
        self.assertIn("https://example.org/expired-job", payload["saved_listings"])

    def test_cli_export_static_and_export_backup(self):
        out = self.root / "cli-dist"
        backup = self.root / "cli-backup.json"
        rc1 = cli_main([
            "--data-dir", str(self.state),
            "--config", str(self.config),
            "export-static", "--output", str(out), "--repo", "octocat/internship-finder",
        ])
        rc2 = cli_main([
            "--data-dir", str(self.state),
            "--config", str(self.config),
            "export-backup", "--output", str(backup),
        ])
        self.assertEqual(rc1, 0)
        self.assertEqual(rc2, 0)
        self.assertTrue((out / "data" / "catalog.json").is_file())
        self.assertTrue(backup.is_file())

    def test_github_pages_workflow_exists_with_10h_schedule(self):
        workflow = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "pages.yml"
        self.assertTrue(workflow.is_file())
        text = workflow.read_text(encoding="utf-8")
        self.assertIn('cron: "17 */10 * * *"', text)
        self.assertIn("workflow_dispatch:", text)
        self.assertIn("export-static --refresh", text)
        self.assertIn("actions/deploy-pages@v5", text)
        self.assertIn("needs: build", text)

    @unittest.skipUnless(shutil.which("node"), "node runtime not installed")
    def test_static_app_js_core_logic_with_node(self):
        js_path = (
            Path(__file__).resolve().parents[1]
            / "internship_finder"
            / "workspace"
            / "static_app.js"
        )
        script = f"""
        const assert = require("assert");
        require({json.dumps(str(js_path))});
        const app = globalThis.__INTERNSHIP_FINDER_STATIC__;
        assert(app, "Expected static app exports");

        // Fit assessment parity
        const fit = app.assessFit("Built APIs in Python and PostgreSQL.", "Required: Python, SQL\\nPreferred: Docker");
        assert.deepStrictEqual(fit.required_matches, ["python", "sql"]);
        assert.deepStrictEqual(fit.preferred_gaps, ["docker"]);
        assert(Math.abs(fit.score - (2 / 3)) < 1e-9);

        // Search aliases, OR, and exclusions
        const jobs = [
          {{ url: "https://a.example/1", title: "Next.js Dashboard", company: "A", location: "Remote", description: "JavaScript freelancer", sources: ["reddit:forhire"], category: "software", eligibility: "worldwide", employment: "contract", pay: {{ status: "paid", label: "$500 fixed price" }} }},
          {{ url: "https://b.example/2", title: "Senior Rust Systems", company: "B", location: "Remote", description: "Backend", sources: ["hackernews:hiring"], category: "software", eligibility: "worldwide", employment: "contract", pay: {{ status: "paid", label: "$90/hr" }} }},
          {{ url: "https://c.example/3", title: "FastAPI Automation", company: "C", location: "Remote", description: "Python scripts", sources: ["freelancer:Freelancer"], category: "software", eligibility: "worldwide", employment: "contract", pay: {{ status: "paid", label: "$400 fixed price" }} }},
        ];
        const qJs = app.parseSearchQuery("js");
        assert.deepStrictEqual(jobs.filter((j) => app.matchesSearch(j, qJs)).map((j) => j.url), ["https://a.example/1"]);

        const qOr = app.parseSearchQuery("rust OR fastapi -senior");
        assert.deepStrictEqual(jobs.filter((j) => app.matchesSearch(j, qOr)).map((j) => j.url), ["https://c.example/3"]);

        // Source-diversified seeded random order
        const pool = [];
        for (let i = 0; i < 8; i++) pool.push({{ url: "https://h/" + i, sources: ["himalayas:Himalayas"] }});
        for (let i = 0; i < 4; i++) pool.push({{ url: "https://r/" + i, sources: ["reddit:s" + i] }});
        const o1 = app.sortJobs(pool, "random", "seed-1").map((j) => j.url);
        const o1Rev = app.sortJobs(pool.slice().reverse(), "random", "seed-1").map((j) => j.url);
        const o2 = app.sortJobs(pool, "random", "seed-2").map((j) => j.url);
        assert.deepStrictEqual(o1, o1Rev);
        assert.notDeepStrictEqual(o1, o2);
        const firstFiveSources = new Set(o1.slice(0, 5).map((u) => pool.find((j) => j.url === u).sources[0]));
        assert.strictEqual(firstFiveSources.size, 5);

        // Compact location helper collapses country walls of text
        const huge = Array.from({{ length: 30 }}, (_, i) => "Remote in Country" + i).concat(["Remote in India"]).join("; ");
        assert.strictEqual(app.compactLocation(huge, "india"), "Worldwide remote (incl. India)");
        assert.strictEqual(app.compactLocation("Remote - India; Bengaluru"), "Remote - India; Bengaluru");

        // Route filtering: /jobs and /internships show only AI & Cybersecurity; /remote and /paid-work allow software
        const routeSample = [
          {{ url: "https://ex/ai-job", employment: "contract", category: "machine-learning", eligibility: "worldwide", is_remote: true, pay: {{ status: "paid" }}, sources: ["himalayas:Himalayas"] }},
          {{ url: "https://ex/cyber-job", employment: "full-time", category: "cybersecurity", eligibility: "worldwide", is_remote: true, pay: {{ status: "unspecified" }}, sources: ["greenhouse:okta"] }},
          {{ url: "https://ex/sw-job", employment: "contract", category: "software", eligibility: "worldwide", is_remote: true, pay: {{ status: "paid" }}, sources: ["freelancer:Freelancer"] }},
          {{ url: "https://ex/ai-intern", employment: "internship", category: "machine-learning", eligibility: "india", is_remote: true, pay: {{ status: "paid" }}, sources: ["internshala:Internshala"] }},
          {{ url: "https://ex/cyber-intern", employment: "apprenticeship", category: "cybersecurity", eligibility: "india", is_remote: true, pay: {{ status: "paid" }}, sources: ["internshala:Internshala"] }},
          {{ url: "https://ex/sw-intern", employment: "internship", category: "software", eligibility: "india", is_remote: true, pay: {{ status: "paid" }}, sources: ["internshala:Internshala"] }},
        ];
        const nowSec = Math.floor(Date.now() / 1000);
        assert.deepStrictEqual(
          app.filterJobsForRoute(routeSample, "/jobs", nowSec).map((j) => j.url),
          ["https://ex/ai-job", "https://ex/cyber-job"]
        );
        assert.deepStrictEqual(
          app.filterJobsForRoute(routeSample, "/internships", nowSec).map((j) => j.url),
          ["https://ex/ai-intern", "https://ex/cyber-intern"]
        );
        assert.deepStrictEqual(
          app.filterJobsForRoute(routeSample, "/remote", nowSec).map((j) => j.url),
          routeSample.map((j) => j.url)
        );
        assert.deepStrictEqual(
          app.filterJobsForRoute(routeSample, "/paid-work", nowSec).map((j) => j.url),
          ["https://ex/ai-job", "https://ex/sw-job"]
        );

        // filterJobsForRoute excludes appliedSet and dismissedSet listings from normal catalog views
        const appliedSet = new Set(["https://ex/ai-job", "https://ex/ai-intern"]);
        const dismissedSet = new Set(["https://ex/cyber-job", "https://ex/sw-job"]);
        assert.deepStrictEqual(
          app.filterJobsForRoute(routeSample, "/", nowSec, {{ appliedSet, dismissedSet }}).map((j) => j.url),
          ["https://ex/cyber-intern", "https://ex/sw-intern"]
        );
        assert.deepStrictEqual(
          app.filterJobsForRoute(routeSample, "/jobs", nowSec, {{ appliedSet }}).map((j) => j.url),
          ["https://ex/cyber-job"]
        );
        assert.deepStrictEqual(
          app.filterJobsForRoute(routeSample, "/jobs", nowSec, {{ appliedSet, dismissedSet }}).map((j) => j.url),
          []
        );
        assert.deepStrictEqual(
          app.filterJobsForRoute(routeSample, "/internships", nowSec, {{ appliedSet, dismissedSet }}).map((j) => j.url),
          ["https://ex/cyber-intern"]
        );
        assert.deepStrictEqual(
          app.filterJobsForRoute(routeSample, "/remote", nowSec, {{ appliedSet, dismissedSet }}).map((j) => j.url),
          ["https://ex/cyber-intern", "https://ex/sw-intern"]
        );
        assert.deepStrictEqual(
          app.filterJobsForRoute(routeSample, "/paid-work", nowSec, {{ appliedSet, dismissedSet }}).map((j) => j.url),
          []
        );

        // matchesPosted parity across windows, tiers, clock skew, and undated records
        const fixedNowSec = Math.floor(Date.parse("2026-12-15T12:00:00Z") / 1000);
        const jobAt = (iso, tier = 0) => ({{
          url: "https://ex/job-" + iso + "-" + tier,
          title: "ML Intern",
          company: "Lab",
          employment: "internship",
          eligibility: "worldwide",
          category: "machine-learning",
          sources: ["greenhouse:lab"],
          pub_tier: tier,
          pub_ms: iso ? Date.parse(iso) : 0,
          pub_iso: iso || "",
          pub_kind: tier === 0 ? "Published" : tier === 1 ? "Publication date unknown · Source updated" : "Publication date unknown · First seen",
        }});
        const j12h = jobAt("2026-12-15T00:00:00Z", 0);
        const j24hExact = jobAt("2026-12-14T12:00:00Z", 0);
        const j24hPlus1s = jobAt("2026-12-14T11:59:59Z", 0);
        const j3dExact = jobAt("2026-12-12T12:00:00Z", 0);
        const j5d = jobAt("2026-12-10T12:00:00Z", 0);
        const j10d = jobAt("2026-12-05T12:00:00Z", 0);
        const j20d = jobAt("2026-11-25T12:00:00Z", 0);
        const j40d = jobAt("2026-11-05T12:00:00Z", 0);
        const jTier1 = jobAt("2026-12-15T06:00:00Z", 1);
        const jTier2 = jobAt("2026-12-15T06:00:00Z", 2);
        const jUndated = jobAt("", 3);
        const jFuture30m = jobAt("2026-12-15T12:30:00Z", 0);
        const jFuture2h = jobAt("2026-12-15T14:00:00Z", 0);

        assert.strictEqual(app.matchesPosted(j40d, "", fixedNowSec), true);
        assert.strictEqual(app.matchesPosted(jUndated, "", fixedNowSec), true);
        assert.strictEqual(app.matchesPosted(j12h, "90d", fixedNowSec), false);
        assert.strictEqual(app.matchesPosted(j12h, "24h", fixedNowSec), true);
        assert.strictEqual(app.matchesPosted(j24hExact, "24h", fixedNowSec), true);
        assert.strictEqual(app.matchesPosted(j24hPlus1s, "24h", fixedNowSec), false);
        assert.strictEqual(app.matchesPosted(j3dExact, "3d", fixedNowSec), true);
        assert.strictEqual(app.matchesPosted(j5d, "3d", fixedNowSec), false);
        assert.strictEqual(app.matchesPosted(j5d, "7d", fixedNowSec), true);
        assert.strictEqual(app.matchesPosted(j10d, "7d", fixedNowSec), false);
        assert.strictEqual(app.matchesPosted(j10d, "14d", fixedNowSec), true);
        assert.strictEqual(app.matchesPosted(j20d, "14d", fixedNowSec), false);
        assert.strictEqual(app.matchesPosted(j20d, "30d", fixedNowSec), true);
        assert.strictEqual(app.matchesPosted(j40d, "30d", fixedNowSec), false);
        assert.strictEqual(app.matchesPosted(jTier1, "24h", fixedNowSec), true);
        assert.strictEqual(app.matchesPosted(jTier2, "24h", fixedNowSec), true);
        assert.strictEqual(app.matchesPosted(jUndated, "30d", fixedNowSec), false);
        assert.strictEqual(app.matchesPosted(jFuture30m, "24h", fixedNowSec), true);
        assert.strictEqual(app.matchesPosted(jFuture2h, "30d", fixedNowSec), false);

        // Freshness New badge parity: tier 0 within 3 days only
        const emptySet = new Set();
        assert(app.renderListingCard(j12h, "", emptySet, emptySet, fixedNowSec).includes('<span class="fresh-badge">New</span>'));
        assert(app.renderListingCard(j3dExact, "", emptySet, emptySet, fixedNowSec).includes('<span class="fresh-badge">New</span>'));
        assert(!app.renderListingCard(j5d, "", emptySet, emptySet, fixedNowSec).includes('fresh-badge'));
        assert(!app.renderListingCard(jTier1, "", emptySet, emptySet, fixedNowSec).includes('fresh-badge'));
        assert(!app.renderListingCard(jTier2, "", emptySet, emptySet, fixedNowSec).includes('fresh-badge'));

        // optionLabel posted labels parity
        assert.strictEqual(app.optionLabel("24h"), "Last 24 hours");
        assert.strictEqual(app.optionLabel("3d"), "Last 3 days");
        assert.strictEqual(app.optionLabel("7d"), "Last 7 days");
        assert.strictEqual(app.optionLabel("14d"), "Last 14 days");
        assert.strictEqual(app.optionLabel("30d"), "Last 30 days");

        // Sources view renders Active yielding sources, filter bar, and outage-first sorting
        const srcHtml = app.renderSourcesView({{
          refresh_interval: 36000,
          last_refresh: fixedNowSec - 60,
          next_due: fixedNowSec + 35940,
          counts: {{ listings: 7, missing_dates: 0, multiple_sources: 0 }},
          sources: [
            {{ source: "greenhouse:zero", status: "ok", count: 0 }},
            {{ source: "greenhouse:pending", status: "pending", count: null }},
            {{ source: "greenhouse:low", status: "ok", count: 2 }},
            {{ source: "greenhouse:high", status: "ok", count: 5 }},
            {{ source: "greenhouse:broken", status: "error", count: 0, error: "503" }},
          ],
        }});
        assert(srcHtml.includes("<dt>Active yielding sources</dt><dd>2</dd>"));
        assert(srcHtml.includes('id="source-search"'));
        assert(srcHtml.includes('class="sources-filter"'));
        const ordered = Array.from(srcHtml.matchAll(/<h3>([^<]+)<\\/h3>/g), (m) => m[1]);
        assert.deepStrictEqual(ordered, [
          "greenhouse:broken",
          "greenhouse:high",
          "greenhouse:low",
          "greenhouse:zero",
          "greenhouse:pending",
        ]);

        // XSS URL guard
        assert.strictEqual(app.safeHttpUrl("javascript:alert(1)"), "");
        assert.strictEqual(app.safeHttpUrl("https://example.org/job"), "https://example.org/job");
        console.log("NODE STATIC APP TESTS OK");
        """
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
        self.assertIn("NODE STATIC APP TESTS OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
