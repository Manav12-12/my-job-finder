# Internship Finder

A private local workspace for AI and cybersecurity jobs, internships, apprenticeships, and flexible work.
Saved listings, application tracking, and resume data live outside the repository.

## Run locally

Use Python 3.11 or later.
The application uses only the Python standard library.

```sh
python -m internship_finder serve
```

Open `http://127.0.0.1:8765` in your browser.
Use `serve --port 9000` to choose another port.
Choose **Jobs** for other employment types, **Internships** for internships and apprenticeships together, **Remote** for remote-only listings, or **Saved** for your bookmarks.
The home view combines all listing types.
Search looks across listing titles, companies, locations, and descriptions.
Cards preview long descriptions and provide **Read full description** to expand them.
Use the category, eligibility, employment, source, experience level (including **PhD / Doctoral**), pay, application, and listing-status filters alongside the sort selector to narrow and order results.
With JavaScript enabled, changing a filter or sort selector updates the listings immediately in place while keeping **Search** and **Reset** working with or without scripts.
Listings sort newest first with real source publication dates ranked ahead of source-updated and first-seen fallbacks.
When publication is unknown, the card labels its source-updated or first-seen date separately.
Dates with no supplied time zone use UTC for ordering and display their time zone as unspecified.

**Load more** retrieves up to 12 matching listings and keeps your search and filters.
With JavaScript enabled, it appends the next page and moves keyboard focus to the first new listing.
With JavaScript disabled, the same link opens a server-rendered next page.
A stale listing is one that no longer appears in any of its sources' latest successful snapshots.
Saved listings remain available after going stale or expiring.

**Save listing** adds a local bookmark, highlights the card with a **Saved** badge and active button state, and confirms changes with a bottom toast notification.
**Apply on source** opens the employer or provider site in a new tab, and **Mark applied** and **Undo applied** update your local application status in place.
Clicking a listing card marks it as the active selected job with an unmistakable highlighted border and **Selected** indicator.
Paste your resume into **Resume** and save it to see required and preferred matches, gaps, uncertainty, and supporting excerpts under **Fit details**.
Save an empty field to clear the resume.

## Workspace design

The workspace uses a deep plum-black background, dark violet panels, and lavender links and focus rings.
Listing cards carry high-contrast badges for employment type, experience level (including a distinct orchid badge for PhD / Doctoral roles), pay, eligibility, listing state, application state, emerald **Saved** bookmarks, and active **Selected** job highlights.
The Sources view uses amber badges for outages.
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
It refreshes every 48 hours from the last completed refresh and catches up on startup if that time passed while the server was stopped.
Use **Refresh sources** in the browser or the `refresh` command to run a refresh immediately and reset the 48-hour interval on completion.
Browser, scheduled, and CLI refreshes share a lock when using the same data directory.
The **Sources** view shows the 48-hour cadence, last completed refresh, next due time, and each source's latest outcome, last attempt, last success, snapshot freshness, and listing count from its latest successful refresh.
Configured sources awaiting their first attempt are identified explicitly.
A source failure keeps its previous snapshot and allows other sources to refresh.
A completed cycle with source errors still advances the schedule.
The CLI returns a nonzero exit status if any source fails or if a forced refresh is already running.
To refresh when the browser server is stopped, schedule `python -m internship_finder refresh --due` from the repository directory.
Run it hourly from a user timer or cron.
It uses the same persisted 48-hour interval and skips a refresh already in progress.

## Sources

Pass the parsed contents of `sources.json` to `internship_finder.sources.fetch(config)` and iterate the results.
Each job has eight string fields: `url`, `title`, `company`, `description`, `location`, `eligibility`, `employment`, and `category`.
The description is plain text, and multiple locations are joined with semicolons.

- For Greenhouse, Lever, and Ashby entries, set `type`, `board` (the careers page slug), and `company`.
  Select Lever's EU instance with `"region": "eu"`.
  Lever uses offset pagination up to `http.max_pages`, with `http.page_size` results per request.
- The bundled `remotive` and `jobicy` connectors use their public listings endpoints and keep each provider's listing link and source attribution.
  Use the app as a private catalog and follow the [Remotive API terms](https://github.com/remotive-com/remote-jobs-api) and [Jobicy fair-use guidelines](https://github.com/Jobicy/remote-jobs-api).
- The `himalayas` connector searches India-compatible remote listings for several specialty terms and preserves its returned application link.
  The `weworkremotely` connector reads its public remote feed.
  The catalog hides expired listings from both sources.
  See the [Himalayas API terms](https://himalayas.app/api) and [We Work Remotely feed](https://weworkremotely.com/remote-job-rss-feed).
- For an import feed, set `type` to `rss` or `json`, supply its HTTP(S) `url` and a fallback `company`, and set `authorized` to `true` once you have permission to import it.
  JSON accepts a list of jobs or an object with a `jobs` list.
  Supply `title`, `url`, and optionally `company`, `description`, `location`, `locations`, `employment`, `workplace`, and `eligibility` on each JSON job.
  The XML importer accepts RSS items and Atom entries.
- Set `enabled` to `false` to skip a source.
  HTTP reads use a socket timeout and a response size limit.
  Request and feed parsing errors propagate to the caller.

The filters select AI and machine learning or cybersecurity roles by title.
The bundled employment filter keeps internships, apprenticeships, part-time roles, and contract roles.
The default geography filter keeps `worldwide`, `india`, `bengaluru-hybrid`, and `uncertain` listings.
A bare remote label yields `uncertain` when there is no further geographic evidence.
Add `restricted` to `filters.eligibility` to include listings with location constraints outside the target geography.
The bundled `sources.json` enables 106 sources.
Himalayas runs India-filtered internship searches for recent listings and targeted terms alongside its broader role keyword searches.
The app also checks the Unstop public internship API, the SimplifyJobs Summer2027 and vanshb03 Summer2026 GitHub feeds, the InternScan India and global feeds, and ATRISI's structured employer posting.
See [Source coverage](docs/source-coverage.md#bundled-internship-feeds) for query and filtering details.
An onsite-only result stays out of the default views even if an internship feed includes it.
`source_concurrency` controls how many sources are fetched in parallel.
The source health view reports failures per source and keeps the previous successful snapshot when a source fails.

Run the source tests with `python -m unittest discover -s tests -v`.
Run the protected acceptance tests with `python -m unittest discover -s qa -v`.
The workspace's desktop and mobile Chromium scenarios require Playwright, its Chromium browser, and a runtime that allows a local loopback server.

```sh
WORKSPACE_CHROMIUM=1 python -m unittest discover -s tests -p test_workspace.py -v
```

The protected Chromium trial also uses Playwright.
After installing Playwright and its Chromium browser, run `python qa/browser_trial.py .`.
