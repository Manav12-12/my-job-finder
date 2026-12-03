"""Compare explicit job criteria against resume text using local rules."""

import re
from dataclasses import dataclass
from decimal import Decimal
from unicodedata import normalize


_SECTION = re.compile(
    r"^(?P<required>required(?: skills| qualifications)?|requirements|"
    r"minimum(?: requirements| qualifications)|must have)|"
    r"^(?P<preferred>preferred(?: skills| qualifications)?|"
    r"desired (?:skills|qualifications)|nice to have|bonus(?: skills)?)"
)
_INLINE_PRIORITY = re.compile(
    r"^(?P<item>.+?)\s+(?:(?:is|are)\s+)?"
    r"(?P<priority>required|preferred|a plus|nice to have)$"
)
_REQUIRED_PREFIX = re.compile(r"^(?:must have|we require)\s+")
_LIST_ITEM = re.compile(r"^(?:[-*•]\s+|\d+[.)]\s+)")
_SKILL = re.compile(r"\.?\w[\w.+#-]*(?:\s+\.?\w[\w.+#-]*){0,3}")
_SKILL_PREFIX = re.compile(
    r"^(?:(?:proficiency|familiarity)\s+(?:in|with)|"
    r"(?:working )?knowledge of|experience (?:in|with|using))\s+"
)
_AMBIGUOUS_LIST = re.compile(r"\b(?:or|either|equivalent|similar)\b|[/()]")
_QUALIFIER = re.compile(
    r"\b(?:and|some|any|optional|years?|months?|must|should|have|has|is|are|"
    r"without|no|not|familiar(?:ity)?|knowledge|experience|proficien\w*|"
    r"ability|degree|certification|eligible|eligibility|currently|enrolled|"
    r"required|preferred|a plus|nice to have|basic|advanced|strong|at least|if)\b"
)
_UNCERTAIN_RESUME = re.compile(
    r"\b(?:no|not|never|without|lack(?:s|ing)?|learning|beginner|beginning|"
    r"limited|planned|planning|interested|interest|exposure|pursuing|"
    r"aspiring|exploring|in progress|to learn|expected|candidate|"
    r"incomplete|coursework toward)\b"
)
_NON_QUALIFICATION = re.compile(
    r"^(?:about(?: us| the role)?|responsibilities|benefits|"
    r"compensation|location|how to apply)\s*(?::|$)"
)
_DURATION = re.compile(
    r"(?:(?:at least|minimum(?: of)?)\s+)?"
    r"(?P<count>\d+(?:\.\d+)?)(?P<plus>\+)?\s*(?:-\s*)?(?P<unit>years?|months?)"
    r"(?:['’])?(?:\s+of)?\s+"
    r"(?:(?P<before>.+?)\s+experience|experience(?:\s+(?:in|with|using)\s+(?P<after>.+))?)"
)
_DEGREE_NAMES = {
    "bachelor": r"bachelor(?:['’]s|s)?(?: of (?:science|arts|engineering))?|"
    r"b\.?s\.?|b\.?sc\.?|b\.?a\.?|b\.?eng\.?",
    "master": r"master(?:['’]s|s)?(?: of (?:science|arts|engineering))?|"
    r"m\.?s\.?|m\.?sc\.?|m\.?a\.?|m\.?eng\.?",
    "doctorate": r"doctorate|doctoral|ph\.?d\.?",
    "associate": r"associate(?:['’]s|s)?",
}
_DEGREE = re.compile(
    r"(?:(?:earned|completed|hold|holds)\s+(?:an?\s+)?)?"
    r"(?P<level>" + "|".join(
        f"(?P<{level}>{names})" for level, names in _DEGREE_NAMES.items()
    ) + r")(?:\s+degree)?(?:\s+in\s+(?P<field>.+))?"
)
_ALIASES = {
    "amazon web services": "aws",
    "google cloud platform": "gcp",
    "js": "javascript",
    "ts": "typescript",
    "nodejs": "node.js",
    "node js": "node.js",
    "reactjs": "react",
    "react.js": "react",
    "postgres": "postgresql",
    "k8s": "kubernetes",
    "c sharp": "c#",
    "c plus plus": "c++",
    "structured query language": "sql",
    "cs": "computer science",
}


@dataclass(frozen=True)
class Criterion:
    kind: str
    subject: str
    minimum: Decimal | None = None
    field: str | None = None


def _normalized(text: str) -> str:
    return " ".join(normalize("NFKC", text).casefold().split())


def _criteria(description: str):
    section = None
    ignored_section = False
    for raw_line in description.splitlines():
        line = _LIST_ITEM.sub("", _normalized(raw_line))
        if not line:
            continue

        heading = _SECTION.match(line)
        if heading and line[heading.end():].strip()[:1] in ("", ":"):
            section = heading.lastgroup
            ignored_section = False
            line = line[heading.end():].strip().removeprefix(":").strip()
        elif _NON_QUALIFICATION.match(line):
            ignored_section = True
            continue
        elif line.endswith(":"):
            section = None
            ignored_section = False
            yield None, line[:-1].strip()
            continue

        if not line or ignored_section:
            continue

        line = line.rstrip(".")
        if _AMBIGUOUS_LIST.search(line):
            yield section, line
            continue
        for item in re.split(r"[,;]", line):
            item = item.strip()
            if not item:
                continue
            inline = _INLINE_PRIORITY.fullmatch(item)
            if inline:
                priority = "required" if inline["priority"] == "required" else "preferred"
                yield priority, inline["item"]
            elif _REQUIRED_PREFIX.match(item):
                yield "required", _REQUIRED_PREFIX.sub("", item)
            else:
                yield section, item


def _parse(item: str) -> Criterion | None:
    if _AMBIGUOUS_LIST.search(item):
        return None
    duration = _DURATION.fullmatch(item)
    if duration:
        subject = duration["before"] or duration["after"] or ""
        if subject and (not _SKILL.fullmatch(subject) or _QUALIFIER.search(subject)):
            return None
        months = Decimal(duration["count"])
        if duration["unit"].startswith("year"):
            months *= 12
        return Criterion("experience", _ALIASES.get(subject, subject), months)

    degree = _DEGREE.fullmatch(item)
    if degree:
        level = next(level for level in _DEGREE_NAMES if degree[level])
        field = degree["field"]
        if field and (not _SKILL.fullmatch(field) or _QUALIFIER.search(field)):
            return None
        return Criterion("degree", level, field=_ALIASES.get(field, field))

    skill = _SKILL_PREFIX.sub("", item)
    if _SKILL.fullmatch(skill) and not _QUALIFIER.search(skill):
        return Criterion("skill", _ALIASES.get(skill, skill))
    return None


def _subject_pattern(subject: str) -> re.Pattern:
    names = [subject, *(alias for alias, name in _ALIASES.items() if name == subject)]
    if subject == "sql":
        names.extend(("postgresql", "postgres"))
    terms = "|".join(map(re.escape, names))
    return re.compile(r"(?<![\w.+#-])(?:" + terms + r")(?![\w+#-]|\.\w)")


def _resume_clauses(resume: str):
    # Keep periods within credentials and technology names, such as B.S. and Node.js.
    chunks = re.split(r"\n+|;|(?<=[!?])\s+|(?<!\b\w\.)(?<=\.)\s+", resume)
    for chunk in chunks:
        original = chunk.strip()
        if original:
            normalized = _LIST_ITEM.sub("", _normalized(original)).rstrip(".")
            yield original, normalized, bool(_UNCERTAIN_RESUME.search(normalized))


def _assess_criterion(criterion, clauses):
    if criterion.kind == "skill":
        pattern = _subject_pattern(criterion.subject)
        mentions = [(original, uncertain) for original, line, uncertain in clauses
                    if pattern.search(line)]
        evidence = [original for original, uncertain in mentions if not uncertain]
        if evidence:
            return True, evidence, None
        if mentions:
            return None, [], "Resume mentions the skill with qualifying or negative wording."
        return False, [], None

    positive = []
    lower = []
    uncertain_duration = False
    subject_pattern = _subject_pattern(criterion.subject) if criterion.subject else None
    for original, line, uncertain in clauses:
        if uncertain:
            # Do not use negated or unfinished claims as positive or gap evidence.
            if criterion.kind == "experience" and (
                subject_pattern is None or subject_pattern.search(line)
            ):
                uncertain_duration = True
            continue
        claim = _parse(line)
        if claim is None or claim.kind != criterion.kind:
            continue
        if criterion.kind == "degree":
            if claim.subject == criterion.subject and (
                criterion.field is None or claim.field == criterion.field
            ):
                positive.append(original)
        elif claim.subject == criterion.subject:
            if claim.minimum >= criterion.minimum:
                positive.append(original)
            elif _DURATION.fullmatch(line)["plus"] or line.startswith(("at least ", "minimum ")):
                uncertain_duration = True
            else:
                lower.append(original)

    if positive:
        return True, positive, None
    if lower and not uncertain_duration:
        return False, lower, None
    if criterion.kind == "degree":
        return None, [], "Resume does not establish a completed degree at the stated level and field."
    return None, [], "Resume does not establish a duration for the stated experience."


def assess(resume: str, description: str) -> dict:
    """Return normalized criteria, source excerpts, and reasons for uncertainty.

    Each distinct assessed criterion counts equally. Uncertain criteria are
    excluded from the denominator. Missing skills have no source excerpt.
    """
    buckets = {"required": ([], []), "preferred": ([], [])}
    evidence = {}
    uncertainty = {}
    clauses = list(_resume_clauses(resume))
    criteria = [
        (section, item, _parse(item) if section else None)
        for section, item in dict.fromkeys(_criteria(description))
    ]
    required = {criterion for section, _, criterion in criteria if section == "required"}
    seen = set()

    for section, item, criterion in criteria:
        if criterion is None:
            uncertainty[item] = "Role wording does not specify a supported, unambiguous criterion."
            continue
        if section == "preferred" and criterion in required:
            continue
        if (section, criterion) in seen:
            continue
        seen.add((section, criterion))

        if not clauses:
            uncertainty[item] = "Resume text is empty."
            continue
        matched, excerpts, reason = _assess_criterion(criterion, clauses)
        if reason:
            uncertainty[item] = reason
            continue
        matches, gaps = buckets[section]
        (matches if matched else gaps).append(item)
        if excerpts:
            evidence[item] = list(dict.fromkeys(excerpts))

    required_matches, required_gaps = buckets["required"]
    preferred_matches, preferred_gaps = buckets["preferred"]
    matched = len(required_matches) + len(preferred_matches)
    assessed = matched + len(required_gaps) + len(preferred_gaps)
    return {
        "required_matches": required_matches,
        "required_gaps": required_gaps,
        "preferred_matches": preferred_matches,
        "preferred_gaps": preferred_gaps,
        "unknowns": list(uncertainty),
        "score": matched / assessed if assessed else None,
        "evidence": evidence,
        "uncertainty": uncertainty,
    }
