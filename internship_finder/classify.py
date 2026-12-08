"""Experience-level classification, pay extraction, and catalog sorting."""

import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timezone


EXPERIENCE_FILTER_OPTIONS = (
    "entry-level",
    "non-entry",
    "mid-level",
    "senior",
    "phd",
    "unspecified",
)

PAY_FILTER_OPTIONS = (
    "paid",
    "unpaid",
    "unspecified",
)

SPECIALIZED_CATEGORIES = (
    "machine-learning",
    "cybersecurity",
)
_SPECIALIZED_CATEGORY_SET = frozenset(SPECIALIZED_CATEGORIES)

DEFAULT_SORT = "random"

SORT_OPTIONS = {
    "random": "Random order",
    "newest": "Latest first",
    "oldest": "Oldest first",
    "source": "Source (A-Z)",
    "source-desc": "Source (Z-A)",
    "pay-desc": "Pay (highest first)",
    "experience": "Experience (entry level first)",
    "experience-desc": "Experience (senior first)",
}

_RANDOM_KEY_RE = re.compile(r"^\d{6}:[0-9a-f]{16}$")
_LOC_INDIA_RE = re.compile(
    r"\b(?:india|bengaluru|bangalore|hyderabad|pune|mumbai|delhi|gurugram|gurgaon|chennai|noida|kolkata)\b",
    re.I,
)
_LOC_REMOTE_RE = re.compile(r"\b(?:remote|world[\s-]?wide|anywhere|global|distributed|wfh)\b", re.I)


def compact_location(location, *, eligibility="", max_items=3):
    """Collapse huge multi-country location walls of text into a concise display label."""
    text = location.strip() if isinstance(location, str) else ""
    if not text:
        return ""
    raw_parts = [part.strip() for part in text.split(";") if part.strip()]
    if len(raw_parts) == 1 and len(text) > 140 and text.count(",") >= 6:
        raw_parts = [part.strip() for part in text.split(",") if part.strip()]

    parts = []
    seen = set()
    for part in raw_parts:
        key = part.casefold()
        if key not in seen:
            seen.add(key)
            parts.append(part)

    joined = "; ".join(parts)
    if len(parts) <= max_items and len(joined) <= 120:
        return joined

    has_india = any(_LOC_INDIA_RE.search(part) for part in parts)
    has_remote = eligibility == "worldwide" or any(_LOC_REMOTE_RE.search(part) for part in parts)
    if len(parts) >= 12:
        if has_remote:
            return "Worldwide remote (incl. India)" if has_india else "Worldwide remote"
        if has_india:
            return f"India (+{len(parts) - 1} other regions)"
        return f"{parts[0][:45]} (+{len(parts) - 1} more)"

    def _priority(part):
        if _LOC_INDIA_RE.search(part):
            return 0
        if _LOC_REMOTE_RE.search(part):
            return 1
        return 2

    ordered = sorted(parts, key=_priority)
    shown = [item if len(item) <= 50 else item[:47].rstrip() + "..." for item in ordered[:max_items]]
    extra = len(parts) - len(shown)
    summary = "; ".join(shown)
    return f"{summary} (+{extra} more)" if extra > 0 else summary


_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]+")
_SEEKER_ROLE_ADJ = (
    r"(?:full[\s-]*time|part[\s-]*time|remote|hybrid|onsite|on[\s-]*site|paid|unpaid|"
    r"freelance|contract|summer|winter|fall|spring|entry[\s-]*level|junior|mid[\s-]*level|senior|"
    r"new[\s-]*grad|graduate|fresher|software|web|full[\s-]*stack|front[\s-]*end|back[\s-]*end|backend|"
    r"frontend|mobile|ios|android|python|react|node|js|javascript|typescript|java|rust|go|php|"
    r"shopify|wordpress|ai|ml|ai/ml|genai|llm|artificial\s+intelligence|machine\s+learning|"
    r"deep\s+learning|data\s+science|data|cyber[\s-]*security|security|infosec|forward\s+deployed|"
    r"fde|engineering|engineer|developer|development|dev|coding|programming|tech|it|cs|cse|swe|sde)"
)
_SEEKER_NOUN = (
    r"(?:job|jobs|work|role|roles|position|positions|internship|internships|"
    r"apprenticeship|apprenticeships|opportunity|opportunities|clients?|gigs?|employment|projects?)"
)
_SEEKER_TITLE_NOUN = (
    r"(?:job|jobs|work|role|roles|position|positions|internship|internships|"
    r"apprenticeship|apprenticeships|opportunity|opportunities|clients?|gigs?|employment)"
)

_NON_LISTING_TITLE_RE = re.compile(
    rf"(?:"
    rf"\[\s*(?:for\s*hire|portfolio|offer|promo|seeking\s+work|looking\s+for\s+work|job\s*seeker)\s*\]|"
    rf"\bfor\s+hire\b|#forhire\b|#opentowork\b|#hireme\b|#jobseeker\b|#jobsearch\b|"
    rf"\bopen\s+to\s+(?:work|internships?|freelance|new\s+(?:roles?|opportunities)|part[\s-]*time|full[\s-]*time)\b|"
    rf"\bavailable\s+for\s+(?:hire|work|freelance|projects?|contracts?|gigs?|internships?)\b|"
    rf"\bhire\s+me\b|"
    rf"\b(?:is\s+)?anyone\s+(?:here\s+)?hiring\b|"
    rf"\b(?:looking|searching|hunting)\s+for\s+(?:a\s+|an\s+|my\s+(?:first\s+|next\s+)?)?(?:{_SEEKER_ROLE_ADJ}\s*(?:[/,&-]\s*|\bor\b\s+)?){{0,6}}{_SEEKER_NOUN}\b|"
    rf"\bseeking\s+(?:a\s+|an\s+|my\s+(?:first\s+|next\s+)?)?(?:{_SEEKER_ROLE_ADJ}\s*(?:[/,&-]\s*|\bor\b\s+)?){{0,6}}{_SEEKER_TITLE_NOUN}\b|"
    rf"\b(?:need|needs|needing)\s+(?:a\s+|an\s+)?(?:{_SEEKER_ROLE_ADJ}\s*){{0,3}}(?:job|work|internship|referral)\b|"
    rf"\b(?:student|new\s+grad|graduate|fresher)\s+(?:looking|seeking|searching)\b|"
    rf"\b(?:i\s+(?:build|finish|create|design|develop|make|offer|turn)|i(?:'m|’m|\s+am)\s+a\s+freelance)\b|"
    rf"\b(?:my|check\s+out\s+my|here(?:'s|’s|\s+is)\s+my|roast\s+my|review\s+my|critique\s+my|feedback\s+on\s+my)\s+(?:portfolio|services|resume|cv)\b|"
    rf"\b(?:portfolio|resume)\s+(?:review|critique|feedback)\b|"
    rf"\boffering\s+(?:free\s+)?(?:[\w/+#-]+\s+){{0,4}}(?:help|services?|mentoring)\b|"
    rf"\b(?:learn\s+and\s+build|practice\s+and\s+build|projects?\s+together)\b|"
    rf"\bposition\s+(?:has\s+been\s+)?filled\b|\bclosed\b|"
    rf"^\s*who(?:'s|’s|\s+is)\s+hiring\b|"
    rf"^\s*who\s+wants\s+to\s+be\s+hired\b|"
    rf"\bi\s+made\s+a\s+list\s+of\b|"
    rf"\bjobs?\s+hiring\s+this\s+week\b|"
    rf"\b\d{{2,4}}\s+remote\s+(?:jobs?|roles?)\b|"
    rf"\bmake\s+extra\s+money\b"
    rf")",
    re.I,
)
_BARE_HIRING_TITLE_RE = re.compile(r"^\s*(?:\[\s*hiring\s*\]|hiring\s*[:!-]?)\s*$", re.I)

_NON_LISTING_BODY_RE = re.compile(
    rf"(?:"
    rf"\[\s*(?:for\s*hire|portfolio)\s*\]|#forhire\b|#opentowork\b|#hireme\b|#jobseeker\b|"
    rf"\bopen\s+to\s+work\b|\bhire\s+me\b|"
    rf"\b(?:is\s+)?anyone\s+(?:here\s+)?hiring\b|"
    rf"\b(?:can|could|would)\s+(?:anyone|someone)\s+(?:hire|refer|recommend)\s+me\b|"
    rf"\b(?:i(?:'m|’m|\s+am)|i\s+have\s+been)\s+(?:actively\s+|currently\s+)?(?:looking\s+for|searching\s+for|hunting\s+for|seeking)\s+(?:a\s+|an\s+|my\s+(?:first\s+|next\s+)?)?(?:{_SEEKER_ROLE_ADJ}\s*(?:[/,&-]\s*|\bor\b\s+)?){{0,6}}{_SEEKER_NOUN}\b|"
    rf"(?:^|\n)\s*(?:looking\s+for|seeking)\s+(?:a\s+|an\s+|my\s+)?(?:{_SEEKER_ROLE_ADJ}\s*(?:[/,&-]\s*|\bor\b\s+)?){{0,6}}{_SEEKER_TITLE_NOUN}\b|"
    rf"\b(?:i(?:'m|’m|\s+am)|currently)\s+(?:open\s+to|available\s+for)\s+(?:taking\s+on\s+)?(?:work|hire|freelance(?:\s+[\w-]+){{0,3}}|new\s+(?:roles?|clients?|projects?|opportunities)|internships?|part[\s-]*time|full[\s-]*time|contract|gigs?|projects?)\b|"
    rf"(?:^|\n)\s*open\s+to\s+(?:internships?|work|hire|freelance|part[\s-]*time|full[\s-]*time|contract|roles?|opportunities)\b|"
    rf"\b(?:looking\s+to|trying\s+to|hoping\s+to)\s+(?:land|get|find|secure)\s+(?:my\s+(?:first|next)|a|an)\s+(?:job|role|internship|position|client|gig)\b|"
    rf"\bi(?:'m|’m|\s+am)\s+(?:a\s+|an\s+)?(?:\d(?:st|nd|rd|th)[\s-]*year|final[\s-]*year|undergrad(?:uate)?|cs|cse|computer\s+science|b\.?tech|college|university|international)\s+student\b|"
    rf"\bi(?:'m|’m|\s+am)\s+(?:teaching\s+my\s*self|self[\s-]*taught)\b|"
    rf"\b(?:attaching|attached|sharing|here(?:'s|’s|\s+is)|check\s+out|view|visit|see|browse)\s+my\s+(?:resume|cv|portfolio|github|services|rates?|pricing)\b|"
    rf"(?:^|\n)\s*(?:my\s+)?(?:portfolio|resume|cv|portfolio\s+link|website\s*/\s*portfolio)\s*:\s*\[?https?://|"
    rf"\b(?:opening\s+up\s+slots|taking\s+on\s+(?:new\s+)?(?:clients?|projects?|freelance)|accepting\s+(?:new\s+)?(?:clients?|projects?|commissions?))\b|"
    rf"\bi\s+(?:turn\s+[\w\s]{{1,20}}\s+into|build|create|design|develop|offer|provide|deliver|craft)\s+(?:custom\s+|responsive\s+|modern\s+|clean\s+|fast\s+|scalable\s+|production[\s-]*ready\s+|full[\s-]*stack\s+|web\s+|mobile\s+|ai\s+){{0,3}}(?:websites?|web\s*apps?|apps?|landing\s+pages?|shopify\s+stores?|wordpress\s+sites?|webflow\s+sites?|bots?|scrapers?|apis?|backends?|frontends?|dashboards?|freelance\s+services?)\b|"
    rf"\bdm\s+me\s+(?:your\s+project|if\s+you\s+need|for\s+(?:a\s+)?(?:quote|rates?|pricing|my\s+portfolio|my\s+resume))\b|"
    rf"\boffering\s+(?:free\s+)?(?:[\w/+#-]+\s+){{0,4}}(?:help|services?|mentoring)\b|"
    rf"\bmy\s+(?:hourly\s+|daily\s+)?(?:rate|rates|pricing)\s+(?:is|are|starts?\s+at)\b|"
    rf"\b(?:team\s+up|learn\s+and\s+build|practice\s+and\s+build)\b.{{0,50}}\btogether\b|"
    rf"\bbuild\s+(?:some\s+)?(?:cool\s+)?(?:side\s+|full[\s-]*stack\s+)?projects?\s+together\b|"
    rf"\b(?:paid\s+research\s+study|live\s+role\s+tracker|tracking\s+open\s+listings\s+across)\b|"
    rf"\bwelcome\s+to\s+the\s+(?:trial|first\s+official)\s+post\s+of\s+[\"']?who['’]s\s+hiring"
    rf")",
    re.I,
)


def is_specialized_category(job) -> bool:
    """Return whether a listing belongs to the AI/ML or cybersecurity tracks."""
    if not isinstance(job, dict):
        return False
    return _text(job.get("category")).lower() in _SPECIALIZED_CATEGORY_SET


def is_non_listing_text(title, description="", flair="") -> bool:
    """Return whether title/flair/description indicate a job seeker, self-promo/portfolio ad, or non-listing thread."""
    clean_title = _ZERO_WIDTH_RE.sub("", _text(title))
    clean_flair = _ZERO_WIDTH_RE.sub("", _text(flair))
    clean_desc = _ZERO_WIDTH_RE.sub("", _text(description))
    if clean_flair and _NON_LISTING_TITLE_RE.search(clean_flair):
        return True
    if clean_title and (_NON_LISTING_TITLE_RE.search(clean_title) or _BARE_HIRING_TITLE_RE.search(clean_title)):
        return True
    if clean_desc and _NON_LISTING_BODY_RE.search(clean_desc):
        return True
    return False


def is_non_listing_post(job) -> bool:
    """Return whether a catalog listing record is a seeker, portfolio/service ad, or meta thread."""
    if not isinstance(job, dict):
        return False
    return is_non_listing_text(job.get("title", ""), job.get("description", ""))

_EXPLICIT_EXPERIENCE = {"entry-level", "mid-level", "senior", "phd"}
_INTERNSHIP_TYPES = {"internship", "apprenticeship"}
_EXPERIENCE_RANK = {"entry-level": 1, "mid-level": 2, "senior": 3}

_TITLE_PHD = re.compile(
    r"\b(?:ph\.?\s*d\.?s?|d\.?\s*phil\.?|doctoral|doctorate|post[\s-]?doc(?:toral|s)?)(?!\w)"
)
_UNDERGRAD_ALT = re.compile(
    r"\b(?:bachelor(?:['’]?s)?|undergrad(?:uate)?s?|bs|bsc|b\.s\.?(?:c\.?)?|b\.a\.?|b\.e\.?|b\.?tech\.?|"
    r"ba(?=\s*(?:[/,]|\bor\b|\bin\b|\bdegree\b)))(?!\w)"
)
_SENTENCE_BOUNDARY = re.compile(
    r"[\n;]|(?<!\b[a-z])(?<!\bph)(?<!\bsc)(?<!\btech)\.(?=\s|$)"
)
_PHD_DEGREE_TOKEN = r"(?:ph\.?\s*d\.?|d\.?\s*phil\.?|doctoral(?:\s+degree)?|doctorate(?:\s+degree)?)(?!\w)"
_GRAD_ALT_TOKEN = r"(?:ms|m\.s\.|msc|m\.sc\.|master(?:['’]?s)?)"
_DESC_PHD_PURSUING = re.compile(
    rf"\b(?:pursuing|enrolled\s+in|working\s+towards?|completing|studying\s+for)\s+"
    rf"(?:an?\s+)?(?:\S+\s+){{0,4}}{_PHD_DEGREE_TOKEN}"
)
_DESC_PHD_REQUIRED = re.compile(
    rf"\b{_PHD_DEGREE_TOKEN}(?:\s+(?:degree|level))?"
    rf"(?:\s*(?:or|/)\s*(?:{_GRAD_ALT_TOKEN}|doctoral|doctorate)(?:\s+degree)?)?"
    rf"(?:\s+in\s+[^.;\n]{{1,80}})?(?:\s+or\s+equivalent)?"
    rf"(?:\s+(?:is\s+)?|\s*[:\-–—(]\s*)(?:required|mandatory|essential|needed)\b"
)
_DESC_PHD_REQUIRES = re.compile(
    rf"\b(?:requires?|requiring|must\s+(?:have|hold|possess)|hold(?:ing)?|completed|earned|"
    rf"minimum\s+(?:qualifications?|requirements?)\s*:?)\s+"
    rf"(?:an?\s+)?(?:{_GRAD_ALT_TOKEN}\s*(?:or|/)\s*)?{_PHD_DEGREE_TOKEN}"
)
_DESC_PHD_ROLE = re.compile(
    r"\b(?:(?:ph\.?\s*d\.?|doctoral|doctorate)\s+(?:candidate|student|intern(?:ship)?|fellow(?:ship)?|researcher)s?|"
    r"post[\s-]?doc(?:toral)?\s+(?:role|position|fellow(?:ship)?|researcher|scientist|associate|scholar|opportunity)s?)\b"
)
_PHD_COLLAB_PREFIX = re.compile(
    r"\b(?:work(?:ing)?\s+(?:with|alongside)|collaborat\w+\s+with|mentor(?:ing)?|"
    r"supervis(?:e|ing)|manag(?:e|ing)|lead(?:ing)?|support(?:ing)?|report(?:ing)?\s+to)\s+"
    r"(?:a|an|our|the|other)?\s*$"
)
_PHD_PREFERRED_GUARD = re.compile(
    r"\b(?:preferred|a\s+plus|plus|optional|bonus|desired|nice\s+to\s+have)\b"
)
_PHD_PREFERRED_AFTER = re.compile(
    r"^\s*(?:is\s+|are\s+)?(?:strongly\s+|highly\s+)?(?:preferred|a\s+plus|plus|optional|bonus|desired|nice\s+to\s+have)\b"
)

_TITLE_INTERN = re.compile(r"\b(?:intern(?:ship|s)?|apprentice(?:ship|s)?)\b")
_TITLE_STRONG_ENTRY = re.compile(
    r"\b(?:entry[\s-]level|junior|jr|new[\s-]grad(?:uate)?s?|freshers?|early[\s-]career)\b"
)
_TITLE_SENIOR_CORE = re.compile(
    r"\b(?:senior|sr|staff|principal|lead|director|head\s+of|architect)\b"
)
_TITLE_MID = re.compile(r"\b(?:mid[\s-]?level|intermediate)\b")
_TITLE_MANAGER = re.compile(r"\bmanager\b")
_TITLE_EXPERT = re.compile(r"(?<!\bnon-)(?<!\bnon )\bexpert\b")
_TITLE_WEAK_ENTRY = re.compile(r"\b(?:associate|graduate)\b")

_REMOTE_ELIGIBILITIES = {"worldwide", "india"}
_NON_REMOTE_ELIGIBILITIES = {"bengaluru-hybrid", "india-onsite"}
_NON_REMOTE_LABEL_RE = re.compile(
    r"\b(?:hybrid|on[\s-]?site|in[\s-]?office|in[\s-]?person|non[\s-]?remote|not\s+remote)\b"
)
_NON_REMOTE_DESC_RE = re.compile(
    r"\b(?:hybrid\s+(?:role|position|work\s+model|work\s+arrangement|work\s+schedule|working\s+model|environment|schedule)|"
    r"on[\s-]?site\s+(?:role|position|only|work|required|job|internship)|"
    r"in[\s-]?office\s+(?:days|role|position|only|required|work|job|internship)|"
    r"in[\s-]?person\s+(?:role|position|only|required|internship)|"
    r"days?\s+(?:per\s+week\s+)?(?:in|at)\s+(?:the\s+|our\s+)?office|"
    r"(?:work|working|based)\s+(?:on[\s-]?site|in[\s-]?office)|"
    r"not\s+(?:a\s+|eligible\s+for\s+)?remote(?:\s+(?:role|position|job|internship|work))?|"
    r"no\s+remote\s+work)\b"
)
_REMOTE_LOCATION_RE = re.compile(
    r"\b(?:remote(?:ly)?|virtual|distributed|wfh|work\s+from\s+home|telecommut(?:e|ing))\b"
)
_REMOTE_TITLE_RE = re.compile(
    r"\b(?:remote(?:ly)?|wfh|work\s+from\s+home|telecommut(?:e|ing)|"
    r"virtual(?!\s+(?:reality|machines?|memory|private|assistant|network))|"
    r"distributed\s+(?:team|workforce|role|position))\b"
)
_REMOTE_DESC_RE = re.compile(
    r"\b(?:(?:fully\s+|100%\s+)?remote(?:[\s-]first)?\s+(?:role|position|job|internship|opportunity|team|work)|"
    r"work(?:ing)?\s+(?:fully\s+)?remotely|"
    r"work\s+from\s+home|wfh|telecommut(?:e|ing)|"
    r"virtual\s+(?:role|position|internship)|"
    r"distributed\s+(?:team|company|workforce))\b"
)

_YEARS_EXPR = re.compile(
    r"(?:"
    r"\b(?P<up_to>up\s+to|less\s+than|under)\s+(?P<up_high>\d{1,2})\s*(?:years?|yrs?)\b"
    r"|"
    r"\b(?P<r_low>\d{1,2})\s*(?:[-–—]|to)\s*(?P<r_high>\d{1,2})(?P<r_plus>\+)?\s*(?:years?|yrs?)\b"
    r"|"
    r"(?:(?P<s_prefix>\b(?:at\s+least|minimum(?:\s+of)?|min\.?|over|more\s+than)\s+))?"
    r"\b(?P<s_low>\d{1,2})(?P<s_plus>\+)?\s*(?:years?|yrs?)\b"
    r")"
)
_YEARS_NON_EXP_AFTER = re.compile(
    r"^\s*(?:ago|old|degree|bachelor|master|ph\.?d|diploma|program|course|"
    r"contract|warranty|lease|history|anniversary|of\s+(?:company\s+)?history|"
    r"in\s+business|serving|ahead|roadmap|plan|horizon|vesting|cliff|schedule|term)\b"
)
_YEARS_NON_EXP_BEFORE = re.compile(
    r"\b(?:founded|established|over\s+the\s+(?:past|last|next)|"
    r"for\s+the\s+(?:past|last|next)|past|last|next|every|within)\s+$"
)
_YEARS_EXP_AFTER = re.compile(
    r"\b(?:experience|exp|working|building|developing|designing|hands[\s-]on|"
    r"in\s+(?:software|engineering|development|data|ml|ai|python|backend|frontend|"
    r"full[\s-]?stack|devops|cloud|product|design|industry|production|a\s+similar|the\s+field))\b"
)
_YEARS_EXP_BEFORE = re.compile(
    r"\b(?:experience|exp|requires?|requiring|must\s+have|with|minimum(?:\s+of)?|"
    r"at\s+least|have|having|seeking|looking\s+for|qualifications?|requirements?)\b"
)

_DESC_ENTRY = re.compile(
    r"\b(?:entry[\s-]?level|junior[\s-]level|"
    r"junior\s+(?:role|position|engineer|developer|analyst|scientist|designer)|"
    r"new[\s-]grad(?:uate)?s?|recent\s+graduates?|early[\s-]career|freshers?|"
    r"no\s+(?:prior\s+)?experience\s+(?:required|needed|necessary)|"
    r"internship|apprenticeship)\b"
)
_PRIOR_PREFIX = re.compile(r"\b(?:prior|previous|past|former)\s+$")
_DESC_MID = re.compile(
    r"\b(?:mid[\s-]?level|"
    r"intermediate(?:\s+(?:level|role|position|engineer|developer|analyst|scientist))?|"
    r"mid[\s-]career)\b"
)
_DESC_SENIOR = re.compile(
    r"\b(?:(?:senior|sr\.?|staff|principal|lead)[\s-]level|"
    r"(?:senior|staff|principal)\s+(?:role|position|engineer|developer|scientist|analyst|architect|designer))\b"
)
_MENTORING_PREFIX = re.compile(
    r"\b(?:with|by|to|from|under|alongside|mentored\s+by|reporting\s+to|"
    r"report\s+to|collaborat\w+\s+with)\s+(?:a|an|our|the|other)?\s*$"
)

# Pay classification patterns
_CURRENCY_TO_USD = {
    "USD": 1.0,
    "INR": 1.0 / 85.0,
    "EUR": 1.08,
    "GBP": 1.27,
}
_CURRENCY_SYMBOL = {
    "USD": "$",
    "INR": "₹",
    "EUR": "€",
    "GBP": "£",
}
_PERIOD_MULTIPLIER = {
    "hourly": 2080,
    "daily": 260,
    "weekly": 52,
    "monthly": 12,
    "annual": 1,
}
_PERIOD_SUFFIX = {
    "hourly": "/hr",
    "daily": "/day",
    "weekly": "/wk",
    "monthly": "/mo",
    "annual": "/yr",
}

_NUMBER = r"\d+(?:,\d{2,3})*(?:\.\d+)?"
_NO_BIG_SCALE = r"(?!\s*(?:m\b|mn\b|mm\b|b\b|bn\b|million\b|billion\b|trillion\b|%))"
_PERIOD_PART = (
    r"(?:"
    r"/\s*(?P<p_slash>hr|hour|h|day|wk|week|mo|mth|month|yr|year|annum)\b"
    r"|\s+(?:per|an?)\s+(?P<p_per>hr|hour|day|wk|week|mo|mth|month|yr|year|annum)\b"
    r"|\s+(?P<p_word>hourly|daily|weekly|monthly|annually|yearly|p\.?m\.?|p\.?a\.?)(?!\w)"
    r")"
)

_LPA_RE = re.compile(
    r"(?:(?:₹|\brs\.?|\binr)\s*)?"
    r"(?P<low>\d+(?:\.\d+)?)"
    r"(?:\s*(?:[-–—]|to)\s*(?:(?:₹|\brs\.?|\binr)\s*)?(?P<high>\d+(?:\.\d+)?))?"
    r"\s*(?:lpa\b|(?:lakhs?|lacs?)\s*(?:per\s+annum|/\s*(?:yr|year|annum)|p\.?a\.?(?!\w)|pa\b))",
    re.IGNORECASE,
)

_PREFIX_CUR = r"(?:us\$|\$|₹|\brs\.|\brs(?=\s)|\binr\b|\busd\b|€|\beur\b|£|\bgbp\b)"
_PREFIX_PAY_RE = re.compile(
    rf"(?P<cur>{_PREFIX_CUR})\s*"
    rf"(?P<low>{_NUMBER})(?P<k1>k\b)?{_NO_BIG_SCALE}"
    rf"(?:\s*(?:[-–—]|to)\s*(?:(?P<cur2>{_PREFIX_CUR})\s*)?"
    rf"(?P<high>{_NUMBER})(?P<k2>k\b)?{_NO_BIG_SCALE})?"
    rf"(?P<period>{_PERIOD_PART})?",
    re.IGNORECASE,
)

_SUFFIX_PAY_RE = re.compile(
    rf"\b(?P<low>{_NUMBER})(?P<k1>k)?{_NO_BIG_SCALE}"
    rf"(?:\s*(?:[-–—]|to)\s*(?P<high>{_NUMBER})(?P<k2>k)?{_NO_BIG_SCALE})?"
    rf"\s*(?P<cur>usd|inr|eur|gbp)\b"
    rf"(?P<period>{_PERIOD_PART})?",
    re.IGNORECASE,
)

_NON_PAY_CONTEXT = re.compile(
    r"\b(?:raised|funding|series\s+[a-f]|valuation|valued\s+at|revenue|arr|gmv|aum|"
    r"market\s+cap|invested|investment|seed\s+round|budget|prize|prizes|gift\s+card|"
    r"customers|users|downloads)\b",
    re.IGNORECASE,
)
_PERK_CONTEXT = re.compile(
    r"\b(?:learning|education|wellness|equipment|home[\s-]office|wfh|commuter|"
    r"travel|meal|food|relocation|moving|phone|internet|sign[\s-]on|signing|referral)\s+"
    r"(?:stipend|bonus|allowance|reimbursement|credit|budget)\b|"
    r"\b(?:relocation|sign[\s-]on|signing|referral)\s+bonus\b",
    re.IGNORECASE,
)
_PAY_CONTEXT = re.compile(
    r"\b(?:salary|pay|stipend|compensation|wage|rate|ctc|package|ote|remuneration|base)\b",
    re.IGNORECASE,
)
_STIPEND_WORD = re.compile(r"\bstipend\b", re.IGNORECASE)
_HOURLY_CTX = re.compile(r"\b(?:hourly|per\s+hour)\b|/\s*hr\b", re.IGNORECASE)
_MONTHLY_CTX = re.compile(r"\b(?:monthly|per\s+month)\b|/\s*mo\b", re.IGNORECASE)
_ANNUAL_CTX = re.compile(r"\b(?:annual|annually|yearly|per\s+year|per\s+annum)\b|/\s*yr\b", re.IGNORECASE)

_UNPAID_CORE_RE = re.compile(
    r"\b(?:unpaid|non[\s-]paid|no\s+stipend|without\s+pay|uncompensated|zero\s+stipend)\b",
    re.IGNORECASE,
)
_UNPAID_LEAVE_AFTER = re.compile(
    r"^\s*(?:leave|time\s+off|vacation|sabbatical|breaks?|holidays?|parental|medical|family|furlough)\b",
    re.IGNORECASE,
)
_VOLUNTEER_RE = re.compile(r"\bvolunteer\b", re.IGNORECASE)
_VOLUNTEER_BENEFIT_AFTER = re.compile(
    r"^\s*(?:time|days?|hours?|leave|pto|vto|matching|grants?|program)\b",
    re.IGNORECASE,
)
_NEGATED_PREFIX = re.compile(r"\b(?:not(?:\s+an?)?|never|no)\s+$", re.IGNORECASE)

_PAID_MENTION_RE = re.compile(
    r"(?<!non-)(?<!non )\bpaid\b|"
    r"\b(?:salary|stipend|compensation|remuneration)\b",
    re.IGNORECASE,
)
_PAID_FALSE_CONTEXT = re.compile(
    r"\b(?:workers['’]?\s+compensation|unemployment\s+compensation)\b",
    re.IGNORECASE,
)
_PTO_RE = re.compile(
    r"\bpaid\s+(?:time\s+off|leave|vacation|holidays?|sick|parental|family|"
    r"volunteer|relocation|travel|meals?|expenses|lunch|parking|gym|tuition|"
    r"housing|flights?|commute|insurance|benefits)\b",
    re.IGNORECASE,
)


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _clause_around(text, start, end, back=60, forward=70):
    left = max(0, start - back)
    right = min(len(text), end + forward)
    before = text[left:start]
    after = text[end:right]
    for sep in ("\n", ".", ";"):
        idx = before.rfind(sep)
        if idx != -1:
            before = before[idx + 1:]
        idx = after.find(sep)
        if idx != -1:
            after = after[:idx]
    return before, after


def _classify_years_in_description(description):
    text = description.lower()
    best = None
    best_rank = 0
    for match in _YEARS_EXPR.finditer(text):
        before, after = _clause_around(text, match.start(), match.end())
        if _YEARS_NON_EXP_AFTER.search(after) or _YEARS_NON_EXP_BEFORE.search(before):
            continue

        has_exp_context = bool(_YEARS_EXP_AFTER.search(after) or _YEARS_EXP_BEFORE.search(before))
        level = None

        if match.group("up_to"):
            high = int(match.group("up_high"))
            if high > 40 or not has_exp_context:
                continue
            if high <= 2:
                level = "entry-level"
            elif high <= 4:
                level = "mid-level"
            else:
                level = "senior"
        elif match.group("r_low") is not None:
            low = int(match.group("r_low"))
            high = int(match.group("r_high"))
            if low > high or high > 40:
                continue
            if low >= 5:
                level = "senior"
            elif low == 0 or (low == 1 and high <= 2):
                level = "entry-level"
            else:
                level = "mid-level"
        else:
            low = int(match.group("s_low"))
            has_plus = bool(match.group("s_plus"))
            has_prefix = bool(match.group("s_prefix"))
            if low > 40:
                continue
            if not (has_plus or (has_exp_context and (has_prefix or "experience" in after or "exp" in after or "experience" in before))):
                continue
            if low >= 5:
                level = "senior"
            elif low >= 3:
                level = "mid-level"
            elif low == 2:
                level = "mid-level" if (has_plus or has_prefix) else "entry-level"
            else:
                level = "entry-level"

        if level and _EXPERIENCE_RANK[level] > best_rank:
            best = level
            best_rank = _EXPERIENCE_RANK[level]
    return best


def _classify_keywords_in_description(description):
    text = description.lower()
    for match in _DESC_SENIOR.finditer(text):
        before, _ = _clause_around(text, match.start(), match.end(), back=40, forward=0)
        if not _MENTORING_PREFIX.search(before):
            return "senior"
    if _DESC_MID.search(text):
        return "mid-level"
    for match in _DESC_ENTRY.finditer(text):
        before, _ = _clause_around(text, match.start(), match.end(), back=25, forward=0)
        if match.group(0) in ("internship", "apprenticeship") and _PRIOR_PREFIX.search(before):
            continue
        return "entry-level"
    return None


def _has_phd_signal(title, description):
    if title and _TITLE_PHD.search(title) and not _UNDERGRAD_ALT.search(title):
        return True
    if not description:
        return False
    for clause in _SENTENCE_BOUNDARY.split(description.lower()):
        if not clause.strip() or _UNDERGRAD_ALT.search(clause):
            continue
        for pattern in (_DESC_PHD_PURSUING, _DESC_PHD_REQUIRED, _DESC_PHD_REQUIRES):
            for match in pattern.finditer(clause):
                if _PHD_PREFERRED_GUARD.search(match.group(0)):
                    continue
                if _PHD_PREFERRED_AFTER.search(clause[match.end():]):
                    continue
                return True
        for match in _DESC_PHD_ROLE.finditer(clause):
            before = clause[max(0, match.start() - 40):match.start()]
            if _PHD_COLLAB_PREFIX.search(before):
                continue
            if _PHD_PREFERRED_AFTER.search(clause[match.end():]):
                continue
            return True
    return False


def experience_level(job):
    """Classify a listing into entry-level, mid-level, phd, senior, or unspecified."""
    if not isinstance(job, dict):
        return "unspecified"

    for field in ("experience", "experience_level"):
        raw = _text(job.get(field)).lower().replace("_", "-")
        if raw in _EXPLICIT_EXPERIENCE:
            return raw

    title = _text(job.get("title")).lower()
    description = _text(job.get("description"))
    if _has_phd_signal(title, description):
        return "phd"

    employment = _text(job.get("employment")).lower()
    if employment in _INTERNSHIP_TYPES:
        return "entry-level"

    if title:
        if _TITLE_INTERN.search(title) or _TITLE_STRONG_ENTRY.search(title):
            return "entry-level"
        if _TITLE_SENIOR_CORE.search(title):
            return "senior"
        if _TITLE_MID.search(title):
            return "mid-level"
        if _TITLE_MANAGER.search(title) or _TITLE_EXPERT.search(title):
            return "senior"
        if _TITLE_WEAK_ENTRY.search(title):
            return "entry-level"

    if description:
        by_years = _classify_years_in_description(description)
        if by_years:
            return by_years
        by_keywords = _classify_keywords_in_description(description)
        if by_keywords:
            return by_keywords

    return "unspecified"


def matches_experience(job, selected):
    """Return whether a listing matches the chosen experience filter."""
    if not selected:
        return True
    level = experience_level(job)
    if selected == "non-entry":
        return level != "entry-level"
    return level == selected


def is_remote_listing(job) -> bool:
    """Return whether a listing is remote (excluding hybrid and onsite roles)."""
    if not isinstance(job, dict):
        return False

    eligibility = _text(job.get("eligibility")).lower()
    if eligibility in _REMOTE_ELIGIBILITIES:
        return True
    if eligibility in _NON_REMOTE_ELIGIBILITIES:
        return False

    location = _text(job.get("location")).lower()
    workplace = _text(job.get("workplace")).lower()
    title = _text(job.get("title")).lower()
    description = _text(job.get("description")).lower()
    labels = f"{location} {workplace} {title}"

    if _NON_REMOTE_LABEL_RE.search(labels) or _NON_REMOTE_DESC_RE.search(description):
        return False
    if (
        _REMOTE_LOCATION_RE.search(f"{location} {workplace}")
        or _REMOTE_TITLE_RE.search(title)
        or _REMOTE_DESC_RE.search(description)
    ):
        return True
    return eligibility == "uncertain"


def _normalize_currency(token):
    cleaned = token.strip().lower().rstrip(".")
    if cleaned in ("$", "us$", "usd"):
        return "USD"
    if cleaned in ("₹", "rs", "inr"):
        return "INR"
    if cleaned in ("€", "eur"):
        return "EUR"
    if cleaned in ("£", "gbp"):
        return "GBP"
    return None


def _normalize_period(match):
    token = (
        match.group("p_slash")
        or match.group("p_per")
        or match.group("p_word")
        or ""
    ).lower().replace(".", "")
    if not token:
        return None
    if token in ("hr", "hour", "h", "hourly"):
        return "hourly"
    if token in ("day", "daily"):
        return "daily"
    if token in ("wk", "week", "weekly"):
        return "weekly"
    if token in ("mo", "mth", "month", "monthly", "pm"):
        return "monthly"
    if token in ("yr", "year", "annum", "annually", "yearly", "pa"):
        return "annual"
    return None


def _parse_number(raw):
    return float(raw.replace(",", ""))


def _format_scalar(value):
    if value == int(value):
        return str(int(value))
    return f"{value:.1f}".rstrip("0").rstrip(".")


def _format_money(value, currency, period):
    symbol = _CURRENCY_SYMBOL[currency]
    if period == "annual" and currency in ("USD", "EUR", "GBP") and value >= 1000:
        if value % 1000 == 0:
            return f"{symbol}{int(value // 1000)}k"
        if value % 100 == 0:
            return f"{symbol}{value / 1000:.1f}k"
        return f"{symbol}{value:,.0f}"
    if value == int(value):
        return f"{symbol}{int(value):,}"
    return f"{symbol}{value:,.2f}"


def _format_pay_label(low, high, currency, period):
    suffix = _PERIOD_SUFFIX[period]
    if high is not None:
        return f"{_format_money(low, currency, period)}-{_format_money(high, currency, period)}{suffix}"
    return f"{_format_money(low, currency, period)}{suffix}"


def _has_unpaid_signal(text):
    for match in _UNPAID_CORE_RE.finditer(text):
        before, after = _clause_around(text, match.start(), match.end(), back=25, forward=30)
        if _NEGATED_PREFIX.search(before):
            continue
        if match.group(0).lower().replace("-", " ") in ("unpaid", "non paid") and _UNPAID_LEAVE_AFTER.search(after):
            continue
        return True
    for match in _VOLUNTEER_RE.finditer(text):
        before, after = _clause_around(text, match.start(), match.end(), back=25, forward=30)
        if _NEGATED_PREFIX.search(before):
            continue
        if _VOLUNTEER_BENEFIT_AFTER.search(after):
            continue
        if re.search(r"\bpaid\s+$", before, re.IGNORECASE):
            continue
        return True
    return False


def _has_paid_mention(text):
    cleaned = _PTO_RE.sub(" ", text)
    cleaned = _PERK_CONTEXT.sub(" ", cleaned)
    cleaned = _PAID_FALSE_CONTEXT.sub(" ", cleaned)
    for match in _PAID_MENTION_RE.finditer(cleaned):
        before, _ = _clause_around(cleaned, match.start(), match.end(), back=20, forward=0)
        if _NEGATED_PREFIX.search(before):
            continue
        return True
    return False


def _extract_numeric_pay(text, *, from_dedicated_field=False):
    candidates = []

    for match in _LPA_RE.finditer(text):
        low = float(match.group("low"))
        high = float(match.group("high")) if match.group("high") else None
        if low <= 0 or low > 500:
            continue
        if high is not None and (high < low or high > 500):
            high = None
        mid = (low + high) / 2.0 if high is not None else low
        usd_annual = int(round(mid * 100_000 / 85.0))
        label = (
            f"₹{_format_scalar(low)}-{_format_scalar(high)} LPA"
            if high is not None
            else f"₹{_format_scalar(low)} LPA"
        )
        priority = 4 if from_dedicated_field else 3
        candidates.append((priority, match.start(), usd_annual, label))

    for regex in (_PREFIX_PAY_RE, _SUFFIX_PAY_RE):
        for match in regex.finditer(text):
            cur = _normalize_currency(match.group("cur"))
            if cur is None:
                continue
            before, after = _clause_around(text, match.start(), match.end(), back=50, forward=50)
            clause = f"{before} {match.group(0)} {after}"
            if not from_dedicated_field:
                if _PERK_CONTEXT.search(clause) and not re.search(
                    r"\b(?:base\s+salary|salary|hourly|per\s+year|/yr|annual)\b", clause, re.IGNORECASE
                ):
                    continue
                if _NON_PAY_CONTEXT.search(clause) and not _PAY_CONTEXT.search(clause) and not match.group("period"):
                    continue

            low = _parse_number(match.group("low"))
            k1 = bool(match.group("k1"))
            high_raw = match.group("high")
            k2 = bool(match.group("k2")) if high_raw else False
            high = _parse_number(high_raw) if high_raw else None

            if k1:
                low *= 1000.0
            if high is not None:
                if k2:
                    high *= 1000.0
                    if not k1 and low < 1000:
                        low *= 1000.0
                if high < low:
                    high = None
                    k2 = False

            if low == 0 and (high is None or high == 0):
                return {"status": "unpaid", "amount": 0, "label": "Unpaid"}

            period = _normalize_period(match) if match.group("period") else None
            has_k = k1 or k2
            ref = high if high is not None else low

            if period is None:
                if _HOURLY_CTX.search(clause):
                    period = "hourly"
                elif _MONTHLY_CTX.search(clause):
                    period = "monthly"
                elif _ANNUAL_CTX.search(clause):
                    period = "annual"
                elif cur == "INR":
                    if ref >= 200_000:
                        period = "annual"
                    elif ref >= 1_000:
                        period = "monthly"
                    else:
                        continue
                else:
                    if ref >= 15_000:
                        period = "annual"
                    elif 200 <= ref < 15_000 and (from_dedicated_field or _STIPEND_WORD.search(clause) or _PAY_CONTEXT.search(clause)):
                        period = "monthly"
                    elif 5 <= ref < 200 and (from_dedicated_field or _PAY_CONTEXT.search(clause)):
                        period = "hourly"
                    elif has_k and ref >= 1_000 and from_dedicated_field:
                        period = "annual"
                    else:
                        continue

            mid = (low + high) / 2.0 if high is not None else low
            usd_annual = int(round(mid * _PERIOD_MULTIPLIER[period] * _CURRENCY_TO_USD[cur]))
            if usd_annual <= 0 or usd_annual > 5_000_000:
                continue

            label = _format_pay_label(low, high, cur, period)
            priority = 4 if from_dedicated_field else (
                3 if _PAY_CONTEXT.search(clause) and match.group("period")
                else 2 if (_PAY_CONTEXT.search(clause) or match.group("period"))
                else 1
            )
            candidates.append((priority, match.start(), usd_annual, label))

    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], item[1]))
    _, _, usd_annual, label = candidates[0]
    return {"status": "paid", "amount": usd_annual, "label": label}


def pay_info(job):
    """Extract pay status, approximate annual USD amount, and a concise display label."""
    if not isinstance(job, dict):
        return {"status": "unspecified", "amount": None, "label": ""}

    project_budget = _text(job.get("project_budget"))
    if project_budget:
        return {"status": "paid", "amount": None, "label": f"{project_budget} fixed price"}

    dedicated = " ".join(
        _text(job.get(field))
        for field in ("pay", "salary", "stipend", "compensation")
        if _text(job.get(field))
    )
    title = _text(job.get("title"))
    description = _text(job.get("description"))

    for text, is_dedicated in ((dedicated, True), (title, False), (description, False)):
        if not text:
            continue
        parsed = _extract_numeric_pay(text, from_dedicated_field=is_dedicated)
        if parsed is not None:
            return parsed

    combined = " ".join(part for part in (dedicated, title, description) if part)
    if combined:
        if _has_unpaid_signal(combined):
            return {"status": "unpaid", "amount": 0, "label": "Unpaid"}
        if _has_paid_mention(combined):
            return {"status": "paid", "amount": None, "label": "Paid"}

    return {"status": "unspecified", "amount": None, "label": ""}


def matches_pay(job, selected):
    """Return whether a listing matches the chosen pay filter."""
    if not selected:
        return True
    return pay_info(job)["status"] == selected


_UTC_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_EXPERIENCE_ASC_ORDER = {
    "entry-level": 0,
    "mid-level": 1,
    "phd": 2,
    "senior": 3,
    "unspecified": 4,
}
_EXPERIENCE_DESC_ORDER = {
    "senior": 0,
    "phd": 1,
    "mid-level": 2,
    "entry-level": 3,
    "unspecified": 4,
}


def _normalize_utc(date):
    if date.tzinfo is not None:
        return date.astimezone(timezone.utc)
    return date.replace(tzinfo=timezone.utc)


def _timestamp_micros(utc_date):
    delta = utc_date - _UTC_EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def _publication_tier_asc(job, label):
    text = _text(label).lower()
    if text == "published":
        return 0
    if "source updated" in text or text == "source_updated_at":
        return 1
    if "first seen" in text or text == "first_seen":
        return 2
    if isinstance(job, dict):
        if _text(job.get("published_at")):
            return 0
        if _text(job.get("source_updated_at")):
            return 1
        if _text(job.get("first_seen")):
            return 2
    return 0


def _publication_info(job, publication_fn):
    date, label = publication_fn(job)
    if date is None:
        return 3, "", 0
    utc = _normalize_utc(date)
    tier_asc = _publication_tier_asc(job, label)
    stamp = utc.isoformat(timespec="microseconds")
    micros = _timestamp_micros(utc)
    return tier_asc, stamp, micros


def _source_key(job):
    sources = job.get("sources")
    if isinstance(sources, (list, tuple)):
        values = sorted(str(item).strip().casefold() for item in sources if item)
        return ", ".join(values)
    if isinstance(sources, str):
        return sources.strip().casefold()
    source = job.get("source")
    if isinstance(source, str):
        return source.strip().casefold()
    return ""


def _entry_key(job, sort_mode, publication_fn):
    url = str(job.get("url", ""))
    tier_asc, stamp, micros = _publication_info(job, publication_fn)
    tier_desc = 3 - tier_asc
    neg_micros = -micros if tier_asc < 3 else 0

    if sort_mode == "newest":
        return (tier_desc, stamp, url)
    if sort_mode == "oldest":
        return (tier_asc, stamp, url)
    if sort_mode == "source":
        src = _source_key(job)
        return (0 if src else 1, src, tier_asc, neg_micros, url)
    if sort_mode == "source-desc":
        return (_source_key(job), tier_desc, stamp, url)
    if sort_mode == "pay-desc":
        info = pay_info(job)
        if info["status"] == "paid" and info["amount"] is not None:
            rank, neg_amount = 0, -info["amount"]
        elif info["status"] == "paid":
            rank, neg_amount = 1, 0
        elif info["status"] == "unspecified":
            rank, neg_amount = 2, 0
        else:
            rank, neg_amount = 3, 0
        return (rank, neg_amount, tier_asc, neg_micros, url)
    if sort_mode == "experience":
        rank = _EXPERIENCE_ASC_ORDER[experience_level(job)]
        return (rank, tier_asc, neg_micros, url)
    if sort_mode == "experience-desc":
        rank = _EXPERIENCE_DESC_ORDER[experience_level(job)]
        return (rank, tier_asc, neg_micros, url)
    raise ValueError(f"Invalid sort mode: {sort_mode}")


def _is_descending(sort_mode):
    return sort_mode in ("newest", "source-desc")


def _primary_source(job):
    sources = job.get("sources")
    if isinstance(sources, (list, tuple)):
        values = sorted(str(item).strip().casefold() for item in sources if item)
        if values:
            return values[0]
    elif isinstance(sources, str) and sources.strip():
        return sources.strip().casefold()
    source = job.get("source")
    if isinstance(source, str) and source.strip():
        return source.strip().casefold()
    company = job.get("company")
    if isinstance(company, str) and company.strip():
        return company.strip().casefold()
    return ""


def _random_hash(seed, value):
    return hashlib.sha256(f"{seed}:{value}".encode("utf-8")).hexdigest()[:16]


def _random_entries(jobs, seed):
    """Order listings in a source-diversified, seeded pseudo-random sequence."""
    buckets = defaultdict(list)
    for job in jobs:
        url = str(job.get("url", ""))
        buckets[_primary_source(job)].append((_random_hash(seed, url), url, job))

    entries = []
    for bucket_items in buckets.values():
        bucket_items.sort(key=lambda item: (item[0], item[1]))
        for round_idx, (_, url, job) in enumerate(bucket_items):
            token = f"{round_idx:06d}:{_random_hash(seed, f'r:{round_idx}:{url}')}"
            entries.append(((token, url), job))
    entries.sort(key=lambda row: row[0])
    return entries


def sort_entries(jobs, sort_mode, publication_fn, *, seed=""):
    """Return sorted (key, job) entries for the requested catalog sort mode."""
    if sort_mode not in SORT_OPTIONS:
        raise ValueError(f"Invalid sort mode: {sort_mode}")
    if sort_mode == "random":
        return _random_entries(jobs, seed)
    entries = [(_entry_key(job, sort_mode, publication_fn), job) for job in jobs]
    entries.sort(key=lambda row: row[0], reverse=_is_descending(sort_mode))
    return entries


def _is_strict_int(value):
    return type(value) is int


def _is_valid_desc_freshness(tier_desc, stamp):
    if not _is_strict_int(tier_desc) or tier_desc not in (0, 1, 2, 3):
        return False
    if not isinstance(stamp, str):
        return False
    return (tier_desc == 0) == (stamp == "")


def _is_valid_asc_date(tier_asc, stamp):
    if not _is_strict_int(tier_asc) or tier_asc not in (0, 1, 2, 3):
        return False
    if not isinstance(stamp, str):
        return False
    return (tier_asc == 3) == (stamp == "")


def _is_valid_asc_freshness(tier_asc, neg_micros):
    if not _is_strict_int(tier_asc) or tier_asc not in (0, 1, 2, 3):
        return False
    if not _is_strict_int(neg_micros):
        return False
    if tier_asc == 3 and neg_micros != 0:
        return False
    return True


def _validate_cursor(cursor, sort_mode):
    if not isinstance(cursor, list):
        raise ValueError("Invalid listing cursor")
    if sort_mode == "random":
        if (
            len(cursor) != 2
            or not isinstance(cursor[0], str)
            or not _RANDOM_KEY_RE.fullmatch(cursor[0])
            or not isinstance(cursor[1], str)
        ):
            raise ValueError("Invalid listing cursor")
    elif sort_mode == "newest":
        if (
            len(cursor) != 3
            or not _is_valid_desc_freshness(cursor[0], cursor[1])
            or not isinstance(cursor[2], str)
        ):
            raise ValueError("Invalid listing cursor")
    elif sort_mode == "oldest":
        if (
            len(cursor) != 3
            or not _is_valid_asc_date(cursor[0], cursor[1])
            or not isinstance(cursor[2], str)
        ):
            raise ValueError("Invalid listing cursor")
    elif sort_mode == "source":
        if (
            len(cursor) != 5
            or not _is_strict_int(cursor[0])
            or cursor[0] not in (0, 1)
            or not isinstance(cursor[1], str)
            or ((cursor[0] == 1) != (cursor[1] == ""))
            or not _is_valid_asc_freshness(cursor[2], cursor[3])
            or not isinstance(cursor[4], str)
        ):
            raise ValueError("Invalid listing cursor")
    elif sort_mode == "source-desc":
        if (
            len(cursor) != 4
            or not isinstance(cursor[0], str)
            or not _is_valid_desc_freshness(cursor[1], cursor[2])
            or not isinstance(cursor[3], str)
        ):
            raise ValueError("Invalid listing cursor")
    elif sort_mode == "pay-desc":
        if (
            len(cursor) != 5
            or not _is_strict_int(cursor[0])
            or cursor[0] not in (0, 1, 2, 3)
            or not _is_strict_int(cursor[1])
            or cursor[1] > 0
            or (cursor[0] != 0 and cursor[1] != 0)
            or not _is_valid_asc_freshness(cursor[2], cursor[3])
            or not isinstance(cursor[4], str)
        ):
            raise ValueError("Invalid listing cursor")
    elif sort_mode in ("experience", "experience-desc"):
        if (
            len(cursor) != 4
            or not _is_strict_int(cursor[0])
            or cursor[0] not in (0, 1, 2, 3, 4)
            or not _is_valid_asc_freshness(cursor[1], cursor[2])
            or not isinstance(cursor[3], str)
        ):
            raise ValueError("Invalid listing cursor")
    else:
        raise ValueError(f"Invalid sort mode: {sort_mode}")
    return tuple(cursor)


def apply_cursor(entries, sort_mode, after):
    """Filter sorted entries past an encoded cursor and return (filtered_entries, cursor_fn)."""
    if sort_mode not in SORT_OPTIONS:
        raise ValueError(f"Invalid sort mode: {sort_mode}")

    def cursor_fn(item):
        if (
            isinstance(item, tuple)
            and len(item) == 2
            and isinstance(item[0], tuple)
            and isinstance(item[1], dict)
        ):
            key = item[0]
        else:
            key = item
        return json.dumps(key, separators=(",", ":"))

    if not after:
        return list(entries), cursor_fn
    if not isinstance(after, str):
        raise ValueError("Invalid listing cursor")

    cursor = _validate_cursor(json.loads(after), sort_mode)
    if _is_descending(sort_mode):
        filtered = [(key, job) for key, job in entries if key < cursor]
    else:
        filtered = [(key, job) for key, job in entries if key > cursor]
    return filtered, cursor_fn
