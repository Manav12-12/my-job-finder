"""Fetch public job boards and explicitly authorized import feeds."""

import json
import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from time import sleep, time
from urllib.parse import quote, urlencode, urljoin, urlsplit
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from xml.etree import ElementTree


ENDPOINTS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{board}",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{board}",
    "smartrecruiters": "https://api.smartrecruiters.com/v1/companies/{board}/postings",
}
GITHUB_INTERNSHIP_FEEDS = {
    "simplify": "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json",
    "simplify2026": "https://raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/.github/scripts/listings.json",
    "vanshb03": "https://raw.githubusercontent.com/vanshb03/Summer2026-Internships/dev/.github/scripts/listings.json",
    "vanshb03_2027": "https://raw.githubusercontent.com/vanshb03/Summer2027-Internships/dev/.github/scripts/listings.json",
}
PUBLIC_FEEDS = {
    **GITHUB_INTERNSHIP_FEEDS,
    "remotive": "https://remotive.com/api/remote-jobs",
    "jobicy": "https://jobicy.com/api/v2/remote-jobs?count=100",
    "himalayas": "https://himalayas.app/jobs/api/search",
    "weworkremotely": "https://weworkremotely.com/remote-jobs.rss",
    "internscan": "https://internscan.vercel.app/in/api/active.json",
    "unstop": "https://unstop.com/api/public/opportunity/search-result",
    "atrisi": "https://atrisi.org/collaborate/ml-ai-intern",
    "remoteok": "https://remoteok.com/api",
    "workingnomads": "https://www.workingnomads.com/api/exposed_jobs/",
}
DEFAULT_ELIGIBILITIES = {"worldwide", "india", "uncertain", "bengaluru-hybrid"}
PUBLICATION_FIELDS = {
    "greenhouse": "first_published",
    "ashby": "publishedAt",
    "remotive": "publication_date",
    "jobicy": "pubDate",
    "weworkremotely": "pubDate",
    "json": "published_at",
    "internscan": "posted",
    "atrisi": "datePosted",
    "remoteok": "date",
    "workingnomads": "pub_date",
    "smartrecruiters": "releasedDate",
}
ROLE_PATTERNS = {
    "cybersecurity": r"\b(?:cyber[\s-]*security|cyber[\s-]*defense|(?:application|cloud|information|product|offensive) security|"
                     r"security (?:engineer\w*|analyst|consultant|research\w*|intern\w*|apprentice\w*)|appsec|infosec|"
                     r"devsecops|secops|red[\s-]*team\w*|blue[\s-]*team\w*|detection engineer\w*|vulnerability research\w*|"
                     r"penetration test\w*|threat (?:intelligence|research\w*|detection|advisor)|incident response|"
                     r"soc (?:analyst|intern))\b",
    "machine-learning": r"\b(?:ai|ml|ai/ml|mlops|gen[\s-]*ai|ai safety|artificial intelligence|machine learning|deep learning|"
                        r"applied scientist|research scientist\w*|research engineer\w*|computer vision|nlp|natural language processing|"
                        r"generative ai|llms?|data scien\w*|ai agents?|agentic|foundation models?|"
                        r"model (?:evaluation|training)|reinforcement learning|robotics research)\b",
}
GENERIC_INTERN_TITLE = re.compile(
    r"\b(?:software|data|developer|summer|winter|spring|fall|graduate|student|"
    r"science|research|engineering|technical|analyst|security|cyber|ai|ml)"
    r"(?:\s+(?:engineer(?:ing)?|developer|development|scien(?:ce|tist)|analyst|research|technical|20\d{2}))?"
    r"\s+(?:intern(?:ship)?|apprentice(?:ship)?)\b",
    re.I,
)
LOW_QUALITY_TITLE = re.compile(
    r"\b(?:"
    r"(?:ai|llm|gen\s*ai|generative\s+ai)(?:\s+[\w&/+-]+){0,3}\s+trainers?|"
    r"trainers?\s*[-–—:]\s*(?:ai|ml|cyber\s*security|data\s+science)\b|"
    r"(?:ai\s+data|data|ai|llm|search\s+quality|response)\s+raters?|"
    r"(?:(?:ai\s+)?data|ai|image|text|video|audio)\s+(?:annotators?|labell?ers?)|"
    r"(?:(?:ai|llm)\s+)?prompt\s+writers?|"
    r"(?:ai|llm)\s+content\s+writers?|"
    r"ai\s+(?:data|training)\s+(?:specialists?|contributors?)|"
    r"(?:campus|student)\s+ambassadors?|"
    r"for\s+ai\s+training"
    r")\b",
    re.I,
)
LOW_QUALITY_COMPANY = re.compile(
    r"\b(?:dataannotation(?:\.tech)?|remotasks|mindrift|alignerr)\b",
    re.I,
)
LOW_QUALITY_DESCRIPTION = re.compile(
    r"\b(?:"
    r"freelance\s+(?:ai|llm)\s+trainers?|"
    r"(?:ai|llm)\s+data\s+raters?|"
    r"campus\s+ambassador\s+(?:program|internship|role|position)|"
    r"as\s+a\s+campus\s+ambassador|"
    r"(?:paid|pay)\s+per\s+task"
    r")\b",
    re.I,
)
LOW_QUALITY_FEE = re.compile(
    r"\b(?:"
    r"(?:registration|training|enrollment|enrolment|certification|internship|application|program|course)\s+fees?|"
    r"pay[\s-]+to[\s-]+intern|"
    r"fee[\s-]+based\s+(?:training|internship)|"
    r"paid\s+training\s+programs?"
    r")\b",
    re.I,
)
LOW_QUALITY_FEE_NEGATION = re.compile(
    r"\b(?:no|zero|without|free\s+of|waived?|not\s+(?:a|an))\b",
    re.I,
)
UNSTOP_GMT_TIMESTAMP = re.compile(
    r"^(\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)\s*(?:GMT|UTC)(?:([+-]\d{2}):?(\d{2}))?$"
)
EMPLOYMENT_PATTERNS = {
    "apprenticeship": r"\bapprentice(?:ship)?s?\b",
    "internship": r"\b(?:intern(?:ship)?s?|co[\s-]?op)\b",
    "part-time": r"\bpart[\s-]?time\b",
    "contract": r"\b(?:contract(?:or)?|freelance|fractional|temporary)\b",
    "full-time": r"\bfull[\s-]?time\b",
}
WORLD = (
    r"\b(?:remote(?:ly)?(?: work)?\s*[-:]?\s*world[\s-]?wide|"
    r"(?:work|hire|hiring) from anywhere in the world|"
    r"(?:work|hire|hiring) from anywhere(?=\s*[.!?\n]|$)|"
    r"(?:applications|applicants|candidates) (?:are )?(?:welcome|accepted) from anywhere in the world)\b"
)
INDIA = r"\b(?:india|bengaluru|bangalore|hyderabad|pune|mumbai|delhi|gurugram|gurgaon|chennai|noida|kolkata|ahmedabad|kochi)\b"
BENGALURU = r"\b(?:bengaluru|bangalore)\b"
MODE = r"\b(?:remote|virtual|distributed|hybrid|on[\s-]?site|in[\s-]?office)\b"
PHYSICAL = r"\b(?:on[\s-]?site|in[\s-]?office)\b"
RESTRICTION = (
    r"\b(?:must (?:currently )?(?:be |live |reside |work |have (?:work )?authorization )"
    r"(?:based |located )?(?:in|within|from)|"
    r"(?:only|exclusively) (?:open to|available to|in|from|within)|"
    r"(?:candidates|applicants) (?:based|located|residing) in|"
    r"(?:can|able to) (?:work|hire) (?:remotely )?from|"
    r"(?:work|working|hire|hiring) from anywhere (?:in|within)|"
    r"(?:can )?work remotely (?:from|in|within))\s+([^!?\n]+?)(?:\.(?=\s|$)|[!?\n]|$)"
)
INDIA_EXCLUSION = r"\b(?:except|excluding|outside|not (?:available |eligible )?(?:in|from))\s+india\b"
LOCATION_PLACEHOLDER = r"(?:anywhere|global|unspecified|unknown|n/?a|tbd)?"
AMBIGUOUS_REMOTE_REGION = r"(?:asia|south asia|apac|asia pacific)(?: only)?"


class _DescriptionParser(HTMLParser):
    breaks = {"address", "article", "br", "div", "h1", "h2", "h3", "h4", "h5", "h6",
              "li", "p", "section", "tr", "ul", "ol"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = None

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"} and not self.hidden:
            self.hidden = tag
        if tag in self.breaks and not self.hidden:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = None
        if tag in self.breaks and not self.hidden:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _plain(value):
    parser = _DescriptionParser()
    parser.feed(unescape(_text(value)))
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)


def _object(value):
    return value if isinstance(value, dict) else {}


def _array(value):
    return value if isinstance(value, list) else []


def _http_url(value):
    try:
        parts = urlsplit(value)
        return parts.scheme in {"http", "https"} and bool(parts.hostname) and parts.username is None
    except ValueError:
        return False


def _bounded_int(config, key, default, maximum):
    value = config.get(key, default)
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"http.{key} must be an integer from 1 to {maximum}")
    return value


def _read(url, timeout, max_bytes):
    if not _http_url(url):
        raise ValueError(f"Invalid HTTP(S) feed URL: {url!r}")
    request = Request(url, headers={
        "User-Agent": "InternshipFinder/1.0",
        "Accept": "application/json, application/rss+xml, application/atom+xml, application/xml, text/html",
    })
    with urlopen(request, timeout=timeout) as response:
        body = response.read(max_bytes + 1)
    if len(body) > max_bytes:
        raise ValueError(f"Feed response exceeds {max_bytes} bytes")
    return body


def _rss_rows(body, url):
    # The importer only needs ordinary RSS/Atom and does not accept DTDs.
    if b"<!doctype" in body.replace(b"\0", b"").lower():
        raise ValueError("RSS/Atom feeds must not contain a doctype")
    root = ElementTree.fromstring(body)
    for entry in root.iter():
        if entry.tag.rsplit("}", 1)[-1] not in {"item", "entry"}:
            continue
        fields = {}
        for child in entry:
            key = child.tag.rsplit("}", 1)[-1]
            if key == "link":
                link = _text(child.get("href") or child.text)
                if link and child.get("rel", "alternate") == "alternate":
                    fields.setdefault("url", urljoin(url, link))
            else:
                fields[key] = "".join(child.itertext())
        fields["description"] = (
            fields.get("encoded") or fields.get("description")
            or fields.get("content") or fields.get("summary")
        )
        yield fields


class JobPostingMarkup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.chunks = None
        self.postings = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("type") == "application/ld+json":
            self.chunks = []

    def handle_data(self, data):
        if self.chunks is not None:
            self.chunks.append(data)

    def handle_endtag(self, tag):
        if tag != "script" or self.chunks is None:
            return
        content = "".join(self.chunks)
        self.chunks = None
        try:
            value = json.loads(content)
        except ValueError:
            return
        rows = value if isinstance(value, list) else _array(_object(value).get("@graph")) or [value]
        self.postings.extend(row for row in rows if _object(row).get("@type") == "JobPosting")


def _rows(source, provider, timeout, max_bytes, page_size, max_pages):
    if provider in {"json", "rss"}:
        if source.get("authorized") is not True:
            return
        url = _text(source.get("url"))
    elif provider in PUBLIC_FEEDS:
        url = PUBLIC_FEEDS[provider]
        if provider == "internscan" and source.get("scope") == "global":
            url = "https://internscan.vercel.app/api/active.json"
    else:
        board = _text(source.get("board"))
        if not re.fullmatch(r"[\w-]+", board, re.ASCII):
            raise ValueError(f"Invalid {provider} board: {board!r}")
        url = ENDPOINTS[provider].format(board=quote(board, safe=""))
        if provider == "lever" and source.get("region") == "eu":
            url = url.replace("api.lever.co", "api.eu.lever.co", 1)

    if provider == "lever":
        for page in range(max_pages):
            query = urlencode({"mode": "json", "skip": page * page_size, "limit": page_size})
            rows = json.loads(_read(f"{url}?{query}", timeout, max_bytes))
            if not isinstance(rows, list):
                raise ValueError("Expected a list of Lever postings")
            yield from rows
            if len(rows) < page_size:
                break
        return

    if provider == "smartrecruiters":
        for page in range(max_pages):
            query = urlencode({"limit": page_size, "offset": page * page_size})
            payload = json.loads(_read(f"{url}?{query}", timeout, max_bytes))
            rows = _object(payload).get("content")
            if not isinstance(rows, list):
                raise ValueError("Expected a list of SmartRecruiters postings")
            yield from rows
            if len(rows) < page_size:
                break
        return

    if provider == "unstop":
        pages = _bounded_int(source, "max_pages", min(3, max_pages), max_pages)
        for term in ("machine learning", "artificial intelligence", "cybersecurity", "data science", "deep learning"):
            for page in range(1, pages + 1):
                query = urlencode({
                    "opportunity": "internships", "per_page": 50, "searchTerm": term, "page": page,
                })
                payload = json.loads(_read(f"{url}?{query}", timeout, max_bytes))
                results = _object(_object(payload).get("data"))
                rows = results.get("data")
                if not isinstance(rows, list):
                    raise ValueError("Expected a list of Unstop postings")
                yield from rows
                last_page = results.get("last_page")
                if not rows or type(last_page) is not int or page >= last_page:
                    break
        return

    if provider == "himalayas":
        queries = source.get("queries", ["machine learning", "cybersecurity", "ai research", "agentic ai"])
        if not isinstance(queries, list) or not queries or any(not _text(term) for term in queries):
            raise ValueError("Himalayas queries must be a nonempty list of search terms")
        searches = [(term, "Intern,Part Time,Contractor,Temporary") for term in dict.fromkeys(queries)]
        if source.get("internship_search") is True:
            internship_terms = ("", "machine learning", "ai", "cybersecurity", "security", "research")
            searches = [(term, "Intern") for term in internship_terms] + searches
        for term, employment in searches:
            for page in range(1, max_pages + 1):
                params = {
                    "q": term, "country": "IN", "page": page,
                    "employment_type": employment,
                }
                if not term:
                    params = {key: value for key, value in params.items() if key != "q"}
                    params["sort"] = "recent"
                payload = _object(json.loads(_read_himalayas(f"{url}?{urlencode(params)}", timeout, max_bytes)))
                rows = payload.get("jobs")
                if not isinstance(rows, list):
                    raise ValueError("Expected a list of Himalayas postings")
                yield from rows
                offset, total = payload.get("offset"), payload.get("totalCount")
                if not rows or (type(offset) is int and type(total) is int and offset + len(rows) >= total):
                    break
        return

    try:
        body = _read(url, timeout, max_bytes)
    except HTTPError as error:
        if provider == "atrisi" and error.code in (404, 410):
            return
        raise
    if provider == "atrisi":
        parser = JobPostingMarkup()
        parser.feed(body.decode("utf-8"))
        parser.close()
        if not parser.postings:
            raise ValueError("ATRISI career page has no readable JobPosting metadata")
        yield from parser.postings
        return
    if provider in {"rss", "weworkremotely"}:
        yield from _rss_rows(body, url)
        return
    payload = json.loads(body)
    if (
        provider in GITHUB_INTERNSHIP_FEEDS
        or provider in {"remoteok", "workingnomads"}
        or (provider == "json" and isinstance(payload, list))
    ):
        rows = payload
    else:
        rows = _object(payload).get("jobs")
    if not isinstance(rows, list):
        raise ValueError(f"Expected a list of {provider} postings")
    yield from rows


def _read_himalayas(url, timeout, max_bytes):
    try:
        return _read(url, timeout, max_bytes)
    except HTTPError as error:
        if error.code != 429:
            raise
        retry_after = error.headers.get("Retry-After", "60") if error.headers else "60"
        if not retry_after.isdigit() or int(retry_after) > 60:
            raise
        sleep(max(1, int(retry_after)))
        return _read(url, timeout, max_bytes)


def _location(value):
    if isinstance(value, dict):
        return _text(value.get("name") or value.get("location"))
    return _text(value)


def _address(value):
    address = _object(value)
    address = _object(address.get("postalAddress", address))
    fields = ("addressLocality", "addressRegion", "addressCountry")
    return ", ".join(filter(None, (_text(address.get(field)) for field in fields)))


def _parse_unstop_timestamp(value):
    text = _text(value)
    if not text:
        return None
    match = UNSTOP_GMT_TIMESTAMP.fullmatch(text)
    if match:
        stamp, hours, minutes = match.groups()
        offset = f"{hours}:{minutes}" if hours and minutes else "+00:00"
        candidate = f"{stamp}{offset}"
    else:
        if not re.match(r"\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}", text):
            return None
        candidate = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", text.replace("Z", "+00:00"))
    try:
        published = datetime.fromisoformat(candidate)
    except (ValueError, OverflowError):
        return None
    if published.tzinfo is None:
        return None
    return published.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _remoteok_salary(row):
    low = row.get("salary_min")
    high = row.get("salary_max")
    low = low if type(low) is int and low > 0 else None
    high = high if type(high) is int and high > 0 else None
    if low and high:
        if low == high:
            return f"${low:,}/yr"
        if high < low:
            low, high = high, low
        return f"${low:,} - ${high:,}/yr"
    if low:
        return f"${low:,}/yr"
    if high:
        return f"${high:,}/yr"
    return ""


def _is_low_quality(title, company, description):
    if LOW_QUALITY_TITLE.search(title) or LOW_QUALITY_COMPANY.search(company):
        return True
    if LOW_QUALITY_DESCRIPTION.search(description):
        return True
    combined = f"{title}\n{description}"
    for match in LOW_QUALITY_FEE.finditer(combined):
        before = combined[max(0, match.start() - 48):match.start()]
        for sep in ("\n", ".", ";", ","):
            idx = before.rfind(sep)
            if idx != -1:
                before = before[idx + 1:]
        if not LOW_QUALITY_FEE_NEGATION.search(before):
            return True
    return False


def _published_at(row, provider):
    if provider in GITHUB_INTERNSHIP_FEEDS:
        epoch = row.get("date_posted")
        if type(epoch) in (int, float):
            try:
                return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")
            except (ValueError, OverflowError, OSError):
                pass
        return None
    if provider == "unstop":
        for field in ("approved_date", "updated_at"):
            parsed = _parse_unstop_timestamp(row.get(field))
            if parsed:
                return parsed
        return None
    if provider == "rss":
        value = row.get("pubDate") or row.get("published")
    else:
        value = row.get(PUBLICATION_FIELDS.get(provider))
    value = _text(value)
    if not value:
        return None
    try:
        if provider in {"atrisi", "internscan"} and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return datetime.fromisoformat(value).replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
        if provider in {"rss", "weworkremotely"} and row.get("pubDate"):
            published = parsedate_to_datetime(value)
        else:
            if not re.match(r"\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}", value):
                return None
            published = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if published.tzinfo is not None:
            return published.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        if provider == "remotive":
            return published.isoformat()
    except (ValueError, OverflowError):
        pass
    return None


def _provider_fields(row, provider, source=None):
    """Map provider fields to import fields before applying shared normalization."""
    if provider in GITHUB_INTERNSHIP_FEEDS:
        return {
            "company": row.get("company_name"), "title": row.get("title"), "url": row.get("url"),
            "locations": row.get("locations"), "employment": "internship",
        }
    if provider == "unstop":
        detail = _object(row.get("jobDetail"))
        mode = _text(detail.get("type")).casefold()
        workplace = {"wfh": "Remote", "hybrid": "Hybrid", "office": "Onsite"}.get(mode, "")
        cities = detail.get("locations") or row.get("locations")
        if isinstance(cities, str):
            cities = [cities]
        places = list(filter(None, map(_location, _array(cities))))
        location = ", ".join(places)
        url = _text(row.get("seo_url"))
        public_url = _text(row.get("public_url"))
        if not _http_url(url) and public_url:
            url = "https://unstop.com/" + public_url.lstrip("/")
        return {
            "company": _object(row.get("organisation")).get("name"), "title": row.get("title"),
            "url": url, "description": row.get("details"),
            "location": " - ".join(filter(None, (workplace, location))),
            "workplace": workplace, "employment": "internship",
        }
    if provider == "remoteok":
        tags = " ".join(_text(tag).replace("_", "-") for tag in _array(row.get("tags")))
        apply_url = _text(row.get("apply_url"))
        return {
            "title": row.get("position"),
            "company": row.get("company"),
            "description": row.get("description"),
            "location": row.get("location"),
            "url": row.get("url"),
            "apply_url": apply_url if _http_url(apply_url) else "",
            "salary": _remoteok_salary(row),
            "workplace": "remote",
            "employment": tags,
        }
    if provider == "workingnomads":
        return {
            "title": row.get("title"),
            "company": row.get("company_name"),
            "description": row.get("description"),
            "location": row.get("location"),
            "url": row.get("url"),
            "workplace": "remote",
        }
    if provider == "smartrecruiters":
        board = _text(_object(source).get("board"))
        raw_id = row.get("id")
        posting_id = _text(raw_id) or (str(raw_id) if type(raw_id) is int else "")
        url = (
            f"https://jobs.smartrecruiters.com/{quote(board, safe='')}/{quote(posting_id, safe='')}"
            if board and posting_id else ""
        )
        loc = _object(row.get("location"))
        location = _text(loc.get("fullLocation")) or ", ".join(
            filter(None, (_text(loc.get("city")), _text(loc.get("country"))))
        )
        if loc.get("remote") is True:
            workplace = "remote"
        elif loc.get("hybrid") is True:
            workplace = "hybrid"
        else:
            workplace = ""
        return {
            "title": row.get("name"),
            "company": _object(row.get("company")).get("name"),
            "url": url,
            "description": row.get("description"),
            "location": location,
            "country": loc.get("country"),
            "workplace": workplace,
            "employment": _object(row.get("typeOfEmployment")).get("label"),
            "experience": _object(row.get("experienceLevel")).get("label"),
        }
    if provider == "internscan":
        return {**row, "employment": "internship", "locations": _array(row.get("locations"))}
    if provider == "atrisi":
        organization = _object(row.get("hiringOrganization"))
        locations = row.get("jobLocation")
        locations = locations if isinstance(locations, list) else [locations]
        applicants = row.get("applicantLocationRequirements")
        applicants = applicants if isinstance(applicants, list) else [applicants]
        remote = row.get("jobLocationType") == "TELECOMMUTE"
        return {
            "title": row.get("title"), "company": organization.get("name"), "url": row.get("url"),
            "description": row.get("description"), "locations": [_address(item) for item in locations],
            "employment": "internship" if "INTERN" in _array(row.get("employmentType")) else "",
            "workplace": "remote" if remote else "",
            "eligibility": "india" if remote and any(
                _text(_object(place).get("name")).casefold() == "india" for place in applicants
            ) else "",
        }
    if provider == "greenhouse":
        return {
            "title": row.get("title"), "url": row.get("absolute_url"),
            "description": row.get("content"), "location": row.get("location"),
        }
    if provider == "lever":
        categories = _object(row.get("categories"))
        return {
            "title": row.get("text"), "url": row.get("hostedUrl") or row.get("applyUrl"),
            "description": "\n".join(filter(None, (
                _plain(row.get("descriptionPlain") or row.get("description")),
                *(_plain(f"{item.get('text', '')}\n{item.get('content', '')}")
                  for item in _array(row.get("lists")) if isinstance(item, dict)),
                _plain(row.get("additionalPlain") or row.get("additional")),
            ))),
            "location": categories.get("location"), "locations": categories.get("allLocations"),
            "employment": categories.get("commitment"), "workplace": row.get("workplaceType"),
            "country": row.get("country"),
        }
    if provider == "ashby":
        secondary = [_object(item) for item in _array(row.get("secondaryLocations"))]
        return {
            "title": row.get("title"), "url": row.get("jobUrl") or row.get("applyUrl"),
            "description": row.get("descriptionPlain") or row.get("descriptionHtml"),
            "location": row.get("location"),
            "locations": [_address(row.get("address")), *(_location(item) for item in secondary),
                          *(_address(item.get("address")) for item in secondary)],
            "employment": row.get("employmentType"),
            "workplace": row.get("workplaceType") or ("remote" if row.get("isRemote") is True else ""),
        }
    if provider == "remotive":
        return {
            "title": row.get("title"), "url": row.get("url"),
            "company": row.get("company_name"), "description": row.get("description"),
            "location": row.get("candidate_required_location"),
            "employment": _text(row.get("job_type")).replace("_", "-"), "workplace": "remote",
        }
    if provider == "jobicy":
        return {
            "title": row.get("jobTitle"), "url": row.get("url"), "company": row.get("companyName"),
            "description": row.get("jobDescription") or row.get("jobExcerpt"),
            "location": row.get("jobGeo"), "workplace": "remote",
            "eligibility": "worldwide" if _text(row.get("jobGeo")).casefold() == "anywhere" else "",
            "employment": " ".join(_text(kind) for kind in _array(row.get("jobType"))),
        }
    if provider == "himalayas":
        locations = [_text(place) for place in _array(row.get("locationRestrictions"))]
        locations = list(filter(None, locations))
        offsets = _array(row.get("timezoneRestrictions"))
        india = any(place.upper() in {"IN", "IND"} or re.search(INDIA, place, re.I) for place in locations)
        if (locations and not india) or (offsets and 5.5 not in offsets):
            eligibility = "restricted"
        elif india:
            eligibility = "india"
        elif row.get("locationRestrictions") == [] and row.get("timezoneRestrictions") == []:
            eligibility = "worldwide"
        else:
            eligibility = "uncertain"
        return {
            "title": row.get("title"), "url": row.get("guid"), "company": row.get("companyName"),
            "description": row.get("description") or row.get("excerpt"),
            "location": "; ".join(locations) or "Remote",
            "employment": row.get("employmentType"), "workplace": "remote", "eligibility": eligibility,
        }
    if provider == "weworkremotely":
        employer, separator, role = _text(row.get("title")).partition(": ")
        region = _text(row.get("region"))
        return {
            **row, "title": role if separator else employer, "company": employer if separator else "",
            "location": region, "employment": row.get("type"), "workplace": "remote",
            "eligibility": "worldwide" if region.casefold() in {"anywhere in the world", "worldwide", "anywhere"} else "",
        }
    return row


def _eligibility(location, workplace, title, description, explicit, country):
    location, workplace, title, description = (
        value.lower() for value in (location, workplace, title, description)
    )
    labels = f"{location} {workplace} {title}"
    if explicit == "restricted" or re.search(INDIA_EXCLUSION, f"{labels}\n{description}"):
        return "restricted"
    limits = re.findall(RESTRICTION, f"{location}\n{description}")
    if any(not re.search(f"{INDIA}|{WORLD}|anywhere in the world", limit)
           and not re.fullmatch(r"(?:anywhere|the world|worldwide)", limit.strip()) for limit in limits):
        return "restricted"
    office_days = re.search(
        r"\b(?:in-office days|days? (?:per week )?(?:in|at) (?:the |our )?office)\b", description
    )
    if re.search(r"\bhybrid\b", labels) or office_days or re.search(
        r"\bhybrid (?:role|position|work model|work arrangement|work schedule|working model)\b", description
    ):
        if re.search(BENGALURU, location) or explicit == "bengaluru-hybrid" or (
            office_days and re.search(BENGALURU, description[office_days.start():office_days.end() + 60])
        ):
            return "bengaluru-hybrid"
        return "restricted" if location else "uncertain"
    if re.search(PHYSICAL, labels):
        return "india-onsite" if (re.search(INDIA, location) or country.upper() == "IN") else "restricted"
    remote = re.search(r"\b(?:remote|virtual|distributed)\b", labels) or re.search(
        r"\b(?:work (?:fully )?remotely|(?:fully remote|remote-first) (?:role|position|team)|"
        r"(?:remote work|remote role|remote position) (?:from|in|within))\b", description,
    )
    if explicit == "india" or (remote and (
        re.search(INDIA, location) or any(re.search(INDIA, limit) for limit in limits) or country.upper() == "IN"
    )):
        return "india"
    if not remote and (re.search(INDIA, location) or country.upper() == "IN"):
        return "india-onsite"

    region = re.sub(MODE, "", location)
    region = re.sub(r"[\W_]+", " ", region).strip()
    worldwide_label = re.fullmatch(
        r"(?:world\s?wide|anywhere in the world)(?: anywhere)?", region
    )
    if remote and re.fullmatch(AMBIGUOUS_REMOTE_REGION, region):
        return "uncertain"
    if region and not worldwide_label and not re.fullmatch(LOCATION_PLACEHOLDER, region):
        return "restricted"
    if worldwide_label or explicit == "worldwide" or re.search(WORLD, description):
        return "worldwide"
    if country:
        return "india" if country.upper() == "IN" and remote else "restricted"
    if explicit == "bengaluru-hybrid":
        return explicit
    return "uncertain" if remote or explicit == "uncertain" else "restricted"


def _normalize(row, source, provider):
    if not isinstance(row, dict) or (provider == "ashby" and row.get("isListed") is False):
        return None
    if provider in GITHUB_INTERNSHIP_FEEDS and (
        row.get("active") is not True or row.get("is_visible") is False
    ):
        return None
    if provider == "remoteok" and (not _text(row.get("position")) or not _text(row.get("url"))):
        return None
    fields = _provider_fields(row, provider, source)
    title = _text(fields.get("title"))
    url = _text(fields.get("url") or fields.get("link"))
    company = _text(fields.get("company") or source.get("company") or source.get("board"))
    if not title or not company or not _http_url(url):
        return None
    description = fields["description"] if provider == "lever" else _plain(fields.get("description"))
    if _is_low_quality(title, company, description):
        return None
    role_evidence = title
    if GENERIC_INTERN_TITLE.search(title):
        role_evidence = f"{title} {description}"
    category = next(
        (name for name, pattern in ROLE_PATTERNS.items() if re.search(pattern, role_evidence, re.I)),
        "",
    )
    if not category:
        return None
    employment_text = _text(fields.get("employment"))
    employment = next(
        (name for name, pattern in EMPLOYMENT_PATTERNS.items()
         if re.search(pattern, f"{title} {employment_text}", re.I)),
        "unspecified",
    )
    locations = [_location(fields.get("location")), *map(_location, _array(fields.get("locations")))]
    location = "; ".join(dict.fromkeys(filter(None, locations)))
    eligibility = _eligibility(
        location, _text(fields.get("workplace")), "" if provider == "unstop" else title, description,
        _text(fields.get("eligibility")), _text(fields.get("country")),
    )
    job = {
        "url": url,
        "title": title,
        "company": company,
        "description": description,
        "location": location,
        "eligibility": eligibility,
        "employment": employment,
        "category": category,
        "published_at": _published_at(row, provider),
    }
    if provider == "remoteok":
        apply_url = _text(fields.get("apply_url"))
        if _http_url(apply_url):
            job["apply_url"] = apply_url
        salary = _text(fields.get("salary"))
        if salary:
            job["salary"] = salary
    if provider == "smartrecruiters":
        experience = _text(fields.get("experience"))
        if experience:
            job["experience"] = experience
    if provider == "unstop":
        if not fields["workplace"]:
            return None
        registration = _object(row.get("regnRequirements"))
        status = _text(registration.get("reg_status")).casefold()
        if status and status != "started":
            return None
        deadline = _text(registration.get("end_regn_dt") or row.get("end_date"))
        try:
            date = datetime.fromisoformat(deadline)
            if date.tzinfo is None:
                return None
            expires = date.timestamp()
        except (ValueError, OverflowError, OSError):
            return None
        if expires <= time():
            return None
        job["expires_at"] = expires
    if provider == "himalayas":
        expires = row.get("expiryDate")
        apply_url = _text(row.get("applicationLink"))
        if type(expires) not in (float, int) or expires <= time() or not _http_url(apply_url):
            return None
        job.update(expires_at=expires, apply_url=apply_url)
        updated = row.get("pubDate")
        if type(updated) in (float, int) and 0 < updated <= time():
            job["source_updated_at"] = datetime.fromtimestamp(updated, timezone.utc).isoformat()
    if provider == "weworkremotely" and row.get("expires_at"):
        try:
            expires = parsedate_to_datetime(row["expires_at"]).timestamp()
        except (ValueError, TypeError, OverflowError):
            return None
        if expires <= time():
            return None
        job["expires_at"] = expires
    return job


def fetch(config: Mapping) -> Iterable[dict[str, str | int | float | None]]:
    """Yield normalized postings using the configuration documented in README.md."""
    http = config.get("http", {})
    timeout = _bounded_int(http, "timeout_seconds", 10, 60)
    max_bytes = _bounded_int(http, "max_bytes", 8 * 1024 * 1024, 32 * 1024 * 1024)
    page_size = _bounded_int(http, "page_size", 100, 100)
    max_pages = _bounded_int(http, "max_pages", 20, 100)
    filters = config.get("filters", {})
    eligibility = set(filters.get("eligibility", DEFAULT_ELIGIBILITIES))
    employment = set(filters.get(
        "employment", {"internship", "apprenticeship", "part-time", "contract", "unspecified"},
    ))
    categories = set(filters.get("categories", ROLE_PATTERNS))
    for source in config.get("sources", []):
        if source.get("enabled") is False:
            continue
        provider = source.get("type")
        if provider not in {*ENDPOINTS, *PUBLIC_FEEDS, "json", "rss"}:
            raise ValueError(f"Unsupported source type: {provider!r}")
        deduplicate = provider == "unstop" or (
            provider == "himalayas" and source.get("internship_search") is True
        )
        seen_urls = set()
        for row in _rows(source, provider, timeout, max_bytes, page_size, max_pages):
            job = _normalize(row, source, provider)
            if (job and job["eligibility"] in eligibility and job["employment"] in employment
                    and job["category"] in categories):
                if deduplicate:
                    if job["url"] in seen_urls:
                        continue
                    seen_urls.add(job["url"])
                yield job
