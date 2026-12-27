"""Fetch public job boards and explicitly authorized import feeds."""

import json
import re
import zlib
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from html import unescape
from html.parser import HTMLParser
import random
from threading import BoundedSemaphore, Lock
from time import sleep, time
from urllib.parse import quote, urlencode, urljoin, urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from .classify import (
    _NGO_COMPANY_RE as _NGO_COMPANY_CHECK,
    compact_location,
    is_low_quality_listing,
    is_non_listing_text,
    pay_info,
)


ENDPOINTS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{board}",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{board}",
    "smartrecruiters": "https://api.smartrecruiters.com/v1/companies/{board}/postings",
    "rippling": "https://api.rippling.com/platform/api/ats/v1/board/{board}/jobs",
}
GITHUB_INTERNSHIP_FEEDS = {
    "simplify": "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json",
    "simplify2026": "https://raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/.github/scripts/listings.json",
    "simplify_newgrad": "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json",
    "vanshb03": "https://raw.githubusercontent.com/vanshb03/Summer2026-Internships/dev/.github/scripts/listings.json",
    "vanshb03_2027": "https://raw.githubusercontent.com/vanshb03/Summer2027-Internships/dev/.github/scripts/listings.json",
}
WEWORKREMOTELY_FEEDS = {
    "all": "https://weworkremotely.com/remote-jobs.rss",
    "programming": "https://weworkremotely.com/categories/remote-programming-jobs.rss",
    "fullstack": "https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss",
    "backend": "https://weworkremotely.com/categories/remote-back-end-programming-jobs.rss",
    "frontend": "https://weworkremotely.com/categories/remote-front-end-programming-jobs.rss",
    "devops": "https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss",
}
INTERNSHALA_DEFAULT_CATEGORIES = (
    "work-from-home-computer-science-internships",
    "work-from-home-web-development-internships",
    "work-from-home-software-development-internships",
    "work-from-home-artificial-intelligence-ai-internships",
    "work-from-home-cyber-security-internships",
    "work-from-home-machine-learning-internships",
    "work-from-home-data-science-internships",
    "work-from-home-generative-ai-internships",
    "work-from-home-natural-language-processing-nlp-internships",
    "work-from-home-computer-vision-internships",
    "work-from-home-network-security-internships",
    "work-from-home-ethical-hacking-internships",
    "work-from-home-python-django-internships",
    "work-from-home-backend-development-internships",
    "work-from-home-cloud-computing-internships",
    "work-from-home-data-engineering-internships",
    "work-from-home-devops-internships",
)
FREELANCER_DEFAULT_JOBS = (3, 9, 13, 31, 69, 95, 116, 500, 613, 759, 1031, 1087, 1977, 2164, 2376)
PUBLIC_FEEDS = {
    **GITHUB_INTERNSHIP_FEEDS,
    "eightythousandhours": "https://W6KM1UDIB3-dsn.algolia.net/1/indexes/jobs_prod/query",
    "remotive": "https://remotive.com/api/remote-jobs",
    "jobicy": "https://jobicy.com/api/v2/remote-jobs?count=100",
    "himalayas": "https://himalayas.app/jobs/api/search",
    "weworkremotely": "https://weworkremotely.com/remote-jobs.rss",
    "internscan": "https://internscan.vercel.app/in/api/active.json",
    "unstop": "https://unstop.com/api/public/opportunity/search-result",
    "atrisi": "https://atrisi.org/collaborate/ml-ai-intern",
    "remoteok": "https://remoteok.com/api",
    "workingnomads": "https://www.workingnomads.com/api/exposed_jobs/",
    "freelancer": "https://www.freelancer.com/api/projects/0.1/projects/active/",
    "reddit": "https://arctic-shift.photon-reddit.com/api/posts/search",
    "hackernews": "https://hn.algolia.com/api/v1/search_by_date",
    "mastodon": "https://mastodon.social/api/v1/timelines/tag/hiring",
    "lobsters": "https://lobste.rs/t/job.json",
    "internshala": "https://internshala.com/internships/",
    "jobspresso": "https://jobspresso.co/feed/?post_type=job_listing",
    "pythonorg": "https://www.python.org/jobs/feed/rss/",
    "arbeitnow": "https://www.arbeitnow.com/api/job-board-api",
    "jobscollider": "https://jobscollider.com/remote-jobs.rss",
    "fossjobs": "https://www.fossjobs.net/rss/all/",
    "nodesk": "https://nodesk.co/remote-jobs/index.xml",
    "cybersecurityjobsite": "https://www.cybersecurityjobsite.com/jobsrss/",
}
_80K_ALGOLIA_HEADERS = {
    "X-Algolia-Application-Id": "W6KM1UDIB3",
    "X-Algolia-API-Key": "d1d7f2c8696e7b36837d5ed337c4a319",
    "Content-Type": "application/json",
}
_80K_EXCLUDED_ROLE_TYPES = frozenset({"course", "funding", "volunteering", "prize"})
RSS_PROVIDERS = {
    "rss", "weworkremotely", "jobspresso", "pythonorg",
    "jobscollider", "fossjobs", "nodesk", "cybersecurityjobsite",
}
SOCIAL_AND_FREELANCE_PROVIDERS = {"reddit", "hackernews", "freelancer", "mastodon", "lobsters"}
ATS_PROVIDERS = {"greenhouse", "lever", "ashby", "smartrecruiters", "rippling"}
BLOCKED_PLATFORM_HOSTS = ("upwork.com",)
DEFAULT_ELIGIBILITIES = {"worldwide", "india", "uncertain", "bengaluru-hybrid"}
PUBLICATION_FIELDS = {
    "greenhouse": "first_published",
    "ashby": "publishedAt",
    "rippling": "publishedAt",
    "remotive": "publication_date",
    "jobicy": "pubDate",
    "weworkremotely": "pubDate",
    "jobspresso": "pubDate",
    "pythonorg": "pubDate",
    "jobscollider": "pubDate",
    "fossjobs": "pubDate",
    "nodesk": "pubDate",
    "cybersecurityjobsite": "pubDate",
    "json": "published_at",
    "internscan": "posted",
    "atrisi": "datePosted",
    "remoteok": "date",
    "workingnomads": "pub_date",
    "smartrecruiters": "releasedDate",
    "hackernews": "created_at",
    "mastodon": "created_at",
    "lobsters": "created_at",
}
ROLE_PATTERNS = {
    "llm-eval-rl": r"\b(?:rlvr|rlhf|post[\s-]?training|reward\s+model\w*|verifiable\s+rewards?|"
                   r"(?:ai|llm|model)\s+eval(?:uation)?s?|eval(?:uation)?s?\s+(?:engineer\w*|scientist|research\w*|lead|intern\w*)|"
                   r"benchmarks?\s+(?:engineer\w*|research\w*|design\w*|intern\w*)|"
                   r"(?:ai|llm|cybersecurity|security|agent)\s+benchmarks?|"
                   r"llm[\s-]?as[\s-]?a[\s-]?judge|automated\s+grad(?:er|ing)|trace\s+replay|"
                   r"alignment\s+(?:scientist|research\w*|engineer\w*|intern\w*)|"
                   r"(?:ai|frontier)\s+safety|autonomous\s+verification|"
                   r"(?:computer[\s-]?use|gui)\s+agents?|"
                   r"reinforcement\s+learning(?:\s+(?:engineer\w*|scientist|research\w*|intern\w*))?|"
                   r"red\s+team\w*\s+(?:attack\s+)?(?:research\w*|ai|llm|model))\b",
    "cybersecurity": r"\b(?:cyber[\s-]*security|cyber[\s-]*defense|"
                     r"(?:application|cloud|information|product|offensive|defensive|network|hardware|ai|platform)\s+security|"
                     r"security\s+(?:engineer\w*|analyst|consultant|research\w*|architect|auditor|specialist|intern\w*|apprentice\w*|operations)|"
                     r"appsec|infosec|devsecops|secops|grc\b|governance,?\s+risk|"
                     r"compliance\s+(?:engineer\w*|automation|architect)|"
                     r"red[\s-]*team\w*|blue[\s-]*team\w*|detection\s+engineer\w*|vulnerability\s+research\w*|"
                     r"penetration\s+test\w*|pentest\w*|threat\s+(?:intelligence|research\w*|detection|hunting|advisor)|"
                     r"incident\s+response|soc\s+(?:analyst|engineer\w*|intern)|"
                     r"cryptograph\w*|key\s+management|hardware\s+security|hsm\b|op[\s-]?tee)\b",
    "ai-agents": r"\b(?:ai|ml|ai/ml|mlops|gen[\s-]*ai|artificial\s+intelligence|machine\s+learning|deep\s+learning|"
                 r"applied\s+scientist|research\s+scientist\w*|research\s+engineer\w*|computer\s+vision|nlp|natural\s+language\s+processing|"
                 r"generative\s+ai|llms?|data\s+scien\w*|ai\s+agents?|agentic|multi[\s-]?agent|"
                 r"harness\s+engineering|model\s+context\s+protocol|\bmcp\b|rag\b|foundation\s+models?|"
                 r"model\s+training|robotics\s+research|inference\s+engineer\w*)\b",
    "software": r"\b(?:software (?:engineer\w*|develop\w*|architect\w*|intern\w*|apprentice\w*|consult\w*)|"
                r"full[\s-]*stack|front[\s-]*end|back[\s-]*end|"
                r"(?:web|mobile|app|ios|android|game|api|plugin|bot|wordpress|shopify|freelance|python|"
                r"javascript|typescript|react|node|php|java|ruby|go|golang|rust|flutter|cloud)\s+develop\w*|"
                r"web (?:engineer\w*|app(?:lication)?s?|scrap\w*|automation)|"
                r"mobile (?:engineer\w*|app(?:lication)?s?)|ios engineer\w*|android engineer\w*|"
                r"devops|sre|site reliability|platform engineer\w*|infrastructure engineer\w*|cloud engineer\w*|"
                r"systems? (?:engineer\w*|programm\w*)|embedded (?:engineer\w*|develop\w*|software)|"
                r"data engineer\w*|analytics engineer\w*|database (?:engineer\w*|develop\w*)|"
                r"api (?:integrat\w*|engineer\w*)|automation (?:engineer\w*|script\w*)|"
                r"qa (?:engineer\w*|automation)|test automation|sdet|blockchain|smart contract\w*|web3|"
                r"python|javascript|typescript|react(?:\.?js)?|next\.?js|vue(?:\.?js)?|angular|svelte|"
                r"node\.?js|django|flask|fastapi|golang|rust|kotlin|swift|flutter|react native|"
                r"c\+\+|c#|dotnet|\.net|ruby on rails|php|laravel|wordpress|shopify|graphql|postgresql|"
                r"programmer|coder|coding|saas|web scraper|chrome extension|browser extension|rest api)\b",
}
NON_TECH_TITLE = re.compile(
    r"\b(?:sales|account executive|business development|bdr|sdr|recruiter|recruiting|"
    r"talent acquisition|marketing|marketer|social media|video (?:editor|editing|creation|making|producer|production)|"
    r"reels|tiktok|youtube|scriptwriter|graphic design\w*|industrial design\w*|product rendering|"
    r"3d artist|animator|copywriter|content (?:writer|developer|creator|manager|assistant|specialist)|"
    r"customer success|customer support|virtual assistant|bookkeep\w*|accountant|human resources|"
    r"hr manager|legal counsel|paralegal|lawyer|attorney|investment banking|m&a|physician|nurse|"
    r"dentist|pharmacist|real estate|cold call\w*|appointment setter|commission[\s-]*only|"
    r"referral partner|girlfriend experience|illustration|mecha art|photography|translation|"
    r"voice actor|voice recording|transcription|podcast|tutor(?:ing)?|spokesperson|partnerships|"
    r"ads reviewer|product listing|biotechnology|pathology|wet lab|life sciences|genomics|"
    r"clinical trial|drilling engineer\w*|energy project engineer\w*|electrical engineering expert|"
    r"capital markets|private equity|retail store manager)\b",
    re.I,
)
REDDIT_FOR_HIRE_RE = re.compile(
    r"(?:\[\s*(?:for\s*hire|portfolio|offer|promo)\s*\]|\bfor\s+hire\b|\bopen\s+to\s+work\b|\bavailable\s+for\s+(?:hire|work)\b|"
    r"\blooking\s+for\s+(?:a\s+|an\s+|my\s+)?(?:job|work|clients|projects?|freelance\s+work|remote\s+(?:job|work|role|internship)|internship|role|opportunities)\b|"
    r"\bseeking\s+(?:a\s+|an\s+)?(?:job|work|role|internship|clients|opportunities)\b|\bhire\s+me\b|"
    r"\bi\s+(?:build|finish|create|design|develop|make|offer)\b|\bmy\s+(?:portfolio|services)\b|"
    r"\bposition\s+(?:has\s+been\s+)?filled\b|\bclosed\b)",
    re.I,
)
REDDIT_HIRING_RE = re.compile(
    r"(?:\[\s*hiring\s*\]|\bhiring\b|\blooking\s+for\s+(?:a|an|experienced|remote|freelance|part[\s-]*time|contract)?\s*"
    r"(?:[\w./+#-]+\s+){0,3}(?:dev(?:eloper)?s?|engineers?|programmers?|coders?|freelancers?|contractors?|interns?|specialists?|experts?)(?!\s*(?:roles?|positions?|jobs?|internships?|opportunities)\b)|"
    r"\bneed\s+(?:a|an)\s+(?:[\w./+#-]+\s+){0,3}(?:dev(?:eloper)?s?|engineers?|programmers?|coders?|freelancers?|website|web\s+app|script|scraper|bot|api)|"
    r"\b(?:dev(?:eloper)?|engineer|programmer|freelancer)\s+needed\b|"
    r"\bseeking\s+(?:a|an)?\s*(?:[\w./+#-]+\s+){0,2}(?:dev(?:eloper)?s?|engineers?|freelancers?|contractors?)(?!\s*(?:roles?|positions?|jobs?|internships?|opportunities)\b)|"
    r"\bpaid\s+(?:remote\s+)?(?:internship|gig|project|contract|task)\b)",
    re.I,
)
MASTODON_SEEKER_RE = re.compile(
    r"(?:#forhire|#opentowork|\bopen\s+to\s+work\b|\blooking\s+for\s+(?:a\s+|my\s+next\s+)?(?:job|role|work|clients|internship)\b|"
    r"\bseeking\s+(?:a\s+|my\s+next\s+)?(?:job|role|work|internship)\b|\bavailable\s+for\s+(?:hire|work|freelance)\b|"
    r"\bhire\s+me\b|\bi(?:'m| am)\s+a\s+freelance\b)",
    re.I,
)
MASTODON_HIRING_RE = re.compile(
    r"(?:\bhiring\b|\bwe(?:'re| are)\s+(?:looking\s+for|seeking|recruiting)\b|\bopen\s+(?:role|position)\b|"
    r"\bapply\s+(?:here|now|at)\b|\b(?:remote|freelance|contract)\s+(?:job|role|position|opportunity|gig)\b|"
    r"\binternship\b|\bcontract\s+role\b)",
    re.I,
)
PROJECT_BUDGET_RE = re.compile(
    r"(?:\b(?:budget|fixed(?:\s+price)?|paying|pay|compensation|bounty|price|offering)\s*(?:is|of|:|-|–)?\s*"
    r"(?P<c1>us\$|\$|₹|€|£|\busd\b|\binr\b|\beur\b|\bgbp\b)\s*"
    r"(?P<a1>\d+(?:,\d{2,3})*(?:\.\d+)?)(?!\d|\.\d|,\d)"
    r"(?:\s*(?:-|–|to)\s*(?:us\$|\$|₹|€|£)?\s*(?P<a2>\d+(?:,\d{2,3})*(?:\.\d+)?)(?!\d|\.\d|,\d))?"
    r"(?!\s*(?:/|per\s+(?:hr|hour|mo|month|yr|year|wk|week)|hourly|monthly|annually|yearly|"
    r"k\b|m\b|b\b|million|billion|%|(?:-|–|to)\s*(?:us\$|\$|₹|€|£)?\s*\d))|"
    r"(?P<c2>us\$|\$|₹|€|£)\s*(?P<b1>\d+(?:,\d{2,3})*)(?!\d|\.\d|,\d)"
    r"(?:\s*(?:-|–|to)\s*(?:us\$|\$|₹|€|£)?\s*(?P<b2>\d+(?:,\d{2,3})*)(?!\d|\.\d|,\d))?"
    r"(?!\s*(?:/|per\s+(?:hr|hour|mo|month|yr|year|wk|week)|hourly|monthly|annually|yearly|"
    r"k\b|m\b|b\b|million|billion|%))"
    r"\s*(?:fixed|flat|total|budget|project|bounty)\b)",
    re.I,
)
GENERIC_INTERN_TITLE = re.compile(
    r"\b(?:software|data|developer|summer|winter|spring|fall|graduate|student|"
    r"science|research|engineering|technical|analyst|security|cyber|ai|ml)"
    r"(?:\s+(?:engineer(?:ing)?|developer|development|scien(?:ce|tist)|analyst|research|technical|20\d{2}))?"
    r"\s+(?:intern(?:ship)?|apprentice(?:ship)?)\b",
    re.I,
)
UNSTOP_GMT_TIMESTAMP = re.compile(
    r"^(\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)\s*(?:GMT|UTC)(?:([+-]\d{2}):?(\d{2}))?$"
)
_INTERNSHALA_URL_EPOCH_RE = re.compile(r"(?<!\d)(\d{10})$")
_INTERNSHALA_REL_TIME_RE = re.compile(
    r"\b(?:"
    r"(?P<just>just\s+now|today)|"
    r"(?P<yesterday>yesterday)|"
    r"(?P<few_min>few\s+minutes?\s+ago)|"
    r"(?P<few_hr>few\s+hours?\s+ago)|"
    r"(?P<thirty_plus>30\+\s*days?\s+ago)|"
    r"(?P<num>\d+)\s*(?P<unit>min(?:ute)?s?|hrs?|hours?|days?|weeks?|months?)\s+ago"
    r")\b",
    re.I,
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
MODE = r"\b(?:remote|virtual|distributed|home[\s-]?based|hybrid|on[\s-]?site|in[\s-]?office)\b"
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

_ROLE_RE = {name: re.compile(pattern, re.I) for name, pattern in ROLE_PATTERNS.items()}
_URL_RE = re.compile(r"https?://\S+", re.I)
_EXPLICIT_SOFTWARE_TITLE_RE = re.compile(
    r"\b(?:full[\s-]*stack|front[\s-]*end|back[\s-]*end|frontend|backend|web\s+dev\w*|mobile|"
    r"ios|android|wordpress|shopify|webflow|woocommerce|devops|sre|qa\b|sdet|blockchain|web3|"
    r"react|next\.?js|vue|angular|node\.?js|django|flask|fastapi|laravel|php|ruby|rails|flutter)\b",
    re.I,
)
_DESC_SPECIALIZED_RE = {
    "llm-eval-rl": re.compile(
        r"\b(?:"
        r"rlvr|verifiable\s+rewards?|llm[\s-]?as[\s-]?a[\s-]?judge|trace\s+replay|"
        r"post[\s-]?training|rlhf|reward\s+model(?:ing|s)?|policy\s+gradients?|"
        r"(?:build|design|develop|create|own|run)\w*\s+(?:[\w-]+\s+){0,3}(?:llm|ai|model|agent)\s+(?:eval(?:uation)?s?|benchmarks?)|"
        r"evaluation\s+harness|automated\s+grad(?:er|ing)\s+(?:pipeline|system|suite|framework)|"
        r"frontier\s+(?:ai\s+)?safety|ai\s+alignment\s+research|"
        r"computer[\s-]?use\s+agents?"
        r")\b",
        re.I,
    ),
    "cybersecurity": re.compile(
        r"\b(?:(?:application|cloud|information|product|offensive|defensive|network|hardware)\s+security|"
        r"security\s+(?:engineer\w*|analyst|consultant|research\w*|architect|auditor|intern\w*|apprentice\w*|operations)|"
        r"cyber[\s-]*security\s+(?:intern\w*|engineer\w*|analyst|research\w*|operations|specialist|consultant|role|position|team)|"
        r"appsec|infosec|devsecops|secops|grc\b|oscal\b|opa\s+rego|nist\s+(?:sp\s+)?800[\s-]?53|"
        r"red[\s-]*team\w*|blue[\s-]*team\w*|"
        r"detection\s+engineer\w*|vulnerability\s+research\w*|penetration\s+test\w*|"
        r"threat\s+(?:intelligence|research\w*|detection|hunting)|incident\s+response|"
        r"malware\s+analysis|soc\s+(?:analyst|intern)|hardware\s+security\s+module)\b",
        re.I,
    ),
    "ai-agents": re.compile(
        r"\b(?:"
        r"(?:build|develop|design|train|fine[\s-]?tun\w*|deploy|optimize|implement|research|work\s+on|assist\s+with|support|evaluate|create)(?:ing)?\s+"
        r"(?:[\w-]+\s+){0,3}"
        r"(?:machine\s+learning|deep\s+learning|computer\s+vision|natural\s+language\s+processing|"
        r"neural\s+networks?|foundation\s+models?|llms?|ai\s+agents?|multi[\s-]?agent|ml\s+models?|ai\s+models?|ml\s+pipelines?|ai\s+pipelines?)|"
        r"(?:machine\s+learning|deep\s+learning|computer\s+vision|nlp|natural\s+language\s+processing)\s+"
        r"(?:intern\w*|engineer\w*|scientist|research\w*|models?|pipelines?|inference|datasets?|algorithms?|systems?|role|position|team)|"
        r"mlops|model\s+context\s+protocol|harness\s+engineering|"
        r"model\s+training|"
        r"fine[\s-]?tun(?:e|ing)\s+(?:llms?|models?)|"
        r"llm\s+(?:training|inference|fine[\s-]?tuning)|"
        r"(?:ai|ml)\s+(?:research|engineer\w*|scientist|models?|pipelines?|inference)|"
        r"data\s+scien(?:ce|tist)\s+(?:intern|role|position|models?|pipelines?))\b",
        re.I,
    ),
}
_ML_INCIDENTAL_BEFORE_RE = re.compile(
    r"\b(?:about\s+us|who\s+we\s+are|our\s+mission|our\s+company|company\s+overview|"
    r"exposure\s+to|familiarity\s+with|interest\s+in|passion\s+for|curiosity\s+(?:about|in)|"
    r"awareness\s+of|understanding\s+of|powered\s+by|using|leveraging|leverages|uses|"
    r"utilizing|utilizes|bonus|nice\s+to\s+have|preferred|plus\s*:|"
    r"(?:work(?:ing)?|collaborat\w+|partner\w*)\s+(?:with|alongside))\b",
    re.I,
)
_ML_INCIDENTAL_AFTER_RE = re.compile(
    r"\b(?:concepts?|is\s+a\s+plus|a\s+plus|nice\s+to\s+have|preferred|optional|bonus)\b",
    re.I,
)
_PRIOR_INTERNSHIP_BEFORE_RE = re.compile(
    r"\b(?:prior|previous|past|former|including|includes?|excluding|excludes?|not\s+including)\b",
    re.I,
)
_EMPLOYMENT_RE = {name: re.compile(pattern, re.I) for name, pattern in EMPLOYMENT_PATTERNS.items()}
_NON_INDIA_GEO = (
    r"(?:u\.s\.a?\.?|usa?|united\s+states|u\.k\.?|uk|united\s+kingdom|canada|"
    r"europe|eu|emea|latam|australia|germany|france|spain|ireland|netherlands|"
    r"va|md|pa|nc|de|nj|dc|tx|ca|ny|fl|il|wa|ma|ga|oh|co|az|mi|mn|mo|wi|tn|ut|"
    r"nv|ct|nh|vt|ri|sc|al|ky|la|ks|ia|ne|nm|id|mt|wy|sd|nd|wv|ak|hi)"
)
_GEO_RESTRICTION_CLAUSE_RE = re.compile(
    rf"(?:"
    rf"\bremote\s+(?:in|within|from)\s+(?:the\s+)?{_NON_INDIA_GEO}(?!\w)|"
    rf"\banywhere\s+in\s+(?:the\s+)?(?:u\.s\.a?\.?|usa?|united\s+states|u\.k\.?|uk|united\s+kingdom|canada|europe|eu|emea|latam|australia)(?!\w)|"
    rf"\b(?:mid[\s-]?atlantic|north\s+central|northeast|southeast|midwest|pacific\s+northwest)\s+region\b|"
    rf"\b(?:us|u\.s\.|usa|uk|u\.k\.|eu|canada)\s+only\b"
    rf")",
    re.I,
)
_TITLE_REMOTE_REGION_RE = re.compile(
    r"(?:"
    r"\bremote\s*[-,:/(]\s*(?:the\s+)?(?:u\.s\.a?\.?|usa?|united\s+states|u\.k\.?|uk|united\s+kingdom|canada|eu|europe|emea|latam|australia)(?!\w)|"
    r"\b(?:u\.s\.a?\.?|usa?|u\.k\.?|uk|canada|eu|europe|emea|latam|australia)\s+remote\b|"
    r"(?:[-\u2013\u2014,|/(]\s*)(?:u\.s\.a?\.?|usa?|united\s+states|u\.k\.?|uk|united\s+kingdom|canada|eu|europe|emea|latam|australia|germany|france|spain|ireland|netherlands|poland|brazil|mexico)\s*\)?\s*$"
    r")",
    re.I,
)
_CLEARANCE_RESTRICTION_RE = re.compile(
    r"\b(?:"
    r"itar|"
    r"sc[\s-]+(?:cleared|clearance)|"
    r"(?:active\s+)?(?:secret|top\s+secret|ts/sci)\s+clearance|"
    r"security\s+clearance|"
    r"u\.?s\.?\s+citizen(?:ship)?|"
    r"u\.?s\.?\s+person"
    r")\b",
    re.I,
)
_CLEARANCE_NEGATION_RE = re.compile(
    r"\b(?:no|without|not\s+(?:require|required|need|needed)|never\s+require)\s+(?:a\s+|an\s+|active\s+)?$",
    re.I,
)
_BENEFITS_ONLY_CONTEXT_RE = re.compile(
    r"\b(?:401\s*\(?k\)?|benefits?|medical|dental|vision|health\s+insurance|hsa|fsa|pto|holidays?|payroll|w-?2)\b",
    re.I,
)
_WORLD_RE = re.compile(WORLD)
_INDIA_RE = re.compile(INDIA)
_BENGALURU_RE = re.compile(BENGALURU)
_MODE_RE = re.compile(MODE)
_PHYSICAL_RE = re.compile(PHYSICAL)
_RESTRICTION_RE = re.compile(RESTRICTION)
_INDIA_EXCLUSION_RE = re.compile(INDIA_EXCLUSION)
_LOCATION_PLACEHOLDER_RE = re.compile(LOCATION_PLACEHOLDER)
_AMBIGUOUS_REMOTE_REGION_RE = re.compile(AMBIGUOUS_REMOTE_REGION)
_WORLD_OR_INDIA_RE = re.compile(f"{INDIA}|{WORLD}|anywhere in the world")
_WORLD_ONLY_RE = re.compile(r"^(?:anywhere|the\s+world|world[\s-]?wide)\b")
_WORLDWIDE_LABEL_RE = re.compile(r"(?:world\s?wide|anywhere in the world)(?: anywhere)?")
_NON_WORD_RE = re.compile(r"[\W_]+")
_OFFICE_DAYS_RE = re.compile(r"\b(?:in-office days|days? (?:per week )?(?:in|at) (?:the |our )?office)\b")
_HYBRID_LABEL_RE = re.compile(r"\bhybrid\b")
_HYBRID_DESC_RE = re.compile(r"\bhybrid (?:role|position|work model|work arrangement|work schedule|working model)\b")
_REMOTE_LABEL_RE = re.compile(r"\b(?:remote|virtual|distributed|home[\s-]?based)\b")
_MULTI_REGION_GLOBAL_RE = re.compile(r"\bapac\b.*\b(?:emea|latam|usa|americas|europe)\b|\b(?:emea|latam|usa|americas|europe)\b.*\bapac\b", re.I)
_REMOTE_DESC_RE = re.compile(
    r"\b(?:work (?:fully )?remotely|(?:fully remote|remote-first) (?:role|position|team)|"
    r"(?:remote work|remote role|remote position) (?:from|in|within))\b"
)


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


def _is_blocked_platform(value):
    if not isinstance(value, str) or not value:
        return False
    try:
        host = (urlsplit(value).hostname or "").lower()
    except ValueError:
        return False
    return any(host == blocked or host.endswith(f".{blocked}") for blocked in BLOCKED_PLATFORM_HOSTS)


def _extract_project_budget(text):
    if not text:
        return ""
    match = PROJECT_BUDGET_RE.search(text)
    if not match:
        return ""
    currency = (match.group("c1") or match.group("c2") or "").strip()
    low = match.group("a1") or match.group("b1") or ""
    high = match.group("a2") or match.group("b2") or ""
    if not low:
        return ""
    try:
        low_num = float(low.replace(",", ""))
    except ValueError:
        return ""
    if low_num <= 0 or low_num > 500_000:
        return ""
    cur_norm = currency.upper()
    prefix = {"US$": "$", "USD": "$", "INR": "₹", "EUR": "€", "GBP": "£"}.get(cur_norm, currency)
    if high:
        return f"{prefix}{low}-{prefix}{high}"
    return f"{prefix}{low}"


def _extract_external_url(html_or_text, *, skip_hosts=()):
    for match in re.finditer(r'https?://[^\s<>"\')]+', html_or_text or ""):
        candidate = match.group(0).rstrip(".,;:!?)")
        if not _http_url(candidate) or _is_blocked_platform(candidate):
            continue
        host = (urlsplit(candidate).hostname or "").lower()
        if any(host == skip or host.endswith(f".{skip}") for skip in skip_hosts):
            continue
        return candidate
    return ""


def _bounded_int(config, key, default, maximum):
    value = config.get(key, default)
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"http.{key} must be an integer from 1 to {maximum}")
    return value


def _decompress_bounded(data, encoding, max_bytes):
    if encoding == "gzip":
        decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    elif encoding == "deflate":
        decompressor = zlib.decompressobj()
    else:
        return data
    out = decompressor.decompress(data, max_bytes + 1)
    if len(out) > max_bytes or decompressor.unconsumed_tail:
        raise ValueError(f"Feed response exceeds {max_bytes} bytes")
    tail = decompressor.flush(max_bytes + 1 - len(out))
    out += tail
    if len(out) > max_bytes:
        raise ValueError(f"Feed response exceeds {max_bytes} bytes")
    return out


_HOST_SEMAPHORES_LOCK = Lock()
_HOST_SEMAPHORES: dict[str, BoundedSemaphore] = {}
_PER_HOST_CONCURRENCY = 8


def _host_semaphore(url):
    host = (urlsplit(url).hostname or "").lower()
    if not host or host in {"127.0.0.1", "localhost", "::1"}:
        return None
    with _HOST_SEMAPHORES_LOCK:
        sem = _HOST_SEMAPHORES.get(host)
        if sem is None:
            sem = BoundedSemaphore(_PER_HOST_CONCURRENCY)
            _HOST_SEMAPHORES[host] = sem
        return sem


def _read(url, timeout, max_bytes, *, user_agent=None, data=None, headers=None):
    if not _http_url(url):
        raise ValueError(f"Invalid HTTP(S) feed URL: {url!r}")
    req_headers = {
        "User-Agent": user_agent or "InternshipFinder/2.0 (Mozilla/5.0 compatible)",
        "Accept": "application/json, application/rss+xml, application/atom+xml, application/xml, text/html, */*",
        "Accept-Encoding": "gzip, deflate",
    }
    if headers:
        req_headers.update(headers)
    request = Request(url, data=data, headers=req_headers)
    sem = _host_semaphore(url)
    for attempt in range(3):
        if sem is not None:
            sem.acquire()
        try:
            with urlopen(request, timeout=timeout) as response:
                encoding = ""
                headers = getattr(response, "headers", None)
                if headers is not None and hasattr(headers, "get"):
                    encoding = (headers.get("Content-Encoding") or "").strip().lower()
                body = response.read(max_bytes + 1)
            break
        except HTTPError:
            raise
        except (TimeoutError, URLError, HTTPException):
            if attempt == 2:
                raise
            sleep((0.6 * (attempt + 1)) + random.uniform(0.2, 1.0))
        finally:
            if sem is not None:
                sem.release()
    if len(body) > max_bytes:
        raise ValueError(f"Feed response exceeds {max_bytes} bytes")
    if encoding in {"gzip", "deflate"}:
        body = _decompress_bounded(body, encoding, max_bytes)
    elif body[:2] == b"\x1f\x8b":
        body = _decompress_bounded(body, "gzip", max_bytes)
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


class _InternshalaParser(HTMLParser):
    """Extract structured internship cards from Internshala listing pages."""

    _VOID_TAGS = {
        "area", "base", "br", "col", "embed", "hr", "img",
        "input", "link", "meta", "param", "source", "track", "wbr",
    }

    def __init__(self, base_url):
        super().__init__()
        self.base_url = base_url
        self.cards = []
        self._card = None
        self._card_depth = 0
        self._capture = None
        self._capture_depth = 0
        self._buf = []

    def _has_class(self, attrs_dict, token):
        return token in attrs_dict.get("class", "").split()

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)
        is_void = tag in self._VOID_TAGS
        if self._card is None:
            if tag == "div" and self._has_class(attrs_dict, "individual_internship"):
                href = _text(attrs_dict.get("data-href"))
                self._card = {
                    "title": "",
                    "url": urljoin(self.base_url, href) if href else "",
                    "company": "",
                    "location": "",
                    "pay": "",
                    "duration": "",
                    "about": "",
                    "skills": [],
                    "statuses": [],
                }
                self._card_depth = 1
            return

        if not is_void:
            self._card_depth += 1
        if self._capture is not None:
            if not is_void:
                self._capture_depth += 1
            return

        if is_void:
            return
        if tag == "a" and self._has_class(attrs_dict, "job-title-href"):
            href = _text(attrs_dict.get("href"))
            if href:
                self._card["url"] = urljoin(self.base_url, href)
            self._start_capture("title")
        elif tag == "p" and self._has_class(attrs_dict, "company-name"):
            self._start_capture("company")
        elif tag == "div" and self._has_class(attrs_dict, "locations"):
            self._start_capture("location")
        elif tag == "span" and self._has_class(attrs_dict, "stipend"):
            self._start_capture("pay")
        elif tag == "div" and self._has_class(attrs_dict, "about_job"):
            self._start_capture("about")
        elif tag == "div" and self._has_class(attrs_dict, "job_skill"):
            self._start_capture("skill")
        elif tag in {"div", "span"} and any(
            cls.startswith("status-") or cls == "status_container"
            for cls in attrs_dict.get("class", "").split()
        ):
            self._start_capture("status")

    def _start_capture(self, field):
        self._capture = field
        self._capture_depth = 1
        self._buf = []

    def handle_data(self, data):
        if self._capture is not None:
            self._buf.append(data)

    def handle_endtag(self, tag):
        if self._card is None or tag in self._VOID_TAGS:
            return
        if self._capture is not None:
            self._capture_depth -= 1
            if self._capture_depth == 0:
                value = " ".join("".join(self._buf).split())
                if value:
                    if self._capture == "skill":
                        self._card["skills"].append(value)
                    elif self._capture == "status":
                        self._card["statuses"].append(value)
                    elif not self._card[self._capture]:
                        self._card[self._capture] = value
                self._capture = None
                self._buf = []
        self._card_depth -= 1
        if self._card_depth == 0:
            if self._card["title"] and self._card["url"]:
                self.cards.append(self._card)
            self._card = None


def _rows(source, provider, timeout, max_bytes, page_size, max_pages):
    if provider in {"json", "rss"}:
        if source.get("authorized") is not True:
            return
        url = _text(source.get("url"))
    elif provider in PUBLIC_FEEDS:
        url = PUBLIC_FEEDS[provider]
        if provider == "internscan" and source.get("scope") == "global":
            url = "https://internscan.vercel.app/api/active.json"
        elif provider == "weworkremotely":
            feed_name = _text(source.get("feed")) or "all"
            if feed_name not in WEWORKREMOTELY_FEEDS:
                raise ValueError(f"Unsupported We Work Remotely feed: {feed_name!r}")
            url = WEWORKREMOTELY_FEEDS[feed_name]
        elif provider == "remotive":
            category = _text(source.get("category"))
            if category:
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", category):
                    raise ValueError(f"Invalid Remotive category: {category!r}")
                url = f"{url}?{urlencode({'category': category})}"
        elif provider == "jobicy":
            params = {}
            industry = _text(source.get("industry"))
            tag = _text(source.get("tag"))
            geo = _text(source.get("geo"))
            if industry:
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", industry):
                    raise ValueError(f"Invalid Jobicy industry: {industry!r}")
                params["industry"] = industry
            if tag:
                if not re.fullmatch(r"[A-Za-z0-9_.+-]{1,64}", tag):
                    raise ValueError(f"Invalid Jobicy tag: {tag!r}")
                params["tag"] = tag
            if geo:
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", geo):
                    raise ValueError(f"Invalid Jobicy geo: {geo!r}")
                params["geo"] = geo
            if params:
                url = f"{url}&{urlencode(params)}"
    else:
        board = _text(source.get("board"))
        if not re.fullmatch(r"[\w-]+", board, re.ASCII):
            raise ValueError(f"Invalid {provider} board: {board!r}")
        url = ENDPOINTS[provider].format(board=quote(board, safe=""))
        if provider == "lever" and source.get("region") == "eu":
            url = url.replace("api.lever.co", "api.eu.lever.co", 1)

    if provider == "eightythousandhours":
        pages = _bounded_int(source, "max_pages", min(3, max_pages), max_pages)
        facet_filters = [["tags_location_80k:Remote, Global", "tags_country:India"]]
        for page in range(pages):
            payload_body = json.dumps({
                "hitsPerPage": 200,
                "page": page,
                "facetFilters": facet_filters,
            }).encode("utf-8")
            resp = _object(json.loads(_read(url, timeout, max_bytes, data=payload_body, headers=_80K_ALGOLIA_HEADERS)))
            hits = resp.get("hits")
            if not isinstance(hits, list):
                raise ValueError("Expected a list of 80,000 Hours postings")
            for hit in hits:
                if isinstance(hit, dict):
                    yield hit
            nb_pages = resp.get("nbPages")
            if not hits or (type(nb_pages) is int and page + 1 >= nb_pages):
                break
        return

    if provider == "lever":
        lever_pages = _bounded_int(source, "max_pages", min(6, max_pages), max_pages)
        for page in range(lever_pages):
            query = urlencode({"mode": "json", "skip": page * page_size, "limit": page_size})
            rows = json.loads(_read(f"{url}?{query}", timeout, max_bytes))
            if not isinstance(rows, list):
                raise ValueError("Expected a list of Lever postings")
            yield from rows
            if len(rows) < page_size:
                break
        return

    if provider == "smartrecruiters":
        sr_pages = _bounded_int(source, "max_pages", min(5, max_pages), max_pages)
        for page in range(sr_pages):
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
        terms = source.get(
            "queries",
            ("machine learning", "artificial intelligence", "cybersecurity", "data science", "deep learning"),
        )
        if not isinstance(terms, (list, tuple)) or not terms or any(not _text(term) for term in terms):
            raise ValueError("Unstop queries must be a nonempty list of search terms")
        extra_queries = source.get("extra_queries")
        if extra_queries is not None:
            if not isinstance(extra_queries, (list, tuple)) or any(not _text(term) for term in extra_queries):
                raise ValueError("Unstop extra_queries must be a list of nonempty search terms")
            terms = [*terms, *extra_queries]
        for term in dict.fromkeys(_text(t) for t in terms):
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
        pages = _bounded_int(source, "max_pages", max_pages, max_pages)
        searches = [(term, "Intern,Part Time,Contractor,Temporary") for term in dict.fromkeys(queries)]
        if source.get("internship_search") is True:
            internship_terms = ("", "machine learning", "ai", "cybersecurity", "security", "research")
            searches = [(term, "Intern") for term in internship_terms] + searches
        for term, employment in searches:
            for page in range(1, pages + 1):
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

    if provider == "freelancer":
        limit = _bounded_int(source, "limit", 60, 100)
        job_ids = source.get("jobs", list(FREELANCER_DEFAULT_JOBS))
        if not isinstance(job_ids, list) or not job_ids or any(type(j) is not int or j <= 0 for j in job_ids):
            raise ValueError("Freelancer jobs must be a nonempty list of positive integers")
        params = [
            ("limit", str(limit)),
            ("full_description", "true"),
            ("job_details", "true"),
            *(("jobs[]", str(job_id)) for job_id in job_ids),
        ]
        payload = json.loads(_read(f"{url}?{urlencode(params)}", timeout, max_bytes))
        rows = _object(_object(payload).get("result")).get("projects")
        if not isinstance(rows, list):
            raise ValueError("Expected a list of Freelancer projects")
        yield from rows
        return

    if provider == "reddit":
        subreddit = _text(source.get("subreddit"))
        if not re.fullmatch(r"[A-Za-z0-9_]{2,32}", subreddit):
            raise ValueError(f"Invalid Reddit subreddit: {subreddit!r}")
        limit = _bounded_int(source, "limit", 100, 100)
        params = {"subreddit": subreddit, "limit": limit, "sort": "desc"}
        title_filter = _text(source.get("title_filter"))
        if title_filter:
            try:
                body = _read_reddit(f"{url}?{urlencode({**params, 'title': title_filter})}", timeout, max_bytes)
            except HTTPError as error:
                if error.code != 422:
                    raise
                body = _read_reddit(f"{url}?{urlencode(params)}", timeout, max_bytes)
        else:
            body = _read_reddit(f"{url}?{urlencode(params)}", timeout, max_bytes)
        payload = json.loads(body)
        rows = _object(payload).get("data")
        if not isinstance(rows, list):
            raise ValueError("Expected a list of Reddit posts")
        yield from rows
        return

    if provider == "hackernews":
        mode = _text(source.get("mode")) or "hiring"
        if mode not in {"hiring", "freelancer"}:
            raise ValueError(f"Unsupported Hacker News mode: {mode!r}")
        story_query = "Who is hiring" if mode == "hiring" else "Seeking freelancer"
        story_params = urlencode({
            "query": story_query,
            "tags": "story,author_whoishiring",
            "hitsPerPage": 5,
        })
        stories = _object(json.loads(_read(f"{url}?{story_params}", timeout, max_bytes))).get("hits")
        if not isinstance(stories, list):
            raise ValueError("Expected a list of Hacker News stories")
        expected_phrase = "who is hiring" if mode == "hiring" else "seeking freelancer"
        target_story = next(
            (s for s in stories if isinstance(s, dict) and expected_phrase in _text(s.get("title")).lower()),
            None,
        )
        if not target_story or not _text(str(target_story.get("objectID", ""))):
            return
        story_id = str(target_story["objectID"])
        pages = _bounded_int(source, "max_pages", min(2, max_pages), max_pages)
        for page in range(pages):
            comment_params = urlencode({
                "tags": f"comment,story_{story_id}",
                "hitsPerPage": 100,
                "page": page,
            })
            payload = _object(json.loads(_read(f"{url}?{comment_params}", timeout, max_bytes)))
            hits = payload.get("hits")
            if not isinstance(hits, list):
                raise ValueError("Expected a list of Hacker News comments")
            for hit in hits:
                if isinstance(hit, dict) and str(hit.get("parent_id", "")) == story_id:
                    yield {**hit, "_hn_mode": mode}
            nb_pages = payload.get("nbPages")
            if not hits or (type(nb_pages) is int and page + 1 >= nb_pages):
                break
        return

    if provider == "mastodon":
        instance = _text(source.get("instance")) or "mastodon.social"
        tag = _text(source.get("tag")) or "hiring"
        if not re.fullmatch(r"[A-Za-z0-9.-]{3,128}", instance) or ".." in instance:
            raise ValueError(f"Invalid Mastodon instance: {instance!r}")
        if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", tag):
            raise ValueError(f"Invalid Mastodon tag: {tag!r}")
        limit = _bounded_int(source, "limit", 40, 40)
        tag_url = f"https://{instance}/api/v1/timelines/tag/{quote(tag, safe='')}?limit={limit}"
        rows = json.loads(_read(tag_url, timeout, max_bytes))
        if not isinstance(rows, list):
            raise ValueError("Expected a list of Mastodon posts")
        yield from rows
        return

    if provider == "internshala":
        explicit_categories = "categories" in source
        categories = source.get("categories", list(INTERNSHALA_DEFAULT_CATEGORIES))
        if not isinstance(categories, list) or not categories or any(
            not re.fullmatch(r"[a-z0-9-]+", _text(slug)) for slug in categories
        ):
            raise ValueError("Internshala categories must be a nonempty list of URL slugs")
        default_pages = 1 if explicit_categories else min(2, max_pages)
        pages = _bounded_int(source, "max_pages", default_pages, max_pages)
        page_urls = [
            f"{url}{slug}/" if page == 1 else f"{url}{slug}/page-{page}/"
            for slug in dict.fromkeys(categories)
            for page in range(1, pages + 1)
        ]

        def _fetch_internshala_page(page_url):
            body = _read(page_url, timeout, max_bytes)
            parser = _InternshalaParser("https://internshala.com")
            parser.feed(body.decode("utf-8", "replace"))
            parser.close()
            return parser.cards

        if len(page_urls) == 1:
            yield from _fetch_internshala_page(page_urls[0])
        else:
            with ThreadPoolExecutor(max_workers=min(4, len(page_urls))) as pool:
                for cards in pool.map(_fetch_internshala_page, page_urls):
                    yield from cards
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
    if provider in RSS_PROVIDERS:
        yield from _rss_rows(body, url)
        return
    payload = json.loads(body)
    if (
        provider in GITHUB_INTERNSHIP_FEEDS
        or provider in {"remoteok", "workingnomads", "lobsters"}
        or (provider == "json" and isinstance(payload, list))
    ):
        rows = payload
    elif provider == "rippling":
        if isinstance(payload, list):
            rows = payload
        else:
            obj = _object(payload)
            rows = obj.get("items") if "items" in obj else obj.get("jobs")
    elif provider == "arbeitnow":
        rows = _object(payload).get("data")
    else:
        rows = _object(payload).get("jobs")
    if not isinstance(rows, list):
        raise ValueError(f"Expected a list of {provider} postings")
    yield from rows


_REDDIT_LOCK = Lock()
_REDDIT_LAST_CALL = 0.0


def _read_reddit(url, timeout, max_bytes):
    global _REDDIT_LAST_CALL
    for attempt in range(2):
        with _REDDIT_LOCK:
            wait = 0.6 - (time() - _REDDIT_LAST_CALL)
            if wait > 0:
                sleep(wait)
            try:
                body = _read(url, timeout, max_bytes)
                _REDDIT_LAST_CALL = time()
                return body
            except HTTPError as error:
                _REDDIT_LAST_CALL = time()
                if error.code in (422, 429) and attempt == 0:
                    sleep(1.5)
                    continue
                raise


def _read_himalayas(url, timeout, max_bytes):
    try:
        return _read(url, timeout, max_bytes)
    except HTTPError as error:
        if error.code != 429:
            raise
        retry_after = (error.headers.get("Retry-After", "15") if error.headers else "15").strip()
        if not retry_after.isdigit() or int(retry_after) > 15:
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


def _is_low_quality(title, company, description, *, pay_status=""):
    return is_low_quality_listing(title, company, description, pay_status=pay_status)


def _epoch_to_iso(value):
    if type(value) in (int, float) and 0 < value < 10_000_000_000:
        try:
            return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")
        except (ValueError, OverflowError, OSError):
            return None
    return None


def _parse_internshala_published_at(row):
    url = _text(row.get("url"))
    if url:
        path = urlsplit(url).path.rstrip("/")
        match = _INTERNSHALA_URL_EPOCH_RE.search(path)
        if match:
            epoch = int(match.group(1))
            if 1_400_000_000 <= epoch < 2_500_000_000:
                iso = _epoch_to_iso(epoch)
                if iso:
                    return iso
    statuses = []
    raw_statuses = row.get("statuses")
    if isinstance(raw_statuses, list):
        statuses.extend(_text(item) for item in raw_statuses if _text(item))
    single_status = _text(row.get("status"))
    if single_status:
        statuses.append(single_status)
    if not statuses:
        return None
    now = time()
    for text in statuses:
        rel = _INTERNSHALA_REL_TIME_RE.search(text)
        if not rel:
            continue
        if rel.group("just"):
            delta = 0
        elif rel.group("yesterday"):
            delta = 86400
        elif rel.group("few_min"):
            delta = 5 * 60
        elif rel.group("few_hr"):
            delta = 3 * 3600
        elif rel.group("thirty_plus"):
            delta = 30 * 86400
        else:
            count = int(rel.group("num"))
            unit = rel.group("unit").lower()
            if unit.startswith("min"):
                delta = count * 60
            elif unit.startswith(("hr", "hour")):
                delta = count * 3600
            elif unit.startswith("day"):
                delta = count * 86400
            elif unit.startswith("week"):
                delta = count * 7 * 86400
            else:
                delta = count * 30 * 86400
        return _epoch_to_iso(int(now - delta))
    return None


def _parse_iso_timestamp(value):
    text = _text(value)
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (ValueError, OverflowError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _published_at(row, provider):
    if provider in GITHUB_INTERNSHIP_FEEDS:
        return _epoch_to_iso(row.get("date_posted"))
    if provider == "freelancer":
        return _epoch_to_iso(row.get("time_submitted"))
    if provider == "reddit":
        return _epoch_to_iso(row.get("created_utc"))
    if provider == "arbeitnow":
        return _epoch_to_iso(row.get("created_at"))
    if provider == "eightythousandhours":
        posted = row.get("posted_at")
        if type(posted) in (int, float):
            return _epoch_to_iso(posted)
        if isinstance(posted, str):
            try:
                parsed = datetime.fromisoformat(posted.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
            except (ValueError, OverflowError):
                return None
        return None
    if provider == "internshala":
        return _parse_internshala_published_at(row)
    if provider == "unstop":
        for field in ("approved_date", "updated_at"):
            parsed = _parse_unstop_timestamp(row.get(field))
            if parsed:
                return parsed
        return None
    if provider in RSS_PROVIDERS:
        value = row.get("pubDate") or row.get("published")
    elif provider == "rippling":
        value = row.get("publishedAt") or row.get("createdAt")
    else:
        value = row.get(PUBLICATION_FIELDS.get(provider))
    value = _text(value)
    if not value:
        return None
    try:
        if provider in {"atrisi", "internscan"} and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return datetime.fromisoformat(value).replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
        if provider in RSS_PROVIDERS and row.get("pubDate"):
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


def _freelancer_budget(row):
    budget = _object(row.get("budget"))
    currency = _object(row.get("currency"))
    low = budget.get("minimum")
    high = budget.get("maximum")
    low = float(low) if type(low) in (int, float) and low > 0 else None
    high = float(high) if type(high) in (int, float) and high > 0 else None
    if low is None and high is None:
        return "", ""
    code = _text(currency.get("code")).upper()
    sign = _text(currency.get("sign"))
    prefix = sign if code in {"USD", "INR", "EUR", "GBP"} and sign else (f"{code} " if code else "$")
    def _fmt(val):
        return f"{int(val):,}" if val == int(val) else f"{val:,.2f}"
    if low is not None and high is not None and high > low:
        amount = f"{prefix}{_fmt(low)}-{prefix}{_fmt(high)}"
    else:
        amount = f"{prefix}{_fmt(low if low is not None else high)}"
    if _text(row.get("type")).lower() == "hourly":
        return f"{amount}/hr", ""
    return "", amount


def _parse_hn_comment(row):
    mode = _text(row.get("_hn_mode")) or "hiring"
    object_id = _text(str(row.get("objectID", "")))
    if not object_id:
        return None
    text = _plain(row.get("comment_text"))
    if not text or len(text) < 25:
        return None
    if re.search(r"\b(?:position\s+(?:has\s+been\s+)?filled|seeking\s+work)\b", text[:160], re.I):
        return None
    if is_non_listing_text("", text):
        return None
    if mode == "freelancer" and not re.search(r"\bseeking\s+freelancer\b", text[:160], re.I):
        return None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return None
    header = lines[0]
    parts = [part.strip() for part in header.split("|") if part.strip()]
    company = ""
    title = ""
    location = ""
    workplace = ""
    employment = ""
    if len(parts) >= 2:
        company = parts[0][:80]
        if re.search(r"\bseeking\s+freelancer\b", company, re.I) and len(parts) >= 3:
            company = parts[1][:80]
            rest = parts[2:]
        else:
            rest = parts[1:]
        for part in rest:
            if not title and not re.fullmatch(
                r"(?:remote|onsite|on-site|hybrid|full[\s-]*time|part[\s-]*time|contract|freelance|visa|worldwide|global|us|usa|uk|eu|india|europe)",
                part,
                re.I,
            ):
                title = part[:140]
            if re.search(r"\b(?:remote|worldwide|anywhere|india|us|usa|uk|eu|europe|san francisco|new york|london|berlin|bangalore|bengaluru)\b", part, re.I):
                location = "; ".join(filter(None, (location, part)))
            if re.search(r"\bremote\b", part, re.I):
                workplace = "remote"
            elif re.search(r"\bhybrid\b", part, re.I) and not workplace:
                workplace = "hybrid"
            elif re.search(r"\b(?:onsite|on-site)\b", part, re.I) and not workplace:
                workplace = "onsite"
            if re.search(r"\b(?:intern(?:ship)?|apprentice|part[\s-]*time|contract|freelance|full[\s-]*time)\b", part, re.I):
                employment = " ".join(filter(None, (employment, part)))
    if not title:
        title = header[:120]
    if not company:
        author = _text(row.get("author"))
        company = f"HN ({author})" if author else "Hacker News"
    if mode == "freelancer" and not employment:
        employment = "contract"
    if not workplace and re.search(r"\bremote\b", text[:400], re.I):
        workplace = "remote"
    apply_url = _extract_external_url(row.get("comment_text") or "", skip_hosts=("ycombinator.com",))
    fields = {
        "title": title,
        "company": company,
        "url": f"https://news.ycombinator.com/item?id={object_id}",
        "description": text,
        "location": location or ("Remote" if workplace == "remote" else ""),
        "workplace": workplace,
        "employment": employment,
    }
    if apply_url:
        fields["apply_url"] = apply_url
    budget = _extract_project_budget(text)
    if budget:
        fields["project_budget"] = budget
    return fields


def _parse_reddit_post(row, source):
    subreddit = _text(row.get("subreddit") or _object(source).get("subreddit"))
    title = unescape(_text(row.get("title")))
    permalink = _text(row.get("permalink"))
    selftext = unescape(_text(row.get("selftext")))
    flair = _text(row.get("link_flair_text"))
    if not title or not permalink or selftext in {"[deleted]", "[removed]"}:
        return None
    if REDDIT_FOR_HIRE_RE.search(flair) or REDDIT_FOR_HIRE_RE.search(title):
        return None
    if is_non_listing_text(title, selftext, flair):
        return None
    if title.rstrip().endswith("?") and not re.search(r"\[\s*hiring\s*\]", title, re.I):
        return None
    has_hiring_flair = bool(re.search(r"\bhiring\b", flair, re.I) and not re.search(r"\bfor\s*hire\b", flair, re.I))
    if not has_hiring_flair and not REDDIT_HIRING_RE.search(title):
        return None
    url = urljoin("https://www.reddit.com", permalink)
    external = _text(row.get("url"))
    apply_url = ""
    if _http_url(external):
        host = (urlsplit(external).hostname or "").lower()
        if not (host.endswith("reddit.com") or host == "redd.it" or host.endswith(".redd.it")):
            apply_url = external
    if not apply_url:
        apply_url = _extract_external_url(selftext, skip_hosts=("reddit.com", "redd.it"))
    author = _text(row.get("author"))
    company = f"Reddit r/{subreddit} (u/{author})" if author and author != "[deleted]" else f"Reddit r/{subreddit}"
    combined = f"{title}\n{selftext}"
    workplace = "remote"
    if re.search(r"\b(?:on[\s-]?site\s+only|in[\s-]?office\s+only|no\s+remote)\b", combined, re.I):
        workplace = "onsite"
    location = ""
    if re.search(r"\b(?:worldwide|global|anywhere|international)\b", combined, re.I):
        location = "Worldwide remote"
    elif re.search(INDIA, combined, re.I):
        location = "Remote - India"
    else:
        location = "Remote"
    # Respect explicit US/UK/EU/Canada-only markers in title so eligibility filters them accurately.
    if re.search(r"\[\s*(?:us|usa|uk|eu|ca|canada)\s*\]|\b(?:us|usa|uk|eu|canada)\s+only\b", title, re.I):
        loc_match = re.search(r"\[\s*(us|usa|uk|eu|ca|canada)\s*\]|\b(us|usa|uk|eu|canada)\s+only\b", title, re.I)
        region_tag = (loc_match.group(1) or loc_match.group(2)).upper()
        location = f"Remote - {region_tag}"
    employment = ""
    if subreddit.lower() == "internships" or re.search(r"\b(?:intern(?:ship)?s?|apprentice)\b", title, re.I):
        employment = "internship"
    elif re.search(r"\bpart[\s-]*time\b", combined, re.I):
        employment = "part-time"
    elif re.search(r"\b(?:freelance|contract(?:or)?|gig|bounty|one[\s-]*off|project[\s-]*based|fixed[\s-]*price)\b", combined, re.I):
        employment = "contract"
    elif subreddit.lower() in {"forhire", "hiring", "jobbit"} and not re.search(r"\bfull[\s-]*time\b", title, re.I):
        employment = "contract"
    fields = {
        "title": title,
        "company": company,
        "url": url,
        "description": selftext or title,
        "location": location,
        "workplace": workplace,
        "employment": employment,
    }
    if apply_url:
        fields["apply_url"] = apply_url
    budget = _extract_project_budget(combined)
    if budget:
        fields["project_budget"] = budget
    return fields


def _parse_mastodon_post(row, source):
    if row.get("reblog") is not None or row.get("in_reply_to_id") is not None:
        return None
    html_content = _text(row.get("content"))
    text = _plain(html_content)
    url = _text(row.get("url"))
    if not text or not _http_url(url):
        return None
    if MASTODON_SEEKER_RE.search(text) or is_non_listing_text("", text) or not MASTODON_HIRING_RE.search(text):
        return None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return None
    title = re.sub(r"(?:\s+#\w+)+$", "", lines[0]).strip()[:140]
    if not title:
        title = text[:120]
    account = _object(row.get("account"))
    instance = _text(_object(source).get("instance")) or "mastodon.social"
    acct = _text(account.get("display_name")) or _text(account.get("acct")) or "Mastodon"
    company = f"{acct} (Mastodon)"
    skip_hosts = (instance, (urlsplit(url).hostname or "").lower())
    apply_url = ""
    for match in re.finditer(r'href="(https?://[^"]+)"', html_content):
        candidate = unescape(match.group(1))
        if "/tags/" in candidate or "/@" in candidate:
            continue
        if _is_blocked_platform(candidate):
            return None
        host = (urlsplit(candidate).hostname or "").lower()
        if host in skip_hosts:
            continue
        if _http_url(candidate):
            apply_url = candidate
            break
    workplace = "remote" if re.search(r"\b(?:remote|distributed|wfh|freelance|anywhere)\b", text, re.I) else ""
    location = "Remote" if workplace == "remote" else ""
    if re.search(r"\b(?:worldwide|anywhere in the world|global remote)\b", text, re.I):
        location = "Worldwide remote"
    elif re.search(INDIA, text, re.I):
        location = "Remote - India" if workplace == "remote" else "India"
    employment = ""
    if _EMPLOYMENT_RE["apprenticeship"].search(text):
        employment = "apprenticeship"
    elif _has_non_prior_internship(text):
        employment = "internship"
    elif re.search(r"\bpart[\s-]*time\b", text, re.I):
        employment = "part-time"
    elif re.search(r"\b(?:freelance|contract(?:or)?)\b", text, re.I):
        employment = "contract"
    fields = {
        "title": title,
        "company": company,
        "url": url,
        "description": text,
        "location": location,
        "workplace": workplace,
        "employment": employment,
    }
    if apply_url:
        fields["apply_url"] = apply_url
    budget = _extract_project_budget(text)
    if budget:
        fields["project_budget"] = budget
    return fields


def _provider_fields(row, provider, source=None):
    """Map provider fields to import fields before applying shared normalization."""
    if provider in GITHUB_INTERNSHIP_FEEDS:
        employment = "internship" if provider != "simplify_newgrad" else ""
        return {
            "company": row.get("company_name"), "title": row.get("title"), "url": row.get("url"),
            "locations": row.get("locations"), "employment": employment,
        }
    if provider == "freelancer":
        if _text(row.get("status")).lower() not in {"", "active"}:
            return {}
        seo_url = _text(row.get("seo_url")).lstrip("/")
        if not seo_url:
            return {}
        skills = [
            _text(_object(item).get("name"))
            for item in _array(row.get("jobs"))
            if _text(_object(item).get("name"))
        ]
        desc = _text(row.get("description") or row.get("preview_description"))
        if skills:
            desc = "\n".join(filter(None, (desc, "Skills: " + ", ".join(skills))))
        pay, project_budget = _freelancer_budget(row)
        fields = {
            "title": row.get("title"),
            "company": "Freelancer client",
            "url": f"https://www.freelancer.com/projects/{seo_url}",
            "description": desc,
            "location": "Worldwide remote",
            "workplace": "remote",
            "eligibility": "worldwide",
            "employment": "contract",
        }
        if pay:
            fields["pay"] = pay
        if project_budget:
            fields["project_budget"] = project_budget
        return fields
    if provider == "reddit":
        return _parse_reddit_post(row, source) or {}
    if provider == "hackernews":
        return _parse_hn_comment(row) or {}
    if provider == "mastodon":
        return _parse_mastodon_post(row, source) or {}
    if provider == "lobsters":
        title = _text(row.get("title"))
        desc = _plain(row.get("description_plain") or row.get("description"))
        if not re.search(r"\b(?:hiring|job|intern(?:ship)?|freelance|contract|seeking|engineer|developer|programmer)\b", f"{title}\n{desc}", re.I):
            return {}
        if re.search(r"\bjob\s+search\s+cli\b", title, re.I) or is_non_listing_text(title, desc):
            return {}
        url = _text(row.get("url")) or _text(row.get("short_id_url"))
        author = _text(row.get("submitter_user"))
        workplace = "remote" if re.search(r"\b(?:remote|distributed|anywhere)\b", f"{title}\n{desc}", re.I) else ""
        return {
            "title": title,
            "company": f"Lobsters ({author})" if author else "Lobsters",
            "url": url,
            "description": desc or title,
            "location": "Remote" if workplace == "remote" else "",
            "workplace": workplace,
        }
    if provider == "internshala":
        loc = _text(row.get("location"))
        is_wfh = bool(re.search(r"\b(?:work\s+from\s+home|remote|wfh)\b", loc, re.I))
        skills = _array(row.get("skills"))
        about = _text(row.get("about"))
        pay = _text(row.get("pay"))
        desc_parts = [about]
        if skills:
            desc_parts.append("Skills: " + ", ".join(skills))
        if pay:
            desc_parts.append(f"Stipend: {pay}")
        return {
            "title": row.get("title"),
            "company": row.get("company") or "Internshala employer",
            "url": row.get("url"),
            "description": "\n".join(filter(None, desc_parts)),
            "location": "Remote - India" if is_wfh else loc,
            "workplace": "remote" if is_wfh else "",
            "eligibility": "india" if is_wfh else "",
            "employment": "internship",
            "pay": pay,
        }
    if provider == "jobspresso":
        creator_raw = _text(row.get("creator"))
        company_part, _, loc_part = creator_raw.partition("<br")
        company = _plain(company_part)
        location = _plain("<br" + loc_part).lstrip("⚲ ").strip() if loc_part else ""
        return {
            **row,
            "company": company or "Jobspresso employer",
            "location": location or "Remote",
            "workplace": "remote",
        }
    if provider == "pythonorg":
        raw_title = _text(row.get("title"))
        role, sep, company = raw_title.rpartition(", ")
        return {
            **row,
            "title": role if sep else raw_title,
            "company": company if sep else "Python.org employer",
        }
    if provider == "arbeitnow":
        types = " ".join(_text(t) for t in _array(row.get("job_types")))
        remote = row.get("remote") is True
        return {
            "title": row.get("title"),
            "company": row.get("company_name"),
            "description": row.get("description"),
            "location": row.get("location"),
            "url": row.get("url"),
            "workplace": "remote" if remote else "",
            "employment": types,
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
    if provider == "rippling":
        loc = _object(row.get("workLocation"))
        location = _text(loc.get("label")) or _location(row.get("workLocation"))
        dept = _object(row.get("department"))
        dept_label = _text(dept.get("label")) or _text(dept.get("name"))
        description = _text(row.get("description"))
        if not description and dept_label:
            description = f"Department: {dept_label}"
        workplace = "remote" if "remote" in location.lower() else ""
        return {
            "title": row.get("name") or row.get("title"),
            "url": row.get("url"),
            "description": description,
            "location": location,
            "workplace": workplace,
            "employment": _text(row.get("employmentType")),
        }
    if provider in {"nodesk", "jobscollider"}:
        raw_title = _text(row.get("title"))
        role, sep, company = raw_title.rpartition(" at ")
        default_company = "NoDesk employer" if provider == "nodesk" else "JobsCollider employer"
        location = _text(row.get("location")) or _text(row.get("region")) or "Remote"
        return {
            **row,
            "title": role.strip() if sep else raw_title,
            "company": (company.strip() if sep else _text(row.get("company"))) or default_company,
            "location": location,
            "workplace": "remote",
        }
    if provider == "cybersecurityjobsite":
        raw_title = _text(row.get("title"))
        company, sep, role = raw_title.partition(": ")
        return {
            **row,
            "title": role.strip() if sep else raw_title,
            "company": company.strip() if sep else (_text(row.get("company")) or "CyberSecurityJobsite employer"),
            "location": _text(row.get("location")),
        }
    if provider == "eightythousandhours":
        role_types = [_text(rt) for rt in _array(row.get("tags_role_type")) if _text(rt)]
        if any(rt.lower() in _80K_EXCLUDED_ROLE_TYPES for rt in role_types):
            return {}
        locs_80k = [_text(loc) for loc in _array(row.get("tags_location_80k")) if _text(loc)]
        countries = [_text(c) for c in _array(row.get("tags_country")) if _text(c)]
        loc_types = [_text(lt).lower() for lt in _array(row.get("tags_location_type")) if _text(lt)]
        is_global_remote = any(loc.lower() in {"remote, global", "global"} for loc in locs_80k)
        is_india = any(c.lower() == "india" for c in countries)
        is_remote = is_global_remote or "remote" in loc_types
        if is_global_remote:
            eligibility = "worldwide"
            location = "Worldwide remote"
        elif is_india and is_remote:
            eligibility = "india"
            location = "Remote - India"
        elif is_india:
            eligibility = "india-onsite"
            location = "; ".join(locs_80k) or "India"
        else:
            return {}
        url = _text(row.get("url_external"))
        if not url and row.get("post_pk"):
            url = f"https://jobs.80000hours.org/jobs/{row['post_pk']}"
        description = _text(row.get("description")) or _text(row.get("description_short"))
        skills = [_text(s) for s in _array(row.get("tags_skill")) if _text(s)]
        areas = [_text(a) for a in _array(row.get("tags_area")) if _text(a)]
        if skills or areas:
            extra_meta = []
            if areas:
                extra_meta.append("Areas: " + ", ".join(areas))
            if skills:
                extra_meta.append("Skills: " + ", ".join(skills))
            description = "\n".join(filter(None, (description, *extra_meta)))
        fields = {
            "title": row.get("title"),
            "company": row.get("company_name") or "80,000 Hours employer",
            "url": url,
            "description": description,
            "location": location,
            "workplace": "remote" if is_remote else "",
            "eligibility": eligibility,
            "employment": " ".join(role_types),
            "salary": _text(row.get("salary")),
        }
        return fields
    if provider == "fossjobs":
        raw_title = _text(row.get("title"))
        employment = _text(row.get("type"))
        title_clean = raw_title
        tag_match = re.match(r"^\s*\[([^\]]+)\]\s*(.+)$", raw_title)
        if tag_match:
            employment = " ".join(filter(None, (tag_match.group(1).strip(), employment)))
            title_clean = tag_match.group(2).strip()
        company = _text(row.get("company")) or _text(row.get("author"))
        if not company:
            for sep_token in (" at ", " @ "):
                role, sep, comp = title_clean.rpartition(sep_token)
                if sep and role.strip() and comp.strip():
                    title_clean, company = role.strip(), comp.strip()
                    break
        return {
            **row,
            "title": title_clean,
            "company": company or "FOSSJobs employer",
            "employment": employment,
            "location": _text(row.get("location")),
        }
    return row


def _has_clearance_restriction(text):
    for match in _CLEARANCE_RESTRICTION_RE.finditer(text):
        before = text[max(0, match.start() - 40):match.start()]
        if _CLEARANCE_NEGATION_RE.search(before):
            continue
        return True
    return False


def _has_geo_restriction(title, description):
    if title and (_GEO_RESTRICTION_CLAUSE_RE.search(title) or _TITLE_REMOTE_REGION_RE.search(title)):
        if not _INDIA_RE.search(title):
            return True
    if _has_clearance_restriction(title) or _has_clearance_restriction(description):
        return True
    if description:
        for match in _GEO_RESTRICTION_CLAUSE_RE.finditer(description):
            before = description[max(0, match.start() - 80):match.start()]
            after = description[match.end():min(len(description), match.end() + 80)]
            for sep in ("\n", ".", ";"):
                idx = before.rfind(sep)
                if idx != -1:
                    before = before[idx + 1:]
                idx = after.find(sep)
                if idx != -1:
                    after = after[:idx]
            clause = f"{before}{match.group(0)}{after}"
            if _INDIA_RE.search(clause) or _WORLD_RE.search(clause):
                continue
            if match.group(0).lower().endswith("only") and _BENEFITS_ONLY_CONTEXT_RE.search(clause):
                continue
            return True
    return False


def _eligibility(location, workplace, title, description, explicit, country):
    location, workplace, title, description = (
        value.lower() for value in (location, workplace, title, description)
    )
    labels = f"{location} {workplace} {title}"
    if (
        explicit == "restricted"
        or _INDIA_EXCLUSION_RE.search(f"{labels}\n{description}")
        or _has_geo_restriction(title, description)
    ):
        return "restricted"
    limits = _RESTRICTION_RE.findall(f"{location}\n{title}\n{description}")
    if any(not _WORLD_OR_INDIA_RE.search(limit)
           and not _WORLD_ONLY_RE.match(limit.strip()) for limit in limits):
        return "restricted"
    office_days = _OFFICE_DAYS_RE.search(description)
    if _HYBRID_LABEL_RE.search(labels) or office_days or _HYBRID_DESC_RE.search(description):
        if _BENGALURU_RE.search(location) or explicit == "bengaluru-hybrid" or (
            office_days and _BENGALURU_RE.search(description[office_days.start():office_days.end() + 60])
        ):
            return "bengaluru-hybrid"
        if _INDIA_RE.search(location) or explicit == "india-hybrid" or country.upper() == "IN" or (
            office_days and _INDIA_RE.search(description[office_days.start():office_days.end() + 60])
        ):
            return "india-hybrid"
        return "restricted" if location else "uncertain"
    if _PHYSICAL_RE.search(labels):
        return "india-onsite" if (_INDIA_RE.search(location) or country.upper() == "IN") else "restricted"
    remote = _REMOTE_LABEL_RE.search(labels) or _REMOTE_DESC_RE.search(description)
    if explicit == "india" or (remote and (
        _INDIA_RE.search(location) or any(_INDIA_RE.search(limit) for limit in limits) or country.upper() == "IN"
    )):
        return "india"
    if not remote and (_INDIA_RE.search(location) or country.upper() == "IN"):
        return "india-onsite"

    region = _NON_WORD_RE.sub(" ", _MODE_RE.sub("", location)).strip()
    worldwide_label = _WORLDWIDE_LABEL_RE.fullmatch(region)
    if remote and (_AMBIGUOUS_REMOTE_REGION_RE.fullmatch(region) or _MULTI_REGION_GLOBAL_RE.search(region)):
        return "uncertain"
    if region and not worldwide_label and not _LOCATION_PLACEHOLDER_RE.fullmatch(region):
        return "restricted"
    if worldwide_label or explicit == "worldwide" or _WORLD_RE.search(description):
        return "worldwide"
    if country:
        return "india" if country.upper() == "IN" and remote else "restricted"
    if explicit in {"bengaluru-hybrid", "india-hybrid"}:
        return explicit
    return "uncertain" if remote or explicit == "uncertain" else "restricted"


def _has_desc_ml_signal(clean_desc):
    for match in _DESC_SPECIALIZED_RE["ai-agents"].finditer(clean_desc):
        before = clean_desc[max(0, match.start() - 120):match.start()]
        after = clean_desc[match.end():min(len(clean_desc), match.end() + 60)]
        for sep in ("\n", ".", ";"):
            idx = before.rfind(sep)
            if idx != -1:
                before = before[idx + 1:]
            idx = after.find(sep)
            if idx != -1:
                after = after[:idx]
        if _ML_INCIDENTAL_BEFORE_RE.search(before) or _ML_INCIDENTAL_AFTER_RE.search(after):
            continue
        return True
    return False


def _has_non_prior_internship(text):
    for match in _EMPLOYMENT_RE["internship"].finditer(text):
        before = text[max(0, match.start() - 60):match.start()]
        for sep in ("\n", ".", ";", "("):
            idx = before.rfind(sep)
            if idx != -1:
                before = before[idx + 1:]
        if _PRIOR_INTERNSHIP_BEFORE_RE.search(before):
            continue
        return True
    return False


def _detect_employment(title, employment_text, description, provider):
    primary = f"{title} {employment_text}"
    for name, pattern in _EMPLOYMENT_RE.items():
        if pattern.search(primary):
            return name
    if provider in SOCIAL_AND_FREELANCE_PROVIDERS and description:
        for name, pattern in _EMPLOYMENT_RE.items():
            if name == "internship":
                if _has_non_prior_internship(description):
                    return name
            elif pattern.search(description):
                return name
    return "unspecified"


def _classify_category(title, description, provider):
    if NON_TECH_TITLE.search(title):
        return ""
    # Check specialized tracks in priority order so role taxonomy stays sharp.
    for name in ("llm-eval-rl", "cybersecurity", "ai-agents"):
        if _ROLE_RE[name].search(title):
            if name == "ai-agents" and description and _DESC_SPECIALIZED_RE["llm-eval-rl"].search(_URL_RE.sub(" ", description)):
                return "llm-eval-rl"
            return name
    allow_desc_specialized = (
        (GENERIC_INTERN_TITLE.search(title) or provider in SOCIAL_AND_FREELANCE_PROVIDERS)
        and not _EXPLICIT_SOFTWARE_TITLE_RE.search(title)
    )
    if allow_desc_specialized and description:
        clean_desc = _URL_RE.sub(" ", description)
        if _DESC_SPECIALIZED_RE["llm-eval-rl"].search(clean_desc):
            return "llm-eval-rl"
        if _DESC_SPECIALIZED_RE["cybersecurity"].search(clean_desc):
            return "cybersecurity"
        if _has_desc_ml_signal(clean_desc):
            return "ai-agents"
    software_evidence = (
        f"{title} {description}"
        if (provider in SOCIAL_AND_FREELANCE_PROVIDERS or provider == "internshala" or GENERIC_INTERN_TITLE.search(title))
        else title
    )
    if _ROLE_RE["software"].search(software_evidence):
        return "software"
    return ""


def _normalize(row, source, provider, *, allow_ats_software_fulltime=False):
    if not isinstance(row, dict) or (provider == "ashby" and row.get("isListed") is False):
        return None
    if provider in GITHUB_INTERNSHIP_FEEDS and (
        row.get("active") is not True or row.get("is_visible") is False
    ):
        return None
    if provider == "remoteok" and (not _text(row.get("position")) or not _text(row.get("url"))):
        return None
    fields = _provider_fields(row, provider, source)
    if not fields:
        return None
    title = _text(fields.get("title"))
    url = _text(fields.get("url") or fields.get("link"))
    apply_url_field = _text(fields.get("apply_url"))
    company = _text(fields.get("company") or source.get("company") or source.get("board"))
    if not title or not company or not _http_url(url) or _is_blocked_platform(url):
        return None
    if apply_url_field and _is_blocked_platform(apply_url_field):
        return None
    # Fast title/employment/company pre-filters BEFORE expensive HTML parsing (_plain).
    if NON_TECH_TITLE.search(title):
        return None
    allow_sw_ft = allow_ats_software_fulltime or bool(source.get("include_software_fulltime"))
    needs_desc_for_category = (
        provider in SOCIAL_AND_FREELANCE_PROVIDERS
        or provider == "internshala"
        or bool(GENERIC_INTERN_TITLE.search(title))
    )
    employment_text = _text(fields.get("employment"))
    if not needs_desc_for_category:
        quick_cat = _classify_category(title, "", provider)
        if not quick_cat:
            return None
        if provider in ATS_PROVIDERS and quick_cat == "software" and not allow_sw_ft:
            quick_emp = _detect_employment(title, employment_text, "", provider)
            if quick_emp not in {"internship", "apprenticeship", "part-time", "contract"}:
                return None
    if _is_low_quality(title, company, ""):
        return None
    if is_non_listing_text(title, ""):
        return None
    description = fields["description"] if provider == "lever" else _plain(fields.get("description"))
    if description:
        pay_status = ""
        if _NGO_COMPANY_CHECK.search(company):
            pay_status = pay_info({
                "title": title,
                "description": description,
                "pay": _text(fields.get("pay")),
                "salary": _text(fields.get("salary")),
                "stipend": _text(fields.get("stipend")),
                "compensation": _text(fields.get("compensation")),
                "project_budget": _text(fields.get("project_budget")),
            })["status"]
        if _is_low_quality(title, company, description, pay_status=pay_status):
            return None
        if provider not in ATS_PROVIDERS and is_non_listing_text(title, description):
            return None
    category = _classify_category(title, description, provider)
    if not category:
        return None
    employment = _detect_employment(title, employment_text, description, provider)
    if provider in ATS_PROVIDERS and category == "software" and employment not in {
        "internship", "apprenticeship", "part-time", "contract"
    } and not allow_sw_ft:
        return None
    locations = [_location(fields.get("location")), *map(_location, _array(fields.get("locations")))]
    raw_location = "; ".join(dict.fromkeys(filter(None, locations)))
    eligibility = _eligibility(
        raw_location, _text(fields.get("workplace")), "" if provider == "unstop" else title, description,
        _text(fields.get("eligibility")), _text(fields.get("country")),
    )
    location = compact_location(raw_location, eligibility=eligibility)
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
    if _http_url(apply_url_field) and not _is_blocked_platform(apply_url_field):
        job["apply_url"] = apply_url_field
    for extra in ("salary", "pay", "project_budget"):
        value = _text(fields.get(extra))
        if value:
            job[extra] = value
    if provider == "smartrecruiters":
        experience = _text(fields.get("experience"))
        if experience:
            job["experience"] = experience
    if provider == "eightythousandhours" and row.get("closes_at"):
        closes = row.get("closes_at")
        expires = None
        if type(closes) in (int, float) and closes > 0:
            expires = float(closes)
        elif isinstance(closes, str):
            expires = _parse_iso_timestamp(closes)
        if expires is not None:
            if expires <= time():
                return None
            job["expires_at"] = expires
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
        if (
            type(expires) not in (float, int)
            or expires <= time()
            or not _http_url(apply_url)
            or _is_blocked_platform(apply_url)
        ):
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


def _cap_source_listings(jobs: list[dict], limit: int) -> list[dict]:
    """Select up to `limit` highest-quality, newest, track-balanced listings from a source."""
    if len(jobs) <= limit:
        return jobs
    buckets: dict[str, list[dict]] = {}
    for job in jobs:
        buckets.setdefault(str(job.get("category") or "software"), []).append(job)

    def _quality_key(item: dict):
        p = pay_info(item)
        pay_rank = 0 if (p["status"] == "paid" and p["amount"]) else (1 if p["status"] == "paid" else (2 if p["status"] == "unspecified" else 3))
        pay_amt = -(p["amount"] or 0)
        ts = _parse_iso_timestamp(item.get("published_at")) or _parse_iso_timestamp(item.get("source_updated_at")) or 0.0
        return (pay_rank, -ts, pay_amt, str(item.get("url") or ""))

    for bucket in buckets.values():
        bucket.sort(key=_quality_key)

    track_order = ("llm-eval-rl", "cybersecurity", "ai-agents", "software")
    ordered_keys = [k for k in track_order if k in buckets] + [k for k in sorted(buckets) if k not in track_order]
    selected: list[dict] = []
    idx = 0
    while len(selected) < limit:
        progressed = False
        for key in ordered_keys:
            bucket = buckets[key]
            if idx < len(bucket):
                selected.append(bucket[idx])
                progressed = True
                if len(selected) >= limit:
                    break
        if not progressed:
            break
        idx += 1
    return selected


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
    raw_categories = set(filters.get("categories", ROLE_PATTERNS))
    if "machine-learning" in raw_categories:
        raw_categories.update({"ai-agents", "llm-eval-rl"})
    categories = raw_categories
    allow_ats_software_fulltime = "full-time" in employment
    max_age_days = filters.get("max_age_days")
    if max_age_days is not None:
        if type(max_age_days) is not int or max_age_days < 1:
            raise ValueError("filters.max_age_days must be a positive integer")
        min_timestamp = time() - max_age_days * 86400
    else:
        min_timestamp = None
    for source in config.get("sources", []):
        if source.get("enabled") is False:
            continue
        provider = source.get("type")
        if provider not in {*ENDPOINTS, *PUBLIC_FEEDS, "json", "rss"}:
            raise ValueError(f"Unsupported source type: {provider!r}")
        max_listings = source.get("max_listings")
        if max_listings is not None:
            if type(max_listings) is not int or not 1 <= max_listings <= 5000:
                raise ValueError("source.max_listings must be an integer from 1 to 5000")
        deduplicate = provider in {"unstop", "internshala", "eightythousandhours"} or (
            provider == "himalayas" and source.get("internship_search") is True
        ) or max_listings is not None
        seen_urls = set()
        buffered: list[dict] | None = [] if max_listings is not None else None
        for row in _rows(source, provider, timeout, max_bytes, page_size, max_pages):
            job = _normalize(
                row, source, provider,
                allow_ats_software_fulltime=allow_ats_software_fulltime,
            )
            if (job and job["eligibility"] in eligibility and job["employment"] in employment
                    and job["category"] in categories):
                if min_timestamp is not None:
                    stamp = _parse_iso_timestamp(job.get("published_at"))
                    if stamp is None:
                        stamp = _parse_iso_timestamp(job.get("source_updated_at"))
                    if stamp is not None and stamp < min_timestamp:
                        continue
                if deduplicate:
                    if job["url"] in seen_urls:
                        continue
                    seen_urls.add(job["url"])
                if buffered is not None:
                    buffered.append(job)
                else:
                    yield job
        if buffered is not None:
            yield from _cap_source_listings(buffered, max_listings)
