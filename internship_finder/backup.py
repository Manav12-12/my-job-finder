"""Export private local resume profiles, saved listings, applied flags, and dismissed URLs."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from time import time


def export_backup(product, output_path: Path | str, *, now: float | None = None) -> dict:
    """Write a private 0600 JSON backup of local resumes, saved/applied listings, and dismissals."""
    current_time = time() if now is None else now
    exported_at = datetime.fromtimestamp(current_time, timezone.utc).isoformat().replace("+00:00", "Z")
    resume = product.read_resume()
    resumes = product.read_resumes()
    with product.store() as store:
        saved_jobs = store.saved_jobs(include_dismissed=True)
        all_jobs = store.jobs(include_dismissed=True)
        dismissed = store.dismissed_urls()

    payload = {
        "version": 2,
        "exported_at": exported_at,
        "resume": resume,
        "resumes": resumes,
        "saved": sorted(job["url"] for job in saved_jobs),
        "applied": sorted(job["url"] for job in all_jobs if job.get("applied")),
        "dismissed": dismissed,
        "saved_listings": {job["url"]: job for job in saved_jobs},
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
        "dismissed": len(payload["dismissed"]),
        "has_resume": bool(resume.strip() or resumes),
        "resume_slots": len(resumes),
    }
