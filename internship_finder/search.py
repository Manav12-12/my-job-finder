"""Field-weighted, alias-aware, typo-tolerant search and relevance ranking for listings."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .classify import (
    classify_track,
    experience_level,
    is_contractual_listing,
    pay_info,
    work_mode,
    work_mode_label,
)
from .resumes import TRACK_LABELS


_QUERY_TOKEN_RE = re.compile(
    r'(?P<neg>-)?(?:(?P<field>title|company|loc|location|source|track|category|skill):)?'
    r'(?:"(?P<quoted>[^"]+)"|(?P<bare>\S+))',
    re.I,
)
_WORD_RE = re.compile(r"[a-z0-9][a-z0-9.+#-]*", re.I)

SEARCH_ALIASES: dict[str, tuple[str, ...]] = {
    "ai": ("ai", "artificial intelligence", "machine learning", "llm", "genai", "agentic"),
    "ml": ("ml", "machine learning", "deep learning", "ai/ml", "mlops"),
    "dl": ("dl", "deep learning", "neural"),
    "nlp": ("nlp", "natural language processing", "llm"),
    "cv": ("cv", "computer vision"),
    "llm": ("llm", "llms", "large language model", "foundation model", "genai"),
    "agent": ("agent", "agents", "agentic", "multi-agent", "multi agent", "autonomous"),
    "agents": ("agent", "agents", "agentic", "multi-agent", "multi agent"),
    "agentic": ("agentic", "agent", "agents", "multi-agent", "harness"),
    "mcp": ("mcp", "model context protocol"),
    "rag": ("rag", "retrieval-augmented", "retrieval augmented", "vector search", "bm25"),
    "eval": ("eval", "evals", "evaluation", "evaluations", "benchmark", "benchmarks", "grader", "llm-as-a-judge"),
    "evals": ("eval", "evals", "evaluation", "evaluations", "benchmark", "benchmarks", "llm-as-a-judge"),
    "evaluation": ("evaluation", "evaluations", "eval", "evals", "benchmark", "grading"),
    "rl": ("rl", "rlvr", "rlhf", "reinforcement learning", "post-training", "reward modeling", "policy gradient"),
    "rlvr": ("rlvr", "verifiable rewards", "reinforcement learning", "post-training", "rlhf", "verifier"),
    "rlhf": ("rlhf", "rlvr", "post-training", "reinforcement learning", "alignment", "reward model"),
    "post-training": ("post-training", "post training", "rlhf", "rlvr", "fine-tuning", "alignment"),
    "safety": ("ai safety", "frontier safety", "alignment", "red team", "red teaming"),
    "cyber": ("cyber", "cybersecurity", "cyber security", "infosec", "appsec", "devsecops", "security"),
    "sec": ("sec", "security", "cybersecurity", "infosec", "appsec", "devsecops"),
    "appsec": ("appsec", "application security", "product security", "owasp", "burp"),
    "grc": ("grc", "compliance", "nist", "iso 27001", "soc 2", "pci dss", "oscal", "opa", "rego", "governance"),
    "pentest": ("pentest", "pentesting", "penetration test", "penetration testing", "offensive security", "red team"),
    "soc": ("soc", "siem", "threat detection", "incident response", "detection engineer", "blue team"),
    "hsm": ("hsm", "hardware security", "tee", "op-tee", "cryptography", "key management"),
    "js": ("js", "javascript", "node.js", "nodejs", "react", "next.js"),
    "ts": ("ts", "typescript"),
    "py": ("py", "python", "django", "fastapi", "flask", "pytest"),
    "go": ("go", "golang"),
    "golang": ("golang", "go"),
    "rust": ("rust", "cargo", "tokio"),
    "c++": ("c++", "cpp"),
    "cpp": ("cpp", "c++"),
    "postgres": ("postgres", "postgresql"),
    "postgresql": ("postgresql", "postgres"),
    "fe": ("fe", "frontend", "front-end", "react", "vue", "angular"),
    "be": ("be", "backend", "back-end", "api"),
    "fs": ("fs", "fullstack", "full-stack", "full stack"),
    "fullstack": ("fullstack", "full-stack", "full stack"),
    "frontend": ("frontend", "front-end", "front end"),
    "backend": ("backend", "back-end", "back end"),
    "swe": ("swe", "software engineer", "software engineering", "software developer"),
    "sde": ("sde", "software engineer", "software developer"),
    "k8s": ("k8s", "kubernetes"),
    "node": ("node", "node.js", "nodejs"),
    "react": ("react", "reactjs", "react.js", "next.js"),
    "freelance": ("freelance", "freelancer", "contract", "contractor", "gig", "fixed price"),
    "contract": ("contract", "contractor", "contractual", "freelance", "freelancer", "part-time"),
    "intern": ("intern", "internship", "apprentice", "apprenticeship", "co-op"),
    "wfh": ("wfh", "remote", "work from home", "distributed"),
    "remote": ("remote", "worldwide", "distributed", "wfh", "work from home", "home based"),
    "bengaluru": ("bengaluru", "bangalore"),
    "bangalore": ("bangalore", "bengaluru"),
    "gurugram": ("gurugram", "gurgaon"),
    "gurgaon": ("gurgaon", "gurugram"),
    "delhi": ("delhi", "new delhi", "ncr", "gurugram", "noida"),
}

_FIELD_NORMALIZE = {
    "title": "title",
    "company": "company",
    "loc": "location",
    "location": "location",
    "source": "source",
    "track": "track",
    "category": "track",
    "skill": "skill",
}


@dataclass(frozen=True)
class QueryTerm:
    text: str
    field: str | None = None
    quoted: bool = False


@dataclass(frozen=True)
class ParsedQuery:
    groups: tuple[tuple[QueryTerm, ...], ...]
    excluded: tuple[QueryTerm, ...]

    @property
    def is_empty(self) -> bool:
        return not self.groups and not self.excluded


def parse_search_query(search: str) -> ParsedQuery:
    """Parse search text into OR-groups of required terms plus excluded terms with optional fields."""
    groups: list[list[QueryTerm]] = []
    current: list[QueryTerm] = []
    excluded: list[QueryTerm] = []

    for match in _QUERY_TOKEN_RE.finditer(search or ""):
        neg = bool(match.group("neg"))
        raw_field = (match.group("field") or "").lower()
        field = _FIELD_NORMALIZE.get(raw_field) if raw_field else None
        quoted = match.group("quoted")
        bare = match.group("bare")

        if quoted is not None:
            term = quoted.casefold().strip()
            if not term:
                continue
            item = QueryTerm(term, field=field, quoted=True)
            (excluded if neg else current).append(item)
            continue

        assert bare is not None
        if not neg and not field and bare == "OR" and current:
            groups.append(current)
            current = []
            continue

        term = bare.casefold().strip()
        if not term:
            continue
        item = QueryTerm(term, field=field, quoted=False)
        (excluded if neg else current).append(item)

    if current:
        groups.append(current)
    return ParsedQuery(
        groups=tuple(tuple(g) for g in groups),
        excluded=tuple(excluded),
    )


def _token_boundary_re(token: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z0-9+#]){re.escape(token)}(?![a-z0-9+#])")


_BOUNDARY_CACHE: dict[str, re.Pattern[str]] = {}


def _boundary_pattern(token: str) -> re.Pattern[str]:
    pat = _BOUNDARY_CACHE.get(token)
    if pat is None:
        pat = _token_boundary_re(token)
        _BOUNDARY_CACHE[token] = pat
    return pat


def _edit_distance_le_one(a: str, b: str) -> bool:
    """Return True if Damerau-Levenshtein distance between a and b is <= 1."""
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if a == b:
        return True
    if la == lb:
        diffs = [i for i in range(la) if a[i] != b[i]]
        if len(diffs) == 1:
            return True
        if len(diffs) == 2 and diffs[1] == diffs[0] + 1:
            i, j = diffs
            return a[i] == b[j] and a[j] == b[i]
        return False
    short, long = (a, b) if la < lb else (b, a)
    i = j = 0
    skipped = False
    while i < len(short) and j < len(long):
        if short[i] == long[j]:
            i += 1
            j += 1
        elif skipped:
            return False
        else:
            skipped = True
            j += 1
    return True


def _light_stem(token: str) -> str:
    if len(token) <= 4:
        return token
    for suffix in ("tions", "ation", "ments", "ings", "ing", "ies", "ied", "ers", "ed", "es", "s"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 4:
            if suffix in ("ies", "ied"):
                return token[:-3] + "y"
            return token[: -len(suffix)]
    return token


_PAY_OR_EXP_QUERY_RE = re.compile(
    r"\b(?:paid|unpaid|stipend|salary|lpa|hourly|fixed|entry|junior|mid|senior|staff|principal|phd|doctoral)\b|[\$₹€£]",
    re.I,
)


def _needs_pay_exp(parsed: ParsedQuery) -> bool:
    for group in parsed.groups:
        for term in group:
            if _PAY_OR_EXP_QUERY_RE.search(term.text):
                return True
    for term in parsed.excluded:
        if _PAY_OR_EXP_QUERY_RE.search(term.text):
            return True
    return False


def _build_fields(
    job: dict,
    matched_skills: list[str] | None = None,
    *,
    include_pay_exp: bool = False,
) -> dict[str, str]:
    track = classify_track(job)
    sources = " ".join(str(src) for src in job.get("sources", ()) if src)
    mode = work_mode(job)
    mode_lbl = work_mode_label(job)
    contract_hint = "contract contractual freelance" if is_contractual_listing(job) else ""
    skills_str = " ".join(matched_skills or ())

    extra_skill_parts = [
        skills_str,
        str(job.get("employment") or ""),
        contract_hint,
        str(job.get("pay") or ""),
        str(job.get("salary") or ""),
        str(job.get("project_budget") or ""),
    ]
    if include_pay_exp:
        pay = pay_info(job)
        exp = experience_level(job)
        extra_skill_parts.extend((
            exp if exp != "unspecified" else "",
            pay["label"],
            pay["status"] if pay["status"] != "unspecified" else "",
        ))

    title = str(job.get("title") or "").casefold()
    company = str(job.get("company") or "").casefold()
    location = " ".join(
        filter(None, (str(job.get("location") or ""), str(job.get("eligibility") or ""), mode, mode_lbl))
    ).casefold()
    source = sources.casefold()
    track_str = " ".join(
        filter(None, (track, TRACK_LABELS.get(track, ""), str(job.get("category") or "")))
    ).casefold()
    skill_str = " ".join(filter(None, extra_skill_parts)).casefold()
    description = str(job.get("description") or "").casefold()

    return {
        "title": title,
        "company": company,
        "location": location,
        "source": source,
        "track": track_str,
        "skill": skill_str,
        "description": description,
    }


def _match_variant_in_text(variant: str, text: str, *, strict_boundary: bool) -> int:
    """Return match strength in text: 2 for exact word/phrase boundary, 1 for prefix/substring, 0 for none."""
    if not text or not variant or variant not in text:
        return 0
    if strict_boundary or len(variant) <= 3:
        return 2 if _boundary_pattern(variant).search(text) else 0
    if " " in variant or "-" in variant or ":" in variant:
        return 2
    if _boundary_pattern(variant).search(text):
        return 2
    return 1


def _score_term_against_fields(
    term: QueryTerm,
    fields: dict[str, str],
    vocab: set[str],
    *,
    allow_fuzzy: bool = True,
) -> float:
    """Return relevance score (>0 if matched, 0.0 if not matched) for one query term."""
    field_weights: tuple[tuple[str, float], ...]
    if term.field == "title":
        field_weights = (("title", 10.0),)
    elif term.field == "company":
        field_weights = (("company", 8.0),)
    elif term.field == "location":
        field_weights = (("location", 8.0),)
    elif term.field == "source":
        field_weights = (("source", 8.0),)
    elif term.field == "track":
        field_weights = (("track", 8.0),)
    elif term.field == "skill":
        field_weights = (("title", 6.0), ("skill", 6.0), ("description", 2.5))
    else:
        field_weights = (
            ("title", 10.0),
            ("track", 5.5),
            ("skill", 5.0),
            ("company", 4.5),
            ("location", 3.5),
            ("source", 3.0),
            ("description", 1.5),
        )

    if term.quoted:
        score = 0.0
        for fname, weight in field_weights:
            text = fields[fname]
            if not text:
                continue
            hit = _match_variant_in_text(term.text, text, strict_boundary=(len(term.text) <= 3))
            if hit:
                score += weight * (1.2 if hit == 2 else 0.85)
        return score

    variants = SEARCH_ALIASES.get(term.text, (term.text,))
    best_score = 0.0
    for idx, variant in enumerate(variants):
        # Primary term gets full weight; expanded aliases get slightly discounted so exact hits rank first.
        alias_factor = 1.0 if idx == 0 else 0.78
        strict = len(variant) <= 3
        variant_score = 0.0
        for fname, weight in field_weights:
            text = fields[fname]
            if not text:
                continue
            hit = _match_variant_in_text(variant, text, strict_boundary=strict)
            if hit:
                field_mult = 1.0 if hit == 2 else 0.7
                if fname == "description":
                    # Bonus for early occurrence and multiple mentions (capped).
                    pos = text.find(variant)
                    early_bonus = 1.25 if 0 <= pos < 240 else 1.0
                    variant_score += weight * field_mult * early_bonus
                else:
                    variant_score += weight * field_mult
        if variant_score > 0:
            best_score = max(best_score, variant_score * alias_factor)

    if best_score > 0:
        return best_score

    # Stemmed prefix check for non-short single tokens (e.g. "evaluating" -> "evaluat" matches "evaluation").
    stem = _light_stem(term.text)
    if stem != term.text and len(stem) >= 4:
        for fname, weight in field_weights:
            text = fields[fname]
            if text and stem in text:
                best_score += weight * 0.6
        if best_score > 0:
            return best_score

    # Controlled typo tolerance (edit distance 1) for single words >= 5 chars.
    if allow_fuzzy and term.field is None and len(term.text) >= 5 and term.text.isalpha():
        for word in vocab:
            if abs(len(word) - len(term.text)) <= 1 and word[0] == term.text[0] and _edit_distance_le_one(term.text, word):
                # Score fuzzy match modestly against title vs description.
                if word in fields["title"]:
                    return 4.5
                if word in fields["company"] or word in fields["track"] or word in fields["skill"]:
                    return 2.5
                return 1.0

    return 0.0


def evaluate_search(
    job: dict,
    parsed: ParsedQuery,
    *,
    matched_skills: list[str] | None = None,
) -> tuple[bool, float]:
    """Evaluate a listing against a parsed query, returning (matched, relevance_score)."""
    if parsed.is_empty:
        return True, 0.0

    fields = _build_fields(
        job,
        matched_skills=matched_skills,
        include_pay_exp=_needs_pay_exp(parsed),
    )
    vocab: set[str] = set()
    need_vocab = any(
        not t.quoted and t.field is None and len(t.text) >= 5 and t.text.isalpha()
        for group in parsed.groups
        for t in group
    )
    if need_vocab:
        for text in fields.values():
            if text:
                vocab.update(w for w in _WORD_RE.findall(text) if len(w) >= 4)

    for neg_term in parsed.excluded:
        if _score_term_against_fields(neg_term, fields, vocab, allow_fuzzy=False) > 0:
            return False, 0.0

    if not parsed.groups:
        return True, 1.0

    best_group_score = 0.0
    for group in parsed.groups:
        group_score = 0.0
        all_matched = True
        for term in group:
            term_score = _score_term_against_fields(term, fields, vocab, allow_fuzzy=True)
            if term_score <= 0:
                all_matched = False
                break
            group_score += term_score
        if all_matched:
            # Normalize slightly so multi-term queries rank listings hitting all terms strongly.
            best_group_score = max(best_group_score, group_score)

    return (best_group_score > 0), round(best_group_score, 4)
