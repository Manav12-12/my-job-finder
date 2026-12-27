# Source coverage

## Curated live-verified registry

The bundled `sources.json` contains only live-verified, actively yielding sources across curated AI safety and evaluation boards, direct employer ATS APIs, India internship feeds, and high-signal remote boards.
The default filters target **remote worldwide** and **India (remote, hybrid, and on-site)** roles across all four tracks (`ai-agents`, `cybersecurity`, `llm-eval-rl`, and `software`), covering `full-time`, `internship`, `apprenticeship`, `part-time`, `contract`, and `unspecified` employment within a 60-day recency window (`filters.max_age_days: 60`).
Non-India on-site/hybrid postings and non-India geographic or security-clearance restrictions remain classified as `restricted` and excluded.

### Curated connectors

- **80,000 Hours** (`eightythousandhours`) queries the public Algolia job index (`jobs_prod`) filtered to `Remote, Global` and `India` roles, excluding courses, funding, volunteering, and expired postings.
  It provides high-signal coverage for LLM evaluation, AI safety, red teaming, post-training, autonomous verification, and cybersecurity benchmark engineering roles.
- **Employer ATS boards** (`greenhouse`, `ashby`, `lever`, `smartrecruiters`, `rippling`) connect directly to official company posting APIs for live-verified India and worldwide-remote engineering employers (including Zscaler, Okta, Rippling, Rubrik, Supabase, Sarvam, DeepIntent, OneTrust, NielsenIQ, Zeta, Meesho, Paytm, CloudSEK, Anthropic, OpenAI, GitLab, Freshworks, Netskope, Western Digital, Experian, Bosch, Wise, Grab, Canonical, MongoDB, Celonis, New Relic, Bugcrowd, Harness, Commvault, Atlan, ProjectDiscovery, HackerOne, Razorpay, and others).
  Zero-yield US/EU-only ATS boards are pruned from the registry.
- **Global remote boards** include **Himalayas** (India-compatible remote internships and targeted AI/eval/RL/security/Rust searches), **We Work Remotely** (main + programming, fullstack, backend, frontend, and DevOps feeds), **Jobicy** (explicit `geo=anywhere` and `geo=india` feeds), **RemoteOK**, **Working Nomads**, **JobsCollider**, **NoDesk**, **Python.org**, **FOSSJobs**, **Hacker News Who is Hiring**, and **Lobste.rs**.
- **India internship feeds** include **InternScan**, **Unstop**, **ATRISI**, and a single unified **Internshala** source with `max_listings: 30`.
  When a source configures `max_listings`, `fetch()` ranks deduplicated matching roles by compensation quality and recency and round-robins across the four tracks before truncating to the configured cap.
  This keeps Internshala at 30 high-signal balanced listings instead of letting it flood the catalog.
- **Excluded low-signal or broken sources**: broken Reddit archive scrapers (`arctic-shift.photon-reddit.com`), noisy Mastodon aggregator bots, low-ball micro-gig freelance feeds, expired hardcoded paid-work leads, and crowdsourced AI-trainer spam platforms (`DataAnnotation`, `Remotasks`, `Outlier`, `Alignerr`, `Mindrift`, `Micro1`, `Mercor`, `Turing`).

## Eligibility and track classification

- **Eligibility**:
  - `worldwide`: explicit worldwide or anywhere-in-the-world remote roles (including `Home based - Worldwide` listings).
  - `india`: remote roles eligible in India.
  - `bengaluru-hybrid`: hybrid roles in Bengaluru/Bangalore.
  - `india-hybrid`: hybrid roles in other Indian hubs (Hyderabad, Pune, Mumbai, Delhi, Gurugram, Noida, Chennai, Kolkata, Ahmedabad, Kochi).
  - `india-onsite`: on-site roles in India.
  - `uncertain`: remote roles with broad multi-region or unspecified geographic text and no non-India restriction.
  - `restricted`: non-India on-site/hybrid roles, non-India remote restrictions (US/UK/EU/Canada-only), and security-clearance/ITAR/US-citizenship requirements.
- **Four-track taxonomy**:
  - `llm-eval-rl`: LLM evaluations, benchmarks, automated grading, LLM-as-a-judge, trace replay, RLVR, RLHF, post-training, reward modeling, AI/frontier safety, alignment, autonomous verification, and computer-use agent roles.
  - `cybersecurity`: AppSec, cloud/product/network/hardware security, GRC (NIST, ISO 27001, SOC 2, PCI DSS, OSCAL, OPA Rego), compliance engineering, security auditing, threat detection, vulnerability research, pentesting, cryptography, and DevSecOps.
  - `ai-agents`: AI/ML engineering, agentic AI, multi-agent orchestration, harness engineering, MCP, RAG, local LLM inference, MLOps, NLP, computer vision, and applied/research engineering.
  - `software`: general backend, full-stack, frontend, systems, Rust, Python, TypeScript, Go, infrastructure, DevOps, SRE, and data engineering roles.

## Refresh and retirement

`Product.refresh()` fetches sources concurrently with host-aware interleaving and per-host rate limits, records per-source failures without overwriting prior snapshots, and retires removed sources via `Store.retire_sources()` while preserving any bookmarked or applied listings.
Run `uv run --locked internship-finder refresh` to update the local catalog and inspect **Sources** in the browser workspace.
