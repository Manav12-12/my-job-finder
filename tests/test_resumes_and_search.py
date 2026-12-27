"""Unit tests for multi-resume extraction/matching, field-weighted search, source caps, and retirement."""

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from internship_finder.classify import (
    classify_track,
    contractual_label,
    is_contractual_listing,
    sort_entries,
    work_mode,
    work_mode_label,
)
from internship_finder.resumes import (
    build_resume_record,
    detect_resume_track,
    discover_resume_files,
    extract_resume_bytes,
    extract_skills,
    score_job_against_resumes,
)
from internship_finder.search import evaluate_search, parse_search_query
from internship_finder.sources import fetch
from internship_finder.storage import Store
from internship_finder.web import publication


def _make_docx(paragraphs: list[str]) -> bytes:
    buf = io.BytesIO()
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


class ResumeExtractionAndMatchingTests(unittest.TestCase):
    def test_docx_extraction_and_fail_fast_errors(self):
        raw = _make_docx([
            "Software Engineer",
            "Skills: Python, Rust, FastAPI, Model Context Protocol (MCP), RAG, Multi-Agent Orchestration",
        ])
        text = extract_resume_bytes(raw, "resume_a.docx")
        self.assertIn("Model Context Protocol (MCP)", text)
        skills = extract_skills(text)
        self.assertIn("Python", skills)
        self.assertIn("Rust", skills)
        self.assertIn("Model Context Protocol (MCP)", skills)
        self.assertIn("Multi-Agent Orchestration", skills)
        self.assertEqual(detect_resume_track(text), "ai-agents")

        with self.assertRaises(ValueError):
            extract_resume_bytes(b"not a zip", "broken.docx")
        with self.assertRaises(ValueError):
            extract_resume_bytes(b"hello", "resume.exe")
        with self.assertRaises(ValueError):
            extract_resume_bytes(b"not a pdf", "fake.pdf")

    def test_auto_track_detection_across_three_domains(self):
        ai_text = "Multi-agent orchestration, Harness engineering, MCP, llama.cpp, RAG, Rust, FastAPI"
        cyber_text = "GRC, NIST SP 800-53, ISO 27001, SOC 2, OSCAL, OPA Rego, Suricata, Burp Suite, OP-TEE HSM"
        eval_text = "RLVR, Reinforcement Learning with Verifiable Rewards, LLM-as-a-Judge, Trace Replay, Benchmark Design, Automated Grading, Computer Use Agents"

        self.assertEqual(detect_resume_track(ai_text), "ai-agents")
        self.assertEqual(detect_resume_track(cyber_text), "cybersecurity")
        self.assertEqual(detect_resume_track(eval_text), "llm-eval-rl")

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "A.docx").write_bytes(_make_docx([ai_text]))
            (folder / "C.docx").write_bytes(_make_docx([cyber_text]))
            (folder / "L.txt").write_text(eval_text, encoding="utf-8")
            discovered = discover_resume_files(folder)
            self.assertEqual(set(discovered), {"ai-agents", "cybersecurity", "llm-eval-rl"})
            self.assertEqual(discovered["ai-agents"].name, "A.docx")
            self.assertEqual(discovered["cybersecurity"].name, "C.docx")
            self.assertEqual(discovered["llm-eval-rl"].name, "L.txt")

    def test_job_scoring_picks_best_resume_and_ranks_correctly(self):
        resumes = {
            "ai-agents": build_resume_record(
                "ai-agents",
                "Python, Rust, TypeScript, Multi-Agent Orchestration, Model Context Protocol (MCP), RAG, FastAPI",
                filename="A.pdf",
            ),
            "cybersecurity": build_resume_record(
                "cybersecurity",
                "GRC, NIST SP 800-53, ISO 27001, SOC 2, OPA Rego, AppSec, Burp Suite, Suricata, Python",
                filename="C.pdf",
            ),
            "llm-eval-rl": build_resume_record(
                "llm-eval-rl",
                "RLVR, Reinforcement Learning, Benchmark Design, LLM-as-a-Judge, Trace Replay, Automated Grading, Docker, pytest",
                filename="L.pdf",
            ),
        }

        eval_job = {
            "title": "LLM Evaluation & Post-Training Research Engineer",
            "description": "Design automated grading benchmarks, trace replay, LLM-as-a-judge calibration, and RLVR verifiers in Python and Docker.",
            "category": "llm-eval-rl",
        }
        eval_match = score_job_against_resumes(eval_job, resumes, job_track="llm-eval-rl")
        self.assertEqual(eval_match["best_track"], "llm-eval-rl")
        self.assertGreaterEqual(eval_match["best_score"], 60)
        self.assertIn("RLVR", eval_match["matched_skills"]["llm-eval-rl"])

        grc_job = {
            "title": "Security & GRC Automation Engineer",
            "description": "Automate NIST SP 800-53, ISO 27001, SOC 2 compliance audits using OPA Rego and Python.",
            "category": "cybersecurity",
        }
        grc_match = score_job_against_resumes(grc_job, resumes, job_track="cybersecurity")
        self.assertEqual(grc_match["best_track"], "cybersecurity")
        self.assertGreaterEqual(grc_match["best_score"], 60)

        agent_job = {
            "title": "Agentic AI Systems Engineer (Rust / MCP)",
            "description": "Build multi-agent orchestration pipelines with Model Context Protocol (MCP), RAG, and FastAPI.",
            "category": "ai-agents",
        }
        agent_match = score_job_against_resumes(agent_job, resumes, job_track="ai-agents")
        self.assertEqual(agent_match["best_track"], "ai-agents")
        self.assertGreaterEqual(agent_match["best_score"], 60)


class ImprovedSearchEngineTests(unittest.TestCase):
    def test_short_tokens_enforce_word_boundaries(self):
        world_job = {
            "url": "https://ex/1",
            "title": "Backend Software Engineer",
            "company": "Google",
            "location": "Worldwide remote",
            "description": "Build early-stage distributed web services around the world.",
            "category": "software",
            "eligibility": "worldwide",
            "employment": "full-time",
        }
        rl_job = {
            "url": "https://ex/2",
            "title": "Post-Training RL Engineer",
            "company": "EvalLab",
            "location": "Worldwide remote",
            "description": "Train RLVR reward models and verifiable rewards.",
            "category": "llm-eval-rl",
            "eligibility": "worldwide",
            "employment": "full-time",
        }
        parsed_rl = parse_search_query("rl")
        self.assertFalse(evaluate_search(world_job, parsed_rl)[0])
        self.assertTrue(evaluate_search(rl_job, parsed_rl)[0])

        # "go" must not match "Google"
        parsed_go = parse_search_query("go")
        self.assertFalse(evaluate_search(world_job, parsed_go)[0])

    def test_field_weighted_relevance_ranks_title_above_description(self):
        title_hit = {
            "url": "https://ex/title",
            "title": "Rust Agentic AI Engineer",
            "company": "CoreAI",
            "location": "Remote - Worldwide",
            "description": "Build multi-agent systems.",
            "category": "ai-agents",
            "eligibility": "worldwide",
            "employment": "full-time",
        }
        desc_hit = {
            "url": "https://ex/desc",
            "title": "Platform Support Engineer",
            "company": "OtherCo",
            "location": "Remote - Worldwide",
            "description": "Maintain internal tooling; occasional exposure to rust microservices.",
            "category": "software",
            "eligibility": "worldwide",
            "employment": "full-time",
        }
        parsed = parse_search_query("rust")
        ok1, s1 = evaluate_search(title_hit, parsed)
        ok2, s2 = evaluate_search(desc_hit, parsed)
        self.assertTrue(ok1 and ok2)
        self.assertGreater(s1, s2)

        ranked = sort_entries(
            [{**desc_hit, "_search_score": s2}, {**title_hit, "_search_score": s1}],
            "relevance",
            publication,
        )
        self.assertEqual([j["url"] for _, j in ranked], ["https://ex/title", "https://ex/desc"])

    def test_field_prefixes_aliases_stemming_and_typo_tolerance(self):
        job = {
            "url": "https://ex/k8s",
            "title": "Kubernetes Security Engineer",
            "company": "CloudSEK",
            "location": "Bengaluru, India",
            "description": "Automated evaluation of cloud infrastructure and compliance controls.",
            "category": "cybersecurity",
            "eligibility": "india-onsite",
            "employment": "full-time",
            "sources": ["greenhouse:cloudsek"],
        }
        # Field prefixes
        self.assertTrue(evaluate_search(job, parse_search_query("company:cloudsek"))[0])
        self.assertFalse(evaluate_search(job, parse_search_query("company:okta"))[0])
        self.assertTrue(evaluate_search(job, parse_search_query("loc:bangalore"))[0])
        self.assertTrue(evaluate_search(job, parse_search_query("source:greenhouse"))[0])
        self.assertFalse(evaluate_search(job, parse_search_query("company:cloudsek -loc:bengaluru"))[0])
        # Stemming ("evaluating" -> "evaluat" matches "evaluation")
        self.assertTrue(evaluate_search(job, parse_search_query("evaluating"))[0])
        # Typo tolerance (distance 1 on >= 5 char word)
        self.assertTrue(evaluate_search(job, parse_search_query("kubernets"))[0])


class TrackWorkModeContractualAndCapTests(unittest.TestCase):
    def test_four_track_classification_work_mode_and_contractual_tags(self):
        self.assertEqual(classify_track({"title": "LLM Evaluation & RLVR Engineer"}), "llm-eval-rl")
        self.assertEqual(classify_track({"title": "GRC Compliance Engineer (NIST / SOC 2)"}), "cybersecurity")
        self.assertEqual(classify_track({"title": "Agentic AI Systems Engineer"}), "ai-agents")
        self.assertEqual(classify_track({"title": "Backend Rust Engineer"}), "software")
        self.assertEqual(classify_track({"title": "Applied ML Engineer", "category": "machine-learning"}), "ai-agents")

        self.assertEqual(work_mode({"eligibility": "worldwide"}), "remote")
        self.assertEqual(work_mode_label({"eligibility": "worldwide"}), "Remote · Worldwide")
        self.assertEqual(work_mode({"eligibility": "india-hybrid"}), "hybrid")
        self.assertEqual(work_mode_label({"eligibility": "india-hybrid"}), "Hybrid · India")
        self.assertEqual(work_mode({"eligibility": "india-onsite"}), "onsite")
        self.assertEqual(work_mode_label({"eligibility": "india-onsite"}), "On-site · India")

        self.assertTrue(is_contractual_listing({"employment": "contract", "title": "Rust Dev"}))
        self.assertEqual(contractual_label({"employment": "contract"}), "Contract")
        self.assertEqual(contractual_label({"employment": "part-time"}), "Part-time")
        self.assertFalse(is_contractual_listing({"employment": "full-time", "title": "Software Engineer"}))

    def test_source_max_listings_cap_balances_tracks_and_prefers_paid(self):
        rows = [
            {
                "title": f"Software Development Intern {i}",
                "company": f"Co {i}",
                "url": f"https://example.org/sw/{i}",
                "location": "Remote - India",
                "employment": "internship",
                "pay": "₹20,000/mo" if i < 10 else "",
                "published_at": f"2026-12-{(i % 20) + 1:02d}T10:00:00Z",
            }
            for i in range(40)
        ] + [
            {
                "title": f"Cybersecurity Intern {i}",
                "company": f"Sec {i}",
                "url": f"https://example.org/sec/{i}",
                "location": "Remote - India",
                "employment": "internship",
                "pay": "₹25,000/mo",
                "published_at": f"2026-12-{(i % 20) + 1:02d}T10:00:00Z",
            }
            for i in range(15)
        ] + [
            {
                "title": f"Machine Learning Intern {i}",
                "company": f"AI {i}",
                "url": f"https://example.org/ai/{i}",
                "location": "Remote - India",
                "employment": "internship",
                "pay": "₹30,000/mo",
                "published_at": f"2026-12-{(i % 20) + 1:02d}T10:00:00Z",
            }
            for i in range(15)
        ]
        config = {
            "sources": [{"type": "json", "url": "https://example.org/feed.json", "authorized": True, "max_listings": 30}],
        }
        with patch("internship_finder.sources.urlopen", return_value=io.BytesIO(json.dumps(rows).encode())):
            capped = list(fetch(config))
        self.assertEqual(len(capped), 30)
        # Balanced round-robin: 10 each across cybersecurity, ai-agents, software!
        cats = [j["category"] for j in capped]
        self.assertEqual(cats.count("cybersecurity"), 10)
        self.assertEqual(cats.count("ai-agents"), 10)
        self.assertEqual(cats.count("software"), 10)

    def test_eightythousandhours_home_based_india_hybrid_and_title_country_guard(self):
        # 80,000 Hours Algolia response
        algolia_resp = {
            "hits": [
                {
                    "title": "Lead Research Engineer, AI Evaluations and Red Teaming",
                    "company_name": "Syntony",
                    "url_external": "https://syntony.example/jobs/1",
                    "description": "Build LLM evaluation suites and red team models.",
                    "tags_location_80k": ["Remote, Global"],
                    "tags_country": [],
                    "tags_location_type": ["Remote"],
                    "tags_role_type": ["Full-time"],
                    "posted_at": 1_797_000_000,
                },
                {
                    "title": "Technical AI Safety Course",
                    "company_name": "BlueDot",
                    "url_external": "https://bluedot.example/course",
                    "tags_location_80k": ["Remote, Global"],
                    "tags_role_type": ["Course"],
                },
            ],
            "nbPages": 1,
        }
        config = {
            "sources": [{"type": "eightythousandhours", "company": "80,000 Hours"}],
            "filters": {"employment": ["full-time", "internship", "contract", "part-time", "unspecified"]},
        }
        with patch("internship_finder.sources.urlopen", return_value=io.BytesIO(json.dumps(algolia_resp).encode())):
            jobs = list(fetch(config))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["category"], "llm-eval-rl")
        self.assertEqual(jobs[0]["eligibility"], "worldwide")

        # Home based worldwide + India hybrid + trailing non-India country rejection
        geo_rows = [
            {"title": "Rust Systems Engineer", "company": "Canonical", "url": "https://ex/can", "location": "Home based - Worldwide"},
            {"title": "Security Engineer", "company": "Wise", "url": "https://ex/wise", "location": "Hybrid - Hyderabad, India"},
            {"title": "Senior Agentic AI Developer - Canada", "company": "Clover", "url": "https://ex/ca", "location": "Remote"},
        ]
        geo_config = {
            "sources": [{"type": "json", "url": "https://example.org/geo.json", "authorized": True}],
            "filters": {
                "eligibility": ["worldwide", "india", "bengaluru-hybrid", "india-hybrid", "india-onsite", "uncertain"],
                "employment": ["full-time", "unspecified"],
            },
        }
        with patch("internship_finder.sources.urlopen", return_value=io.BytesIO(json.dumps(geo_rows).encode())):
            geo_jobs = list(fetch(geo_config))
        self.assertEqual(
            [(j["url"], j["eligibility"]) for j in geo_jobs],
            [("https://ex/can", "worldwide"), ("https://ex/wise", "india-hybrid")],
        )

    def test_store_retire_sources_removes_dropped_sources_and_preserves_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            with Store(Path(tmp) / "catalog.sqlite3") as store:
                store.refresh("dead:reddit", [
                    {"url": "https://ex/dead-unsaved", "title": "Unsaved"},
                    {"url": "https://ex/dead-saved", "title": "Saved"},
                ])
                store.refresh("alive:zscaler", [
                    {"url": "https://ex/live", "title": "Live Role"},
                ])
                store.set_saved("https://ex/dead-saved", True)

                retired = store.retire_sources(["alive:zscaler"])
                self.assertEqual(retired, 1)
                urls = {j["url"] for j in store.jobs()}
                self.assertIn("https://ex/live", urls)
                self.assertIn("https://ex/dead-saved", urls)
                self.assertNotIn("https://ex/dead-unsaved", urls)
                # Saved job from retired source is marked stale, and retired source is hidden from active source health
                saved = next(j for j in store.saved_jobs() if j["url"] == "https://ex/dead-saved")
                self.assertTrue(saved["stale"])
                self.assertEqual([s["source"] for s in store.sources()], ["alive:zscaler"])
                # Re-running retire_sources reports 0 newly retired sources
                self.assertEqual(store.retire_sources(["alive:zscaler"]), 0)

    def test_store_refresh_prune_stale_enforces_cap_while_preserving_saved_and_dismissed(self):
        with tempfile.TemporaryDirectory() as tmp:
            with Store(Path(tmp) / "catalog.sqlite3") as store:
                store.refresh(
                    "internshala:Internshala",
                    [
                        {"url": "https://ex/old-unsaved", "title": "Old Unsaved"},
                        {"url": "https://ex/old-saved", "title": "Old Saved"},
                        {"url": "https://ex/old-dismissed", "title": "Old Dismissed"},
                    ],
                    prune_stale=True,
                )
                store.set_saved("https://ex/old-saved", True)
                store.set_dismissed("https://ex/old-dismissed", True)

                store.refresh(
                    "internshala:Internshala",
                    [{"url": "https://ex/new-fresh", "title": "New Fresh"}],
                    prune_stale=True,
                )
                active_urls = {j["url"] for j in store.jobs()}
                self.assertEqual(active_urls, {"https://ex/new-fresh", "https://ex/old-saved"})
                self.assertEqual(store.dismissed_urls(), ["https://ex/old-dismissed"])

    def test_serve_shuts_down_cleanly_on_sigterm(self):
        import select
        import signal
        import subprocess
        import sys

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            config_path = root / "sources.json"
            config_path.write_text('{"sources": []}', encoding="utf-8")
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "internship_finder",
                    "--data-dir",
                    str(state_dir),
                    "--config",
                    str(config_path),
                    "serve",
                    "--port",
                    "0",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                ready, _, _ = select.select([proc.stdout], [], [], 10)
                self.assertTrue(ready, "Server did not announce listening address")
                line = proc.stdout.readline()
                self.assertIn("http://127.0.0.1:", line)
                proc.send_signal(signal.SIGTERM)
                exit_code = proc.wait(timeout=5)
                self.assertEqual(exit_code, 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()


if __name__ == "__main__":
    unittest.main()
