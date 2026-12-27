# Internship Finder

A private, local-only workspace for AI & Agentic Systems, Cybersecurity & GRC, LLM Evaluation & RLVR, and General Software Development jobs and internships.
All saved listings, application tracking, removed listings, and uploaded resumes stay strictly on your local machine outside the repository.

## Prerequisites

- Python 3.11 or later with `uv`.
- `pdftotext` (from `poppler` / `poppler-utils`) for PDF resume extraction.
- DOCX, TXT, and Markdown resume extraction uses Python's standard library with zero external runtime packages.

## Quick Start

Install dependencies and launch the workspace on loopback (`127.0.0.1`):

```sh
uv sync --locked
uv run --locked internship-finder serve
```

Open `http://127.0.0.1:8765` in your browser.
Press `Ctrl+C` in the terminal to stop a foreground server cleanly.

## Command Reference

All commands use global flags before the subcommand when overriding the default data directory (`~/.local/state/internship-finder` or `${XDG_STATE_HOME}/internship-finder`) or config file (`./sources.json`).

### Setup and Server

```sh
# Install or sync locked project dependencies into .venv
uv sync --locked

# Start the local web workspace on the default port (127.0.0.1:8765)
uv run --locked internship-finder serve

# Start on a custom loopback port
uv run --locked internship-finder serve --port 9000

# Start with a custom private data directory and source config
uv run --locked internship-finder --data-dir ~/.internship-finder --config ./sources.json serve
```

### Refreshing Sources

```sh
# Force an immediate refresh of all configured sources
uv run --locked internship-finder refresh

# Refresh only if the last completed refresh is at least 10 hours old
uv run --locked internship-finder refresh --due

# Refresh with a custom data directory and source config
uv run --locked internship-finder --data-dir ~/.internship-finder --config ./sources.json refresh
```

### Importing Resumes

```sh
# Auto-detect and import all resumes (.pdf, .docx, .txt, .md) from a folder
uv run --locked internship-finder import-resumes ~/Documents/resume

# Import or replace a single resume for a specific track
# Valid tracks: ai-agents, cybersecurity, llm-eval-rl
uv run --locked internship-finder import-resumes ~/Documents/resume/ai_resume.pdf --track ai-agents
uv run --locked internship-finder import-resumes ~/Documents/resume/security_resume.pdf --track cybersecurity
uv run --locked internship-finder import-resumes ~/Documents/resume/eval_resume.pdf --track llm-eval-rl
```

You can also upload, replace, or clear any of the three resume slots directly from the **Resumes & local fit matching** panel in the web interface.

### Private Backup

```sh
# Export resumes, saved, applied, and dismissed state as a mode-0600 JSON file
uv run --locked internship-finder export-backup --output ~/internship-finder-backup.json
```

### Tests and Verification

```sh
# Compile check across package modules
uv run --locked python -m compileall -q internship_finder

# Unit and integration tests
uv run --locked pytest -q

# QA contract tests
uv run --locked python -m unittest discover -s qa -v

# Browser E2E tests (requires Chromium via Playwright)
uv run --with playwright python qa/browser_trial.py .
WORKSPACE_CHROMIUM=1 uv run --with playwright python -m unittest discover -s tests -p test_workspace.py -v
```

## Running in the Background (No Persistent Terminal)

The server handles `SIGTERM` and `SIGINT` gracefully by stopping the background refresh scheduler, finishing any in-flight HTTP request, closing the loopback socket, and exiting with code `0`.

### Option 1: `systemd --user` Service (Recommended on Linux)

Running as a `systemd --user` service keeps Internship Finder running in the background without an open terminal, restarts it automatically on failure, captures logs in `journald`, and starts it automatically when you log in.

Run these commands once from the repository root (after `uv sync --locked`):

```sh
mkdir -p ~/.config/systemd/user
cat <<EOF > ~/.config/systemd/user/internship-finder.service
[Unit]
Description=Internship Finder local workspace
After=network-online.target

[Service]
Type=simple
WorkingDirectory=$(pwd)
ExecStart=$(pwd)/.venv/bin/internship-finder serve --port 8765
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now internship-finder.service
```

Manage the background service:

```sh
# Check status
systemctl --user status internship-finder.service

# View live logs
journalctl --user -u internship-finder.service -f

# Restart after updating code or sources.json
systemctl --user restart internship-finder.service

# Cleanly shut down the service now (keeps auto-start enabled for next login)
systemctl --user stop internship-finder.service

# Cleanly shut down now AND disable auto-start on login
systemctl --user disable --now internship-finder.service
```

To completely remove the user service unit later:

```sh
systemctl --user disable --now internship-finder.service
rm -f ~/.config/systemd/user/internship-finder.service
systemctl --user daemon-reload
```

By default, `systemd --user` services run while your user session is logged in.
If you want the service to stay alive even after logging out completely, enable lingering once:

```sh
loginctl enable-linger "$USER"
```

### Option 2: Detached Process with a PID File (No `systemd` Needed)

If you prefer a one-off background process without creating a `systemd` unit, start the `.venv` entrypoint directly with `setsid` so closing your terminal will not terminate it:

```sh
mkdir -p ~/.local/state/internship-finder && chmod 700 ~/.local/state/internship-finder
setsid "$(pwd)/.venv/bin/internship-finder" serve --port 8765 \
  </dev/null >>~/.local/state/internship-finder/server.log 2>&1 &
echo $! > ~/.local/state/internship-finder/server.pid
```

Check that it is running or inspect logs:

```sh
ps -p "$(cat ~/.local/state/internship-finder/server.pid)" -o pid,etime,cmd
tail -f ~/.local/state/internship-finder/server.log
```

Cleanly shut down the detached background server:

```sh
kill -TERM "$(cat ~/.local/state/internship-finder/server.pid)"
rm -f ~/.local/state/internship-finder/server.pid
```

Verify nothing is still listening on port `8765`:

```sh
ss -ltnp | grep 8765 || echo "Server stopped cleanly"
```

## Workspace Features

### Views and Track Subcategories

Choose **Jobs** (`/jobs`) for full-time, contract, and part-time roles, **Internships** (`/internships`) for internships and apprenticeships, **Applied** (`/saved`) for your applied and saved listings, or **Sources** (`/sources`) for live source health.
The home view (`/`) combines all listing types.
Under **Jobs**, **Internships**, and **All listings**, use the four subcategory tabs to focus on each resume track plus general software development:

- **AI & Agentic Systems**: multi-agent orchestration, harness engineering, MCP, RAG, local LLM inference, and applied AI engineering.
- **Cybersecurity & GRC**: AppSec, cloud security, GRC (NIST, ISO 27001, SOC 2, PCI DSS, OSCAL, OPA Rego), threat detection, pentesting, and hardware security.
- **LLM Eval & RLVR**: LLM evaluation, benchmark design, automated grading, trace replay, RLVR, post-training, and AI safety.
- **General Software Dev**: backend, full-stack, systems, Rust, Python, TypeScript, and infrastructure roles.

Every listing card carries badges for work mode (`Remote · Worldwide`, `Remote · India`, `Hybrid · Bengaluru`, `Hybrid · India`, `On-site · India`) and highlights contractual or part-time roles (`Contract`, `Part-time`) directly on the card alongside track, resume match percentage, experience level (including **PhD / Doctoral**), pay, and **New** freshness (published within the last 3 days).

### Search, Filters, and Sorting

Search uses field-weighted relevance ranking across titles, tracks, extracted skills, companies, locations, sources, and descriptions.
Queries support quoted phrases (`"model context protocol"`), `OR` groups (`rust OR fastapi`), `-exclude` terms (`-senior`), field prefixes (`title:`, `company:`, `loc:`, `source:`, `track:`, `skill:`), strict word boundaries for short tech tokens (`go`, `c`, `rl`, `mcp`, `grc`), domain synonyms, light stemming, and single-character typo tolerance for longer words.
Entering a search query automatically ranks results by **Best match (search)** unless you choose another sort order.
You can also sort by **Best resume match**, **Random order** (source-diversified with a **Shuffle order** button), **Latest first**, **Oldest first**, **Source (A-Z / Z-A)**, **Pay (highest first)**, or **Experience**.
Use the category, work mode (`Remote`, `Hybrid`, `On-site`), eligibility, employment, source, experience level, pay, **Posted** recency (`Last 24 hours` to `Last 30 days`), and listing-status filters alongside search.

### Multi-Resume Matching and Tracking Actions

- **Resume fit matching**: scores every listing against all uploaded resume tracks, shows a **Resume fit** badge on matching cards, and provides skill and criteria breakdowns under **Fit details**.
- **Apply on source**: opens the employer or provider listing in a new tab.
- **Save listing**: adds a local bookmark with an emerald **Saved** badge and toast confirmation.
- **Mark applied**: moves the listing out of active catalog views into **Applied** (`/saved`) with a one-click **Undo** toast.
- **Remove**: hides an unwanted listing across future refreshes with an **Undo** toast.
- **Load more**: retrieves up to 12 additional listings in place while preserving active filters and keyboard focus.

## Local Privacy, Refresh Schedule, and Sources

The data directory must be private (mode `0700`) and not a symlink, and all state files are stored with mode `0600`.
The HTTP server binds exclusively to `127.0.0.1`, validates the `Host` header, and rejects cross-origin writes.
While running, the server checks for a due refresh at startup and once per minute, refreshing every 10 hours and catching up automatically on startup if the interval elapsed while stopped.
If you want private access from another device you own without exposing the app publicly, route to it over a private mesh VPN such as Tailscale rather than publishing it to the internet.

The bundled [sources.json](sources.json) keeps only live-verified, actively yielding sources focused on worldwide remote roles and India non-remote/remote roles across all four tracks.
Unproductive zero-yield boards, broken scrapers, and micro-gig spam feeds are excluded, and **Internshala** is capped at 30 active listings (`max_listings: 30`) with track-balanced, quality-first selection and automatic stale-row pruning.
Removed sources are retired cleanly on refresh while preserving any saved or applied listings.
See [Source coverage](docs/source-coverage.md) for connector details, eligibility rules, and quality guards.
