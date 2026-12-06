"""Export the catalog and workspace as a static bundle for GitHub Pages / Cloudflare Pages."""

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from time import time
from urllib.parse import urlsplit

from .classify import (
    _normalize_utc,
    _publication_tier_asc,
    experience_level,
    is_remote_listing,
    pay_info,
)
from .paid_work import import_openings
from .sources import _is_blocked_platform
from .web import (
    ASSETS,
    REFRESH_INTERVAL,
    employment_group,
    listing_state,
    publication,
    refresh_safely,
)


_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

_STATIC_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>All listings | Internship Finder</title>
  <link rel="stylesheet" href="./assets/workspace.css">
  <script defer src="./assets/static_app.js"></script>
</head>
<body>
  <a class="skip button" href="#workspace">Skip to content</a>
  <header>
    <div class="topbar">
      <a class="brand" id="brand-link" href="#/">Internship Finder</a>
      <nav aria-label="Workspace" id="workspace-nav">
        <a href="#/jobs" data-route="/jobs">Jobs</a>
        <a href="#/internships" data-route="/internships">Internships</a>
        <a href="#/remote" data-route="/remote">Remote</a>
        <a href="#/paid-work" data-route="/paid-work">Paid Work</a>
        <a href="#/saved" data-route="/saved">Saved</a>
        <a href="#/sources" data-route="/sources">Sources</a>
      </nav>
    </div>
  </header>
  <main id="workspace" tabindex="-1">
    <p class="panel" id="loading-panel">Loading listings...</p>
    <noscript>
      <p class="panel">JavaScript is required to browse the static site. Your resume, saved listings, and applied status are stored privately in your browser.</p>
    </noscript>
  </main>
</body>
</html>
"""


def _valid_http_url(value):
    if not isinstance(value, str) or not value:
        return ""
    try:
        parts = urlsplit(value)
        if parts.scheme in {"http", "https"} and parts.hostname and not _is_blocked_platform(value):
            return value
    except ValueError:
        pass
    return ""


def serialize_job(job, now):
    """Serialize a listing for static JSON with precomputed classification and zero private flags."""
    pub_date, pub_kind = publication(job)
    if pub_date is not None:
        pub_utc = _normalize_utc(pub_date)
        pub_tier = _publication_tier_asc(job, pub_kind)
        pub_iso = pub_date.isoformat()
        pub_tz = pub_date.tzinfo is not None
        pub_ms = int(round(pub_utc.timestamp() * 1000))
    else:
        pub_tier = 3
        pub_iso = ""
        pub_tz = False
        pub_ms = 0

    return {
        "url": job["url"],
        "apply_url": _valid_http_url(job.get("apply_url")),
        "title": str(job.get("title", "Untitled listing")),
        "company": str(job.get("company", "")),
        "location": str(job.get("location", "")),
        "description": str(job.get("description", "")),
        "category": str(job.get("category", "")),
        "eligibility": str(job.get("eligibility") or "uncertain"),
        "employment": str(job.get("employment") or "unspecified"),
        "employment_group": employment_group(job.get("employment")) or "job",
        "sources": [str(src) for src in job.get("sources", ()) if src],
        "stale": bool(job.get("stale")),
        "state": listing_state(job, now),
        "experience": experience_level(job),
        "pay": pay_info(job),
        "is_remote": is_remote_listing(job),
        "published_at": job.get("published_at"),
        "source_updated_at": job.get("source_updated_at"),
        "first_seen": job.get("first_seen"),
        "expires_at": job.get("expires_at"),
        "pub_iso": pub_iso,
        "pub_tz": pub_tz,
        "pub_kind": pub_kind,
        "pub_tier": pub_tier,
        "pub_ms": pub_ms,
    }


def _include_in_public_catalog(job, now):
    url = str(job.get("url", ""))
    if not _valid_http_url(url):
        return False
    expiry = job.get("expires_at")
    if expiry is not None and expiry <= now:
        return False
    sources = job.get("sources", ())
    if (job.get("stale") or expiry is None) and sources and all(
        str(src).startswith("unstop:") for src in sources
    ):
        return False
    return True


def _write_text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def export_static(product, output_dir, *, refresh=False, repo="", now=None):
    """Build a deployable static site bundle (HTML, CSS, JS, JSON) for GitHub/Cloudflare Pages."""
    refresh_outcome = None
    if refresh:
        with product.store() as store:
            import_openings(store)
        refresh_outcome = refresh_safely(product, force=True)
        if refresh_outcome == "failed":
            raise RuntimeError("Source refresh failed before static export")

    current_time = time() if now is None else now
    generated_at = datetime.fromtimestamp(current_time, timezone.utc).isoformat().replace("+00:00", "Z")

    with product.store() as store:
        raw_jobs = store.jobs()
        sources, last_refresh, config_error = product.source_dashboard(store.sources())
        counts = store.current_catalog_counts()

    public_jobs = [
        serialize_job(job, current_time)
        for job in raw_jobs
        if _include_in_public_catalog(job, current_time)
    ]

    clean_repo = repo.strip() if isinstance(repo, str) else ""
    actions_url = (
        f"https://github.com/{clean_repo}/actions/workflows/pages.yml"
        if _REPO_RE.fullmatch(clean_repo)
        else ""
    )

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    _write_text(out / ".nojekyll", "")
    _write_text(out / "index.html", _STATIC_HTML)
    _write_text(out / "404.html", _STATIC_HTML)
    _write_text(out / "assets" / "workspace.css", (ASSETS / "workspace.css").read_text(encoding="utf-8"))
    _write_text(out / "assets" / "static_app.js", (ASSETS / "static_app.js").read_text(encoding="utf-8"))

    catalog_payload = {
        "version": 1,
        "generated_at": generated_at,
        "count": len(public_jobs),
        "jobs": public_jobs,
    }
    sources_payload = {
        "version": 1,
        "generated_at": generated_at,
        "refresh_interval": REFRESH_INTERVAL,
        "last_refresh": last_refresh,
        "next_due": (last_refresh + REFRESH_INTERVAL) if last_refresh is not None else None,
        "counts": counts,
        "error": config_error,
        "actions_url": actions_url,
        "sources": sources,
    }
    _write_text(
        out / "data" / "catalog.json",
        json.dumps(catalog_payload, ensure_ascii=False, separators=(",", ":")),
    )
    _write_text(
        out / "data" / "sources.json",
        json.dumps(sources_payload, ensure_ascii=False, separators=(",", ":")),
    )
    return {
        "output": str(out),
        "listings": len(public_jobs),
        "sources": len(sources),
        "refresh_outcome": refresh_outcome,
    }


def export_backup(product, output_path, *, now=None):
    """Export private local resume, saved listings, and applied flags into a portable JSON backup."""
    current_time = time() if now is None else now
    exported_at = datetime.fromtimestamp(current_time, timezone.utc).isoformat().replace("+00:00", "Z")
    resume = product.read_resume()
    with product.store() as store:
        saved_jobs = store.saved_jobs()
        all_jobs = store.jobs()

    payload = {
        "version": 1,
        "exported_at": exported_at,
        "resume": resume,
        "saved": sorted(job["url"] for job in saved_jobs),
        "applied": sorted(job["url"] for job in all_jobs if job.get("applied")),
        "saved_listings": {job["url"]: serialize_job(job, current_time) for job in saved_jobs},
    }

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=target.parent, delete=False
    ) as tmp:
        tmp_path = Path(tmp.name)
        try:
            os.chmod(tmp_path, 0o600)
            tmp.write(data)
            tmp.close()
            tmp_path.replace(target)
        finally:
            tmp_path.unlink(missing_ok=True)
    return {
        "output": str(target),
        "saved": len(payload["saved"]),
        "applied": len(payload["applied"]),
        "has_resume": bool(resume.strip()),
    }
