# Internship Finder

A private local catalog for AI and cybersecurity internships and flexible work.
Application tracking and resume data live outside the repository.

## Run locally

Use Python 3.11 or later.
The application uses only the Python standard library.

```sh
python -m internship_finder serve
```

Open `http://127.0.0.1:8765` in your browser.
Use `serve --port 9000` to choose another port.
Search looks across listing titles, companies, locations, and descriptions.
Use the category, eligibility, employment, application, and listing-status filters to narrow results.
A stale listing is one that no longer appears in any of its sources' latest successful snapshots.
Open a listing title to visit the original posting, or use **Mark applied** and **Undo applied** to update your local status.

Paste your resume into **Resume** and save it to see required and preferred matches, gaps, and uncertain criteria under **Fit details**.
Save an empty field to clear the resume.
The application keeps resume text and application status on your machine.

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
The **Source health** section shows each attempted source's latest outcome, last attempt, last success, and any error.
A source failure keeps its previous snapshot and allows other sources to refresh.
A completed cycle with source errors still advances the schedule.
The CLI returns a nonzero exit status if any source fails or if a forced refresh is already running.
To refresh when the browser server is stopped, schedule `python -m internship_finder refresh --due` from the repository directory.
Run it hourly from a user timer or cron. It uses the same persisted 48-hour interval and skips a refresh already in progress.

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
The default employment filter keeps internships, part-time and contract roles.
The default geography filter keeps `worldwide`, `india`, `bengaluru-hybrid`, and `uncertain` listings.
A bare remote label yields `uncertain` when there is no further geographic evidence.
Add `restricted` to `filters.eligibility` to include listings with location constraints outside the target geography.
The bundled configuration includes 65 separate employer boards and public job networks.
`source_concurrency` controls how many sources are fetched in parallel.
The source health view reports failures per source and keeps the previous successful snapshot when a source fails.

Run the source tests with `python -m unittest discover -s tests -v`.
Run the protected acceptance tests with `python -m unittest discover -s qa -v`.
The optional Chromium trial uses Playwright in a separate verification environment.
After installing Playwright and its Chromium browser, run `python qa/browser_trial.py .`.
