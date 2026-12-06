"""Manually checked paid software leads bundled with the workspace."""

from collections import defaultdict
from datetime import datetime


SOURCE = "Curated paid work"
# Marketplace projects without a stated closing date are hidden after a local recheck window.
MARKETPLACE_RECHECK = "2026-12-10T00:00:00+00:00"
OPENINGS = (
    {
        "url": "https://himalayas.app/companies/xperteez-technology/jobs/sr-full-stack-software-engineer-remote-contract",
        "title": "Senior full-stack software engineer, remote contract",
        "company": "Xperteez Technology",
        "platform": "Himalayas",
        "description": "Develop and review full-stack engineering tasks for an AI training project. Himalayas advertises USD 50 to 100 per hour, and the description says actual payment is per accepted task. Apply before Jan 14, 2027.",
        "pay": "$50-$100 per hour",
        "published_at": "2026-11-13",
        "expires_at": "2027-01-14T00:00:00+00:00",
    },
    {
        "url": "https://www.freelancer.com/projects/nextjs/next-python-bug-fixes-40121770",
        "platform": "Freelancer",
        "title": "Next.js and Python bug fixes",
        "company": "Freelancer client",
        "description": "Fix frontend and Python backend bugs, then verify and deploy the app. The project page shows a USD 250–750 bidding range, and the client states a USD 250 budget and a three- to five-day delivery window.",
        "project_budget": "$250",
        "expires_at": "2026-12-08T00:00:00+00:00",
    },
    {
        "url": "https://www.freelancer.com/projects/beautifulsoup/custom-csv-web-scraper-build",
        "platform": "Freelancer",
        "title": "Reusable Python data export scripts",
        "company": "Freelancer client",
        "description": "Build configurable scripts for approved public data sources and export clean CSV or Excel files. Deliver a short setup guide and respect source policies and rate limits.",
        "project_budget": "₹1,500–₹12,500",
        "expires_at": MARKETPLACE_RECHECK,
    },
    {
        "url": "https://www.freelancer.com/projects/php/One-Off-WordPress-Refresh-Design",
        "platform": "Freelancer",
        "title": "One-off WordPress refresh and stability fixes",
        "company": "Freelancer client",
        "description": "Refresh an existing WordPress shop, repair layout and responsiveness issues, and leave handover notes. The client is looking for delivery in one to two weeks.",
        "project_budget": "₹12,500–₹37,500",
        "expires_at": "2026-12-08T00:00:00+00:00",
    },
    {
        "url": "https://www.freelancer.com/projects/api-developmet/full-stack-web-development-project-40672154",
        "platform": "Freelancer",
        "title": "Full-stack web development project",
        "company": "Freelancer client",
        "description": "Build a web platform with a responsive frontend, REST APIs, database, and Python automation. This is a larger hourly project covering both implementation and handoff.",
        "pay": "$15–$25 per hour",
        "expires_at": MARKETPLACE_RECHECK,
    },
    {
        "url": "https://www.alignerr.com/jobs/904271ac-3476-4897-994a-88c7c93c5eea",
        "platform": "Alignerr",
        "title": "Software engineer, project creation",
        "company": "Alignerr",
        "description": "Bengaluru-based engineers continue building an existing GitHub project they own and provide feedback on AI coding responses. The work is remote and asynchronous. A substantial existing project is required.",
        "eligibility": "india",
        "location": "Remote from Bengaluru",
        "pay": "$60–$100 per hour",
        "expires_at": MARKETPLACE_RECHECK,
    },
    {
        "url": "https://app.outlier.ai/opportunities/4486931005",
        "platform": "Outlier",
        "title": "Coding expertise for AI training",
        "company": "Outlier",
        "description": "Apply for flexible coding and code-review assignments as an independent contractor in India. Outlier quotes an average of USD 13.75 per hour for core India coding work. Projects and rates vary after screening.",
        "eligibility": "india",
        "location": "Remote from India",
        "pay": "Average $13.75 per hour",
        "expires_at": MARKETPLACE_RECHECK,
    },
    {
        "url": "https://wellfound.com/jobs/4962656-python-backend-engineer-remote-india",
        "platform": "Wellfound",
        "title": "Python backend engineer, initial paid contract",
        "company": "Dumbl",
        "description": "Build Python APIs and data pipelines for a sports analytics product. The description explicitly offers an initial paid contract with a potential full-time transition. Contract compensation depends on scope and experience.",
        "eligibility": "india",
        "location": "Remote from India",
        "expires_at": MARKETPLACE_RECHECK,
    },
    {
        "url": "https://weworkremotely.com/remote-jobs/storetasker-senior-shopify-developer-remote-flexible-3",
        "platform": "We Work Remotely",
        "title": "Senior Shopify developer, flexible freelance network",
        "company": "Storetasker",
        "description": "Apply to a vetted network for Shopify client projects. The network advertises USD 100–200 per hour for work you win. It asks for at least three years of Shopify and five years of web development experience.",
        "pay": "$100–$200 per hour",
        "expires_at": "2026-12-29T00:00:00+00:00",
    },
)


def import_openings(store):
    snapshots = defaultdict(list)
    for opening in OPENINGS:
        details = dict(opening)
        platform = details.pop("platform")
        snapshots[f"{SOURCE}: {platform}"].append({
            "location": "Worldwide remote",
            "eligibility": "worldwide",
            "employment": "contract",
            "category": "software",
            **details,
            "apply_url": details["url"],
            "expires_at": datetime.fromisoformat(details["expires_at"]).timestamp(),
        })
    for source, jobs in snapshots.items():
        store.refresh(source, jobs)

    # Retire pre-platform snapshots after updating their replacements.
    for source in store.sources():
        name = source["source"]
        if source["count"] and name not in snapshots and (
            name == SOURCE or name.startswith(f"{SOURCE}: ")
        ):
            store.refresh(name, [])
