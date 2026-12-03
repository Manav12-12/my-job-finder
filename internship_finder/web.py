"""Private, server-rendered catalog and scheduled source refresh."""

import json
import logging
import os
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing, contextmanager
from html import escape
from http import HTTPStatus
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from time import time
from urllib.parse import parse_qs

from .fit import assess
from .sources import fetch
from .storage import Store


REFRESH_INTERVAL = 48 * 60 * 60
DEFAULT_SOURCE_CONCURRENCY = 6
MAX_FORM_BYTES = 512 * 1024
FILTERS = {
    "category": "Category",
    "eligibility": "Eligibility",
    "employment": "Employment",
    "applied": "Application status",
    "freshness": "Listing status",
}
FIT_FIELDS = {
    "required_matches": "Required skills found",
    "required_gaps": "Required skills missing",
    "preferred_matches": "Preferred skills found",
    "preferred_gaps": "Preferred skills missing",
    "unknowns": "Uncertain criteria",
}
CSS = """
:root{color-scheme:dark;background:#0b100e;color:#e7f0eb;font:16px/1.55 system-ui,sans-serif;
--green:#8ee8ae;--muted:#a8bbb0;--border:#2d4437;--panel:#131d17}
*{box-sizing:border-box}body{margin:0}main{max-width:72rem;margin:auto;padding:2rem 1.25rem 4rem}
header,.toolbar,.filters,.actions{display:flex;gap:1rem;flex-wrap:wrap;align-items:center}
header,.toolbar{justify-content:space-between}header{border-bottom:1px solid var(--border)}
h1{font-size:clamp(2rem,5vw,3rem);letter-spacing:-.045em;margin:.5rem 0 1rem}
h2,h3{line-height:1.25;margin:0 0 .65rem}a,summary{color:var(--green)}
summary{cursor:pointer;font-weight:600}a:hover{text-decoration:none}
section{margin:1.5rem 0}.panel,article{padding:1.15rem;border:1px solid var(--border);
border-radius:.75rem;background:var(--panel)}article+article{margin-top:.85rem}
.filters,.actions{align-items:end}.filters label{flex:1 1 9rem}.filters .search{flex:2 1 16rem}
input,select,textarea,button{border:1px solid var(--border);border-radius:.45rem;
font:inherit;color:inherit;background:#0b100e;padding:.5rem .75rem}
input,select,textarea{display:block;width:100%;margin-top:.25rem}textarea{resize:vertical}
button{cursor:pointer;color:var(--green);font-weight:600}
button.primary{background:var(--green);color:#0b100e;border-color:var(--green)}
:focus-visible{outline:2px solid var(--green);outline-offset:3px}
.meta,.tags{color:var(--muted);margin:.4rem 0 .85rem}.tags{display:flex;gap:.5rem;flex-wrap:wrap}
.tags span{padding:.13rem .55rem;border:1px solid var(--border);border-radius:1rem;font-size:.88rem}
details{margin-top:.85rem}dd{margin:0 0 .65rem;color:var(--muted)}
.description{white-space:pre-wrap;overflow-wrap:anywhere}.health{overflow-wrap:anywhere}
.notice{border-left:3px solid var(--green);padding-left:.75rem}nav{display:flex;gap:1rem}
"""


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
                concurrency = config.get("source_concurrency", DEFAULT_SOURCE_CONCURRENCY)
                if type(concurrency) is not int or not 1 <= concurrency <= 24:
                    raise ValueError("source_concurrency must be an integer from 1 to 24")
                failed = False
                with self.store() as store, ThreadPoolExecutor(max_workers=concurrency) as workers:
                    pending = {
                        workers.submit(fetch_snapshot, config, entry): name
                        for name, entry in configured.items()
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


def fetch_snapshot(config, entry):
    return list(fetch({**config, "sources": [entry]}))


def source_name(entry):
    provider = entry.get("type")
    identity = entry.get("board") or entry.get("url") or entry.get("company") or "unnamed"
    region = "eu:" if provider == "lever" and entry.get("region") == "eu" else ""
    return f"{provider}:{region}{identity}"


def option_label(value):
    return {
        "machine-learning": "AI / Machine learning",
        "bengaluru-hybrid": "Bengaluru hybrid",
    }.get(value, value.replace("-", " ").capitalize())


def fit_details(resume, description):
    if not resume.strip():
        return '<a href="#resume">Add resume text to assess fit</a>'
    result = assess(resume, description)
    score = result["score"]
    heading = f"Fit details · {score:.0%} matched" if score is not None else "Fit details"
    criteria = "".join(
        f"<dt>{label}</dt><dd>{escape(', '.join(result[key])) or 'None identified'}</dd>"
        for key, label in FIT_FIELDS.items()
    )
    return f"<details><summary>{heading}</summary><dl>{criteria}</dl></details>"


def listing(job, resume):
    title = escape(str(job.get("title", "Untitled listing")))
    company = escape(str(job.get("company", "")))
    location = escape(str(job.get("location", "")))
    url = escape(job["url"])
    description = str(job.get("description", ""))
    applied = job["applied"]
    provenance = ", ".join(job["sources"])
    apply_link = (
        f'<a href="{escape(job["apply_url"])}" rel="noreferrer">Apply on source</a>'
        if job.get("apply_url") else ""
    )
    values = [
        option_label(str(job.get(field, ""))) for field in ("category", "employment", "eligibility")
        if job.get(field)
    ]
    values.extend(["Stale" if job["stale"] else "Current", "Applied" if applied else "Not applied"])
    tags = "".join(f"<span>{escape(value)}</span>" for value in values)
    return f"""
<article>
  <h3><a href="{url}" rel="noreferrer">{title}</a></h3>
  <p class="meta">{company}{' · ' + location if location else ''}</p>
  <p class="meta">Sources: {escape(provenance)}</p>
  <div class="tags">{tags}</div>
  <div class="actions">
    {apply_link}
    <form action="/applied" method="post">
      <input type="hidden" name="url" value="{url}">
      <button name="applied" value="{0 if applied else 1}">{'Undo applied' if applied else 'Mark applied'}</button>
    </form>
    {fit_details(resume, description)}
  </div>
  <details><summary>Listing description</summary><p class="description">{escape(description)}</p></details>
</article>"""


def source_health(source):
    error = f'<br>{escape(source["error"])}' if source["error"] else ""
    return (
        f'<li><strong>{escape(source["source"])}</strong> · '
        f'{escape(source["status"])}<br>Last attempt {escape(source["last_attempt"])}'
        f'<br>Last success {escape(source["last_success"] or "Never")}{error}</li>'
    )


def catalog_page(jobs, sources, resume, query):
    now = time()
    jobs = [job for job in jobs if job.get("expires_at", now + 1) > now]
    selected = {key: query.get(key, [""])[0] for key in FILTERS}
    search = query.get("q", [""])[0]
    terms = search.casefold().split()
    options = {
        key: sorted({str(job[key]) for job in jobs if job.get(key)})
        for key in ("category", "eligibility", "employment")
    }
    options.update(applied=["applied", "not-applied"], freshness=["current", "stale"])
    controls = []
    for key, label in FILTERS.items():
        choices = ['<option value="">Any</option>']
        for value in options[key]:
            active = " selected" if value == selected[key] else ""
            choices.append(f'<option value="{escape(value)}"{active}>{escape(option_label(value))}</option>')
        controls.append(f'<label>{label}<select name="{key}">{"".join(choices)}</select></label>')

    results = []
    for job in sorted(jobs, key=lambda item: (item["stale"], str(item.get("title", "")).casefold())):
        fields = {
            **job,
            "applied": "applied" if job["applied"] else "not-applied",
            "freshness": "stale" if job["stale"] else "current",
        }
        if any(value and fields.get(key) != value for key, value in selected.items()):
            continue
        searchable = " ".join(str(job.get(key, "")) for key in (
            "title", "company", "location", "description", "category", "eligibility", "employment"
        )).casefold()
        if all(term in searchable for term in terms):
            results.append(listing(job, resume))

    messages = {
        "complete": "Sources refreshed.",
        "errors": "Refresh finished with source errors. See source health.",
        "busy": "A refresh is already running.",
        "failed": "Refresh could not start. Check the server log and source configuration.",
    }
    notice = messages.get(query.get("refresh", [""])[0])
    status = f'<p class="notice" role="status">{notice}</p>' if notice else ""
    health = "".join(source_health(source) for source in sources)
    health = f'<ul class="health">{health}</ul>' if health else "<p>No sources have reported yet.</p>"
    healthy = sum(source["status"] == "ok" for source in sources)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Internship Finder</title><style>{CSS}</style></head>
<body><main>
<header>
  <h1>Internship Finder</h1>
  <nav aria-label="Page sections"><a href="#resume">Resume</a><a href="#sources">Source health</a></nav>
</header>
{status}
<section class="panel" aria-label="Catalog filters">
  <form class="filters" method="get" action="/">
    <label class="search">Search listings<input type="search" name="q" value="{escape(search)}"></label>
    {''.join(controls)}
    <button class="primary">Search</button><a href="/">Reset</a>
  </form>
</section>
<section aria-labelledby="listings-heading">
  <h2 id="listings-heading">{len(results)} {'listing' if len(results) == 1 else 'listings'}</h2>
  {''.join(results) or '<p class="meta">No listings match this search.</p>'}
</section>
<section class="panel" id="resume">
  <h2>Resume</h2>
  <form action="/resume" method="post">
    <label for="resume-text">Resume text</label>
    <textarea id="resume-text" name="resume" rows="7" spellcheck="false">{escape(resume)}</textarea>
    <p class="meta">Saved locally and used to assess listing fit. Save an empty field to clear it.</p>
    <button class="primary">Save resume</button>
  </form>
</section>
<section class="panel" id="sources">
  <div class="toolbar">
    <h2>Source health</h2>
    <form action="/refresh" method="post"><button>Refresh sources</button></form>
  </div>
  <p class="meta">{healthy} of {len(sources)} sources checked successfully in their latest attempt.</p>
  {health}
</section>
</main></body></html>"""


class CatalogHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def log_message(self, format, *args):
        # URLs can contain search terms. Keep request details out of logs.
        pass

    def respond(self, status, body="", *, location=None, html=False):
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8" if html else "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; "
                         "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        if location:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(payload)

    def valid_host(self):
        hosts = self.headers.get_all("Host", [])
        return len(hosts) == 1 and hosts[0] in self.server.hosts

    def do_GET(self):
        if not self.valid_host():
            self.respond(HTTPStatus.FORBIDDEN, "Invalid Host")
            return
        path, _, query = self.path.partition("?")
        if path != "/":
            self.respond(HTTPStatus.NOT_FOUND, "Page not found")
            return
        try:
            parameters = parse_qs(query, max_num_fields=32)
        except ValueError:
            self.respond(HTTPStatus.BAD_REQUEST, "Invalid search")
            return
        product = self.server.product
        with product.store() as store:
            jobs, sources = store.jobs(), store.sources()
        page = catalog_page(jobs, sources, product.read_resume(), parameters)
        self.respond(HTTPStatus.OK, page, html=True)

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
        if self.path not in {"/applied", "/resume", "/refresh"}:
            self.respond(HTTPStatus.NOT_FOUND, "Page not found")
            return

        product = self.server.product
        location = "/"
        try:
            fields = self.parse_form()
            if self.path == "/applied":
                if fields["applied"] not in {"0", "1"}:
                    raise ValueError("Invalid application status")
                with product.store() as store:
                    store.set_applied(fields["url"], fields["applied"] == "1")
            elif self.path == "/resume":
                product.save_resume(fields["resume"])
                location = "/#resume"
            else:
                location = f"/?refresh={refresh_safely(product, force=True)}#sources"
        except (KeyError, ValueError):
            self.respond(HTTPStatus.BAD_REQUEST, "Invalid form")
            return
        except (OSError, sqlite3.Error):
            logging.exception("Could not update local data")
            self.respond(HTTPStatus.INTERNAL_SERVER_ERROR, "Could not update local data")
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
        worker = Thread(target=scheduled_refresh, args=(product, stop), daemon=True)
        worker.start()
        print(f"Internship Finder is listening on http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        finally:
            stop.set()
