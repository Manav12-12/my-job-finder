# Internship Finder

A private, local-only workspace for AI & Agentic Systems, Cybersecurity & GRC, LLM Evaluation & RLVR, and General Software Development jobs and internships.
All saved listings, application tracking, removed listings, and uploaded resumes stay strictly on your local machine outside the repository.

## Run locally

Use Python 3.11 or later with `uv`.
The application runs strictly on loopback (`127.0.0.1`) with zero external Python runtime dependencies (PDF resume extraction uses `pdftotext` from `poppler-utils`, and DOCX extraction uses Python's standard library).

```sh
uv sync --locked
uv run --locked internship-finder serve
```

Open `http://127.0.0.1:8765` in your browser.
Use `serve --port 9000` to choose another port.

### Views and track subcategories

Choose **Jobs** (`/jobs`) for full-time, contract, and part-time roles, **Internships** (`/internships`) for internships and apprenticeships, **Applied** (`/saved`) for your applied and saved listings, or **Sources** (`/sources`) for live source health.
The home view (`/`) combines all listing types.
Under **Jobs**, **Internships**, and **All listings**, use the four subcategory tabs to focus on each resume track plus general software development:

- **AI & Agentic Systems**: multi-agent orchestration, harness engineering, MCP, RAG, local LLM inference, and applied AI engineering.
- **Cybersecurity & GRC**: AppSec, cloud security, GRC (NIST, ISO 27001, SOC 2, PCI DSS, OSCAL, OPA Rego), threat detection, pentesting, and hardware security.
- **LLM Eval & RLVR**: LLM evaluation, benchmark design, automated grading, trace replay, RLVR, post-training, and AI safety.
- **General Software Dev**: backend, full-stack, systems, Rust, Python, TypeScript, and infrastructure roles.

Every listing card carries clear badges indicating remote vs non-remote work mode (`Remote · Worldwide`, `Remote · India`, `Hybrid · Bengaluru`, `Hybrid · India`, `On-site · India`) and highlights contractual or part-time roles (`Contract`, `Part-time`) directly on the card alongside track, resume match percentage, experience level (including **PhD / Doctoral**), pay, and **New** freshness (published within the last 3 days).

### Search, filters, and sorting

Search supports field-weighted relevance ranking across titles, tracks, extracted skills, companies, locations, sources, and descriptions.
Queries support quoted phrases (`"model context protocol"`), `OR` groups (`rust OR fastapi`), `-exclude` terms (`-senior`), field prefixes (`title:`, `company:`, `loc:`, `source:`, `track:`, `skill:`), strict word boundaries for short tech tokens (`go`, `c`, `rl`, `mcp`, `grc`), domain synonyms, light stemming, and single-character typo tolerance for longer words.
Entering a search query automatically ranks results by **Best match (search)** unless you choose another sort order.
You can also sort by **Best resume match**, **Random order** (source-diversified with a **Shuffle order** button), **Latest first**, **Oldest first**, **Source (A-Z / Z-A)**, **Pay (highest first)**, or **Experience**.
Use the category, work mode (`Remote`, `Hybrid`, `On-site`), eligibility, employment, source, experience level, pay, **Posted** recency (`Last 24 hours` to `Last 30 days`), and listing-status filters alongside search.

### Multi-resume upload and fit matching

Upload your 3 track resumes (`.pdf`, `.docx`, `.txt`, or `.md`) directly in the **Resumes & local fit matching** panel or import a folder from the CLI:

```sh
uv run --locked internship-finder import-resumes ~/path/to/resumes
```

The workspace extracts technical skills and domain signals locally, scores every listing against all uploaded resume tracks, shows a **Resume fit** badge on matching cards, and provides skill and criteria breakdowns under **Fit details**.
You can also paste quick override text in the optional **Resume text** box and save an empty field to clear it.
All resume files and extracted profiles are stored with `0600` permissions inside your private local state directory and never leave your device.

### Tracking actions

- **Apply on source** opens the employer or provider listing in a new tab.
- **Save listing** adds a local bookmark with an emerald **Saved** badge and toast confirmation.
- **Mark applied** moves the listing out of active catalog views into **Applied** (`/saved`) with a one-click **Undo** toast.
- **Remove** permanently hides an unwanted listing across future refreshes with an **Undo** toast.
- **Load more** retrieves up to 12 additional listings in place while preserving active filters and keyboard focus.

## Local privacy and background refresh

Local state defaults to `${XDG_STATE_HOME}/internship-finder` when an absolute `XDG_STATE_HOME` is set, or `~/.local/state/internship-finder` otherwise.
The data directory must be private (mode `0700`) and not a symlink, and all state files are stored with mode `0600`.
The HTTP server binds exclusively to `127.0.0.1`, validates the `Host` header, and rejects cross-origin writes.

```sh
uv run --locked internship-finder --data-dir ~/.internship-finder --config ./sources.json serve
uv run --locked internship-finder --data-dir ~/.internship-finder --config ./sources.json refresh
uv run --locked internship-finder export-backup --output ~/internship-finder-backup.json
```

The server checks for a due refresh at startup and once a minute while running, refreshing every 10 hours and catching up automatically on startup if the interval elapsed while stopped.
To keep the catalog fresh while the server is stopped, schedule `uv run --locked internship-finder refresh --due` hourly using a user cron job or systemd user timer.
If you want private access from another device you own without publishing to the public internet, access the local server over a private mesh VPN such as Tailscale rather than exposing it publicly.

## Sources

The bundled `sources.json` keeps only live-verified, actively yielding sources focused on worldwide remote roles and India non-remote/remote roles across all four tracks.
Unproductive zero-yield boards, broken scrapers, and micro-gig spam feeds are excluded, and **Internshala** is strictly capped (`max_listings: 30`) with track-balanced, quality-first selection so it cannot dominate the board.
Removed sources are retired cleanly on refresh while preserving any saved or applied listings.
See [Source coverage](docs/source-coverage.md) for connector details, eligibility rules, and quality guards.

## Verification

Run the unit and contract test suites:

```sh
uv run --locked pytest -q
uv run --locked python -m unittest discover -s qa -v
```

Run end-to-end Chromium verification when Playwright and Chromium are installed:

```sh
WORKSPACE_CHROMIUM=1 uv run --locked python -m unittest discover -s tests -p test_workspace.py -v
uv run --locked python qa/browser_trial.py .
```
