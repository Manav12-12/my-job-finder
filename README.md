# Internship Finder

A private local catalog for AI and cybersecurity internships and flexible work.
Application tracking and resume data live outside the repository.

## Sources

Pass the parsed contents of `sources.json` to `internship_finder.sources.fetch(config)` and iterate the results.
Each job has eight string fields: `url`, `title`, `company`, `description`, `location`, `eligibility`, `employment`, and `category`.
The description is plain text, and multiple locations are joined with semicolons.

- For Greenhouse, Lever, and Ashby entries, set `type`, `board` (the careers page slug), and `company`.
  Select Lever's EU instance with `"region": "eu"`.
  Lever uses offset pagination up to `http.max_pages`, with `http.page_size` results per request.
- For an import feed, set `type` to `rss` or `json`, supply its HTTP(S) `url` and a fallback `company`, and set `authorized` to `true` once you have permission to import it.
  JSON accepts a list of jobs or an object with a `jobs` list.
  Supply `title`, `url`, and optionally `company`, `description`, `location`, `locations`, `employment`, `workplace`, and `eligibility` on each JSON job.
  The XML importer accepts RSS items and Atom entries.
- Set `enabled` to `false` to skip a source.
  HTTP reads use a socket timeout and a response size limit.
  Request and feed parsing errors propagate to the caller.

The filters select AI and machine learning or cybersecurity roles by title.
The default employment filter keeps internships, part-time and contract roles, and postings with no clear employment type.
The default geography filter keeps `worldwide`, `india`, `bengaluru-hybrid`, and `uncertain` listings.
A bare remote label yields `uncertain` when there is no further geographic evidence.
Add `restricted` to `filters.eligibility` to include listings with location constraints outside the target geography.

Run the source tests with `python -m unittest discover -s tests -v`.
