"""Private, server-rendered catalog and scheduled source refresh."""

import json
import logging
import os
import re
import secrets
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from html import escape
from http import HTTPStatus
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from time import time
from urllib.parse import parse_qs, urlencode, urlsplit

from .classify import (
    DEFAULT_SORT,
    EXPERIENCE_FILTER_OPTIONS,
    PAY_FILTER_OPTIONS,
    POSTED_FILTER_OPTIONS,
    SORT_OPTIONS,
    apply_cursor,
    compact_location,
    experience_level,
    is_fresh_listing,
    is_low_quality_post,
    is_non_listing_post,
    is_remote_listing,
    is_specialized_category,
    matches_experience,
    matches_pay,
    matches_posted,
    pay_info,
    sort_entries,
)
from .fit import assess
from .paid_work import import_openings
from .sources import fetch
from .storage import Store, dedupe_listings


REFRESH_INTERVAL = 10 * 60 * 60
DEFAULT_SOURCE_CONCURRENCY = 16
MAX_FORM_BYTES = 512 * 1024
PAGE_SIZE = 12
SEED_RE = re.compile(r"^[0-9A-Za-z_-]{1,32}$")
SEARCH_TOKEN_RE = re.compile(r'(-?)"([^"]+)"|(\S+)')
SEARCH_ALIASES = {
    "ai": ("ai", "artificial intelligence", "machine learning", "llm", "genai"),
    "ml": ("ml", "machine learning", "deep learning", "ai/ml"),
    "dl": ("dl", "deep learning", "neural"),
    "nlp": ("nlp", "natural language processing", "llm"),
    "cv": ("cv", "computer vision"),
    "cyber": ("cyber", "cybersecurity", "infosec", "appsec", "devsecops", "security"),
    "sec": ("sec", "security", "cybersecurity", "infosec", "appsec"),
    "js": ("js", "javascript", "node.js", "nodejs", "react", "next.js"),
    "ts": ("ts", "typescript"),
    "py": ("py", "python", "django", "fastapi", "flask"),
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
    "contract": ("contract", "contractor", "freelance", "freelancer"),
    "intern": ("intern", "internship", "apprentice", "apprenticeship", "co-op"),
    "wfh": ("wfh", "remote", "work from home", "distributed"),
}
VIEWS = {
    "/jobs": "Jobs",
    "/internships": "Internships",
    "/remote": "Remote",
    "/paid-work": "Paid Work",
    "/saved": "Applied",
    "/sources": "Sources",
}
INTERNSHIP_TYPES = {"internship", "apprenticeship"}
WORKSPACE_PATHS = {"/", *VIEWS}
FILTERS = {
    "category": "Category",
    "eligibility": "Eligibility",
    "employment": "Employment",
    "source": "Source",
    "experience": "Experience level",
    "pay": "Pay",
    "applied": "Application status",
    "posted": "Posted",
    "freshness": "Listing status",
}
FIT_FIELDS = {
    "required_matches": "Required skills found",
    "required_gaps": "Required skills missing",
    "preferred_matches": "Preferred skills found",
    "preferred_gaps": "Preferred skills missing",
    "unknowns": "Uncertain criteria",
}
ASSETS = Path(__file__).with_name("workspace")
_ASSET_CACHE = {}


def _read_asset(filename):
    path = ASSETS / filename
    mtime = path.stat().st_mtime_ns
    cached = _ASSET_CACHE.get(filename)
    if cached is None or cached[0] != mtime:
        cached = (mtime, path.read_text(encoding="utf-8"))
        _ASSET_CACHE[filename] = cached
    return cached[1]


def active_sources(config):
    if not isinstance(config, dict) or not isinstance(config.get("sources"), list):
        raise ValueError("Source configuration must contain a sources list")
    configured = {}
    for entry in config["sources"]:
        if not isinstance(entry, dict):
            raise ValueError("Each source must be an object")
        if entry.get("enabled") is False:
            continue
        if entry.get("type") in ("rss", "json") and entry.get("authorized") is not True:
            continue
        name = source_name(entry)
        if name in configured:
            raise ValueError(f"Duplicate source: {name}")
        configured[name] = entry
    return configured


class Product:
    def __init__(self, directory, config):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.directory.is_symlink() or self.directory.stat().st_mode & 0o077:
            raise ValueError("Data directory must be private (mode 0700) and not a symlink")
        self.config = Path(config)
        self.catalog = self.directory / "catalog.sqlite3"
        self.resume = self.directory / "resume.txt"
        self.schedule = self.directory / "refresh.sqlite3"
        for path in (self.catalog, self.schedule):
            try:
                descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                continue
            os.close(descriptor)
        for path in (self.catalog, self.resume, self.schedule):
            if path.is_symlink():
                raise ValueError(f"Private data file cannot be a symlink: {path.name}")
            if path.exists() and (not path.is_file() or path.stat().st_mode & 0o077):
                raise ValueError(f"Expected a private regular file: {path.name}")

    @contextmanager
    def store(self):
        # Store owns its SQLite connection and does not expose a close method.
        store = Store(self.catalog)
        with closing(store._connection):
            yield store

    def read_resume(self):
        try:
            return self.resume.read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""

    def save_resume(self, value):
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self.directory, delete=False
        ) as output:
            temporary = Path(output.name)
            try:
                output.write(value)
                output.close()
                temporary.replace(self.resume)
            finally:
                temporary.unlink(missing_ok=True)

    def last_refresh(self):
        with closing(sqlite3.connect(self.schedule)) as schedule:
            exists = schedule.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'refresh'"
            ).fetchone()
            row = schedule.execute("SELECT completed FROM refresh WHERE id = 1").fetchone() if exists else None
            return row[0] if row else None

    def source_dashboard(self, sources):
        error = ""
        try:
            configured = active_sources(json.loads(self.config.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            configured = {}
            error = "Unable to read the source configuration."
        reported = {source["source"]: source for source in sources}
        for name in configured.keys() - reported.keys():
            reported[name] = dict(source=name, status="pending", error=None, count=None,
                                  last_attempt=None, last_success=None)
        return [reported[name] for name in sorted(reported)], self.last_refresh(), error

    def refresh(self, *, force=False):
        """Return the outcome of one refresh, or report that none was needed."""
        with closing(sqlite3.connect(self.schedule, timeout=0)) as schedule:
            try:
                schedule.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as error:
                if error.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                    return "busy"
                raise

            with schedule:
                schedule.execute(
                    "CREATE TABLE IF NOT EXISTS refresh "
                    "(id INTEGER PRIMARY KEY CHECK (id = 1), completed REAL NOT NULL)"
                )
                last = schedule.execute("SELECT completed FROM refresh WHERE id = 1").fetchone()
                if not force and last and time() - last[0] < REFRESH_INTERVAL:
                    return "current"

                config = json.loads(self.config.read_text(encoding="utf-8"))
                configured = active_sources(config)
                concurrency = config.get("source_concurrency", DEFAULT_SOURCE_CONCURRENCY)
                if type(concurrency) is not int or not 1 <= concurrency <= 32:
                    raise ValueError("source_concurrency must be an integer from 1 to 32")
                failed = False
                ordered = _interleave_sources(configured)
                with self.store() as store, ThreadPoolExecutor(max_workers=concurrency) as workers:
                    pending = {
                        workers.submit(fetch_snapshot, config, entry): name
                        for name, entry in ordered
                    }
                    for result in as_completed(pending):
                        name = pending[result]
                        try:
                            store.refresh(name, result.result())
                        except (OSError, ValueError, TypeError, KeyError, SyntaxError, HTTPException) as error:
                            failed = True
                            store.record_failure(name, str(error) or type(error).__name__)

                schedule.execute("INSERT OR REPLACE INTO refresh VALUES (1, ?)", (time(),))
                return "errors" if failed else "complete"


def _interleave_sources(configured):
    """Round-robin interleave sources by provider type so no single upstream host is saturated."""
    buckets = {}
    for name, entry in configured.items():
        key = str(entry.get("type") or "")
        buckets.setdefault(key, []).append((name, entry))
    queues = list(buckets.values())
    ordered = []
    idx = 0
    while queues:
        next_queues = []
        for queue in queues:
            if idx < len(queue):
                ordered.append(queue[idx])
                if idx + 1 < len(queue):
                    next_queues.append(queue)
        queues = next_queues
        idx += 1
    return ordered


def fetch_snapshot(config, entry):
    return list(fetch({**config, "sources": [entry]}))


def source_name(entry):
    provider = entry.get("type")
    if provider == "reddit" and entry.get("subreddit"):
        return f"reddit:{entry['subreddit']}"
    if provider == "mastodon":
        instance = entry.get("instance") or "mastodon.social"
        tag = entry.get("tag") or "hiring"
        return f"mastodon:{instance}:{tag}"
    if provider == "hackernews" and entry.get("mode"):
        return f"hackernews:{entry['mode']}"
    if provider == "weworkremotely" and entry.get("feed"):
        return f"weworkremotely:{entry['feed']}"
    if provider == "remotive" and entry.get("category"):
        return f"remotive:{entry['category']}"
    if provider == "jobicy":
        if entry.get("industry") or entry.get("tag"):
            return f"jobicy:{entry.get('industry') or ''}:{entry.get('tag') or ''}".rstrip(":")
        return f"jobicy:{entry.get('company') or 'Jobicy'}"
    if provider == "internshala":
        if entry.get("name"):
            return f"internshala:{entry['name']}"
        return f"internshala:{entry.get('company') or 'Internshala'}"
    identity = entry.get("board") or entry.get("url") or entry.get("company") or "unnamed"
    region = "eu:" if provider == "lever" and entry.get("region") == "eu" else ""
    return f"{provider}:{region}{identity}"


def option_label(value):
    return {
        "machine-learning": "AI / Machine learning",
        "software": "Software / Web dev",
        "bengaluru-hybrid": "Bengaluru hybrid",
        "non-entry": "Not entry level",
        "phd": "PhD / Doctoral",
        "24h": "Last 24 hours",
        "3d": "Last 3 days",
        "7d": "Last 7 days",
        "14d": "Last 14 days",
        "30d": "Last 30 days",
    }.get(value, value.replace("-", " ").capitalize())


def filter_option_label(key, value):
    if key == "source":
        return value
    return option_label(value)


def date_value(value):
    if not isinstance(value, str):
        return None
    try:
        date = datetime.fromisoformat(value)
        if date.tzinfo:
            return date.astimezone(timezone.utc)
        return date
    except (ValueError, OverflowError):
        return None


def date_label(date):
    if date is None:
        return "Unknown"
    label = date.strftime("%d %b %Y, %H:%M")
    zone = " UTC" if date.tzinfo else " (time zone unspecified)"
    return f'<time datetime="{date.isoformat()}">{label}{zone}</time>'


def publication(job):
    published = date_value(job.get("published_at"))
    if published is not None:
        return published, "Published"
    updated = date_value(job.get("source_updated_at"))
    if updated is not None:
        return updated, "Publication date unknown · Source updated"
    first_seen = date_value(job.get("first_seen"))
    return first_seen, "Publication date unknown · First seen" if first_seen else "Publication date"


def listing_key(job):
    date, _ = publication(job)
    stamp = date.replace(tzinfo=timezone.utc).isoformat() if date else ""
    return stamp, job["url"]


def page_url(path, parameters):
    return path + ("?" + urlencode(parameters) if parameters else "")


def return_field(target):
    return f'<input type="hidden" name="return_to" value="{escape(target)}">'


def fit_details(resume, description):
    if not resume.strip():
        return '<p class="fit-prompt"><a href="#resume">Add resume text to assess fit</a></p>'
    result = assess(resume, description)
    score = result["score"]
    heading = f"Fit details · {score:.0%} matched" if score is not None else "Fit details · Unknown"
    criteria = []
    for key, label in FIT_FIELDS.items():
        entries = []
        for item in result[key]:
            notes = result["evidence"].get(item) or [result["uncertainty"].get(item)]
            detail = "".join(f'<p class="evidence">{escape(note)}</p>' for note in notes if note)
            entries.append(f"<li>{escape(item)}{detail}</li>")
        values = f'<ul>{"".join(entries)}</ul>' if entries else "None identified"
        criteria.append(f"<dt>{label}</dt><dd>{values}</dd>")
    return f'<details class="fit"><summary>{heading}</summary><dl>{"".join(criteria)}</dl></details>'


def description_preview(description):
    condensed = " ".join(description.split())
    if not condensed:
        return ""
    if len(condensed) <= 210:
        return f'<p class="description-preview">{escape(condensed)}</p>'
    preview = condensed[:210].rsplit(" ", 1)[0] or condensed[:210]
    return (
        '<details class="description-disclosure">'
        f'<summary><span class="description-preview">{escape(preview)}…</span>'
        '<span class="expand-description">Read full description</span>'
        '<span class="collapse-description">Show less</span></summary>'
        f'<p class="description">{escape(description)}</p></details>'
    )


def employment_group(employment):
    return "internship" if employment in INTERNSHIP_TYPES else employment


def listing(job, resume, target, now):
    title = escape(str(job.get("title", "Untitled listing")))
    company = escape(str(job.get("company", "")))
    location = escape(compact_location(job.get("location", ""), eligibility=str(job.get("eligibility") or "")))
    url = escape(job["url"])
    description = str(job.get("description", ""))
    provenance = escape(", ".join(job["sources"]))
    apply_url = job.get("apply_url")
    if not isinstance(apply_url, str):
        apply_url = ""
    try:
        apply_parts = urlsplit(apply_url or "")
        valid_apply = apply_parts.scheme in {"http", "https"} and apply_parts.hostname
    except ValueError:
        valid_apply = False
    apply_link = (
        f'<a class="button primary" href="{escape(apply_url) if valid_apply else url}" '
        'target="_blank" rel="noopener noreferrer">Apply on source</a>'
    )
    date, date_kind = publication(job)
    employment = option_label(employment_group(job.get("employment")) or "job")
    eligibility = option_label(job.get("eligibility") or "uncertain")
    state = listing_state(job, now)
    category = option_label(job["category"]) if job.get("category") else ""
    experience = experience_level(job)
    pay = pay_info(job)
    tags = []
    if is_fresh_listing(job, publication, now):
        tags.append(("fresh-badge", "New"))
    tags.append(("type", employment))
    if category:
        tags.append(("", category))
    if experience != "unspecified":
        exp_kind = "experience phd" if experience == "phd" else "experience"
        tags.append((exp_kind, option_label(experience)))
    if pay["status"] != "unspecified" and pay["label"]:
        pay_kind = "pay" if pay["status"] == "paid" else "pay attention"
        tags.append((pay_kind, pay["label"]))
    tags.extend([
        ("eligibility", f"Eligibility: {eligibility}"),
        ("current" if state == "current" else "attention", option_label(state)),
        ("applied-status current" if job["applied"] else "applied-status",
         "Applied" if job["applied"] else "Not applied"),
    ])
    if job["saved"]:
        tags.append(("saved-status saved", "Saved"))
    badges = "".join(f'<span class="{kind}">{escape(label)}</span>' for kind, label in tags)
    actions = []
    for field, endpoint, positive, negative, active_class in (
        ("saved", "/save", "Save listing", "Remove saved listing", "is-saved"),
        ("applied", "/applied", "Mark applied", "Undo applied", "is-applied"),
    ):
        value = bool(job[field])
        cls = f' class="{active_class}"' if value else ""
        pressed = "true" if value else "false"
        actions.append(f"""<form action="{endpoint}" method="post">
          {return_field(target)}<input type="hidden" name="url" value="{url}">
          <button{cls} name="{field}" value="{int(not value)}" aria-pressed="{pressed}">{negative if value else positive}</button>
        </form>""")
    actions.append(f"""<form action="/dismiss" method="post">
          {return_field(target)}<input type="hidden" name="url" value="{url}">
          <button class="remove-listing" name="dismissed" value="1" aria-label="Remove listing">Remove</button>
        </form>""")
    return f"""
<article class="listing" data-url="{url}" data-applied="{int(bool(job['applied']))}" data-saved="{int(bool(job['saved']))}">
  <div class="tags">{badges}</div>
  <h3 tabindex="-1"><a href="{url}" rel="noreferrer">{title}</a></h3>
  <p class="meta">{company}{' · ' + location if location else ''}</p>
  <p class="meta">{date_kind}: {date_label(date)}</p>
  {description_preview(description)}
  <div class="actions">{apply_link}{''.join(actions)}</div>
  {fit_details(resume, description)}
  <p class="meta provenance">Sources: {provenance}</p>
</article>"""


def _source_category(source):
    status = source.get("status")
    if status == "error":
        return "error"
    if status == "ok":
        count = source.get("count")
        return "yielding" if isinstance(count, int) and count > 0 else "zero"
    return "pending"


def _source_sort_key(source):
    category = _source_category(source)
    rank = {"error": 0, "yielding": 1, "zero": 2, "pending": 3}[category]
    neg_count = -(source.get("count") or 0) if category == "yielding" else 0
    name = str(source.get("source") or "")
    return (rank, neg_count, name.casefold(), name)


def source_health(source, now):
    error = f'<p class="error">{escape(source["error"])}</p>' if source["error"] else ""
    success = date_value(source["last_success"])
    status, style = {
        "ok": ("Healthy", "current"),
        "error": ("Source outage", "attention"),
        "pending": ("Awaiting first refresh", ""),
    }[source["status"]]
    state = _source_category(source)
    fresh = "Unknown"
    if success:
        age = now - success.replace(tzinfo=timezone.utc).timestamp()
        fresh = "Within 10 hours" if age < REFRESH_INTERVAL else "10 hours or older"
    count = source["count"] if source["count"] is not None else "Unknown"
    count_attr = str(source["count"]) if isinstance(source["count"], int) else ""
    source_attr = escape(str(source["source"]).lower())
    status_attr = escape(str(source["status"]))
    return f"""
<article class="source" data-source="{source_attr}" data-status="{status_attr}" data-state="{state}" data-count="{count_attr}">
  <div class="tags"><span class="{style}">{status}</span></div>
  <h3>{escape(source["source"])}</h3>
  <dl>
    <dt>Last attempt</dt><dd>{date_label(date_value(source["last_attempt"]))}</dd>
    <dt>Last success</dt><dd>{date_label(success)}</dd>
    <dt>Latest successful yield</dt><dd>{count}</dd>
    <dt>Snapshot freshness</dt><dd>{fresh}</dd>
  </dl>
  {error}
</article>"""


def sources_section(sources, last, error, counts, target, now):
    next_due = last + REFRESH_INTERVAL if last is not None else None
    schedule = (
        date_label(datetime.fromtimestamp(next_due, timezone.utc))
        if next_due is not None else "Due now"
    )
    if next_due is not None and next_due <= now:
        schedule += " · Due"
    refreshed = date_label(datetime.fromtimestamp(last, timezone.utc)) if last is not None else "Never"
    ordered_sources = sorted(sources, key=_source_sort_key)
    health = "".join(source_health(source, now) for source in ordered_sources)
    succeeded = sum(source["status"] == "ok" for source in ordered_sources)
    yielding_count = sum(_source_category(source) == "yielding" for source in ordered_sources)
    outage_count = sum(_source_category(source) == "error" for source in ordered_sources)
    zero_yield_count = sum(_source_category(source) == "zero" for source in ordered_sources)
    total = len(ordered_sources)
    return f"""
<section id="sources" aria-labelledby="source-heading">
  <div class="panel schedule">
    <div class="toolbar">
      <h2 id="source-heading">Source health</h2>
      <form action="/refresh" method="post">{return_field(target)}<button>Refresh sources</button></form>
    </div>
    <dl>
      <dt>Refresh cadence</dt><dd>Every 10 hours</dd>
      <dt>Last refresh</dt><dd>{refreshed}</dd>
      <dt>Next due</dt><dd>{schedule}</dd>
      <dt>Latest check succeeded</dt><dd>{succeeded} of {total} sources</dd>
      <dt>Active yielding sources</dt><dd>{yielding_count}</dd>
      <dt>Outages</dt><dd>{outage_count}</dd>
      <dt>Current listings</dt><dd>{counts["listings"]}</dd>
      <dt>Missing publication dates</dt><dd>{counts["missing_dates"]}</dd>
      <dt>Listings found on multiple sources</dt><dd>{counts["multiple_sources"]}</dd>
    </dl>
    <p class="meta">Sources with failed attempts keep their last successful snapshot.</p>
    {f'<p class="error" role="status">{escape(error)}</p>' if error else ''}
  </div>
  <div class="sources-filter" role="region" aria-label="Filter sources">
    <label class="sources-search-label" for="source-search">
      <span class="sr-only">Search sources</span>
      <input type="search" id="source-search" placeholder="Filter {total} sources by name or error..." autocomplete="off">
    </label>
    <div class="sources-filter-buttons" role="group" aria-label="Filter sources by status">
      <button type="button" class="source-filter-btn is-active" data-source-filter="all" aria-pressed="true">All ({total})</button>
      <button type="button" class="source-filter-btn" data-source-filter="yielding" aria-pressed="false">Yielding ({yielding_count})</button>
      <button type="button" class="source-filter-btn" data-source-filter="error" aria-pressed="false">Outages ({outage_count})</button>
      <button type="button" class="source-filter-btn" data-source-filter="zero" aria-pressed="false">Zero yield ({zero_yield_count})</button>
    </div>
    <p class="meta sources-filter-count" id="sources-filter-status" role="status">Showing {total} of {total} sources</p>
  </div>
  <div class="source-grid">{health or '<p>No sources have reported yet.</p>'}</div>
  <p class="panel sources-empty" hidden>No sources match this filter.</p>
</section>"""


def listing_state(job, now):
    expiry = job.get("expires_at")
    if expiry is not None and expiry <= now:
        return "expired"
    return "stale" if job["stale"] else "current"


def _search_haystack(job):
    pay = pay_info(job)
    exp = experience_level(job)
    sources = " ".join(str(src) for src in job.get("sources", ()) if src)
    parts = [
        str(job.get(key, ""))
        for key in (
            "title", "company", "location", "description", "category",
            "eligibility", "employment", "project_budget", "pay", "salary",
        )
    ]
    parts.extend((
        sources,
        option_label(job["category"]) if job.get("category") else "",
        option_label(exp) if exp != "unspecified" else "",
        pay["label"],
        pay["status"] if pay["status"] != "unspecified" else "",
    ))
    return " ".join(part for part in parts if part).casefold()


def _term_matches(term, haystack):
    variants = SEARCH_ALIASES.get(term)
    if variants:
        return any(
            (re.search(rf"\b{re.escape(alias)}\b", haystack) if len(alias) <= 2 else alias in haystack)
            for alias in variants
        )
    return term in haystack


def _parse_search_query(search):
    """Parse search text into OR-groups of required terms plus excluded terms."""
    groups = []
    current = []
    excluded = []
    for match in SEARCH_TOKEN_RE.finditer(search):
        neg_quote, quoted, bare = match.groups()
        if quoted is not None:
            term = quoted.casefold().strip()
            if not term:
                continue
            if neg_quote:
                excluded.append(term)
            else:
                current.append(term)
            continue
        if bare == "OR" and current:
            groups.append(current)
            current = []
            continue
        term = bare.casefold()
        if term.startswith("-") and len(term) > 1:
            excluded.append(term[1:])
        elif term:
            current.append(term)
    if current:
        groups.append(current)
    return groups, excluded


def _matches_search(job, groups, excluded):
    if not groups and not excluded:
        return True
    haystack = _search_haystack(job)
    if any(_term_matches(term, haystack) for term in excluded):
        return False
    if not groups:
        return True
    return any(all(_term_matches(term, haystack) for term in group) for group in groups)


def catalog_section(jobs, resume, path, query, now):
    jobs = dedupe_listings(jobs)
    jobs = [job for job in jobs if not job.get("dismissed")]
    if path != "/saved":
        jobs = [
            job for job in jobs
            if not job.get("applied")
            and (job.get("expires_at") is None or job["expires_at"] > now)
            and not is_non_listing_post(job)
            and not is_low_quality_post(job)
            and not (
                (job["stale"] or job.get("expires_at") is None)
                and all(source.startswith("unstop:") for source in job["sources"])
            )
        ]
    if path == "/internships":
        jobs = [
            job for job in jobs
            if job.get("employment") in INTERNSHIP_TYPES and is_specialized_category(job)
        ]
    elif path == "/jobs":
        jobs = [
            job for job in jobs
            if job.get("employment") not in INTERNSHIP_TYPES and is_specialized_category(job)
        ]
    elif path == "/remote":
        jobs = [job for job in jobs if is_remote_listing(job)]
    elif path == "/paid-work":
        jobs = [
            job for job in jobs
            if not job["stale"]
            and job.get("employment") in {"contract", "part-time"}
            and job.get("eligibility") in {"worldwide", "india", "uncertain"}
            and is_remote_listing(job)
            and matches_pay(job, "paid")
        ]
    active_filters = FILTERS if path == "/saved" else {
        key: label for key, label in FILTERS.items() if key != "applied"
    }
    selected = {key: query.get(key, [""])[0] for key in active_filters}
    selected["employment"] = employment_group(selected["employment"])
    sort = query.get("sort", [DEFAULT_SORT])[0] or DEFAULT_SORT
    if sort not in SORT_OPTIONS:
        raise ValueError("Invalid sort mode")
    raw_seed = query.get("seed", [""])[0]
    if raw_seed and not SEED_RE.fullmatch(raw_seed):
        raise ValueError("Invalid random seed")
    seed = (raw_seed or secrets.token_hex(6)) if sort == "random" else ""
    search = query.get("q", [""])[0]
    search_groups, search_excluded = _parse_search_query(search)
    options = {
        key: {str(job[key]) for job in jobs if job.get(key)}
        for key in ("category", "eligibility", "employment")
    }
    options["source"] = {source for job in jobs for source in job.get("sources", ()) if source}
    statuses = {"current", "stale"}
    options["employment"] = {employment_group(value) for value in options["employment"]}
    if path == "/saved":
        statuses.add("expired")
    options.update(applied={"applied", "not-applied"}, freshness=statuses)
    ordered_options = {
        "experience": EXPERIENCE_FILTER_OPTIONS,
        "pay": PAY_FILTER_OPTIONS,
        "posted": POSTED_FILTER_OPTIONS,
    }
    controls = []
    for key, label in active_filters.items():
        if key in ordered_options:
            values = list(ordered_options[key])
            if selected[key] and selected[key] not in values:
                values.append(selected[key])
        else:
            values = sorted(options[key] | ({selected[key]} if selected[key] else set()))
        choices = ['<option value="">Any</option>']
        for value in values:
            active = " selected" if value == selected[key] else ""
            choices.append(
                f'<option value="{escape(value)}"{active}>{escape(filter_option_label(key, value))}</option>'
            )
        controls.append(f'<label>{label}<select name="{key}">{"".join(choices)}</select></label>')
    sort_choices = "".join(
        f'<option value="{escape(key)}"{" selected" if key == sort else ""}>{escape(label)}</option>'
        for key, label in SORT_OPTIONS.items()
    )
    controls.append(f'<label>Sort by<select name="sort">{sort_choices}</select></label>')

    matched = []
    for job in jobs:
        fields = {
            **job,
            "employment": employment_group(job.get("employment")),
            "applied": "applied" if job["applied"] else "not-applied",
            "freshness": listing_state(job, now),
        }
        if any(
            value and fields.get(key) != value
            for key, value in selected.items()
            if key not in {"source", "experience", "pay", "posted"}
        ):
            continue
        if selected["source"] and selected["source"] not in job.get("sources", ()):
            continue
        if selected["experience"] and not matches_experience(job, selected["experience"]):
            continue
        if selected["pay"] and not matches_pay(job, selected["pay"]):
            continue
        if selected["posted"] and not matches_posted(job, selected["posted"], publication, now):
            continue
        if _matches_search(job, search_groups, search_excluded):
            matched.append(job)

    results = sort_entries(matched, sort, publication, seed=seed)
    filters = {key: value for key, value in {"q": search, **selected}.items() if value}
    if sort != DEFAULT_SORT:
        filters["sort"] = sort
    first = page_url(path, filters)
    page_filters = {**filters, "seed": seed} if seed else filters
    after = query.get("after", [""])[0]
    results, cursor_fn = apply_cursor(results, sort, after)
    target = page_url(path, {**page_filters, "after": after}) if after else page_url(path, page_filters)
    next_link = ""
    if len(results) > PAGE_SIZE:
        cursor = cursor_fn(results[PAGE_SIZE - 1])
        next_page = escape(page_url(path, {**page_filters, "after": cursor}))
        next_link = f'<a class="button" id="load-more" href="{next_page}">Load more</a>'
    cards = "".join(listing(job, resume, target, now) for _, job in results[:PAGE_SIZE])
    previous = f'<a href="{escape(first)}">Back to first page</a>' if after else ""
    shuffle_link = (
        f'<a class="button shuffle-button" href="{escape(first)}">Shuffle order</a>'
        if sort == "random" else ""
    )
    seed_attr = f' data-seed="{escape(seed)}"' if seed else ""
    return f"""
<section class="panel" aria-label="Catalog filters">
  <form class="filters" method="get" action="{path}">
    <label class="search">Search listings<input type="search" name="q" value="{escape(search)}" placeholder="Keywords, skills, OR, -exclude"></label>
    {''.join(controls)}
    <div class="actions"><button class="primary">Search</button><a href="{path}">Reset</a></div>
  </form>
</section>
<section id="listings-section" aria-labelledby="listings-heading"{seed_attr}>
  <div class="toolbar"><h2 id="listings-heading">Listings</h2><div class="toolbar-meta"><p class="meta">{escape(SORT_OPTIONS[sort])}</p>{shuffle_link}</div></div>
  <div id="listing-results">{cards}</div>
  {'' if cards else '<p class="panel">No listings match this search.</p>'}
  <div class="actions pagination">{previous}{next_link}</div>
  <p id="page-status" role="status" tabindex="-1"></p>
</section>
<section class="panel" id="resume">
  <h2>Resume</h2>
  <form action="/resume" method="post">
    {return_field(target)}
    <label for="resume-text">Resume text</label>
    <textarea id="resume-text" name="resume" rows="5" spellcheck="false">{escape(resume)}</textarea>
    <p class="meta">Saved locally and used to assess listing fit. Save an empty field to clear it.</p>
    <button class="primary">Save resume</button>
  </form>
</section>"""


def workspace_page(path, jobs, resume, query, dashboard=None):
    now = time()
    title = VIEWS.get(path, "All listings")
    nav = []
    for route, name in VIEWS.items():
        current = ' aria-current="page"' if path == route else ""
        nav.append(f'<a href="{route}"{current}>{name}</a>')
    messages = {
        "complete": "Sources refreshed.",
        "errors": "Refresh finished with source errors. See source health.",
        "busy": "A refresh is already running.",
        "failed": "Refresh could not start. Check the server log and source configuration.",
    }
    notice = messages.get(query.get("refresh", [""])[0])
    status = f'<p class="notice" role="status">{notice}</p>' if notice else ""
    heading = f'<h1>{title}</h1>'
    if path == "/":
        heading = ""
    elif path != "/sources":
        heading += '<a href="#resume">Resume</a>'
    catalog = catalog_section(jobs, resume, path, query, now) if path != "/sources" else ""
    health = sources_section(*dashboard, path, now) if dashboard is not None else ""
    brand = '<h1>Internship Finder</h1>' if path == "/" else '<a class="brand" href="/">Internship Finder</a>'
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} | Internship Finder</title><link rel="stylesheet" href="/assets/workspace.css">
<script defer src="/assets/workspace.js"></script></head>
<body>
<a class="skip button" href="#workspace">Skip to content</a>
<header><div class="topbar">{brand}<nav aria-label="Workspace">{''.join(nav)}</nav></div></header>
<main id="workspace" tabindex="-1">
<div class="toolbar">{heading}</div>
{status}{catalog}{health}
</main></body></html>"""


def form_destination(target):
    parts = urlsplit(target)
    if parts.path not in WORKSPACE_PATHS or parts.scheme or parts.netloc or not target.startswith("/"):
        raise ValueError("Invalid return route")
    query = parse_qs(parts.query, max_num_fields=32)
    allowed = {
        key: values[0]
        for key, values in query.items()
        if key in {*FILTERS, "q", "sort", "seed", "after"} and not (key == "sort" and values[0] == DEFAULT_SORT)
    }
    return page_url(parts.path, allowed)


class CatalogHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def log_message(self, format, *args):
        # URLs can contain search terms. Keep request details out of logs.
        pass

    def respond(self, status, body="", *, location=None, content_type="text/plain"):
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; "
                         "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        if location:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(payload)

    def valid_host(self):
        hosts = self.headers.get_all("Host", [])
        return len(hosts) == 1 and hosts[0] in self.server.hosts

    def wants_json(self):
        accept = ",".join(self.headers.get_all("Accept", []))
        return "application/json" in accept.lower()

    def do_GET(self):
        if not self.valid_host():
            self.respond(HTTPStatus.FORBIDDEN, "Invalid Host")
            return
        path, _, query = self.path.partition("?")
        if path == "/apprenticeships":
            try:
                target = form_destination("/internships?" + query)
            except ValueError:
                target = "/internships"
            self.respond(HTTPStatus.FOUND, location=target)
            return
        if path == "/applied":
            try:
                target = form_destination("/saved?" + query)
            except ValueError:
                target = "/saved"
            self.respond(HTTPStatus.FOUND, location=target)
            return
        assets = {
            "/assets/workspace.css": ("workspace.css", "text/css"),
            "/assets/workspace.js": ("workspace.js", "text/javascript"),
        }
        if path in assets:
            filename, content_type = assets[path]
            self.respond(HTTPStatus.OK, _read_asset(filename), content_type=content_type)
            return
        if path not in WORKSPACE_PATHS:
            self.respond(HTTPStatus.NOT_FOUND, "Page not found")
            return
        product = self.server.product
        try:
            parameters = parse_qs(query, max_num_fields=32)
            with product.store() as store:
                jobs = ([] if path == "/sources" else
                        store.saved_jobs() if path == "/saved" else store.jobs())
                dashboard = (*product.source_dashboard(store.sources()), store.current_catalog_counts()
                             ) if path in {"/", "/sources"} else None
            resume = product.read_resume() if path != "/sources" else ""
            page = workspace_page(path, jobs, resume, parameters, dashboard)
        except ValueError:
            self.respond(HTTPStatus.BAD_REQUEST, "Invalid search or page")
            return
        self.respond(HTTPStatus.OK, page, content_type="text/html")

    def parse_form(self):
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get_all("Transfer-Encoding") or len(lengths) != 1:
            raise ValueError("Expected one Content-Length")
        length = int(lengths[0])
        if not 0 <= length <= MAX_FORM_BYTES:
            raise ValueError("Invalid form size")
        if length and self.headers.get_content_type() != "application/x-www-form-urlencoded":
            raise ValueError("Invalid form content type")
        data = self.rfile.read(length)
        if len(data) != length:
            raise ValueError("Incomplete form")
        fields = parse_qs(data.decode("utf-8"), keep_blank_values=True, max_num_fields=8, errors="strict")
        if any(len(values) != 1 for values in fields.values()):
            raise ValueError("Repeated form field")
        return {key: values[0] for key, values in fields.items()}

    def do_POST(self):
        if (not self.valid_host()
                or self.headers.get_all("Origin", []) != [f"http://{self.headers['Host']}"]):
            self.respond(HTTPStatus.FORBIDDEN, "Invalid Host or Origin")
            return
        if self.path not in {"/applied", "/save", "/dismiss", "/resume", "/refresh"}:
            self.respond(HTTPStatus.NOT_FOUND, "Page not found")
            return

        product = self.server.product
        as_json = self.wants_json()
        payload = None
        try:
            fields = self.parse_form()
            location = form_destination(fields.get("return_to", "/sources" if self.path == "/refresh" else "/"))
            if self.path in {"/applied", "/save", "/dismiss"}:
                field = {"/applied": "applied", "/save": "saved", "/dismiss": "dismissed"}[self.path]
                if fields[field] not in {"0", "1"}:
                    raise ValueError("Invalid listing state")
                value = fields[field] == "1"
                with product.store() as store:
                    update = {
                        "applied": store.set_applied,
                        "saved": store.set_saved,
                        "dismissed": store.set_dismissed,
                    }[field]
                    update(fields["url"], value)
                    state = store.get_job_state(fields["url"])
                if state is None:
                    if as_json:
                        self.respond(
                            HTTPStatus.NOT_FOUND,
                            json.dumps({"ok": False, "error": "Listing not found"}),
                            content_type="application/json",
                        )
                        return
                else:
                    payload = {
                        "ok": True,
                        "url": state["url"],
                        "applied": state["applied"],
                        "saved": state["saved"],
                        "dismissed": state["dismissed"],
                    }
            elif self.path == "/resume":
                product.save_resume(fields["resume"])
                location += "#resume"
                payload = {"ok": True}
            else:
                destination = "/" if location == "/" else "/sources"
                outcome = refresh_safely(product, force=True)
                location = page_url(destination, {"refresh": outcome}) + "#sources"
                payload = {"ok": True, "outcome": outcome}
        except (KeyError, ValueError):
            self.respond(HTTPStatus.BAD_REQUEST, "Invalid form")
            return
        except (OSError, sqlite3.Error):
            logging.exception("Could not update local data")
            self.respond(HTTPStatus.INTERNAL_SERVER_ERROR, "Could not update local data")
            return
        if as_json:
            self.respond(HTTPStatus.OK, json.dumps(payload), content_type="application/json")
            return
        self.respond(HTTPStatus.SEE_OTHER, location=location)


class CatalogServer(ThreadingHTTPServer):
    def __init__(self, product, port):
        self.product = product
        super().__init__(("127.0.0.1", port), CatalogHandler)
        port = self.server_port
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            self.hosts.update(("127.0.0.1", "localhost"))


def refresh_safely(product, *, force=False):
    try:
        return product.refresh(force=force)
    except (OSError, ValueError, sqlite3.Error):
        logging.exception("Could not refresh sources")
        return "failed"


def scheduled_refresh(product, stop):
    while not stop.is_set():
        refresh_safely(product)
        stop.wait(60)


def serve(product, port=8765):
    stop = Event()
    with CatalogServer(product, port) as server:
        with product.store() as store:
            import_openings(store)
        worker = Thread(target=scheduled_refresh, args=(product, stop), daemon=True)
        worker.start()
        print(f"Internship Finder is listening on http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        finally:
            stop.set()
