"""Local multi-resume text extraction, skill profiling, and job-to-resume matching."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from unicodedata import normalize
from xml.etree import ElementTree


MAX_RESUME_BYTES = 5 * 1024 * 1024
SUPPORTED_EXTENSIONS = frozenset({".pdf", ".docx", ".txt", ".md"})

TRACKS: tuple[tuple[str, str], ...] = (
    ("ai-agents", "AI & Agentic Systems"),
    ("cybersecurity", "Cybersecurity & GRC"),
    ("llm-eval-rl", "LLM Eval & RLVR"),
    ("software", "General Software Dev"),
)
TRACK_LABELS: dict[str, str] = dict(TRACKS)
RESUME_TRACKS: tuple[str, ...] = ("ai-agents", "cybersecurity", "llm-eval-rl")
RESUME_TRACK_SHORT_LABELS: dict[str, str] = {
    "ai-agents": "AI & Agentic",
    "cybersecurity": "Cybersecurity & GRC",
    "llm-eval-rl": "LLM Eval & RLVR",
}
TRACK_SUMMARIES: dict[str, str] = {
    "ai-agents": "Multi-agent orchestration, MCP, harness engineering, RAG, local LLM inference, and AI systems.",
    "cybersecurity": "AppSec, GRC (NIST/ISO/SOC 2/OSCAL/OPA), threat detection, pentesting, and hardware security.",
    "llm-eval-rl": "LLM evaluation, benchmark design, automated grading, trace replay, RLVR, and post-training.",
    "software": "General backend, full-stack, systems, Rust, Python, TypeScript, and infrastructure roles.",
}

# Canonical technical skills and domain concepts recognized during resume profiling.
# Each entry maps canonical display label -> tuple of match aliases (case-insensitive).
SKILL_CATALOG: tuple[tuple[str, tuple[str, ...]], ...] = (
    # Languages
    ("Python", ("python",)),
    ("Rust", ("rust",)),
    ("TypeScript", ("typescript",)),
    ("JavaScript", ("javascript",)),
    ("C", ("c",)),
    ("C++", ("c++",)),
    ("Go", ("go", "golang")),
    ("SQL", ("sql",)),
    ("Bash", ("bash", "shell scripting")),
    # AI & Agentic Systems
    ("Multi-Agent Orchestration", ("multi-agent", "multi agent", "agent orchestration", "coding agents", "agentic")),
    ("Harness Engineering", ("harness engineering", "agent harness", "evaluation harness")),
    ("Model Context Protocol (MCP)", ("model context protocol", "mcp")),
    ("Local LLM Inference", ("local llm", "llama.cpp", "ollama", "vllm", "whisper.cpp", "llm inference")),
    ("RAG", ("retrieval-augmented generation", "retrieval augmented generation", "rag", "vector search", "bm25", "fts5")),
    ("Workflow Automation", ("workflow automation", "agent workflows", "automation pipelines")),
    ("PyTorch", ("pytorch",)),
    ("TensorFlow", ("tensorflow",)),
    ("Hugging Face", ("hugging face", "huggingface", "transformers")),
    ("LangChain", ("langchain", "langgraph")),
    ("OSINT", ("osint", "browser intelligence")),
    # LLM Evaluation & RLVR
    ("LLM Evaluation", ("llm evaluation", "llm eval", "llm evals", "model evaluation", "ai evaluation", "evals")),
    ("Benchmark Design", ("benchmark design", "benchmarking", "benchmarks", "benchmark")),
    ("Automated Grading", ("automated grading", "deterministic graders", "graders", "grading")),
    ("LLM-as-a-Judge", ("llm-as-a-judge", "llm as a judge", "llm judge", "llm judges", "cohen's kappa")),
    ("Trace Replay", ("trace replay", "trajectory replay", "failure analysis", "regression testing")),
    ("RLVR", ("rlvr", "reinforcement learning with verifiable rewards", "verifiable rewards")),
    ("Reinforcement Learning", ("reinforcement learning", "rlhf", "policy gradients", "reward design", "reward modeling", "post-training", "post training")),
    ("Computer-Use Agents", ("computer use agents", "computer-use", "gui agents", "browser agents")),
    ("AI Safety", ("ai safety", "alignment", "red teaming", "red-teaming", "adversarial")),
    # Cybersecurity & GRC
    ("GRC", ("grc", "governance risk compliance", "compliance automation", "compliance platform")),
    ("NIST SP 800-53", ("nist sp 800-53", "nist 800-53", "nist")),
    ("ISO 27001", ("iso 27001", "iso27001")),
    ("SOC 2", ("soc 2", "soc2")),
    ("PCI DSS", ("pci dss", "pci-dss")),
    ("OSCAL", ("oscal",)),
    ("OPA Rego", ("opa rego", "open policy agent", "rego")),
    ("Application Security", ("application security", "appsec", "web exploitation", "owasp", "sqli", "xss")),
    ("Vulnerability Triage", ("vulnerability triage", "cve triage", "vulnerability management", "vulnerability research")),
    ("Threat Detection", ("threat detection", "intrusion detection", "ids", "incident detection", "siem", "soc")),
    ("Penetration Testing", ("penetration testing", "penetration tester", "pentest", "pentesting", "ejpt", "ejptv2", "offensive security")),
    ("Cloud Security", ("cloud security", "devsecops", "aws security", "icca")),
    ("Hardware Security / TEE", ("hardware security", "hsm", "op-tee", "trusted execution", "tamper detection", "qemu")),
    ("Cryptography", ("cryptography", "key management", "aes-256", "hmac", "openssl")),
    ("RBAC", ("rbac", "role-based access control", "iam", "access control")),
    ("Suricata", ("suricata",)),
    ("Burp Suite", ("burp suite", "burpsuite")),
    ("Wireshark", ("wireshark",)),
    ("Nmap", ("nmap",)),
    # Backend & Infrastructure
    ("FastAPI", ("fastapi",)),
    ("PostgreSQL", ("postgresql", "postgres")),
    ("SQLite", ("sqlite",)),
    ("React", ("react", "next.js", "nextjs")),
    ("Node.js", ("node.js", "nodejs")),
    ("REST APIs", ("rest api", "rest apis", "graphql")),
    ("Docker", ("docker", "containers", "containerized")),
    ("Kubernetes", ("kubernetes", "k8s")),
    ("Linux", ("linux", "wayland")),
    ("Git", ("git", "git worktrees")),
    ("pytest", ("pytest",)),
    ("CI/CD", ("ci/cd", "github actions")),
    ("AWS", ("aws", "amazon web services")),
    ("GCP", ("gcp", "google cloud")),
    ("Azure", ("azure",)),
)

# Domain-signature skills that uniquely identify which of the 3 resume slots a document belongs to.
_TRACK_DETECTION_WEIGHTS: dict[str, dict[str, int]] = {
    "ai-agents": {
        "Multi-Agent Orchestration": 6,
        "Harness Engineering": 6,
        "Model Context Protocol (MCP)": 4,
        "Local LLM Inference": 6,
        "RAG": 5,
        "Workflow Automation": 4,
        "OSINT": 4,
        "FastAPI": 1,
        "Rust": 1,
        "React": 1,
    },
    "cybersecurity": {
        "GRC": 7,
        "NIST SP 800-53": 6,
        "ISO 27001": 6,
        "SOC 2": 5,
        "PCI DSS": 5,
        "OSCAL": 6,
        "OPA Rego": 6,
        "Application Security": 5,
        "Vulnerability Triage": 5,
        "Threat Detection": 5,
        "Penetration Testing": 6,
        "Cloud Security": 4,
        "Hardware Security / TEE": 6,
        "Cryptography": 5,
        "Suricata": 5,
        "Burp Suite": 5,
        "Wireshark": 4,
        "Nmap": 4,
        "RBAC": 3,
    },
    "llm-eval-rl": {
        "RLVR": 8,
        "Reinforcement Learning": 6,
        "Benchmark Design": 6,
        "Automated Grading": 6,
        "LLM-as-a-Judge": 7,
        "Trace Replay": 7,
        "Computer-Use Agents": 6,
        "LLM Evaluation": 5,
        "AI Safety": 4,
    },
}

_SKILL_WEIGHTS: dict[str, float] = {
    # High-signal domain skills carry more weight than generic staples like Git/Linux.
    "Git": 0.4,
    "Linux": 0.5,
    "Bash": 0.5,
    "REST APIs": 0.6,
    "SQL": 0.7,
    "Docker": 0.7,
    "CI/CD": 0.6,
    "pytest": 0.7,
    "SQLite": 0.8,
}


_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9.+#/-]*")


def _compile_alias_pattern(aliases: tuple[str, ...]) -> re.Pattern[str]:
    parts = [re.escape(alias) for alias in aliases]
    return re.compile(r"(?<![a-z0-9+#])(?:" + "|".join(parts) + r")(?![a-z0-9+#])", re.I)


_SINGLE_WORD_ALIASES: dict[str, list[str]] = {}
_MULTI_WORD_ALIASES: list[tuple[str, str, re.Pattern[str]]] = []
_SKILL_ORDER: dict[str, int] = {}

for _idx, (_label, _aliases) in enumerate(SKILL_CATALOG):
    _SKILL_ORDER[_label] = _idx
    for _alias in _aliases:
        _low = _alias.lower()
        if " " not in _low and "'" not in _low:
            _SINGLE_WORD_ALIASES.setdefault(_low, []).append(_label)
        else:
            _MULTI_WORD_ALIASES.append(
                (_low, _label, _compile_alias_pattern((_low,)))
            )


@lru_cache(maxsize=4096)
def _match_skills_in_text(text: str) -> frozenset[str]:
    """Extract all canonical skill labels present in text in a single fast pass."""
    if not text:
        return frozenset()
    low = text.lower()
    found: set[str] = set()
    # Fast C-level tokenization for single-word aliases (handles Python, Rust, C++, C#, CI/CD, Node.js, etc.).
    tokens = set(_TOKEN_RE.findall(low))
    # Also split slash/hyphen composites (e.g. "ai/ml", "multi-agent", "soc2/iso") so component tokens match.
    extra_tokens: set[str] = set()
    for tok in tokens:
        if "/" in tok:
            extra_tokens.update(tok.split("/"))
        if "-" in tok:
            extra_tokens.update(tok.split("-"))
    all_tokens = tokens | extra_tokens
    for tok in all_tokens:
        labels = _SINGLE_WORD_ALIASES.get(tok)
        if labels:
            found.update(labels)
    # Fast substring pre-check before boundary regex for multi-word phrases.
    for phrase, label, pattern in _MULTI_WORD_ALIASES:
        if label not in found and phrase in low and pattern.search(low):
            found.add(label)
    return frozenset(found)


def extract_skills(text: str) -> list[str]:
    """Extract canonical technical skills and domain signals from resume text."""
    clean = _normalize_text(text or "")
    if not clean.strip():
        return []
    matched = _match_skills_in_text(clean)
    return sorted(matched, key=lambda label: _SKILL_ORDER[label])


def _normalize_text(text: str) -> str:
    return normalize("NFKC", text)


def _extract_docx_bytes(raw: bytes) -> str:
    try:
        with tempfile.SpooledTemporaryFile(max_size=MAX_RESUME_BYTES) as buf:
            buf.write(raw)
            buf.seek(0)
            with zipfile.ZipFile(buf) as archive:
                if "word/document.xml" not in archive.namelist():
                    raise ValueError("Invalid DOCX file: missing word/document.xml")
                xml_bytes = archive.read("word/document.xml")
    except zipfile.BadZipFile as error:
        raise ValueError("Invalid DOCX file: corrupt ZIP archive") from error

    try:
        root = ElementTree.fromstring(xml_bytes)
    except ElementTree.ParseError as error:
        raise ValueError("Invalid DOCX file: unreadable XML content") from error

    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    lines: list[str] = []
    for paragraph in root.findall(".//w:p", ns):
        chunks = [node.text for node in paragraph.findall(".//w:t", ns) if node.text]
        line = " ".join("".join(chunks).split())
        if line:
            lines.append(line)
    text = "\n".join(lines).strip()
    if not text:
        raise ValueError("DOCX file contains no extractable text")
    return _normalize_text(text)


def _extract_pdf_bytes(raw: bytes) -> str:
    if not raw.startswith(b"%PDF"):
        raise ValueError("Invalid PDF file: missing %PDF header")
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", "-", "-"],
            input=raw,
            capture_output=True,
            timeout=20,
            check=False,
        )
    except FileNotFoundError as error:
        raise RuntimeError(
            "PDF extraction requires 'pdftotext' (poppler-utils) to be installed"
        ) from error
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("PDF text extraction timed out") from error

    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise ValueError(f"Failed to extract text from PDF: {detail or 'pdftotext error'}")

    raw_text = proc.stdout.decode("utf-8", "replace")
    lines = [" ".join(line.split()) for line in raw_text.splitlines()]
    text = "\n".join(line for line in lines if line).strip()
    if not text:
        raise ValueError("PDF contains no extractable text (scanned image PDFs are not supported)")
    return _normalize_text(text)


def extract_resume_bytes(raw: bytes, filename: str) -> str:
    """Extract plain text from uploaded PDF, DOCX, TXT, or MD resume bytes."""
    if not isinstance(raw, (bytes, bytearray)):
        raise ValueError("Resume payload must be bytes")
    if not raw:
        raise ValueError("Resume file is empty")
    if len(raw) > MAX_RESUME_BYTES:
        raise ValueError(f"Resume file exceeds {MAX_RESUME_BYTES // (1024 * 1024)} MB limit")

    ext = Path(filename or "").suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"Unsupported resume format {ext or '(none)'!r}; expected .pdf, .docx, .txt, or .md"
        )
    if ext == ".pdf":
        return _extract_pdf_bytes(bytes(raw))
    if ext == ".docx":
        return _extract_docx_bytes(bytes(raw))
    try:
        text = bytes(raw).decode("utf-8").strip()
    except UnicodeDecodeError as error:
        raise ValueError("Text resume must be valid UTF-8") from error
    if not text:
        raise ValueError("Resume text is empty")
    return _normalize_text(text)


def extract_resume_file(path: Path) -> str:
    """Read and extract plain text from a resume file on disk."""
    target = Path(path).expanduser()
    if not target.is_file():
        raise FileNotFoundError(f"Resume file not found: {target}")
    raw = target.read_bytes()
    return extract_resume_bytes(raw, target.name)


def detect_resume_track(text: str) -> str:
    """Classify a resume into one of the 3 specialized tracks based on domain signatures."""
    skills = set(extract_skills(text))
    scores: dict[str, int] = {}
    for track, weights in _TRACK_DETECTION_WEIGHTS.items():
        scores[track] = sum(weight for skill, weight in weights.items() if skill in skills)
    ordered = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    if not ordered or ordered[0][1] == 0:
        raise ValueError(
            "Could not determine resume track automatically; specify the track slot explicitly"
        )
    if len(ordered) > 1 and ordered[0][1] == ordered[1][1]:
        raise ValueError(
            f"Ambiguous resume track between {ordered[0][0]} and {ordered[1][0]}; "
            "specify the track slot explicitly"
        )
    return ordered[0][0]


def discover_resume_files(folder: Path) -> dict[str, Path]:
    """Discover up to 3 resumes in a directory, preferring PDF over DOCX for identical stems."""
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise FileNotFoundError(f"Resume folder not found: {root}")

    by_stem: dict[str, Path] = {}
    ext_priority = {".pdf": 0, ".docx": 1, ".txt": 2, ".md": 3}
    for candidate in sorted(root.iterdir()):
        if not candidate.is_file() or candidate.name.startswith("."):
            continue
        ext = candidate.suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            continue
        stem = candidate.stem.casefold()
        current = by_stem.get(stem)
        if current is None or ext_priority[ext] < ext_priority[current.suffix.lower()]:
            by_stem[stem] = candidate

    if not by_stem:
        raise ValueError(f"No supported resume files (.pdf, .docx, .txt, .md) found in {root}")

    assigned: dict[str, Path] = {}
    for file_path in sorted(by_stem.values()):
        text = extract_resume_file(file_path)
        track = detect_resume_track(text)
        if track in assigned:
            raise ValueError(
                f"Multiple resumes in {root} matched track '{track}': "
                f"{assigned[track].name} and {file_path.name}"
            )
        assigned[track] = file_path
    return assigned


def build_resume_record(track: str, text: str, *, filename: str = "") -> dict:
    """Create a persisted resume slot record with extracted skills and metadata."""
    if track not in RESUME_TRACKS:
        raise ValueError(f"Unknown resume track: {track!r}")
    cleaned = _normalize_text(text or "").strip()
    if not cleaned:
        return {}
    return {
        "track": track,
        "label": TRACK_LABELS[track],
        "filename": filename.strip(),
        "text": cleaned,
        "skills": extract_skills(cleaned),
        "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def score_job_for_resume(
    job: dict,
    record: dict,
    *,
    job_track: str = "",
    title_skills: set[str] | None = None,
    desc_skills: set[str] | None = None,
) -> tuple[int, list[str]]:
    """Score how well a single resume record matches a listing (0-100) with matched skills."""
    skills = record.get("skills") or []
    resume_text = record.get("text") or ""
    if not resume_text.strip() or not skills:
        return 0, []

    if title_skills is None:
        title_skills = _match_skills_in_text(str(job.get("title") or ""))
    if desc_skills is None:
        desc_skills = _match_skills_in_text(str(job.get("description") or ""))

    track = record.get("track") or ""
    domain_weights = _TRACK_DETECTION_WEIGHTS.get(track, {})

    matched_skills: list[tuple[float, str]] = []
    raw_points = 0.0
    max_possible = 0.0

    for skill in skills:
        if skill not in _SKILL_ORDER:
            continue
        base_weight = _SKILL_WEIGHTS.get(skill, 1.2)
        if skill in domain_weights:
            base_weight += min(domain_weights[skill] * 0.35, 2.2)
        max_possible += base_weight
        in_title = skill in title_skills
        in_desc = skill in desc_skills
        if in_title or in_desc:
            earned = base_weight * (1.8 if in_title else 1.0)
            raw_points += earned
            matched_skills.append((earned, skill))

    if not matched_skills and job_track != track:
        return 0, []

    # Normalize skill overlap against a realistic target (matching 4-6 strong skills -> high score).
    normalizer = max(4.5, min(max_possible * 0.42, 11.0))
    skill_ratio = min(1.0, raw_points / normalizer)

    # Track alignment bonus: listings classified into this resume's track get a clear boost.
    effective_track = job_track or str(job.get("category") or "")
    if effective_track == track:
        track_bonus = 0.28
    elif effective_track == "software" and track == "ai-agents":
        track_bonus = 0.08
    elif effective_track in RESUME_TRACKS:
        track_bonus = 0.0
    else:
        track_bonus = 0.04

    blended = 0.72 * skill_ratio + track_bonus

    score = max(0, min(100, int(round(blended * 100))))
    if not matched_skills and effective_track == track:
        score = min(score, 32)
    matched_skills.sort(key=lambda item: (-item[0], item[1]))
    top_skills = [skill for _, skill in matched_skills[:6]]
    return score, top_skills


def score_job_against_resumes(
    job: dict,
    resumes: dict[str, dict],
    *,
    job_track: str = "",
) -> dict:
    """Evaluate a listing against all configured resume slots and identify the best fit."""
    if not resumes:
        return {"best_track": None, "best_score": 0, "scores": {}, "matched_skills": {}}

    title_skills = _match_skills_in_text(str(job.get("title") or ""))
    desc_skills = _match_skills_in_text(str(job.get("description") or ""))

    scores: dict[str, int] = {}
    matched_skills: dict[str, list[str]] = {}
    best_track: str | None = None
    best_score = 0

    for track in RESUME_TRACKS:
        record = resumes.get(track)
        if not record or not record.get("text"):
            continue
        score, skills = score_job_for_resume(
            job,
            record,
            job_track=job_track,
            title_skills=title_skills,
            desc_skills=desc_skills,
        )
        scores[track] = score
        if skills:
            matched_skills[track] = skills
        if score > best_score:
            best_score = score
            best_track = track

    return {
        "best_track": best_track if best_score > 0 else None,
        "best_score": best_score,
        "scores": scores,
        "matched_skills": matched_skills,
    }


def read_resumes_file(path: Path) -> dict[str, dict]:
    """Load private multi-resume JSON store."""
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Invalid resumes.json format: expected an object")
    out: dict[str, dict] = {}
    for track in RESUME_TRACKS:
        entry = raw.get(track)
        if isinstance(entry, dict) and isinstance(entry.get("text"), str) and entry["text"].strip():
            skills = entry.get("skills")
            if not isinstance(skills, list):
                skills = extract_skills(entry["text"])
            out[track] = {
                "track": track,
                "label": TRACK_LABELS[track],
                "filename": str(entry.get("filename") or ""),
                "text": entry["text"],
                "skills": [str(s) for s in skills if isinstance(s, str)],
                "updated_at": str(entry.get("updated_at") or ""),
            }
    return out


def write_resumes_file(path: Path, resumes: dict[str, dict]) -> None:
    """Atomically write private multi-resume JSON store with 0600 permissions."""
    payload = {
        track: resumes[track]
        for track in RESUME_TRACKS
        if track in resumes and resumes[track].get("text", "").strip()
    }
    data = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as output:
        tmp = Path(output.name)
        try:
            os.chmod(tmp, 0o600)
            output.write(data)
            output.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
