# Source coverage

## Bundled internship feeds

The bundled registry enables 254 unique sources with `source_concurrency` set to `16` and `filters.max_age_days` set to `45`.
The bundled `sources.json` filters keep AI, machine learning, cybersecurity, and software/web development roles with worldwide, India, Bengaluru hybrid, or uncertain eligibility, and include `unspecified` employment alongside internships, apprenticeships, part-time, and contract roles so legitimate remote and internship postings without explicit employment tags are retained.
Listings with a publication or source-updated timestamp older than `filters.max_age_days` are filtered out at ingestion time.

- **Unstop public API** queries `https://unstop.com/api/public/opportunity/search-result` for internships.
  In `sources.json`, it searches 12 terms (machine learning, artificial intelligence, cybersecurity, data science, deep learning, nlp, computer vision, information security, software development, web development, full stack, and backend) at up to 50 results per page and deduplicates matching listings by URL across searches.
  Each term defaults to three pages, capped by `http.max_pages`, and the Unstop source can override this using `max_pages`.
  The adapter parses `approved_date` (including `GMT+0530` offsets) or ISO 8601 `updated_at` into UTC ISO 8601 `published_at` timestamps and maps `details` into the plain-text description.
  Work-from-home listings retain the supplied geographic restrictions and appear as uncertain when no location is supplied.
  The feed requires a future registration deadline and excludes listings marked as closed or awaiting registration.
- **Internshala** fetches up to `max_pages` pages (configured to `2` in `sources.json`) concurrently across 17 default work-from-home technical categories covering computer science, web development, software development, AI, cybersecurity, machine learning, data science, generative AI, NLP, computer vision, network security, ethical hacking, Python/Django, backend development, cloud computing, data engineering, and DevOps.
  It extracts `published_at` timestamps from the 10-digit Unix epoch suffix on Internshala listing URLs and falls back to parsing relative status badges (such as "Just now", "Today", "Yesterday", "Few hours ago", "N days ago", "N weeks ago", and "30+ days ago").
  Matching listings are deduplicated by URL across categories and pages.
- **SimplifyJobs Summer2027**, **SimplifyJobs Summer2026**, **SimplifyJobs New Grad**, **vanshb03 Summer2026**, and **vanshb03 Summer2027** each read `.github/scripts/listings.json` from the repository's `dev` branch.
  All five adapters keep rows with `active` set to `true` and skip rows with `is_visible` set to `false`.
  They preserve the employer, application URL, and locations from each listing and use valid `date_posted` Unix timestamps as publication dates.
- **RemoteOK** reads `https://remoteok.com/api` and skips non-job metadata objects that lack `position` or `url`.
  It maps `position`, `company`, `description`, `location`, `url`, valid HTTP(S) `apply_url`, ISO 8601 `date`, and positive integer `salary_min`/`salary_max` bounds, sets `workplace` to `remote`, and infers employment from titles and tags.
- **Working Nomads** reads `https://www.workingnomads.com/api/exposed_jobs/` as a remote job feed.
  It maps `title`, `company_name`, `description`, `location`, `url`, and ISO 8601 `pub_date` timestamps.
- **SmartRecruiters** queries `https://api.smartrecruiters.com/v1/companies/{board}/postings` with offset pagination capped by `http.page_size` and `http.max_pages`.
  It builds canonical listing URLs under `https://jobs.smartrecruiters.com/{board}/{id}` and maps title, company, location, country, remote/hybrid flags, employment type, experience level, and `releasedDate`.
- **Rippling ATS** queries `https://api.rippling.com/platform/api/ats/v1/board/{board}/jobs`.
  It maps `name`/`title`, `url`, `workLocation`, `department`, `employmentType`, and `publishedAt` (falling back to `createdAt`).
- **We Work Remotely**, **Remotive**, and **Jobicy** support targeted category and tag feeds alongside their main endpoints.
  We Work Remotely reads the main feed plus `programming`, `fullstack`, `backend`, `frontend`, and `devops` RSS feeds.
  Remotive reads the main feed plus `data`, `software-dev`, and `devops` category feeds.
  Jobicy reads the main feed plus `industry=data-science`, `industry=dev`, `industry=engineering`, `tag=ai`, `tag=security`, and `tag=intern` filtered feeds.
- **JobsCollider**, **FOSSJobs**, **NoDesk**, and **CyberSecurityJobsite** read their public RSS/XML feeds (`https://jobscollider.com/remote-jobs.rss`, `https://www.fossjobs.net/rss/all/`, `https://nodesk.co/remote-jobs/index.xml`, and `https://www.cybersecurityjobsite.com/jobsrss/`), alongside **Jobspresso**, **Python.org**, and **Arbeitnow**.
  JobsCollider and NoDesk split `"Role at Company"` titles and default to remote workplace metadata, FOSSJobs extracts leading `[Type]` tags and employer suffixes, and CyberSecurityJobsite splits `"Company: Role"` titles.
- **Community and freelance feeds** cover **Freelancer.com**, 14 **Reddit** hiring subreddits (`forhire`, `hiring`, `jobbit`, `remotejs`, `webdevjobs`, `RemoteJobs`, `internships`, `MLjobs`, `CyberSecurityJobs`, `PythonJobs`, `remotepython`, `datasciencejobs`, `aijobs`, and `techjobs`), **Hacker News** (`Who is hiring?` and `Seeking freelancer?`), **Lobste.rs**, and 6 **Mastodon** tag timelines across `mastodon.social`, `fosstodon.org`, `techhub.social`, and `sigmoid.social`.
  The previously bundled `hachyderm.io` Mastodon feed was removed after returning HTTP 422 errors and replaced with the working instances above.
- **InternScan Global** sets `scope` to `global` and reads `https://internscan.vercel.app/api/active.json`.
  The separate India source reads `https://internscan.vercel.app/in/api/active.json`.
  Eligibility still depends on each listing's geographic evidence.
- **Himalayas** sets `country=IN` for all searches.
  With `internship_search` enabled, it requests recent internships without a keyword and runs internship-only searches for machine learning, AI, cybersecurity, security, and research.
  These run alongside the broader keyword searches for internships, part-time, contract, and temporary roles.
  Each search stops when the API reports the final page, returns an empty page, or reaches the configured `http.max_pages` limit, and the adapter deduplicates matching listings by URL across queries.

## Employer board review

The December 3, 2026 review added 12 distinct employer boards to the 65 existing sources.
A subsequent expansion added 24 verified high-signal sources across public feeds and ATS APIs: `simplify2026`, `vanshb03_2027`, `remoteok`, `workingnomads`, Greenhouse boards (`chainguard`, `tailscale`, `labelbox`, `snorkelai`, `bishopfox`), Ashby boards (`cohere`, `perplexity`, `elevenlabs`, `modal`, `langchain`, `sierra`, `semgrep`, `socket`, `vanta`, `supabase`, `cognition`, `deepgram`, `writer`), Lever board (`spotify`), and SmartRecruiters board (`BoschGroup`).
The latest live-verified expansion scaled the bundled registry to 254 unique enabled sources, adding Rippling (`rippling`), 6 SmartRecruiters boards (`Freshworks`, `Wise`, `WesternDigital`, `Continental`, `Experian`, `ServiceNow`), 6 Lever boards (`meesho`, `paytm`, `wealthfront`, `neon`, `rigetti`, `weride`), 44 Greenhouse boards, 44 Ashby boards, 7 Reddit tech hiring subreddits, 3 replacement Mastodon instances (`fosstodon.org`, `techhub.social`, `sigmoid.social`), 4 RSS feeds (`jobscollider`, `fossjobs`, `nodesk`, `cybersecurityjobsite`), and filtered feeds for We Work Remotely, Remotive, and Jobicy.
Spam gig platforms such as Mercor and Turing are explicitly excluded from the registry.
The registry favors employers with India openings or early-career AI, security, and remote software hiring.
Each addition uses the employer's board on a documented public API.
The web evidence below includes both current board views and indexed examples from the earlier December 2026 review, which can outlive the postings (Arbeitnow and Observe.AI were subsequently verified and enabled in later expansions).
[Greenhouse Job Board API](https://docs.greenhouse.io/job-board.html) · [Ashby public Job Postings API](https://developers.ashbyhq.com/docs/public-job-posting-api) · [SmartRecruiters Posting API](https://developers.smartrecruiters.com/reference/listpostings)

### Live probes from the employer board review

The full CLI refresh recorded 77 source-health entries, all with DNS errors in this workspace.
The independent web probes reached the Arbeitnow feed and Glean's Greenhouse listing endpoint without the content parameter.
The Grandmaster independently reached all 12 new boards through the production source adapters outside the worker sandbox.
Five listings from CloudSEK, Enterpret, and Instawork were onsite-only and returned no matches under the default geography.

| Candidate | Official board evidence | API probe and decision |
| --- | --- | --- |
| CloudSEK | Bengaluru security consulting and threat advisory internships. [Board](https://job-boards.greenhouse.io/cloudsek) | Feed unverified. Enabled for India cybersecurity internships. |
| Enterpret | Bengaluru machine learning internship with explicit on-site work. [Posting](https://job-boards.greenhouse.io/enterpret/jobs/7723230003) | Feed unverified. Enabled for India ML internships. |
| Instawork | Bengaluru robotics and AI hardware internship. [Board](https://job-boards.greenhouse.io/instawork) | Feed unverified. Enabled for India AI and robotics internships. |
| Glean | Bengaluru hiring, including ML engineering and an apprenticeship program signal from an accounting opening. [Board](https://job-boards.greenhouse.io/gleanwork) | JSON list responded without descriptions. Enabled for India AI hiring. |
| Zscaler | An India-remote security platform engineering posting. [Posting](https://job-boards.greenhouse.io/zscaler/jobs/5267231007) | Feed unverified. Enabled for India security hiring. The example is a staff role. |
| Sumo Logic | Bengaluru hiring and an indexed India-remote technical pipeline. [Board](https://job-boards.greenhouse.io/sumologic) · [Indexed example](https://job-boards.greenhouse.io/sumologic/jobs/7659824) | Feed unverified. Enabled for security and observability hiring. Early-career matches are unverified. |
| DeepIntent | Pune AI and ML engineering. [Board](https://job-boards.greenhouse.io/deepintent) | Feed unverified. Enabled for India AI hiring. Early-career matches are unverified. |
| Celonis | AI solutions and value engineering internship. [Posting](https://job-boards.greenhouse.io/celonis/jobs/8213877003) | Feed unverified. Enabled for early-career enterprise AI hiring. India eligibility for the example is unverified. |
| Meraki Labs | Bangalore AI engineering internship. [Posting](https://jobs.ashbyhq.com/Meraki-Labs/93ff65d2-f0cd-4fd1-b76f-b2e350f2d6c8) | Feed unverified. Enabled for India AI internships. |
| Sarvam | Bengaluru ML and speech data pipeline internship in an indexed posting. [Posting](https://jobs.ashbyhq.com/sarvam/5588ec03-74d6-4b45-aa66-bace8ce1d38b) | Feed unverified. Enabled for India speech and ML hiring. |
| Altimate.ai | Bengaluru research internship in agentic data engineering in an indexed posting. [Posting](https://jobs.ashbyhq.com/altimate/4e3079fc-2ec6-4b5a-811d-579d22cf576d) | Feed unverified. Enabled for India AI research internships. |
| Ema | Indexed AI/Data Resident listing describes a remote internship. [Posting](https://jobs.ashbyhq.com/ema/e0511c0c-998f-4079-b62c-d2f164bf2c86) | Feed unverified. Enabled for early-career agentic AI hiring. The example's India eligibility and structured employment type are unverified. |
| Arbeitnow | The public JSON feed responded and showed Germany-oriented postings and employer attribution. [API announcement](https://www.arbeitnow.com/blog/job-board-api) · [Feed](https://www.arbeitnow.com/api/job-board-api) | Excluded from the registry. The publisher describes European coverage, and the sampled feed offered weaker India and early-career evidence than the employer boards. |
| Harness, Observe.AI, SentinelOne, DeepMind | Harness and Observe.AI URLs led to their career sites. SentinelOne and DeepMind board probes were inconclusive. [Harness](https://www.harness.io/company/jobs) · [Observe.AI](https://www.observe.ai/careers) | Excluded from the registry pending stronger evidence for the specific board feeds. |

## Normalization and refresh

- Each listing has a nullable `published_at` field.
  It uses ISO 8601, with offsets converted to UTC when available.
  Greenhouse contributes `first_published` when present in the list response, Ashby contributes its last publication time, Rippling contributes `publishedAt` (or `createdAt`), SmartRecruiters contributes `releasedDate`, RemoteOK contributes `date`, Working Nomads contributes `pub_date`, Unstop contributes `approved_date` or `updated_at`, Internshala extracts the 10-digit URL Unix epoch or relative status badge, and Jobicy and Remotive contribute their listing publication times.
  Remotive's documented offset-free timestamp retains its wall-clock time without a timezone.
  RSS feeds (including We Work Remotely, Jobspresso, Python.org, JobsCollider, FOSSJobs, NoDesk, and CyberSecurityJobsite) use `pubDate`, Atom uses `published`, and authorized JSON can supply an offset-aware `published_at`.
  Update timestamps, including Greenhouse `updated_at` and Himalayas `pubDate`, leave publication unknown.
  For Himalayas listings, the app labels the provider's update timestamp separately and uses it before falling back to first seen.
  Lever's public API documentation does not specify a publication field.
  [Greenhouse](https://docs.greenhouse.io/job-board.html) · [Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api) · [Lever](https://github.com/lever/postings-api) · [Jobicy](https://github.com/Jobicy/remote-jobs-api) · [Remotive](https://github.com/remotive-com/remote-jobs-api) · [Himalayas](https://himalayas.app/api)
- Normalization and catalog rendering apply quality and non-listing guards before emitting listings.
  The quality guard filters out freelance AI trainer, data rater, data annotator, prompt writer, AI content/video creator, campus ambassador, fee-based or pay-to-intern listings, crowdsourced gig platforms (`DataAnnotation`, `Remotasks`, `Outlier`, `Alignerr`, `Mindrift`, `Micro1`, `Mercor`, `Turing`, plus AI-training tasks on `G2i` and `Askable`), hackathons, campus-only or high-school-only roles, product management or growth-hacking noise, and unpaid non-technical NGO postings (while preserving legitimate tech foundations such as Linux, Mozilla, Wikimedia, Apache, and OWASP).
  The non-listing filter drops job-seeker posts, self-promotion or portfolio ads, and meta threads across social and forum feeds.
- Role classification covers core AI/ML, cybersecurity, and software/web development titles including MLOps, GenAI, AI/ML, AI safety, research scientist, research engineer, DevSecOps, SecOps, cyber defense, red team, blue team, detection engineering, and vulnerability research.
  Generic technical and seasonal intern titles inspect the description for AI/ML or cybersecurity evidence while ignoring incidental company-overview AI mentions so explicit software roles stay accurately classified.
  Employment detection ignores "prior internship" references in descriptions so experienced roles are not mislabeled as internships.
  Non-technical intern titles such as marketing or sales interns remain excluded.
- `apprenticeship` and `internship` are separate employment values.
  The classifier can label India location evidence without a remote signal as `india-onsite`.
  Add this value explicitly to opt into onsite listings.
  Bengaluru hybrid and explicit India-eligible remote roles retain their own values.
  Non-India geographic restrictions (such as US/UK/EU/Canada-only clauses) and security-clearance, ITAR, or US-citizenship requirements are classified as `restricted` while avoiding false positives on benefits-only text.
  Bare remote and broad, ambiguous regional labels such as APAC remain `uncertain`.
- Workspace filtering includes a **Posted** recency selector (`Last 24 hours`, `Last 3 days`, `Last 7 days`, `Last 14 days`, `Last 30 days`) across both local server and static export modes, and cards display a **New** badge when a listing has a real source `published_at` timestamp within the last 3 days.
- The boards reuse bounded HTTP reads with transparent gzip/deflate decompression and run in parallel according to `source_concurrency` (`16` in `sources.json`).
  The app schedules refreshes every 10 hours, and source errors are recorded without an automatic retry.
  Employer names and returned listing links are preserved, and the catalog tracks source provenance alongside them.
  Keep Jobicy automated sync passes at least an hour apart and follow Remotive's polling guidance when forcing repeated refreshes.
  [Jobicy fair-use guidance](https://github.com/Jobicy/remote-jobs-api) · [Remotive API guidance](https://github.com/remotive-com/remote-jobs-api)

Run `python -m internship_finder --config sources.json refresh` from a network-enabled environment to check live feed status in **Source health**.
Run `python -m unittest discover -s tests -v` for deterministic normalization and registry-health fixtures.
