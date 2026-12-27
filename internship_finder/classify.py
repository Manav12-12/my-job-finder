"""Experience-level classification, pay extraction, and catalog sorting."""

import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from functools import lru_cache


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

POSTED_FILTER_OPTIONS = (
    "24h",
    "3d",
    "7d",
    "14d",
    "30d",
)

_POSTED_WINDOW_SECONDS = {
    "24h": 24 * 3600,
    "3d": 3 * 86400,
    "7d": 7 * 86400,
    "14d": 14 * 86400,
    "30d": 30 * 86400,
}
_MAX_FUTURE_SKEW_SECONDS = 3600

TRACK_CATEGORIES = (
    "ai-agents",
    "cybersecurity",
    "llm-eval-rl",
    "software",
)
RESUME_TRACK_CATEGORIES = (
    "ai-agents",
    "cybersecurity",
    "llm-eval-rl",
)
WORK_MODE_FILTER_OPTIONS = (
    "remote",
    "hybrid",
    "onsite",
)

SPECIALIZED_CATEGORIES = (
    "ai-agents",
    "cybersecurity",
    "llm-eval-rl",
    "machine-learning",
)
_SPECIALIZED_CATEGORY_SET = frozenset(SPECIALIZED_CATEGORIES)

DEFAULT_SORT = "random"

SORT_OPTIONS = {
    "random": "Random order",
    "relevance": "Best match (search)",
    "match": "Best resume match",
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


_TRACK_LLM_EVAL_TITLE_RE = re.compile(
    r"\b(?:"
    r"rlvr|rlhf|post[\s-]?training|reward\s+model\w*|verifiable\s+rewards?|"
    r"(?:ai|llm|model)\s+eval(?:uation)?s?|eval(?:uation)?s?\s+(?:engineer\w*|scientist|research\w*|lead|intern\w*)|"
    r"benchmarks?\s+(?:engineer\w*|research\w*|design\w*|intern\w*)|"
    r"(?:ai|llm|cybersecurity|security|agent)\s+benchmarks?|"
    r"llm[\s-]?as[\s-]?a[\s-]?judge|automated\s+grad(?:er|ing)|trace\s+replay|"
    r"alignment\s+(?:scientist|research\w*|engineer\w*|intern\w*)|"
    r"(?:ai|frontier)\s+safety|autonomous\s+verification|"
    r"(?:computer[\s-]?use|gui)\s+agents?|"
    r"reinforcement\s+learning(?:\s+(?:engineer\w*|scientist|research\w*|intern\w*))?|"
    r"red\s+team\w*\s+(?:attack\s+)?(?:research\w*|ai|llm|model)"
    r")\b",
    re.I,
)
_TRACK_LLM_EVAL_DESC_RE = re.compile(
    r"\b(?:"
    r"rlvr|verifiable\s+rewards?|llm[\s-]?as[\s-]?a[\s-]?judge|trace\s+replay|"
    r"post[\s-]?training|rlhf|reward\s+model(?:ing|s)?|policy\s+gradients?|"
    r"(?:build|design|develop|create|own|run)\w*\s+(?:[\w-]+\s+){0,3}(?:llm|ai|model|agent)\s+(?:eval(?:uation)?s?|benchmarks?)|"
    r"evaluation\s+harness|automated\s+grad(?:er|ing)\s+(?:pipeline|system|suite|framework)|"
    r"frontier\s+(?:ai\s+)?safety|ai\s+alignment\s+research|"
    r"computer[\s-]?use\s+agents?"
    r")\b",
    re.I,
)
_TRACK_CYBER_TITLE_RE = re.compile(
    r"\b(?:"
    r"cyber[\s-]*security|cyber[\s-]*defense|"
    r"(?:application|cloud|information|product|offensive|defensive|network|hardware|ai|platform)\s+security|"
    r"security\s+(?:engineer\w*|analyst|consultant|research\w*|architect|auditor|specialist|intern\w*|apprentice\w*|operations)|"
    r"appsec|infosec|devsecops|secops|grc\b|governance,?\s+risk|"
    r"compliance\s+(?:engineer\w*|automation|architect)|"
    r"red[\s-]*team\w*|blue[\s-]*team\w*|detection\s+engineer\w*|vulnerability\s+research\w*|"
    r"penetration\s+test\w*|pentest\w*|threat\s+(?:intelligence|research\w*|detection|hunting|advisor)|"
    r"incident\s+response|soc\s+(?:analyst|engineer\w*|intern)|"
    r"cryptograph\w*|key\s+management|hardware\s+security|hsm\b|op[\s-]?tee"
    r")\b",
    re.I,
)
_TRACK_AI_AGENTS_TITLE_RE = re.compile(
    r"\b(?:"
    r"ai|ml|ai/ml|mlops|gen[\s-]*ai|artificial\s+intelligence|machine\s+learning|deep\s+learning|"
    r"applied\s+scientist|research\s+scientist\w*|research\s+engineer\w*|computer\s+vision|"
    r"nlp|natural\s+language\s+processing|generative\s+ai|llms?|data\s+scien\w*|"
    r"ai\s+agents?|agentic|multi[\s-]?agent|harness\s+engineering|model\s+context\s+protocol|\bmcp\b|"
    r"rag\b|foundation\s+models?|model\s+training|robotics\s+research|inference\s+engineer\w*"
    r")\b",
    re.I,
)


def classify_track_text(title, description="", current_category="") -> str:
    """Classify a listing into one of the 4 tracks: ai-agents, cybersecurity, llm-eval-rl, software."""
    clean_title = _text(title)
    clean_desc = _text(description)
    current = _text(current_category).lower()

    if clean_title and _TRACK_LLM_EVAL_TITLE_RE.search(clean_title):
        return "llm-eval-rl"
    if clean_title and _TRACK_CYBER_TITLE_RE.search(clean_title):
        return "cybersecurity"
    if current == "llm-eval-rl":
        return "llm-eval-rl"
    if current == "cybersecurity":
        return "cybersecurity"
    if clean_desc and (current in {"", "machine-learning", "ai-agents"} or _TRACK_AI_AGENTS_TITLE_RE.search(clean_title)):
        if _TRACK_LLM_EVAL_DESC_RE.search(clean_desc):
            return "llm-eval-rl"
    if current in {"ai-agents", "machine-learning"}:
        return "ai-agents"
    if clean_title and _TRACK_AI_AGENTS_TITLE_RE.search(clean_title):
        return "ai-agents"
    if current == "software":
        return "software"
    return "software"


def classify_track(job) -> str:
    """Return the normalized track category for a catalog listing dict."""
    if not isinstance(job, dict):
        return "software"
    return classify_track_text(
        job.get("title", ""),
        job.get("description", ""),
        job.get("category", ""),
    )


def is_specialized_category(job) -> bool:
    """Return whether a listing belongs to one of the 3 specialized resume tracks."""
    if not isinstance(job, dict):
        return False
    return _text(job.get("category")).lower() in _SPECIALIZED_CATEGORY_SET


@lru_cache(maxsize=4096)
def _is_non_listing_text_cached(clean_title: str, clean_desc: str, clean_flair: str) -> bool:
    if clean_flair and _NON_LISTING_TITLE_RE.search(clean_flair):
        return True
    if clean_title and (_NON_LISTING_TITLE_RE.search(clean_title) or _BARE_HIRING_TITLE_RE.search(clean_title)):
        return True
    if clean_desc and _NON_LISTING_BODY_RE.search(clean_desc):
        return True
    return False


def is_non_listing_text(title, description="", flair="") -> bool:
    """Return whether title/flair/description indicate a job seeker, self-promo/portfolio ad, or non-listing thread."""
    clean_title = _ZERO_WIDTH_RE.sub("", _text(title))
    clean_flair = _ZERO_WIDTH_RE.sub("", _text(flair))
    clean_desc = _ZERO_WIDTH_RE.sub("", _text(description))
    return _is_non_listing_text_cached(clean_title, clean_desc, clean_flair)


def is_non_listing_post(job) -> bool:
    """Return whether a catalog listing record is a seeker, portfolio/service ad, or meta thread."""
    if not isinstance(job, dict):
        return False
    return is_non_listing_text(job.get("title", ""), job.get("description", ""))


_LOW_QUALITY_COMPANY_RE = re.compile(
    r"\b(?:"
    r"data\s*annotation(?:\.tech|\s+tech)?|"
    r"remotasks|mindrift|alignerr|"
    r"outlier(?:\.?ai|\s+ai)?|"
    r"micro1|mercor|cloud\s+counselage|"
    r"upwork|rise\s+data\s+labs|rustlabs|transperfect|"
    r"inamigos(?:\s+foundation)?|"
    r"queens\s+of\s+change(?:\s+foundation)?|"
    r"women\s+first\s+india(?:\s+foundation)?|"
    r"basti\s+ki\s+pathshala(?:\s+foundation)?|"
    r"naye\s*pankh(?:\s+foundation)?|"
    r"pledge\s+india(?:\s+foundation)?|"
    r"hope\s+behind\s+tails(?:\s+foundation)?|"
    r"she\s+can(?:\s+foundation)?|"
    r"taa?re\s+zameen(?:\s+foundation)?|"
    r"ladli(?:\s+foundation)?|"
    r"unessa(?:\s+foundation)?|"
    r"of\s*people(?:\s+foundation)?"
    r")\b",
    re.IGNORECASE,
)
_TURING_COMPANY_RE = re.compile(r"\bturing\b", re.IGNORECASE)
_ALAN_TURING_RE = re.compile(r"\balan\s+turing\b", re.IGNORECASE)
_G2I_COMPANY_RE = re.compile(r"\bg2i\b", re.IGNORECASE)
_G2I_AI_TRAINING_RE = re.compile(
    r"\b(?:"
    r"(?:ai|llm|gen[\s-]*ai)\s+train\w*|"
    r"train(?:ing)?\s+(?:ai|llms?|models?)|"
    r"for\s+ai\s+training|"
    r"rlhf|"
    r"data\s+(?:annotat\w+|labell?\w+|rat\w+)|"
    r"ai\s+(?:trainers?|raters?|annotators?|code\s+review|coding\s+tasks?|evaluation)|"
    r"prompt\s+writ\w*|"
    r"model\s+evaluation"
    r")\b",
    re.IGNORECASE,
)
_ASKABLE_COMPANY_RE = re.compile(r"\baskable\b", re.IGNORECASE)
_ASKABLE_AI_TASKS_RE = re.compile(
    r"\b(?:"
    r"(?:ai\s+)?coding\s+tasks?|"
    r"ai\s+tasks?|"
    r"ai\s+train\w*|"
    r"(?:paid|pay)[\s-]+per[\s-]+task|"
    r"paid\s+research\s+stud(?:y|ies)|"
    r"data\s+annotat\w*|"
    r"(?:model|ai|llm)\s+(?:evaluation|testing|tasks?)"
    r")\b",
    re.IGNORECASE,
)
_NGO_COMPANY_RE = re.compile(
    r"\b(?:foundation|ngo|trust|samiti|seva|charity|welfare\s+society|pathshala)\b",
    re.IGNORECASE,
)
_LEGIT_FOUNDATION_RE = re.compile(
    r"\b(?:"
    r"linux\s+foundation|"
    r"cloud\s+native\s+computing\s+foundation|"
    r"mozilla\s+foundation|"
    r"wikimedia\s+foundation|"
    r"apache\s+software\s+foundation|"
    r"python\s+software\s+foundation|"
    r"open\s+source\s+security\s+foundation|"
    r"openssf|"
    r"electronic\s+frontier\s+foundation|"
    r"signal(?:\s+technology)?\s+foundation|"
    r"allen\s+institute|"
    r"free\s+software\s+foundation|"
    r"rust\s+foundation|"
    r"eclipse\s+foundation|"
    r"owasp\s+foundation|"
    r"openjs\s+foundation|"
    r"django\s+software\s+foundation|"
    r"blender\s+foundation|"
    r"ethereum\s+foundation|"
    r"web3\s+foundation|"
    r"numfocus|"
    r"software\s+freedom\s+conservancy|"
    r"national\s+science\s+foundation|"
    r"simons\s+foundation|"
    r"chan\s+zuckerberg"
    r")\b",
    re.IGNORECASE,
)
_TECH_SKILL_RE = re.compile(
    r"\b(?:"
    r"python|java|javascript|typescript|c\+\+|c#|golang|rust|ruby|php|sql|nosql|"
    r"react|angular|vue|node\.?js|django|flask|fastapi|next\.?js|"
    r"pytorch|tensorflow|scikit[\s-]?learn|keras|hugging\s*face|transformers?|"
    r"llms?|nlp|computer\s+vision|deep\s+learning|machine\s+learning|neural\s+networks?|"
    r"kubernetes|docker|aws|gcp|azure|terraform|linux|git|github|ci/cd|rest\s+api|graphql|"
    r"postgresql|mongodb|redis|cuda|distributed\s+systems|microservices|"
    r"cyber[\s-]?security|penetration\s+test\w*|pentest\w*|siem|soc|owasp|appsec|"
    r"devsecops|cryptography|vulnerability|malware|reverse\s+engineering|"
    r"embedded|firmware|verilog|fpga|algorithms?|data\s+structures|"
    r"backend|frontend|full[\s-]?stack|software\s+(?:engineering|development)|"
    r"web\s+development|mobile\s+development|android|ios|swift|kotlin|flutter"
    r")\b",
    re.IGNORECASE,
)
_NGO_SOFT_ONLY_RE = re.compile(
    r"\b(?:"
    r"english|communication|fund[\s-]?rais(?:ing|er|ers)|outreach|"
    r"donat(?:ion|ions|or|ors)|social\s+work|social\s+media|awareness|"
    r"community\s+(?:mobiliz\w+|engagement|service)|campaign|volunteer(?:ing)?|"
    r"canva|ms\s+office|excel|powerpoint|crowdfunding|charity|ngo|"
    r"philanthrop\w+|public\s+relations|content\s+writ\w+|copywrit\w+|storytelling"
    r")\b",
    re.IGNORECASE,
)
_ZERO_STIPEND_RE = re.compile(
    r"(?:\b(?:stipend|pay|salary)\s*[:\-]?\s*(?:us\$|\$|₹|rs\.?|inr|€|£)?\s*0(?:\.0+)?(?:\s*/\s*(?:mo|month|yr|year|hr|hour|wk|week))?\b|"
    r"(?:us\$|\$|₹|€|£)\s*0(?:\.0+)?\s*/\s*(?:mo|month|yr|year|hr|hour|wk|week)\b)",
    re.IGNORECASE,
)
_LOW_QUALITY_TITLE_RE = re.compile(
    r"(?:"
    r"\b(?:ai|llm|gen[\s-]*ai|generative\s+ai)(?:\s+[\w&/+-]+){0,3}\s+trainers?\b|"
    r"\btrainers?\s*[-:\u2013\u2014]\s*(?:ai|ml|llm|gen[\s-]*ai|cyber[\s-]*security|data\s+science)\b|"
    r"\bfor\s+ai\s+training\b|"
    r"\bai\s+training\b|"
    r"\btask\s+authors?\b|"
    r"/\s*task\b|"
    r"\bai\s+(?:agent\s+)?evaluators?\b|"
    r"\bai\s+coding\s+assistant\s+evaluation\b|"
    r"\btechnical\s+mentor\b|"
    r"\bcontract\s+it\s+instructor\b|"
    r"\bai\s+(?:data|training)\s+(?:specialists?|contributors?)\b|"
    r"\b(?:ai\s+data|data|ai|llm|search\s+quality|response|model|ads?)\s+raters?\b|"
    r"\b(?:(?:ai\s+|ml\s+)?data|ai|ml|image|text|video|audio|lidar)\s+(?:annotators?|labell?ers?)\b|"
    r"\bdata\s+(?:annotation|labell?ing)\s+(?:intern(?:ship)?|specialist|associate|analyst|executive|contributor|operator)s?\b|"
    r"\b(?:(?:ai|llm|gen[\s-]*ai|generative\s+ai)\s+)?prompt\s+writers?\b|"
    r"\b(?:ai|llm|gen[\s-]*ai|generative\s+ai)\s+content\s+(?:writers?|creators?|specialists?|intern(?:ship)?s?)\b|"
    r"\bcontent\s+writ(?:er|ing)\s*(?:&|and|\+|/|-|\|)\s*(?:ai|gen[\s-]*ai|generative\s+ai)\b|"
    r"\b(?:generative\s+)?(?:ai|gen[\s-]*ai)\s+video(?:\s+(?:generation|generator|artist|maker|creator|editor|editing|producer|production|intern(?:ship)?|specialist))?s?\b|"
    r"\bvideo\s+(?:generation|artist|maker|creator|editor|editing)\s*(?:&|and|\+|/|-|\||with)\s*(?:ai|gen[\s-]*ai|generative\s+ai)\b|"
    r"\bcreative\s+content\s*(?:&|and|\+|/|with)\s*(?:ai|gen[\s-]*ai|generative\s+ai)\b|"
    r"\b(?:ai|gen[\s-]*ai|generative\s+ai)\s*(?:&|and|\+|/)\s*creative\s+content\b|"
    r"\bgrowth\s+hack(?:er|ers|ing)\b|"
    r"\b(?:course|curriculum)\s+(?:developer|developers|designer|designers|creator|creators|writer|writers|author|authors|development|intern(?:ship)?s?)\b|"
    r"\bhackathons?\b|"
    r"\binnovation\s+challenges?\b|"
    r"\besg\s+reporting\b|"
    r"\bgreen[\s-]?washing\b|"
    r"\bcompliance\s+documentation(?:\s+only)?\b|"
    r"\bproduct\s+manag(?:ement|er)\s+intern(?:ship)?s?\b|"
    r"\b(?:associate\s+)?product\s+manager\s*\(\s*intern(?:ship)?\s*\)|"
    r"\b(?:(?:ai|technical|junior)\s+)?pm\s+intern(?:ship)?s?\b|"
    r"\bintern(?:ship)?\s*[-:,/|]\s*product\s+manag(?:ement|er)\b|"
    r"\b(?:campus|student)\s+ambassadors?\b|"
    r"\bai\s+coding\s+tasks?\b|"
    r"\bcoding\s+tasks?\s+for\s+ai\b|"
    r"\b(?:paid|pay)[\s-]+per[\s-]+task\b|"
    r"\bpaid\s+research\s+stud(?:y|ies)\b|"
    r"\bi\s+made\s+a\s+list\s+of\b|"
    r"\bjobs?\s+hiring\s+this\s+week\b|"
    r"\b\d{2,4}\s+remote\s+(?:jobs?|roles?)\b|"
    r"\bbits\s+pilani\b|"
    r"\biit\s+(?:delhi|bombay|madras|kanpur|kharagpur|roorkee|guwahati|\(?bhu)\b|"
    r"\bnit\s+(?:surathkal|trichy|warangal)\b|"
    r"\bcampus[\s-]+only\b|"
    r"\bhigh[\s-]+school(?:\s+[\w&/+-]+){0,3}\s+(?:intern(?:ship|s)?|apprentice(?:ship|s)?)\b|"
    r"\bintern(?:ship)?\s*(?:for|\(|-|[:/])\s*high[\s-]+school(?:ers?|\s+students?)?\b"
    r")",
    re.IGNORECASE,
)
_LOW_QUALITY_DESCRIPTION_RE = re.compile(
    r"\b(?:"
    r"freelance\s+(?:ai|llm|gen[\s-]*ai)\s+trainers?|"
    r"(?:ai|llm|gen[\s-]*ai)\s+data\s+raters?|"
    r"(?:campus|student)\s+ambassador\s+(?:program|internship|role|position)|"
    r"as\s+a\s+(?:campus|student)\s+ambassador|"
    r"(?:paid|pay)[\s-]+per[\s-]+task|"
    r"data\s*annotation(?:\.tech|\s+tech)|"
    r"paid\s+research\s+stud(?:y|ies)|"
    r"compliance\s+documentation\s+only|"
    r"only\s+(?:involves?\s+|focused\s+on\s+)?compliance\s+documentation|"
    r"green[\s-]?washing|"
    r"(?:get\s+paid\s+to|earn\s+(?:money|per\s+task|hourly)\s+(?:by\s+)?(?:completing|solving|doing)|freelance)\s+ai\s+coding\s+tasks?|"
    r"(?:exclusively\s+for|only\s+open\s+to|restricted\s+to)\s+high[\s-]+school\s+students?"
    r")\b",
    re.IGNORECASE,
)
_ESG_DESC_RE = re.compile(r"\besg\s+reporting\b", re.IGNORECASE)
_CORE_TECH_TITLE_RE = re.compile(
    r"\b(?:engineer(?:ing)?|developer|scientist|researcher|architect|security|cyber|sre|devops|swe|sde)\b",
    re.IGNORECASE,
)
_LOW_QUALITY_FEE_RE = re.compile(
    r"\b(?:"
    r"(?:registration|training|enrollment|enrolment|certification|internship|application|program|course)\s+fees?|"
    r"pay[\s-]+to[\s-]+intern|"
    r"fee[\s-]+based\s+(?:training|internship)|"
    r"paid\s+training\s+programs?"
    r")\b",
    re.IGNORECASE,
)
_LOW_QUALITY_FEE_NEGATION_RE = re.compile(
    r"\b(?:no|zero|without|free\s+of|waived?|not\s+(?:a|an)|never\s+(?:charge|ask|require)s?(?:\s+any)?)\b",
    re.IGNORECASE,
)
_LOW_QUALITY_FEE_AFTER_NEGATION_RE = re.compile(
    r"^\s*(?::|-)?\s*(?:is\s+|are\s+)?(?:waived|none|nil|zero|n/?a|(?:us\$|\$|₹|rs\.?|inr|€|£)?\s*0(?:\.0+)?\b)",
    re.IGNORECASE,
)


@lru_cache(maxsize=4096)
def _is_low_quality_cached(clean_title: str, clean_company: str, clean_desc: str, clean_pay_status: str) -> bool:
    if clean_company:
        if _LOW_QUALITY_COMPANY_RE.search(clean_company):
            return True
        if _TURING_COMPANY_RE.search(clean_company) and not _ALAN_TURING_RE.search(clean_company):
            return True
        combined_role = f"{clean_title}\n{clean_desc}"
        if _G2I_COMPANY_RE.search(clean_company) and _G2I_AI_TRAINING_RE.search(combined_role):
            return True
        if _ASKABLE_COMPANY_RE.search(clean_company) and _ASKABLE_AI_TASKS_RE.search(combined_role):
            return True
        if _NGO_COMPANY_RE.search(clean_company) and not _LEGIT_FOUNDATION_RE.search(clean_company):
            if (
                clean_pay_status == "unpaid"
                or _has_unpaid_signal(combined_role)
                or _ZERO_STIPEND_RE.search(combined_role)
            ):
                return True
            if clean_desc and not _TECH_SKILL_RE.search(clean_desc) and _NGO_SOFT_ONLY_RE.search(clean_desc):
                return True

    if clean_title and _LOW_QUALITY_TITLE_RE.search(clean_title):
        return True
    if clean_desc and _LOW_QUALITY_DESCRIPTION_RE.search(clean_desc):
        return True
    if clean_desc and _ESG_DESC_RE.search(clean_desc) and not _CORE_TECH_TITLE_RE.search(clean_title):
        return True

    combined = f"{clean_title}\n{clean_desc}"
    for match in _LOW_QUALITY_FEE_RE.finditer(combined):
        before = combined[max(0, match.start() - 60):match.start()]
        for sep in ("\n", ".", ";", ","):
            idx = before.rfind(sep)
            if idx != -1:
                before = before[idx + 1:]
        after = combined[match.end():min(len(combined), match.end() + 30)]
        for sep in ("\n", ".", ";", ","):
            idx = after.find(sep)
            if idx != -1:
                after = after[:idx]
        if _LOW_QUALITY_FEE_NEGATION_RE.search(before) or _LOW_QUALITY_FEE_AFTER_NEGATION_RE.search(after):
            continue
        return True

    return False


def is_low_quality_listing(title, company="", description="", *, pay_status="") -> bool:
    """Return whether a listing is low-quality spam, AI-training gig work, NGO filler, or fee-based."""
    clean_title = _ZERO_WIDTH_RE.sub("", _text(title))
    clean_company = _ZERO_WIDTH_RE.sub("", _text(company))
    clean_desc = _ZERO_WIDTH_RE.sub("", _text(description))
    clean_pay_status = _text(pay_status).lower()
    return _is_low_quality_cached(clean_title, clean_company, clean_desc, clean_pay_status)


def is_low_quality_post(job) -> bool:
    """Return whether a catalog listing dict is low-quality spam, AI-training gig work, or NGO filler."""
    if not isinstance(job, dict):
        return False
    title = _text(job.get("title"))
    company = _text(job.get("company"))
    description = _text(job.get("description"))
    raw_pay_status = _text(job.get("pay_status")).lower()
    if raw_pay_status in ("paid", "unpaid", "unspecified"):
        pay_status = raw_pay_status
    elif company and _NGO_COMPANY_RE.search(company) and not _LEGIT_FOUNDATION_RE.search(company):
        pay_status = pay_info(job)["status"]
    else:
        pay_status = ""
    return is_low_quality_listing(title, company, description, pay_status=pay_status)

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
_NON_REMOTE_ELIGIBILITIES = {"bengaluru-hybrid", "india-hybrid", "india-onsite"}
_HYBRID_ELIGIBILITIES = {"bengaluru-hybrid", "india-hybrid"}
_NON_REMOTE_LABEL_RE = re.compile(
    r"\b(?:hybrid|on[\s-]?site|in[\s-]?office|in[\s-]?person|non[\s-]?remote|not\s+remote)\b"
)
_HYBRID_SIGNAL_RE = re.compile(
    r"\b(?:hybrid|days?\s+(?:per\s+week\s+)?(?:in|at)\s+(?:the\s+|our\s+)?office|in[\s-]?office\s+days)\b"
)
_ONSITE_SIGNAL_RE = re.compile(
    r"\b(?:on[\s-]?site|in[\s-]?office|in[\s-]?person|non[\s-]?remote|not\s+(?:a\s+)?remote)\b"
)
_CONTRACTUAL_TITLE_RE = re.compile(
    r"\b(?:contract(?:or|ual)?|freelance(?:r)?|fixed[\s-]?term|c2c|corp[\s-]?to[\s-]?corp|fractional|temp(?:orary)?|part[\s-]?time)\b",
    re.I,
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
    r"\b(?:remote(?:ly)?|virtual|distributed|wfh|work\s+from\s+home|home[\s-]?based|telecommut(?:e|ing))\b"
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
    r"customers|users|downloads|"
    r"hsa|fsa|401\s*\(?k\)?|health\s+savings(?:\s+account)?|"
    r"employer\s+contribut(?:e|es|ed|ing|ion|ions)|"
    r"(?:will\s+)?contribut(?:e|es|ed|ing)\s+(?:in\b|up\s+to\b|toward|towards|annually|quarterly|monthly|[\$€£₹]|\d)|"
    r"contribut(?:ion|ions)|"
    r"installments?|per\s+family|per\s+(?:employee|ee)|"
    r"commuter|cell\s+phone|internet|wellness|equipment|home[\s-]+office|tuition|education(?:al)?|child[\s-]?care)\b",
    re.IGNORECASE,
)
_PERK_WORD_STEM = (
    r"learning|education(?:al)?|tuition|wellness|equipment|home[\s-]+office|wfh|commuter|"
    r"travel|meal|food|relocation|moving|(?:cell\s+)?phone|internet|child[\s-]?care|"
    r"health\s+savings|hsa|fsa|401\s*\(?k\)?|sign[\s-]+on|signing|referral"
)
_PERK_CONTEXT = re.compile(
    rf"\b(?:{_PERK_WORD_STEM})\s+"
    r"(?:stipend|bonus|allowance|reimbursement|reimbursements|credit|budget|contribution|contributions|match|benefit|benefits|assistance|subsidy|fund)\b|"
    r"\b(?:relocation|sign[\s-]+on|signing|referral)\s+bonus\b|"
    r"\b(?:hsa|fsa|401\s*\(?k\)?|health\s+savings(?:\s+account)?|"
    r"employer\s+contribut(?:e|es|ed|ing|ion|ions)|"
    r"commuter|cell\s+phone|home[\s-]+office|tuition|child[\s-]?care|"
    r"wellness|equipment|internet|education(?:al)?)\b",
    re.IGNORECASE,
)
_SALARY_OVERRIDE_CONTEXT = re.compile(
    r"\b(?:base\s+salary|annual\s+salary|salary|base\s+pay|hourly\s+(?:rate|pay|wage)|wage|ctc|ote|remuneration)\b",
    re.IGNORECASE,
)
_WITH_OR_PLUS_RE = re.compile(r"\b(?:with|plus)\b", re.IGNORECASE)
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
_VOLUNTEER_BENEFIT_BEFORE = re.compile(
    r"\b(?:paid|(?:paid\s+)?time\s+off\s+to|pto\s+to|days?\s+to|hours?\s+to|opportunit(?:y|ies)\s+to)\s+$",
    re.IGNORECASE,
)
_VOLUNTEER_BENEFIT_AFTER = re.compile(
    r"^\s*(?:"
    r"time|days?|hours?|leave|pto|vto|matching|grants?|program|"
    r"for\s+(?:community|charity|charities|non[\s-]?profits?|environmental)|"
    r"efforts?|activities|opportunities|events?|work\s+with"
    r")\b",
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


def work_mode(job) -> str:
    """Classify a listing's work arrangement into remote, hybrid, onsite, or unknown."""
    if not isinstance(job, dict):
        return "unknown"
    eligibility = _text(job.get("eligibility")).lower()
    if eligibility in _HYBRID_ELIGIBILITIES:
        return "hybrid"
    if eligibility == "india-onsite":
        return "onsite"
    if is_remote_listing(job):
        return "remote"
    location = _text(job.get("location")).lower()
    workplace = _text(job.get("workplace")).lower()
    title = _text(job.get("title")).lower()
    description = _text(job.get("description")).lower()
    labels = f"{location} {workplace} {title}"
    if _HYBRID_SIGNAL_RE.search(labels) or _HYBRID_SIGNAL_RE.search(description):
        return "hybrid"
    if _ONSITE_SIGNAL_RE.search(labels) or _ONSITE_SIGNAL_RE.search(description) or location:
        return "onsite"
    return "unknown"


def work_mode_label(job) -> str:
    """Return a concise card badge label indicating remote vs non-remote status."""
    if not isinstance(job, dict):
        return ""
    eligibility = _text(job.get("eligibility")).lower()
    if eligibility == "worldwide":
        return "Remote · Worldwide"
    if eligibility == "india":
        return "Remote · India"
    if eligibility == "bengaluru-hybrid":
        return "Hybrid · Bengaluru"
    if eligibility == "india-hybrid":
        return "Hybrid · India"
    if eligibility == "india-onsite":
        return "On-site · India"
    mode = work_mode(job)
    if mode == "remote":
        return "Remote"
    if mode == "hybrid":
        return "Hybrid"
    if mode == "onsite":
        return "On-site"
    return ""


def matches_work_mode(job, selected) -> bool:
    """Return whether a listing matches the chosen work-mode filter."""
    if not selected:
        return True
    return work_mode(job) == selected


def is_contractual_listing(job) -> bool:
    """Return whether a listing is contractual, freelance, or part-time."""
    if not isinstance(job, dict):
        return False
    employment = _text(job.get("employment")).lower()
    if employment in {"contract", "part-time"}:
        return True
    if _text(job.get("project_budget")):
        return True
    title = _text(job.get("title"))
    if title and _CONTRACTUAL_TITLE_RE.search(title):
        return True
    return False


def contractual_label(job) -> str:
    """Return a card badge label when a listing is contractual or part-time."""
    if not is_contractual_listing(job):
        return ""
    employment = _text(job.get("employment")).lower()
    if employment == "part-time":
        return "Part-time"
    return "Contract"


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
        before, after = _clause_around(text, match.start(), match.end(), back=40, forward=45)
        if _NEGATED_PREFIX.search(before):
            continue
        if _VOLUNTEER_BENEFIT_BEFORE.search(before):
            continue
        if _VOLUNTEER_BENEFIT_AFTER.search(after):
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
            before, after = _clause_around(text, match.start(), match.end(), back=80, forward=70)
            clause = f"{before} {match.group(0)} {after}"
            if not from_dedicated_field:
                if _PERK_CONTEXT.search(clause) or _NON_PAY_CONTEXT.search(clause):
                    sub_before = _WITH_OR_PLUS_RE.split(before.rsplit(",", 1)[-1])[-1]
                    sub_after = _WITH_OR_PLUS_RE.split(after.split(",", 1)[0], maxsplit=1)[0]
                    salary_before = _SALARY_OVERRIDE_CONTEXT.search(sub_before)
                    salary_after = _SALARY_OVERRIDE_CONTEXT.search(sub_after)
                    if salary_before:
                        between = sub_before[salary_before.end():]
                        local_conflict = bool(
                            _PERK_CONTEXT.search(between)
                            or _NON_PAY_CONTEXT.search(between)
                            or _PERK_CONTEXT.search(sub_after)
                            or _NON_PAY_CONTEXT.search(sub_after)
                        )
                    elif salary_after:
                        local_conflict = bool(
                            _PERK_CONTEXT.search(sub_before)
                            or _NON_PAY_CONTEXT.search(sub_before)
                            or _PERK_CONTEXT.search(sub_after[:salary_after.start()])
                            or _NON_PAY_CONTEXT.search(sub_after[:salary_after.start()])
                        )
                    else:
                        local_conflict = True
                    if local_conflict:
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
            if not from_dedicated_field and period == "annual" and cur in ("USD", "EUR", "GBP") and mid < 3000:
                continue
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


def _now_timestamp(now):
    if now is None:
        return datetime.now(timezone.utc).timestamp()
    if isinstance(now, datetime):
        return _normalize_utc(now).timestamp()
    return float(now)


def matches_posted(job, selected, publication_fn, now) -> bool:
    """Return whether a listing's date (any tier) falls within the selected recency window."""
    if not selected:
        return True
    window = _POSTED_WINDOW_SECONDS.get(selected)
    if window is None or not isinstance(job, dict):
        return False
    date, _ = publication_fn(job)
    if date is None:
        return False
    utc_ts = _normalize_utc(date).timestamp()
    age = _now_timestamp(now) - utc_ts
    return -_MAX_FUTURE_SKEW_SECONDS <= age <= window


def is_fresh_listing(job, publication_fn, now, max_days=3) -> bool:
    """Return whether a listing has a real Published date (tier 0) within max_days of now."""
    if not isinstance(job, dict) or max_days < 0:
        return False
    date, label = publication_fn(job)
    if date is None:
        return False
    if _publication_tier_asc(job, label) != 0:
        return False
    utc_ts = _normalize_utc(date).timestamp()
    age = _now_timestamp(now) - utc_ts
    return -_MAX_FUTURE_SKEW_SECONDS <= age <= max_days * 86400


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

    if sort_mode == "relevance":
        raw_score = job.get("_search_score", 0.0)
        score_int = int(round(float(raw_score) * 1000)) if isinstance(raw_score, (int, float)) else 0
        resume_int = int(job.get("_resume_score", 0) or 0)
        return (-score_int, -resume_int, tier_asc, neg_micros, url)
    if sort_mode == "match":
        resume_int = int(job.get("_resume_score", 0) or 0)
        return (-resume_int, tier_asc, neg_micros, url)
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
    elif sort_mode == "relevance":
        if (
            len(cursor) != 5
            or not _is_strict_int(cursor[0])
            or cursor[0] > 0
            or not _is_strict_int(cursor[1])
            or cursor[1] > 0
            or not _is_valid_asc_freshness(cursor[2], cursor[3])
            or not isinstance(cursor[4], str)
        ):
            raise ValueError("Invalid listing cursor")
    elif sort_mode == "match":
        if (
            len(cursor) != 4
            or not _is_strict_int(cursor[0])
            or cursor[0] > 0
            or not _is_valid_asc_freshness(cursor[1], cursor[2])
            or not isinstance(cursor[3], str)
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
