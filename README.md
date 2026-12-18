# Internship Finder

A private local workspace for AI, cybersecurity, and software jobs, internships, apprenticeships, and remote freelance work.
Saved listings, application tracking, removed listings, and resume data live outside the repository.

## Run locally

Use Python 3.11 or later with `uv`.
The application uses only the Python standard library.

```sh
uv sync --locked
uv run --locked internship-finder serve
```

Open `http://127.0.0.1:8765` in your browser.
Use `serve --port 9000` to choose another port.
Choose **Jobs** for other employment types, **Internships** for internships and apprenticeships together, **Remote** for remote-only listings, or **Applied** (`/saved`) for your applied and saved listings.
The home view combines all listing types.
Open **Paid Work** for paid remote contracts and part-time openings available from India.
Each listing offers **Apply on source**, **Save listing**, **Mark applied**, and **Remove**.
The local server imports bundled manually checked leads at startup.
Use the **Source** filter to show leads from a specific freelance platform or contract board.
Marketplace leads with no stated deadline have a local recheck cutoff and disappear from active views after it.
Search looks across listing titles, companies, locations, descriptions, sources, pay, and experience labels, with support for common tech aliases, quoted phrases, `OR` queries, and `-exclude` terms.
Cards preview long descriptions and provide **Read full description** to expand them.
Use the category, eligibility, employment, source, experience level (including **PhD / Doctoral**), pay, **Posted** recency (`Last 24 hours`, `Last 3 days`, `Last 7 days`, `Last 14 days`, `Last 30 days`), and listing-status filters (plus the application-status filter in **Applied**) alongside the sort selector to narrow and order results.
With JavaScript enabled, changing a filter or sort selector updates the listings immediately in place while keeping **Search** and **Reset** working with or without scripts.
By default, listings appear in a source-diversified random order that refreshes on each load (with a **Shuffle order** button to re-shuffle in place), unless you sort by **Latest first** or another explicit order.
When sorted by **Latest first**, real source publication dates rank ahead of source-updated and first-seen fallbacks.
Listings with a real source publication date within the last 3 days display a **New** badge on the card.
When publication is unknown, the card labels its source-updated or first-seen date separately.
Dates with no supplied time zone use UTC for ordering and display their time zone as unspecified.

**Load more** retrieves up to 12 matching listings and keeps your search and filters.
With JavaScript enabled, it appends the next page and moves keyboard focus to the first new listing.
With JavaScript disabled, the same link opens a server-rendered next page.
A stale listing is one that no longer appears in any of its sources' latest successful snapshots.
Applied and saved listings remain available in **Applied** (`/saved`) after going stale or expiring.

**Save listing** adds a local bookmark, highlights the card with a **Saved** badge and active button state, and confirms changes with a bottom toast notification.
**Apply on source** opens the employer or provider site in a new tab.
**Mark applied** moves the listing out of normal catalog views into the **Applied** (`/saved`) tab, with an **Undo** toast to reverse the change if clicked by mistake, while **Undo applied** clears the application status from **Applied**.
**Remove** hides an unwanted listing immediately with a one-click **Undo** toast and keeps it permanently hidden across future refreshes.
Clicking a listing card marks it as the active selected job with an unmistakable highlighted border and **Selected** indicator.
Paste your resume into **Resume** and save it to see required and preferred matches, gaps, uncertainty, and supporting excerpts under **Fit details**.
Save an empty field to clear the resume.

## Workspace design

The workspace uses a deep plum-black background, dark violet panels, and lavender links and focus rings.
Listing cards carry high-contrast badges for fresh **New** postings (published within the last 3 days), employment type, experience level (including a distinct orchid badge for PhD / Doctoral roles), pay, eligibility, listing state, application state, emerald **Saved** bookmarks, and active **Selected** job highlights.
The **Sources** view uses amber badges for outages and provides search plus status filter buttons (**All**, **Yielding**, **Outages**, and **Zero yield**) to inspect large source registries quickly.
Filters and source cards reflow on small screens, and navigation, actions, and expandable fit details use native links, forms, and disclosures.
Figma handoff is pending an approved design file.

## Data and refresh

Local state defaults to `${XDG_STATE_HOME}/internship-finder` when an absolute `XDG_STATE_HOME` is set, or `~/.local/state/internship-finder` otherwise.
Use a dedicated private directory (mode `0700`) when overriding the data path.
Place `--data-dir` and `--config` before the subcommand.

```sh
python -m internship_finder --data-dir ~/.internship-finder --config ./sources.json serve
python -m internship_finder --data-dir ~/.internship-finder --config ./sources.json refresh
```

The server checks for a due refresh at startup and once a minute while running.
It refreshes every 10 hours from the last completed refresh and catches up on startup if that time passed while the server was stopped.
Use **Refresh sources** in the browser or the `refresh` command to run a refresh immediately and reset the 10-hour interval on completion.
Browser, scheduled, and CLI refreshes share a lock when using the same data directory.
The **Sources** view shows the 10-hour cadence, last completed refresh, next due time, active yielding and outage summaries, filterable source health cards, and each source's latest outcome, last attempt, last success, snapshot freshness, and listing count from its latest successful refresh.
Configured sources awaiting their first attempt are identified explicitly.
A source failure keeps its previous snapshot and allows other sources to refresh.
A completed cycle with source errors still advances the schedule.
The CLI returns a nonzero exit status if any source fails or if a forced refresh is already running.
To refresh when the browser server is stopped, schedule `python -m internship_finder refresh --due` from the repository directory.
Run it hourly from a user timer or cron.
It uses the same persisted 10-hour interval and skips a refresh already in progress.

## Static deployment on GitHub Pages

You can host the catalog online with zero local server using GitHub Pages and the included [pages.yml](.github/workflows/pages.yml) workflow.
The workflow runs every 10 hours (`17 */10 * * *`), refreshes all configured sources, builds a static bundle into `dist/`, and deploys it via GitHub Pages.
On the hosted site, your resume, saved listings, applied flags, and removed listings are stored privately in your browser's `localStorage` and are never uploaded to GitHub.
Use **Export backup (.json)** and **Import backup (.json)** in the **Resume & local data** panel to back up or move your browser state across devices.

To enable GitHub Pages after pushing this repository to GitHub:

1. Open **Settings -> Pages** in your GitHub repository and set **Source** to **GitHub Actions**.
2. Open the **Actions** tab, select **Refresh and Deploy GitHub Pages**, and click **Run workflow** for the first deployment (subsequent refreshes run automatically every 10 hours).
3. To carry over bookmarks and resume data from an existing local SQLite workspace, export a private backup and import it in the browser:

```sh
python -m internship_finder export-backup --output ~/internship-finder-backup.json
```

To build and preview the static bundle locally at any time:

```sh
python -m internship_finder export-static --output ./dist
python -m http.server --directory ./dist 8080
```

## Sources

Pass the parsed contents of `sources.json` to `internship_finder.sources.fetch(config)` and iterate the results.
Each job has eight string fields: `url`, `title`, `company`, `description`, `location`, `eligibility`, `employment`, and `category`.
The description is plain text, and multiple locations are joined with semicolons.

- For Greenhouse, Lever, Ashby, SmartRecruiters, and Rippling entries, set `type`, `board` (the careers page slug), and `company`.
  Select Lever's EU instance with `"region": "eu"`.
  Lever and SmartRecruiters use offset pagination up to `http.max_pages`, with `http.page_size` results per request.
- The bundled `remotive` and `jobicy` connectors use their public listings endpoints (including optional `category` filtering on Remotive and `industry`/`tag` filtering on Jobicy) and keep each provider's listing link and source attribution.
  Use the app as a private catalog and follow the [Remotive API terms](https://github.com/remotive-com/remote-jobs-api) and [Jobicy fair-use guidelines](https://github.com/Jobicy/remote-jobs-api).
- The `himalayas` connector searches India-compatible remote listings for several specialty terms and preserves its returned application link.
  The `weworkremotely` connector supports the main feed plus category feeds (`programming`, `fullstack`, `backend`, `frontend`, and `devops`).
  Additional public remote and security RSS feeds are supported via `jobscollider`, `fossjobs`, `nodesk`, `cybersecurityjobsite`, `jobspresso`, and `pythonorg`.
  The catalog hides expired listings from Himalayas, We Work Remotely, and Unstop.
  See the [Himalayas API terms](https://himalayas.app/api) and [We Work Remotely feed](https://weworkremotely.com/remote-job-rss-feed).
- The `internshala` connector fetches up to `max_pages` pages across 17 default work-from-home technical categories concurrently and extracts publication timestamps from listing URL Unix epochs or relative status badges.
- For an import feed, set `type` to `rss` or `json`, supply its HTTP(S) `url` and a fallback `company`, and set `authorized` to `true` once you have permission to import it.
  JSON accepts a list of jobs or an object with a `jobs` list.
  Supply `title`, `url`, and optionally `company`, `description`, `location`, `locations`, `employment`, `workplace`, and `eligibility` on each JSON job.
  The XML importer accepts RSS items and Atom entries.
- Set `enabled` to `false` to skip a source.
  HTTP reads use a socket timeout and a response size limit, with transparent gzip/deflate decompression.
  Request and feed parsing errors propagate to the caller.

The filters select AI and machine learning, cybersecurity, and software/web development roles (keeping general software on ATS boards focused on internships, apprenticeships, part-time, and contract roles while capturing broad software freelance and remote work across freelance boards, forums, and social feeds).
Quality and refinement guards exclude Upwork links, job-seeker or self-promotion posts, freelance AI trainer or data-annotator gigs, pay-to-intern fees, campus-only or high-school-only listings, non-technical unpaid NGO posts, and non-India geographic or security-clearance restrictions.
The `filters.max_age_days` setting (45 days in the bundled config) drops listings whose publication or source-updated timestamp is older than the configured age window.
The bundled employment filter keeps internships, apprenticeships, part-time roles, contract roles, and unspecified listings.
The default geography filter keeps `worldwide`, `india`, `bengaluru-hybrid`, and `uncertain` listings.
A bare remote label yields `uncertain` when there is no further geographic evidence.
Add `restricted` to `filters.eligibility` to include listings with location constraints outside the target geography.
The bundled `sources.json` enables 255 unique sources across ATS boards (109 Greenhouse, 64 Ashby, 12 Lever, 7 SmartRecruiters, and 1 Rippling), GitHub internship trackers (`SimplifyJobs`, `SimplifyJobs Summer 2026`, `SimplifyJobs New Grad`, `vanshb03`, and `vanshb03 Summer 2027`), remote and security boards (`Remotive`, `Jobicy`, `Himalayas`, `We Work Remotely`, `RemoteOK`, `Working Nomads`, `Jobspresso`, `Python.org`, `Arbeitnow`, `JobsCollider`, `FOSSJobs`, `NoDesk`, and `CyberSecurityJobsite`), India-focused feeds (`Internshala`, `Internshala Software`, `Unstop`, `InternScan`, `InternScan Global`, and `ATRISI`), and freelance/community sources (`Freelancer.com`, 14 Reddit tech hiring subreddits, Hacker News `Who is hiring?` and `Seeking freelancer?`, 6 Mastodon feeds across `mastodon.social`, `fosstodon.org`, `techhub.social`, and `sigmoid.social`, and `Lobste.rs`).
Himalayas runs India-filtered internship searches for recent listings and targeted terms alongside its broader role keyword searches.
See [Source coverage](docs/source-coverage.md#bundled-internship-feeds) for query and filtering details.
An onsite-only result stays out of the default views even if an internship feed includes it.
`source_concurrency` (set to 12 in `sources.json`, up to 32 supported) controls how many sources are fetched in parallel with host-aware interleaving and per-host rate limiting.
The source health view reports failures per source and keeps the previous successful snapshot when a source fails.

Run the source tests with `uv run --locked python -m unittest discover -s tests -v`.
Run the protected acceptance tests with `uv run --locked python -m unittest discover -s qa -v`.
The workspace's desktop and mobile Chromium scenarios require Playwright, its Chromium browser, and a runtime that allows a local loopback server.

```sh
WORKSPACE_CHROMIUM=1 python -m unittest discover -s tests -p test_workspace.py -v
```

The protected Chromium trial also uses Playwright.
After installing Playwright and its Chromium browser, run `python qa/browser_trial.py .`.
