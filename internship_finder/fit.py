"""Compare explicit job criteria against resume text using local rules."""

import re
from unicodedata import normalize


_SECTION = re.compile(
    r"^(?P<required>required(?: skills| qualifications)?|requirements|"
    r"minimum qualifications|must have)|"
    r"^(?P<preferred>preferred(?: skills| qualifications)?|"
    r"desired qualifications|nice to have|bonus(?: skills)?)"
)
_LIST_ITEM = re.compile(r"^(?:[-*•]\s+|\d+[.)]\s+)")
_SKILL = re.compile(r"\.?\w[\w.+#-]*(?:\s+\.?\w[\w.+#-]*){0,3}")
_AMBIGUOUS_LIST = re.compile(r"\b(?:or|either)\b|[/()]")
_QUALIFIER = re.compile(
    r"\b(?:and|or|either|equivalent|similar|some|any|optional|years?|"
    r"must|should|have|has|is|are|without|no|not|familiar(?:ity)?|"
    r"knowledge|experience|proficien\w*|ability|degree|certification|"
    r"eligible|eligibility|currently|enrolled|required|preferred|"
    r"a plus|nice to have|basic|advanced|strong|at least|if)\b"
)
_UNCERTAIN_RESUME = re.compile(
    r"\b(?:no|not|never|without|learning|beginner|beginning|"
    r"limited|planned|planning|interested|interest|exposure|"
    r"aspiring|exploring|in progress|to learn)\b"
)
_NON_QUALIFICATION = re.compile(
    r"^(?:about(?: us| the role)?|responsibilities|benefits|"
    r"compensation|location|how to apply)\s*(?::|$)"
)


def _normalized(text: str) -> str:
    return normalize("NFKC", text).casefold()


def _criteria(description: str):
    section = None
    ignored_section = False
    for raw_line in _normalized(description).splitlines():
        line = _LIST_ITEM.sub("", raw_line.strip()).strip()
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
        if section is None or _AMBIGUOUS_LIST.search(line):
            yield None, line
            continue

        for item in re.split(r"[,;]", line):
            item = item.strip()
            if item:
                if _SKILL.fullmatch(item) and not _QUALIFIER.search(item):
                    yield section, item
                else:
                    yield None, item


def assess(resume: str, description: str) -> dict[str, list[str] | float | None]:
    """Return normalized criteria and the matched share of assessed criteria.

    Each assessed criterion counts equally. Unknown criteria are excluded,
    and the score is None when no criteria can be assessed.
    """
    required_matches: list[str] = []
    required_gaps: list[str] = []
    preferred_matches: list[str] = []
    preferred_gaps: list[str] = []
    unknowns: list[str] = []
    buckets = {
        "required": (required_matches, required_gaps),
        "preferred": (preferred_matches, preferred_gaps),
    }
    resume_clauses = re.split(r"\n+|;|(?<=[.!?])\s+", _normalized(resume))
    criteria = dict.fromkeys(_criteria(description))
    required = {item for section, item in criteria if section == "required"}

    for section, item in criteria:
        if section == "preferred" and item in required:
            continue
        if section is None or not resume.strip():
            unknowns.append(item)
            continue

        pattern = re.compile(
            r"(?<![\w.+#-])" + re.escape(item) + r"(?![\w+#-]|\.\w)"
        )
        mentions = [clause for clause in resume_clauses if pattern.search(clause)]
        matches, gaps = buckets[section]
        if any(not _UNCERTAIN_RESUME.search(clause) for clause in mentions):
            matches.append(item)
        elif mentions:
            unknowns.append(item)
        else:
            gaps.append(item)

    matched = len(required_matches) + len(preferred_matches)
    assessed = matched + len(required_gaps) + len(preferred_gaps)
    return {
        "required_matches": required_matches,
        "required_gaps": required_gaps,
        "preferred_matches": preferred_matches,
        "preferred_gaps": preferred_gaps,
        "unknowns": list(dict.fromkeys(unknowns)),
        "score": matched / assessed if assessed else None,
    }
