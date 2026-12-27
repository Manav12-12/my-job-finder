"""Unit tests for experience classification, pay extraction, remote detection, and catalog sorting."""

import json
import unittest
from datetime import datetime, timezone

from internship_finder.classify import (
    EXPERIENCE_FILTER_OPTIONS,
    PAY_FILTER_OPTIONS,
    POSTED_FILTER_OPTIONS,
    SORT_OPTIONS,
    apply_cursor,
    compact_location,
    experience_level,
    is_fresh_listing,
    is_low_quality_listing,
    is_low_quality_post,
    is_non_listing_post,
    is_non_listing_text,
    is_remote_listing,
    is_specialized_category,
    matches_experience,
    matches_pay,
    matches_posted,
    pay_info,
    sort_entries,
)
from internship_finder.web import publication


class ExperienceClassificationTests(unittest.TestCase):
    def test_explicit_fields_override_heuristics(self):
        self.assertEqual(
            experience_level({"experience": "senior", "title": "Software Intern", "employment": "internship"}),
            "senior",
        )
        self.assertEqual(
            experience_level({"experience_level": "mid-level", "title": "Junior Engineer"}),
            "mid-level",
        )
        self.assertEqual(
            experience_level({"experience": "ENTRY_LEVEL", "title": "Staff Engineer"}),
            "entry-level",
        )
        self.assertEqual(
            experience_level({"experience": "PHD", "title": "Software Intern", "employment": "internship"}),
            "phd",
        )
        self.assertEqual(
            experience_level({"experience_level": "entry-level", "title": "ML Research Intern (PhD)"}),
            "entry-level",
        )
        # Invalid or empty explicit value falls back to normal heuristics.
        self.assertEqual(
            experience_level({"experience": "bogus", "experience_level": "senior"}),
            "senior",
        )
        self.assertEqual(
            experience_level({"experience": "", "title": "Senior Backend Engineer"}),
            "senior",
        )

    def test_employment_internship_and_apprenticeship(self):
        self.assertEqual(
            experience_level({"title": "Software Engineer", "employment": "internship"}),
            "entry-level",
        )
        self.assertEqual(
            experience_level({"title": "Data Analyst", "employment": "apprenticeship"}),
            "entry-level",
        )

    def test_title_classification(self):
        entry_titles = [
            "Entry-Level Software Engineer",
            "Entry Level Data Analyst",
            "Junior Python Developer",
            "Jr. Backend Engineer",
            "Software Engineer (New Grad)",
            "Graduate Software Engineer",
            "Fresher Java Developer",
            "Machine Learning Intern",
            "Software Engineering Apprenticeship",
            "Associate Software Engineer",
            "Early Career Systems Engineer",
            "Product Manager Intern",
            "Junior Project Manager",
        ]
        for title in entry_titles:
            with self.subTest(title=title):
                self.assertEqual(experience_level({"title": title}), "entry-level")

        mid_titles = [
            "Mid-Level Backend Engineer",
            "Mid Level Frontend Developer",
            "Intermediate Data Scientist",
            "Mid-Level Product Manager",
        ]
        for title in mid_titles:
            with self.subTest(title=title):
                self.assertEqual(experience_level({"title": title}), "mid-level")

        senior_titles = [
            "Senior Software Engineer",
            "Sr. ML Engineer",
            "Staff Infrastructure Engineer",
            "Principal Distributed Systems Engineer",
            "Tech Lead, Data Platform",
            "Director of Engineering",
            "Head of AI",
            "Engineering Manager",
            "Cloud Solutions Architect",
            "Senior Associate, Analytics",
            "Associate Director of Product",
        ]
        for title in senior_titles:
            with self.subTest(title=title):
                self.assertEqual(experience_level({"title": title}), "senior")

    def test_phd_doctoral_postdoc_classification(self):
        phd_jobs = [
            {"title": "ML Research Intern (PhD)", "employment": "internship"},
            {"title": "ML Research Intern (PhD)"},
            {"title": "PhD Research Scientist Intern", "employment": "internship"},
            {"title": "Economics Research Expert - PhD - AI Trainer", "employment": "contract"},
            {"title": "ML Engineer (MSc. or PhD)"},
            {"title": "Ph.D. Applied Scientist Intern", "employment": "internship"},
            {"title": "Doctoral Research Intern - NLP", "employment": "internship"},
            {"title": "Doctorate AI Researcher", "employment": "contract"},
            {"title": "Postdoc Fellow, Computational Biology"},
            {"title": "Postdoctoral Researcher in Robotics", "employment": "contract"},
            {"title": "Post-doc ML Scientist"},
            {
                "title": "Research Intern",
                "employment": "internship",
                "description": "Currently pursuing a PhD in Machine Learning or related field.",
            },
            {
                "title": "Applied Science Intern",
                "employment": "internship",
                "description": "Must be enrolled in a Ph.D. program in Computer Science.",
            },
            {
                "title": "AI Researcher",
                "description": "PhD required in Economics, Statistics, or Mathematics.",
            },
            {
                "title": "Research Scientist",
                "description": "Doctoral degree required for this role.",
            },
            {
                "title": "Research Engineer",
                "description": "PhD in Computer Science, Statistics, or Math is required.",
            },
            {
                "title": "Research Scientist",
                "description": "Minimum qualifications: PhD in Machine Learning.",
            },
            {
                "title": "Research Intern",
                "employment": "internship",
                "description": "Open to PhD candidates working on reinforcement learning.",
            },
            {
                "title": "Research Intern",
                "employment": "internship",
                "description": "Pursuing an MS or PhD in Natural Language Processing.",
            },
        ]
        for job in phd_jobs:
            with self.subTest(job=job):
                self.assertEqual(experience_level(job), "phd")

    def test_bs_ms_phd_and_preferred_not_misclassified_as_phd(self):
        cases = [
            (
                {"title": "Software Engineering Intern (BS/MS/PhD)", "employment": "internship"},
                "entry-level",
            ),
            (
                {
                    "title": "Research Intern",
                    "employment": "internship",
                    "description": "Currently pursuing a BS, MS, or PhD in Computer Science.",
                },
                "entry-level",
            ),
            (
                {
                    "title": "Research Intern",
                    "employment": "internship",
                    "description": "Enrolled in a B.S., M.S., or Ph.D. program in EE or CS.",
                },
                "entry-level",
            ),
            (
                {
                    "title": "ML Intern",
                    "employment": "internship",
                    "description": "Pursuing a Bachelor's, Master's, or PhD degree in CS.",
                },
                "entry-level",
            ),
            (
                {
                    "title": "Software Engineer",
                    "description": "BS, MS, or PhD in Computer Science required.",
                },
                "unspecified",
            ),
            (
                {
                    "title": "Software Engineer",
                    "description": "Undergraduate, Master's, or PhD students welcome.",
                },
                "unspecified",
            ),
            (
                {
                    "title": "Software Engineer",
                    "description": "PhD preferred in Machine Learning.",
                },
                "unspecified",
            ),
            (
                {
                    "title": "Software Engineer",
                    "description": "BS in CS required. PhD is a plus.",
                },
                "unspecified",
            ),
            (
                {
                    "title": "Software Engineer",
                    "description": "PhD in CS preferred, Python is required.",
                },
                "unspecified",
            ),
            (
                {
                    "title": "Software Engineer",
                    "description": "Collaborate with PhD researchers and mentor PhD interns.",
                },
                "unspecified",
            ),
            (
                {
                    "title": "ML Engineer",
                    "description": "BS, MS, or PhD in CS required. 5+ years of production ML experience.",
                },
                "senior",
            ),
        ]
        for job, expected in cases:
            with self.subTest(job=job):
                self.assertEqual(experience_level(job), expected)

    def test_expert_title_classification(self):
        cases = [
            ({"title": "AI Domain Expert"}, "senior"),
            (
                {
                    "title": "Finance Expert - AI Trainer",
                    "description": "No prior experience required; 0-2 years of experience.",
                },
                "senior",
            ),
            ({"title": "Subject Matter Expert"}, "senior"),
            ({"title": "Economics Research Expert - PhD - AI Trainer"}, "phd"),
            ({"title": "Junior AI Expert"}, "entry-level"),
            ({"title": "Entry-Level Data Expert"}, "entry-level"),
            ({"title": "Domain Expert Intern"}, "entry-level"),
            ({"title": "Domain Expert", "employment": "internship"}, "entry-level"),
            ({"title": "Mid-Level Domain Expert"}, "mid-level"),
            ({"title": "Non-expert Content Reviewer"}, "unspecified"),
        ]
        for job, expected in cases:
            with self.subTest(job=job):
                self.assertEqual(experience_level(job), expected)

    def test_description_year_ranges_and_keywords(self):
        cases = [
            ("Ideal for candidates with 0-2 years of experience in Python.", "entry-level"),
            ("Requires 1-2 years experience building APIs.", "entry-level"),
            ("Up to 2 years of experience in software testing.", "entry-level"),
            ("Requires 2-4 years of backend engineering experience.", "mid-level"),
            ("We are looking for 3-5 years of experience in ML.", "mid-level"),
            ("Must have 3+ years of Python experience.", "mid-level"),
            ("4+ years building production web services.", "mid-level"),
            ("5+ years of software development experience.", "senior"),
            ("Requires 6+ years experience with Kubernetes.", "senior"),
            ("7+ years of experience designing distributed systems.", "senior"),
            ("8+ years of industry experience required.", "senior"),
            ("10+ years of experience leading architecture.", "senior"),
            ("5+ years of engineering experience and 2+ years of Docker experience.", "senior"),
            ("Entry-level position open to recent graduates.", "entry-level"),
            ("This is a mid-level role on the core platform team.", "mid-level"),
            ("Seeking a senior-level engineer to own data pipelines.", "senior"),
            ("No prior experience required; full training provided.", "entry-level"),
        ]
        for desc, expected in cases:
            with self.subTest(desc=desc):
                self.assertEqual(
                    experience_level({"title": "Software Engineer", "description": desc}),
                    expected,
                )

    def test_unspecified_and_false_positive_guards(self):
        unspecified_cases = [
            {"title": "Software Engineer", "description": "Build web services in Python."},
            {"title": "Software Engineer", "description": "Founded 10 years ago with a 4-year bachelor's degree preferred."},
            {"title": "Software Engineer", "description": "Own our 3-5 year roadmap for platform growth."},
            {"title": "Software Engineer", "description": "Work with senior engineers and report to the engineering manager."},
            {"title": "Software Engineer", "description": "Prior internship experience is a plus."},
            {"title": None, "description": None},
            {},
        ]
        for job in unspecified_cases:
            with self.subTest(job=job):
                self.assertEqual(experience_level(job), "unspecified")

    def test_matches_experience_and_options(self):
        self.assertEqual(
            EXPERIENCE_FILTER_OPTIONS,
            ("entry-level", "non-entry", "mid-level", "senior", "phd", "unspecified"),
        )
        entry = {"title": "Junior Engineer"}
        mid = {"title": "Mid-Level Engineer"}
        phd = {"title": "ML Research Intern (PhD)", "employment": "internship"}
        senior = {"title": "Senior Engineer"}
        unknown = {"title": "Software Engineer"}

        for job in (entry, mid, phd, senior, unknown):
            self.assertTrue(matches_experience(job, ""))
            self.assertTrue(matches_experience(job, None))

        self.assertTrue(matches_experience(entry, "entry-level"))
        self.assertFalse(matches_experience(entry, "non-entry"))

        for job, level in (
            (mid, "mid-level"),
            (phd, "phd"),
            (senior, "senior"),
            (unknown, "unspecified"),
        ):
            self.assertTrue(matches_experience(job, level))
            self.assertTrue(matches_experience(job, "non-entry"))
            self.assertFalse(matches_experience(job, "entry-level"))


class RemoteListingTests(unittest.TestCase):
    def test_explicit_eligibility_rules(self):
        self.assertTrue(is_remote_listing({"eligibility": "worldwide", "location": "Anywhere"}))
        self.assertTrue(is_remote_listing({"eligibility": "india", "location": "India"}))
        self.assertFalse(is_remote_listing({"eligibility": "bengaluru-hybrid", "location": "Bengaluru (Remote/Hybrid)"}))
        self.assertFalse(is_remote_listing({"eligibility": "india-onsite", "location": "Hyderabad, India"}))

    def test_uncertain_eligibility_rules(self):
        self.assertTrue(is_remote_listing({"eligibility": "uncertain", "title": "ML Intern"}))
        self.assertTrue(is_remote_listing({"eligibility": "uncertain", "location": "Remote - APAC"}))
        self.assertFalse(is_remote_listing({"eligibility": "uncertain", "location": "Hybrid - London"}))
        self.assertFalse(is_remote_listing({"eligibility": "uncertain", "workplace": "on-site"}))
        self.assertFalse(is_remote_listing({"eligibility": "uncertain", "title": "ML Engineer (In-Office)"}))
        self.assertFalse(
            is_remote_listing({
                "eligibility": "uncertain",
                "title": "ML Engineer",
                "description": "This is a hybrid work model requiring 3 days per week in the office.",
            })
        )

    def test_missing_or_other_eligibility_remote_and_non_remote_signals(self):
        remote_jobs = [
            {"title": "Backend Engineer", "location": "Remote - US"},
            {"title": "Backend Engineer", "workplace": "WFH"},
            {"title": "Virtual ML Intern"},
            {"title": "Software Engineer", "location": "Distributed"},
            {"title": "Software Engineer", "workplace": "distributed"},
            {"title": "Software Engineer", "description": "100% remote position with flexible hours."},
            {"title": "Software Engineer", "description": "Telecommute from anywhere in Europe."},
            {"title": "Software Engineer", "description": "Work from home full time."},
            {"title": "Software Engineer", "eligibility": "restricted", "location": "Remote - US Only"},
            {"title": "Software Engineer", "description": "Join our distributed team building ML tools."},
        ]
        for job in remote_jobs:
            with self.subTest(remote=job):
                self.assertTrue(is_remote_listing(job))

        non_remote_jobs = [
            {"title": "Software Engineer", "location": "New York, NY"},
            {"title": "Software Engineer", "location": "Hybrid - Remote / Austin, TX"},
            {"title": "Software Engineer", "workplace": "Hybrid"},
            {"title": "Software Engineer", "location": "San Francisco (On-site)"},
            {"title": "Software Engineer", "location": "Seattle, WA (In-Office)"},
            {"title": "On-site ML Engineer"},
            {"title": "Software Engineer", "location": "Non-remote"},
            {"title": "Software Engineer", "description": "This is an onsite role; not a remote position."},
            {"title": "Principal Distributed Systems Engineer", "location": "San Francisco, CA"},
            {"title": "Virtual Reality Engineer", "location": "Austin, TX"},
            {"title": "Software Engineer", "eligibility": "restricted", "location": "London, UK"},
            {},
            None,
        ]
        for job in non_remote_jobs:
            with self.subTest(non_remote=job):
                self.assertFalse(is_remote_listing(job))


class PayClassificationTests(unittest.TestCase):
    def test_unpaid_detection_and_guards(self):
        unpaid_jobs = [
            {"title": "Unpaid Research Intern"},
            {"title": "Volunteer Software Developer"},
            {"title": "ML Intern", "description": "No stipend will be offered for this role."},
            {"title": "Intern", "description": "Academic credit internship without pay."},
            {"title": "Non-paid Apprenticeship"},
            {"title": "Intern", "stipend": "$0/mo"},
        ]
        for job in unpaid_jobs:
            with self.subTest(job=job):
                self.assertEqual(
                    pay_info(job),
                    {"status": "unpaid", "amount": 0, "label": "Unpaid"},
                )

        # Unpaid leave and volunteer days must not misclassify roles as unpaid.
        self.assertEqual(
            pay_info({
                "title": "Software Engineer",
                "description": "Includes 2 paid volunteer days and unpaid sabbatical options.",
            })["status"],
            "unspecified",
        )
        self.assertEqual(
            pay_info({
                "title": "Software Intern",
                "description": "This is not an unpaid internship; stipend ₹25,000/mo.",
            }),
            {"status": "paid", "amount": 3529, "label": "₹25,000/mo"},
        )

    def test_numeric_pay_across_currencies_and_periods(self):
        cases = [
            ({"description": "Base salary: $120,000/yr"}, 120000, "$120k/yr"),
            ({"description": "Compensation: $120k"}, 120000, "$120k/yr"),
            ({"description": "Salary range $100,000 - $140,000 per year"}, 120000, "$100k-$140k/yr"),
            ({"description": "Pay: $100-$140k"}, 120000, "$100k-$140k/yr"),
            ({"description": "Hourly pay: $25/hr"}, 52000, "$25/hr"),
            ({"description": "Rate: $30 - $40 per hour"}, 72800, "$30-$40/hr"),
            ({"description": "Monthly stipend: $3,000/mo"}, 36000, "$3,000/mo"),
            ({"description": "Stipend: ₹25,000/mo"}, round(25000 * 12 / 85), "₹25,000/mo"),
            ({"description": "Stipend: Rs. 30,000 per month"}, round(30000 * 12 / 85), "₹30,000/mo"),
            ({"description": "INR 20,000 - 30,000/month"}, round(25000 * 12 / 85), "₹20,000-₹30,000/mo"),
            ({"description": "Stipend: ₹15,000"}, round(15000 * 12 / 85), "₹15,000/mo"),
            ({"description": "CTC: 12 LPA"}, round(12 * 100000 / 85), "₹12 LPA"),
            ({"description": "Package: 12-18 LPA"}, round(15 * 100000 / 85), "₹12-18 LPA"),
            ({"description": "Salary: Rs. 15 lakhs per annum"}, round(15 * 100000 / 85), "₹15 LPA"),
            ({"description": "Compensation: INR 12,00,000 per annum"}, round(1200000 / 85), "₹1,200,000/yr"),
            ({"description": "Salary: €60,000/yr"}, round(60000 * 1.08), "€60k/yr"),
            ({"description": "Pay: €2,500 per month"}, round(2500 * 12 * 1.08), "€2,500/mo"),
            ({"description": "Salary: £50,000/yr"}, round(50000 * 1.27), "£50k/yr"),
            ({"description": "GBP 45,000 - 55,000 per year"}, round(50000 * 1.27), "£45k-£55k/yr"),
            ({"description": "85,000 USD/yr"}, 85000, "$85k/yr"),
            ({"salary": "$150k", "description": "Raised $50M Series B."}, 150000, "$150k/yr"),
        ]
        for job, expected_amount, expected_label in cases:
            with self.subTest(job=job):
                result = pay_info(job)
                self.assertEqual(result["status"], "paid")
                self.assertEqual(result["amount"], expected_amount)
                self.assertEqual(result["label"], expected_label)

    def test_paid_without_number_and_unspecified_guards(self):
        for job in (
            {"title": "Paid Software Engineering Intern"},
            {"title": "ML Intern (Paid)"},
            {"description": "Competitive salary and equity package."},
            {"description": "Monthly stipend will be provided."},
        ):
            with self.subTest(job=job):
                self.assertEqual(
                    pay_info(job),
                    {"status": "paid", "amount": None, "label": "Paid"},
                )

        for job in (
            {"title": "Software Engineer", "description": "Build Python services."},
            {"description": "We raised $50M Series B funding and serve 10M users."},
            {"description": "Benefits include paid time off, paid parental leave, and $1,000 learning stipend."},
            {},
        ):
            with self.subTest(job=job):
                self.assertEqual(
                    pay_info(job),
                    {"status": "unspecified", "amount": None, "label": ""},
                )

    def test_prefers_base_salary_over_bonus(self):
        result = pay_info({
            "description": "Relocation bonus $5,000. Base salary: $130,000/yr.",
        })
        self.assertEqual(result, {"status": "paid", "amount": 130000, "label": "$130k/yr"})

    def test_matches_pay_and_options(self):
        self.assertEqual(PAY_FILTER_OPTIONS, ("paid", "unpaid", "unspecified"))
        paid = {"description": "Salary: $100k/yr"}
        unpaid = {"title": "Unpaid Intern"}
        unspecified = {"title": "Software Engineer"}

        self.assertTrue(matches_pay(paid, ""))
        self.assertTrue(matches_pay(paid, "paid"))
        self.assertFalse(matches_pay(paid, "unpaid"))
        self.assertTrue(matches_pay(unpaid, "unpaid"))
        self.assertTrue(matches_pay(unspecified, "unspecified"))

    def test_celonis_volunteer_pto_and_benefit_guards_not_unpaid(self):
        non_unpaid_descriptions = [
            "Employees receive paid time off to volunteer for community and environmental causes.",
            "Take PTO to volunteer with local nonprofits.",
            "Every team member gets time off to volunteer each quarter.",
            "We provide 2 days to volunteer and give back.",
            "Enjoy 16 hours to volunteer annually.",
            "Get an opportunity to volunteer during work hours.",
            "Support company volunteer for community initiatives.",
            "Join our volunteer for charity program.",
            "Participate in volunteer for nonprofit projects.",
            "Help with volunteer for environmental cleanups.",
            "Company-sponsored volunteer efforts throughout the year.",
            "Regular team volunteer activities and social impact.",
            "Access global volunteer opportunities across offices.",
            "Quarterly volunteer events hosted by ERGs.",
            "Team volunteer work with local STEM schools.",
        ]
        for desc in non_unpaid_descriptions:
            with self.subTest(desc=desc):
                result = pay_info({"title": "AI Solutions Intern", "company": "Celonis", "description": desc})
                self.assertNotEqual(result["status"], "unpaid")
                self.assertEqual(result["status"], "unspecified")

        # Real unpaid volunteer roles must still be flagged as unpaid.
        for job in (
            {"title": "Volunteer Software Developer"},
            {"title": "AI Intern", "description": "This is a volunteer role with academic credit only."},
        ):
            with self.subTest(unpaid_job=job):
                self.assertEqual(pay_info(job)["status"], "unpaid")

    def test_guidepoint_hsa_and_benefit_contributions_not_salary(self):
        non_salary_descriptions = [
            "GPS will contribute in 4 equal quarterly installments: ($850 per EE annually / $1750 per family annually",
            "Health Savings Account (HSA): employer contribution of $4,150 per family annually.",
            "FSA healthcare employer contribution up to $3,200/yr.",
            "401(k) employer contribution up to $6,500 per year.",
            "401k match: we contribute $4,000 annually toward retirement.",
            "Employer will contribute $3,500 per employee annually.",
            "Commuter allowance of $300/mo for public transit.",
            "Cell phone and internet reimbursement up to $150/mo.",
            "Annual wellness allowance of $3,600/yr.",
            "Equipment and home office setup budget of $4,000/yr.",
            "Tuition reimbursement up to $5,250 per year.",
            "Education assistance of $4,000 annually for courses.",
            "Childcare support up to $5,000/yr for working parents.",
            "Annual stipend for gym membership: $1,200/yr.",
            "We provide $1,500/yr for conferences.",
            "Allowance of €2,400/yr for travel.",
            "Grant of £1,800 per year.",
        ]
        for desc in non_salary_descriptions:
            with self.subTest(desc=desc):
                result = pay_info({"title": "Security Engineer", "company": "GuidePoint Security", "description": desc})
                self.assertIsNone(result["amount"])

        # Exact GuidePoint wording must remain unspecified (not paid with $850/yr).
        self.assertEqual(
            pay_info({
                "title": "Cybersecurity Intern",
                "company": "GuidePoint Security",
                "description": (
                    "GPS will contribute in 4 equal quarterly installments: "
                    "($850 per EE annually / $1750 per family annually"
                ),
            }),
            {"status": "unspecified", "amount": None, "label": ""},
        )

        # Real salary alongside HSA/401k/tuition perks must still extract the real salary.
        self.assertEqual(
            pay_info({
                "description": (
                    "GPS will contribute in 4 equal quarterly installments: "
                    "($850 per EE annually / $1750 per family annually). "
                    "Base salary: $115,000/yr."
                ),
            }),
            {"status": "paid", "amount": 115000, "label": "$115k/yr"},
        )
        self.assertEqual(
            pay_info({
                "description": "Base salary: $130,000/yr with HSA, 401(k), and $5,000 tuition reimbursement.",
            }),
            {"status": "paid", "amount": 130000, "label": "$130k/yr"},
        )
        # Dedicated salary field is not rejected by the non-dedicated <3000 annual guard.
        self.assertEqual(
            pay_info({"salary": "$2,400/yr"}),
            {"status": "paid", "amount": 2400, "label": "$2.4k/yr"},
        )


class SortingAndCursorTests(unittest.TestCase):
    def setUp(self):
        self.jobs = [
            {
                "url": "https://example.org/jobs/1",
                "title": "Junior Python Intern",
                "employment": "internship",
                "sources": ["lever:beta"],
                "published_at": "2025-05-01T12:00:00Z",
                "description": "Stipend: ₹25,000/mo",
            },
            {
                "url": "https://example.org/jobs/2",
                "title": "Senior Staff Engineer",
                "sources": ["ashby:alpha"],
                "published_at": "2025-05-03T12:00:00Z",
                "description": "Base salary: $180,000/yr",
            },
            {
                "url": "https://example.org/jobs/3",
                "title": "Mid-Level Backend Engineer",
                "sources": ["greenhouse:gamma"],
                "published_at": "2025-05-02T16:00:00-05:00",
                "description": "Competitive salary",
            },
            {
                "url": "https://example.org/jobs/4",
                "title": "Unpaid Volunteer Analyst",
                "sources": ["lever:beta"],
                "description": "Unpaid internship opportunity.",
            },
            {
                "url": "https://example.org/jobs/5",
                "title": "Platform Engineer",
                "sources": [],
                "published_at": "2025-05-02T12:00:00Z",
                "description": "Build infrastructure in Go.",
            },
            {
                "url": "https://example.org/jobs/6",
                "title": "Software Engineer",
                "sources": ["ashby:alpha"],
                "published_at": "2025-05-03T12:00:00Z",
                "description": "Salary: €90,000/yr",
            },
            {
                "url": "https://example.org/jobs/7",
                "title": "ML Research Intern (PhD)",
                "employment": "internship",
                "sources": ["ashby:alpha"],
                "source_updated_at": "2026-06-01T12:00:00Z",
                "description": "Base salary: $180,000/yr",
            },
            {
                "url": "https://example.org/jobs/8",
                "title": "Economics Research Expert - PhD - AI Trainer",
                "employment": "contract",
                "sources": ["lever:beta"],
                "first_seen": "2026-07-01T12:00:00Z",
                "description": "Hourly pay: $50/hr",
            },
        ]

    def test_sort_options_contract(self):
        self.assertEqual(
            SORT_OPTIONS,
            {
                "random": "Random order",
                "relevance": "Best match (search)",
                "match": "Best resume match",
                "newest": "Latest first",
                "oldest": "Oldest first",
                "source": "Source (A-Z)",
                "source-desc": "Source (Z-A)",
                "pay-desc": "Pay (highest first)",
                "experience": "Experience (entry level first)",
                "experience-desc": "Experience (senior first)",
            },
        )

    def test_random_sort_is_seeded_varied_and_source_balanced(self):
        heavy_source = [
            {"url": f"https://example.org/h/{i}", "title": f"Heavy {i}", "sources": ["himalayas:Himalayas"]}
            for i in range(10)
        ]
        varied_sources = [
            {"url": f"https://example.org/v/{i}", "title": f"Varied {i}", "sources": [f"reddit:sub{i}"]}
            for i in range(5)
        ]
        pool = heavy_source + varied_sources
        order_a = [job["url"] for _, job in sort_entries(pool, "random", publication, seed="seed-alpha")]
        order_a_again = [
            job["url"] for _, job in sort_entries(list(reversed(pool)), "random", publication, seed="seed-alpha")
        ]
        order_b = [job["url"] for _, job in sort_entries(pool, "random", publication, seed="seed-beta")]
        self.assertEqual(order_a, order_a_again)
        self.assertNotEqual(order_a, order_b)
        self.assertEqual(set(order_a), {job["url"] for job in pool})
        # First 6 items cover all 6 distinct sources before any source repeats.
        first_six_sources = [
            next(job["sources"][0] for job in pool if job["url"] == url)
            for url in order_a[:6]
        ]
        self.assertEqual(len(set(first_six_sources)), 6)

    def test_newest_ranks_published_before_fallbacks_and_undated_with_microsecond_precision(self):
        jobs = [
            {"url": "https://example.org/undated", "title": "Undated"},
            {"url": "https://example.org/first-seen-new", "title": "FS New", "first_seen": "2026-12-01T00:00:00Z"},
            {"url": "https://example.org/first-seen-old", "title": "FS Old", "first_seen": "2026-11-01T00:00:00Z"},
            {"url": "https://example.org/updated-new", "title": "Upd New", "source_updated_at": "2026-10-01T00:00:00Z"},
            {"url": "https://example.org/updated-old", "title": "Upd Old", "source_updated_at": "2026-09-01T00:00:00Z"},
            {"url": "https://example.org/pub-old", "title": "Pub Old", "published_at": "2024-01-01T00:00:00Z"},
            {"url": "https://example.org/pub-us-0", "title": "Pub 0us", "published_at": "2025-05-01T12:00:00Z"},
            {"url": "https://example.org/pub-us-250", "title": "Pub 250ms", "published_at": "2025-05-01T12:00:00.250000Z"},
            {"url": "https://example.org/pub-us-500-a", "title": "Pub 500ms A", "published_at": "2025-05-01T12:00:00.5Z"},
            {"url": "https://example.org/pub-us-500-b", "title": "Pub 500ms B", "published_at": "2025-05-01T07:00:00.500000-05:00"},
            {"url": "https://example.org/pub-naive", "title": "Pub Naive", "published_at": "2025-05-01T12:00:00.100000"},
        ]
        entries = sort_entries(jobs, "newest", publication)
        urls = [job["url"] for _, job in entries]
        self.assertEqual(
            urls,
            [
                "https://example.org/pub-us-500-b",
                "https://example.org/pub-us-500-a",
                "https://example.org/pub-us-250",
                "https://example.org/pub-naive",
                "https://example.org/pub-us-0",
                "https://example.org/pub-old",
                "https://example.org/updated-new",
                "https://example.org/updated-old",
                "https://example.org/first-seen-new",
                "https://example.org/first-seen-old",
                "https://example.org/undated",
            ],
        )
        # Keys have shape (tier_desc, microsecond_utc_stamp, url).
        for key, job in entries:
            self.assertIsInstance(key, tuple)
            self.assertEqual(len(key), 3)
            self.assertIs(type(key[0]), int)
            self.assertIn(key[0], (0, 1, 2, 3))
            self.assertIsInstance(key[1], str)
            self.assertEqual(key[2], job["url"])
            if key[0] == 0:
                self.assertEqual(key[1], "")
            else:
                self.assertRegex(key[1], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}\+00:00$")

        page1, cursor_fn = apply_cursor(entries, "newest", "")
        encoded = json.dumps(page1[4][0], separators=(",", ":"))
        self.assertEqual(cursor_fn(page1[4]), encoded)
        self.assertEqual(cursor_fn(page1[4][0]), encoded)

        page2, _ = apply_cursor(entries, "newest", encoded)
        self.assertEqual([job["url"] for _, job in page2], urls[5:])

    def test_all_sort_modes_order_deterministically(self):
        newest = [job["url"] for _, job in sort_entries(self.jobs, "newest", publication)]
        self.assertEqual(
            newest,
            [
                "https://example.org/jobs/6",  # published 2025-05-03T12:00Z
                "https://example.org/jobs/2",  # published 2025-05-03T12:00Z
                "https://example.org/jobs/3",  # published 2025-05-02T21:00Z
                "https://example.org/jobs/5",  # published 2025-05-02T12:00Z
                "https://example.org/jobs/1",  # published 2025-05-01T12:00Z
                "https://example.org/jobs/7",  # source_updated_at 2026-06-01
                "https://example.org/jobs/8",  # first_seen 2026-07-01
                "https://example.org/jobs/4",  # undated last
            ],
        )

        oldest = [job["url"] for _, job in sort_entries(self.jobs, "oldest", publication)]
        self.assertEqual(
            oldest,
            [
                "https://example.org/jobs/1",  # published 2025-05-01T12:00Z
                "https://example.org/jobs/5",  # published 2025-05-02T12:00Z
                "https://example.org/jobs/3",  # published 2025-05-02T21:00Z
                "https://example.org/jobs/2",  # published 2025-05-03T12:00Z
                "https://example.org/jobs/6",  # published 2025-05-03T12:00Z
                "https://example.org/jobs/7",  # source_updated_at fallback
                "https://example.org/jobs/8",  # first_seen fallback
                "https://example.org/jobs/4",  # undated last
            ],
        )

        by_source = [job["url"] for _, job in sort_entries(self.jobs, "source", publication)]
        self.assertEqual(
            by_source,
            [
                "https://example.org/jobs/2",  # ashby:alpha (published 2025-05-03, url 2 < 6)
                "https://example.org/jobs/6",  # ashby:alpha (published 2025-05-03)
                "https://example.org/jobs/7",  # ashby:alpha (source_updated fallback)
                "https://example.org/jobs/3",  # greenhouse:gamma
                "https://example.org/jobs/1",  # lever:beta (published)
                "https://example.org/jobs/8",  # lever:beta (first_seen fallback)
                "https://example.org/jobs/4",  # lever:beta (undated)
                "https://example.org/jobs/5",  # missing source last
            ],
        )

        by_source_desc = [job["url"] for _, job in sort_entries(self.jobs, "source-desc", publication)]
        self.assertEqual(
            by_source_desc,
            [
                "https://example.org/jobs/1",  # lever:beta (published before fallback/undated)
                "https://example.org/jobs/8",  # lever:beta (first_seen before undated)
                "https://example.org/jobs/4",  # lever:beta (undated)
                "https://example.org/jobs/3",  # greenhouse:gamma
                "https://example.org/jobs/6",  # ashby:alpha (published 2025-05-03, url desc 6 > 2)
                "https://example.org/jobs/2",  # ashby:alpha (published 2025-05-03)
                "https://example.org/jobs/7",  # ashby:alpha (source_updated fallback)
                "https://example.org/jobs/5",  # missing source last
            ],
        )

        by_pay = [job["url"] for _, job in sort_entries(self.jobs, "pay-desc", publication)]
        self.assertEqual(
            by_pay,
            [
                "https://example.org/jobs/2",  # $180k (published beats source_updated)
                "https://example.org/jobs/7",  # $180k (source_updated)
                "https://example.org/jobs/8",  # $50/hr ($104k)
                "https://example.org/jobs/6",  # €90k (~$97.2k)
                "https://example.org/jobs/1",  # ₹25k/mo (~$3.5k)
                "https://example.org/jobs/3",  # Paid (no number)
                "https://example.org/jobs/5",  # Unspecified
                "https://example.org/jobs/4",  # Unpaid
            ],
        )

        by_exp = [job["url"] for _, job in sort_entries(self.jobs, "experience", publication)]
        self.assertEqual(
            by_exp,
            [
                "https://example.org/jobs/1",  # entry-level (published before undated)
                "https://example.org/jobs/4",  # entry-level (undated)
                "https://example.org/jobs/3",  # mid-level
                "https://example.org/jobs/7",  # phd (source_updated before first_seen)
                "https://example.org/jobs/8",  # phd (first_seen)
                "https://example.org/jobs/2",  # senior
                "https://example.org/jobs/6",  # unspecified (2025-05-03 before 2025-05-02)
                "https://example.org/jobs/5",  # unspecified (2025-05-02)
            ],
        )

        by_exp_desc = [job["url"] for _, job in sort_entries(self.jobs, "experience-desc", publication)]
        self.assertEqual(
            by_exp_desc,
            [
                "https://example.org/jobs/2",  # senior
                "https://example.org/jobs/7",  # phd (source_updated before first_seen)
                "https://example.org/jobs/8",  # phd (first_seen)
                "https://example.org/jobs/3",  # mid-level
                "https://example.org/jobs/1",  # entry-level (published before undated)
                "https://example.org/jobs/4",  # entry-level (undated)
                "https://example.org/jobs/6",  # unspecified (newest-first tie-break)
                "https://example.org/jobs/5",  # unspecified
            ],
        )

    def test_non_date_sorts_tiebreak_by_freshness_tier_and_newest_timestamp(self):
        same_group_jobs = [
            {
                "url": "https://example.org/a-undated",
                "title": "Senior Engineer",
                "sources": ["ashby:same"],
                "description": "Base salary: $150,000/yr",
            },
            {
                "url": "https://example.org/b-first-seen",
                "title": "Senior Engineer",
                "sources": ["ashby:same"],
                "first_seen": "2026-12-01T00:00:00Z",
                "description": "Base salary: $150,000/yr",
            },
            {
                "url": "https://example.org/c-updated",
                "title": "Senior Engineer",
                "sources": ["ashby:same"],
                "source_updated_at": "2026-11-01T00:00:00Z",
                "description": "Base salary: $150,000/yr",
            },
            {
                "url": "https://example.org/d-pub-older",
                "title": "Senior Engineer",
                "sources": ["ashby:same"],
                "published_at": "2025-01-01T00:00:00Z",
                "description": "Base salary: $150,000/yr",
            },
            {
                "url": "https://example.org/z-pub-newer",
                "title": "Senior Engineer",
                "sources": ["ashby:same"],
                "published_at": "2025-06-01T00:00:00Z",
                "description": "Base salary: $150,000/yr",
            },
        ]
        expected = [
            "https://example.org/z-pub-newer",
            "https://example.org/d-pub-older",
            "https://example.org/c-updated",
            "https://example.org/b-first-seen",
            "https://example.org/a-undated",
        ]
        for mode in ("experience", "experience-desc", "pay-desc", "source", "source-desc"):
            with self.subTest(mode=mode):
                actual = [job["url"] for _, job in sort_entries(same_group_jobs, mode, publication)]
                self.assertEqual(actual, expected)

    def test_pagination_roundtrip_and_determinism_for_all_modes(self):
        reversed_jobs = list(reversed(self.jobs))
        for mode in SORT_OPTIONS:
            with self.subTest(mode=mode):
                entries_a = sort_entries(self.jobs, mode, publication)
                entries_b = sort_entries(reversed_jobs, mode, publication)
                self.assertEqual(
                    [(key, job["url"]) for key, job in entries_a],
                    [(key, job["url"]) for key, job in entries_b],
                )
                for key, job in entries_a:
                    self.assertEqual(key[-1], job["url"])
                    json.dumps(key)

                # Paginate 2 items at a time and verify exact reconstruction.
                collected = []
                after = ""
                while True:
                    remaining, cursor_fn = apply_cursor(entries_a, mode, after)
                    page = remaining[:2]
                    collected.extend(job["url"] for _, job in page)
                    if len(remaining) <= 2:
                        break
                    after = cursor_fn(page[-1])
                self.assertEqual(collected, [job["url"] for _, job in entries_a])

    def test_strict_cursor_and_mode_validation(self):
        entries = sort_entries(self.jobs, "newest", publication)
        with self.assertRaises(ValueError):
            sort_entries(self.jobs, "invalid-mode", publication)
        with self.assertRaises(ValueError):
            apply_cursor(entries, "invalid-mode", "")

        malformed_by_mode = {
            "random": [
                "not-json",
                '["only-one"]',
                '["not-a-token", "url"]',
                '["000000:ZZZZ", "url"]',
                '[0, "000000:0123456789abcdef", "url"]',
                '["000000:0123456789abcdef", null]',
            ],
            "newest": [
                "not-json",
                "{}",
                '["only-one"]',
                '["2025-05-03T12:00:00+00:00", "url"]',
                '[4, "2025-05-03T12:00:00.000000+00:00", "url"]',
                '[0, "2025-05-03T12:00:00.000000+00:00", "url"]',
                '[3, "", "url"]',
                '[true, "2025-05-03T12:00:00.000000+00:00", "url"]',
                '[3, "2025-05-03T12:00:00.000000+00:00", null]',
            ],
            "oldest": [
                '["a", "b"]',
                '[4, "2025-05-03T12:00:00.000000+00:00", "url"]',
                '[3, "2025-05-03T12:00:00.000000+00:00", "url"]',
                '[0, "", "url"]',
                '[true, "a", "b"]',
                '[0, 123, "b"]',
            ],
            "source": [
                '["a", "b"]',
                '[0, "ashby:alpha", "url"]',
                '[-1, "a", 0, -10, "b"]',
                '[false, "a", 0, -10, "b"]',
                '[1, "non-empty", 0, -10, "b"]',
                '[0, "", 0, -10, "b"]',
                '[0, "a", 3, -10, "b"]',
                '[0, "a", 4, 0, "b"]',
            ],
            "source-desc": [
                '["only-one"]',
                '["ashby:alpha", "url"]',
                '[0, "a", "b"]',
                '["ashby:alpha", 4, "2025-05-01T00:00:00.000000+00:00", "url"]',
                '["ashby:alpha", 0, "2025-05-01T00:00:00.000000+00:00", "url"]',
                '["ashby:alpha", 3, "", "url"]',
                '[1, 3, "2025-05-01T00:00:00.000000+00:00", "url"]',
            ],
            "pay-desc": [
                '[0, -100, "url"]',
                '[0, 100, 0, -10, "url"]',
                '[4, 0, 0, -10, "url"]',
                '[1, -50, 0, -10, "url"]',
                '[true, 0, 0, -10, "url"]',
                '[0, -10.5, 0, -10, "url"]',
                '[0, -100, 3, -10, "url"]',
                '[0, -100, 4, 0, "url"]',
            ],
            "experience": [
                '[0, "url"]',
                '[5, 0, -10, "url"]',
                '[-1, 0, -10, "url"]',
                '[true, 0, -10, "url"]',
                '["0", 0, -10, "url"]',
                '[0, 3, -10, "url"]',
                '[0, 4, 0, "url"]',
                '[0, 0, -10, "url", "extra"]',
            ],
            "experience-desc": [
                '[0, "url"]',
                '[5, 0, -10, "url"]',
                '[false, 0, -10, "url"]',
                '[0, 3, -1, "url"]',
                '[0]',
            ],
        }
        for mode, cursors in malformed_by_mode.items():
            mode_entries = sort_entries(self.jobs, mode, publication)
            for bad in cursors:
                with self.subTest(mode=mode, cursor=bad):
                    with self.assertRaises(ValueError):
                        apply_cursor(mode_entries, mode, bad)
            with self.assertRaises(ValueError):
                apply_cursor(mode_entries, mode, ["not", "a", "string"])

        # Cross-mode mismatched shapes must be rejected with ValueError.
        newest_entries = sort_entries(self.jobs, "newest", publication)
        _, newest_cursor_fn = apply_cursor(newest_entries, "newest", "")
        newest_cursor = newest_cursor_fn(newest_entries[0])

        exp_entries = sort_entries(self.jobs, "experience", publication)
        _, exp_cursor_fn = apply_cursor(exp_entries, "experience", "")
        exp_cursor = exp_cursor_fn(exp_entries[0])

        source_entries = sort_entries(self.jobs, "source", publication)
        _, source_cursor_fn = apply_cursor(source_entries, "source", "")
        source_cursor = source_cursor_fn(source_entries[0])

        pay_entries = sort_entries(self.jobs, "pay-desc", publication)
        _, pay_cursor_fn = apply_cursor(pay_entries, "pay-desc", "")
        pay_cursor = pay_cursor_fn(pay_entries[0])

        random_entries = sort_entries(self.jobs, "random", publication, seed="seed-1")
        _, random_cursor_fn = apply_cursor(random_entries, "random", "")
        random_cursor = random_cursor_fn(random_entries[0])

        for target_mode, foreign_cursor in (
            ("random", newest_cursor),
            ("newest", random_cursor),
            ("oldest", newest_cursor),
            ("experience", newest_cursor),
            ("source", newest_cursor),
            ("source-desc", exp_cursor),
            ("pay-desc", source_cursor),
            ("source", pay_cursor),
            ("newest", exp_cursor),
        ):
            target_entries = sort_entries(self.jobs, target_mode, publication)
            with self.subTest(target_mode=target_mode, foreign_cursor=foreign_cursor):
                with self.assertRaises(ValueError):
                    apply_cursor(target_entries, target_mode, foreign_cursor)


        self.assertEqual(compact_location("Remote - India; Bengaluru"), "Remote - India; Bengaluru")
        huge_countries = "; ".join(
            [f"Remote in Country{i}" for i in range(40)] + ["Remote in India"]
        )
        self.assertEqual(compact_location(huge_countries, eligibility="india"), "Worldwide remote (incl. India)")
        huge_no_india = "; ".join(f"Remote in Country{i}" for i in range(25))
        self.assertEqual(compact_location(huge_no_india, eligibility="worldwide"), "Worldwide remote")
        mid_list = "London; Berlin; Tokyo; Bengaluru; Remote - India; Paris"
        self.assertEqual(compact_location(mid_list), "Bengaluru; Remote - India; London (+3 more)")


class ListingFilterAndCategoryTests(unittest.TestCase):
    def test_specialized_category_helper(self):
        self.assertTrue(is_specialized_category({"category": "machine-learning"}))
        self.assertTrue(is_specialized_category({"category": "cybersecurity"}))
        self.assertFalse(is_specialized_category({"category": "software"}))
        self.assertFalse(is_specialized_category({"category": ""}))
        self.assertFalse(is_specialized_category({}))

    def test_non_listing_text_rejects_seekers_portfolios_and_meta_threads(self):
        rejected = [
            ("[hiring]", "Is Anyone hiring junior front end developers... Im teaching my self html,css & js", "Hiring"),
            (
                "[Hiring] Web Developer — Webflow, WordPress & JavaScript | $15/hr",
                "Have a design ready to build? I turn Figma designs into responsive websites.\nPortfolio: https://matthewcalabia.com/\nDM me your project details.",
                "Hiring",
            ),
            (
                "[Hiring]: Looking for freelance software development work — Full-Stack",
                "Hey everyone, I'm a Senior Software Engineer currently open to taking on freelance software development work.",
                "Hiring",
            ),
            (
                "Seeking full time Artificial Intelligence Engineer or Forward Deployed Engineer roles as a New Grad",
                "Hi all, I am an AI engineer intern. I am seeking full-time AI engineer roles. I am attaching my resume and GitHub.",
                "",
            ),
            (
                "4th year CSE student looking for a remote internship",
                "Looking for a remote software/full-stack/backend internship.\nPortfolio: https://suyashx.dev\nOpen to internships.",
                "",
            ),
            (
                "\u200bBackend and Automation Engineer | Python, Node.js",
                "Hey Reddit, I’m opening up slots for freelance backend and automation development.",
                "",
            ),
            (
                "Offering free coding / webdevelopment help to people who need it",
                "I'm a developer offering free help.",
                "",
            ),
            (
                "Looking for a Junior/Beginner Frontend Dev to learn and build full-stack projects together! [Hiring]",
                "I'm a self taught Backend developer looking for someone to team up and build cool projects together!",
                "Hiring",
            ),
            ("Who's hiring? Q4 2026", "Quarterly hiring discussion thread.", ""),
            ("[For Hire] ML Engineer", "Available for remote work.", "For Hire"),
        ]
        for title, desc, flair in rejected:
            with self.subTest(title=title):
                self.assertTrue(is_non_listing_text(title, desc, flair))

    def test_non_listing_text_allows_real_employer_listings(self):
        allowed = [
            (
                "[Hiring] Looking for Shopify developer",
                "A Denver team has a $2,500 project. Send your portfolio, pricing and availability.",
                "Hiring",
            ),
            (
                "[Hiring] Full-stack Python / React developer - Budget: $600",
                "Remote worldwide project. Need FastAPI + React dashboard.",
                "Hiring",
            ),
            (
                "Web Development Internship",
                "Join our engineering team to learn and build production web apps with React.",
                "",
            ),
            (
                "AI Security Engineer",
                "We are looking for a security engineer to protect our LLM infrastructure.",
                "",
            ),
        ]
        for title, desc, flair in allowed:
            with self.subTest(title=title):
                self.assertFalse(is_non_listing_text(title, desc, flair))
                self.assertFalse(is_non_listing_post({"title": title, "description": desc}))


class LowQualityFilterTests(unittest.TestCase):
    def test_rejects_known_ai_training_and_spam_companies(self):
        spam_companies = [
            "DataAnnotation",
            "DataAnnotation.tech",
            "Remotasks",
            "Mindrift",
            "Alignerr",
            "Outlier",
            "Outlier AI",
            "Micro1",
            "Mercor",
            "Turing",
            "Turing.com",
            "Cloud Counselage",
            "InAmigos Foundation",
            "Queens Of Change Foundation",
            "Women First India Foundation",
            "Basti Ki Pathshala Foundation",
            "NayePankh Foundation",
            "Pledge India Foundation",
            "Hope Behind Tails Foundation",
            "She Can Foundation",
            "Tare Zameen Foundation",
            "Ladli Foundation",
            "Unessa Foundation",
            "OfPeople Foundation",
        ]
        for company in spam_companies:
            with self.subTest(company=company):
                self.assertTrue(is_low_quality_listing("Software Engineering Intern", company, "Build Python tools."))
                self.assertTrue(is_low_quality_post({"title": "Software Engineering Intern", "company": company}))

        # Conditional spam companies: G2i (when AI training) and Askable (when AI coding tasks).
        self.assertTrue(
            is_low_quality_listing("Python Developer for AI Training", "G2i", "Evaluate LLM code outputs with RLHF.")
        )
        self.assertFalse(
            is_low_quality_listing("Senior React Engineer", "G2i", "Build React and TypeScript web apps for fintech.")
        )
        self.assertTrue(
            is_low_quality_listing("Remote Developer", "Askable", "Complete AI coding tasks for research studies.")
        )
        self.assertFalse(
            is_low_quality_listing("Full Stack Engineer", "Askable", "Build Askable's TypeScript and Node.js platform.")
        )
        # Alan Turing Institute must not be confused with Turing spam platform.
        self.assertFalse(
            is_low_quality_listing(
                "ML Research Intern",
                "The Alan Turing Institute",
                "Conduct machine learning research using PyTorch and Python.",
            )
        )

    def test_ngo_foundation_spam_vs_legitimate_tech_foundations(self):
        # General unpaid NGO/charity/foundation spam is rejected.
        self.assertTrue(
            is_low_quality_listing(
                "Web Development Intern",
                "Helping Hands NGO",
                "Build React websites for our organization.",
                pay_status="unpaid",
            )
        )
        self.assertTrue(
            is_low_quality_post({
                "title": "ML Intern",
                "company": "Bright Future Trust",
                "stipend": "Unpaid",
                "description": "Work on Python scripts.",
            })
        )
        self.assertTrue(
            is_low_quality_listing(
                "AI Intern",
                "Seva Welfare Society",
                "Unpaid internship with certificate only.",
            )
        )
        self.assertTrue(
            is_low_quality_listing(
                "Tech Intern",
                "Asha Samiti",
                "Strong English and communication skills needed for fundraising and community outreach.",
                pay_status="paid",
            )
        )
        self.assertTrue(
            is_low_quality_listing(
                "Digital Intern",
                "Rural Pathshala",
                "Stipend: ₹0/mo. Help with awareness campaigns.",
            )
        )

        # Paid technical role at a non-allowlisted research foundation is allowed.
        self.assertFalse(
            is_low_quality_listing(
                "ML Research Intern",
                "Climate Science Foundation",
                "Develop PyTorch deep learning models in Python for satellite imagery.",
                pay_status="paid",
            )
        )

        # Legitimate tech and research foundations must never be rejected as NGO spam.
        legit_foundations = [
            "Linux Foundation",
            "Mozilla Foundation",
            "Wikimedia Foundation",
            "Apache Software Foundation",
            "Python Software Foundation",
            "Open Source Security Foundation",
            "Electronic Frontier Foundation",
            "Signal Foundation",
            "Allen Institute",
        ]
        for company in legit_foundations:
            with self.subTest(company=company):
                self.assertFalse(
                    is_low_quality_listing(
                        "Software Engineering Intern",
                        company,
                        "Unpaid open-source fellowship working on security and distributed systems.",
                        pay_status="unpaid",
                    )
                )

    def test_rejects_low_signal_titles_descriptions_campus_and_fees(self):
        rejected_cases = [
            ("AI Trainer - Coding", "SomeCorp", ""),
            ("LLM Trainer (Python)", "SomeCorp", ""),
            ("GenAI Model Trainer", "SomeCorp", ""),
            ("Search Quality Rater", "SomeCorp", ""),
            ("AI Data Rater", "SomeCorp", ""),
            ("Data Annotator - Computer Vision", "SomeCorp", ""),
            ("Image Labeller Intern", "SomeCorp", ""),
            ("AI Prompt Writer", "SomeCorp", ""),
            ("AI Content Writer Intern", "SomeCorp", ""),
            ("AI Video Generation Intern", "SomeCorp", ""),
            ("AI Video Artist", "SomeCorp", ""),
            ("AI Video Maker", "SomeCorp", ""),
            ("Generative AI Video Creator", "SomeCorp", ""),
            ("Creative Content & AI Intern", "SomeCorp", ""),
            ("Growth Hacking Intern", "SomeCorp", ""),
            ("Course Developer - Python & AI", "SomeCorp", ""),
            ("Curriculum Developer Intern", "SomeCorp", ""),
            ("National AI Hackathon 2026", "SomeCorp", ""),
            ("Global Innovation Challenge", "SomeCorp", ""),
            ("ESG Reporting Intern", "SomeCorp", ""),
            ("Greenwashing Audit Intern", "SomeCorp", ""),
            ("Compliance Documentation Intern", "SomeCorp", ""),
            ("AI Intern", "SomeCorp", "This internship involves compliance documentation only."),
            ("Product Management Intern", "SomeCorp", ""),
            ("Product Manager Intern", "SomeCorp", ""),
            ("AI PM Intern", "SomeCorp", ""),
            ("Campus Ambassador", "SomeCorp", ""),
            ("Student Ambassador - AI", "SomeCorp", ""),
            ("AI Coding Tasks - Remote", "SomeCorp", ""),
            ("Software Intern", "SomeCorp", "Flexible pay-per-task coding gig."),
            ("Research Participant", "SomeCorp", "Join our paid research study for developers."),
            ("ML Internship", "SomeCorp", "Registration fee of ₹999 required to join."),
            ("Cybersecurity Intern", "SomeCorp", "Fee-based training internship with certification."),
            ("AI Training Intern", "SomeCorp", "Enrollment fee applies upon selection."),
            ("BITS Pilani - Software Engineering Intern", "BigTech", ""),
            ("IIT Delhi - ML Intern", "BigTech", ""),
            ("Software Engineer Intern (IIT Bombay)", "BigTech", ""),
            ("IIT Madras Campus Hiring - AI Intern", "BigTech", ""),
            ("IIT Kanpur - Security Intern", "BigTech", ""),
            ("IIT Kharagpur - Data Science Intern", "BigTech", ""),
            ("IIT Roorkee - SWE Intern", "BigTech", ""),
            ("IIT Guwahati - ML Intern", "BigTech", ""),
            ("IIT BHU - Software Intern", "BigTech", ""),
            ("IIT (BHU) Varanasi - AI Intern", "BigTech", ""),
            ("NIT Surathkal - Backend Intern", "BigTech", ""),
            ("NIT Trichy - Cyber Intern", "BigTech", ""),
            ("NIT Warangal - AI Intern", "BigTech", ""),
            ("High School Intern", "BigTech", ""),
            ("High School Internship - AI", "BigTech", ""),
            ("High School ML Research Intern", "BigTech", ""),
            ("Software Engineering Intern (High School)", "BigTech", ""),
        ]
        for title, company, desc in rejected_cases:
            with self.subTest(title=title, desc=desc):
                self.assertTrue(is_low_quality_listing(title, company, desc))
                self.assertTrue(is_low_quality_post({"title": title, "company": company, "description": desc}))

    def test_allows_legitimate_tech_roles_and_negated_fee_mentions(self):
        allowed_cases = [
            ("Research Engineer Intern", "Anthropic", "Evaluate frontier models on AI coding tasks using Python and PyTorch."),
            ("Machine Learning Engineer", "Labelbox", "Build scalable ML pipelines and data labeling infrastructure in Python."),
            ("Software Engineering Intern", "Snorkel AI", "Develop programmatic data labeling SDKs in Python."),
            ("Security Engineering Intern", "Chainguard", "Harden container supply chain security with Go and Linux."),
            ("AI Engineering Intern", "Perplexity", "Optimize RAG retrieval and LLM inference latency."),
            ("Security Research Intern", "Semgrep", "Build static analysis rules and vulnerability detection engines."),
            ("ML Research Intern", "Cohere", "Train and evaluate multilingual foundation models."),
            ("Systems Engineering Intern", "Together AI", "Optimize CUDA kernels and distributed GPU inference."),
            ("Software Engineering Intern", "Mozilla Foundation", "Work on web privacy and browser security."),
            ("Software Engineering Intern", "Wikimedia Foundation", "Build MediaWiki backend services."),
            ("Kernel Security Intern", "Linux Foundation", "Develop eBPF security tooling."),
            ("GenAI Intern", "Motorola Solutions", "Build generative AI applications using Python and LLMs."),
            ("ML Intern", "Acme Tech", "There is no registration fee for this internship. Stipend ₹30,000/mo."),
            ("Cybersecurity Intern", "Acme Tech", "Training fee: ₹0 (waived). Build SIEM detection pipelines."),
            ("Security Compliance Engineer", "Acme Tech", "Automate cloud security compliance checks in Python and Terraform."),
        ]
        for title, company, desc in allowed_cases:
            with self.subTest(title=title, company=company):
                self.assertFalse(is_low_quality_listing(title, company, desc))
                self.assertFalse(is_low_quality_post({"title": title, "company": company, "description": desc}))

        self.assertFalse(is_low_quality_post(None))
        self.assertFalse(is_low_quality_post("not-a-dict"))


class RecencyAndFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.now_dt = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
        self.now_ts = self.now_dt.timestamp()

    def test_posted_filter_options_contract(self):
        self.assertEqual(POSTED_FILTER_OPTIONS, ("24h", "3d", "7d", "14d", "30d"))

    def test_matches_posted_windows_tiers_and_clock_skew(self):
        pub_12h = {"published_at": "2026-06-15T00:00:00Z"}
        pub_24h_exact = {"published_at": "2026-06-14T12:00:00Z"}
        pub_24h_plus_1s = {"published_at": "2026-06-14T11:59:59Z"}
        pub_3d_exact = {"published_at": "2026-06-12T12:00:00Z"}
        pub_5d = {"published_at": "2026-06-10T12:00:00Z"}
        pub_10d = {"published_at": "2026-06-05T12:00:00Z"}
        pub_20d = {"published_at": "2026-05-26T12:00:00Z"}
        pub_40d = {"published_at": "2026-05-06T12:00:00Z"}
        updated_2d = {"source_updated_at": "2026-06-13T12:00:00Z"}
        first_seen_1d = {"first_seen": "2026-06-14T18:00:00Z"}
        undated = {"title": "No Date"}
        future_30m = {"published_at": "2026-06-15T12:30:00Z"}
        future_1h_exact = {"published_at": "2026-06-15T13:00:00Z"}
        future_2h = {"published_at": "2026-06-15T14:00:00Z"}
        tz_offset_6h = {"published_at": "2026-06-15T01:00:00-05:00"}  # 2026-06-15T06:00:00Z
        naive_utc_6h = {"published_at": "2026-06-15T06:00:00"}

        # Empty / None filter always returns True.
        for job in (pub_40d, undated, future_2h):
            self.assertTrue(matches_posted(job, "", publication, self.now_ts))
            self.assertTrue(matches_posted(job, None, publication, self.now_ts))

        # Unknown filter option returns False.
        self.assertFalse(matches_posted(pub_12h, "90d", publication, self.now_ts))
        self.assertFalse(matches_posted(None, "24h", publication, self.now_ts))

        # 24h window and exact boundary.
        self.assertTrue(matches_posted(pub_12h, "24h", publication, self.now_ts))
        self.assertTrue(matches_posted(pub_24h_exact, "24h", publication, self.now_ts))
        self.assertFalse(matches_posted(pub_24h_plus_1s, "24h", publication, self.now_ts))
        self.assertTrue(matches_posted(tz_offset_6h, "24h", publication, self.now_dt))
        self.assertTrue(matches_posted(naive_utc_6h, "24h", publication, self.now_ts))

        # 3d, 7d, 14d, 30d windows.
        self.assertTrue(matches_posted(pub_3d_exact, "3d", publication, self.now_ts))
        self.assertFalse(matches_posted(pub_5d, "3d", publication, self.now_ts))
        self.assertTrue(matches_posted(pub_5d, "7d", publication, self.now_ts))
        self.assertFalse(matches_posted(pub_10d, "7d", publication, self.now_ts))
        self.assertTrue(matches_posted(pub_10d, "14d", publication, self.now_ts))
        self.assertFalse(matches_posted(pub_20d, "14d", publication, self.now_ts))
        self.assertTrue(matches_posted(pub_20d, "30d", publication, self.now_ts))
        self.assertFalse(matches_posted(pub_40d, "30d", publication, self.now_ts))

        # Any tier with a valid date is included by matches_posted; undated is excluded.
        self.assertTrue(matches_posted(updated_2d, "3d", publication, self.now_ts))
        self.assertTrue(matches_posted(first_seen_1d, "24h", publication, self.now_ts))
        self.assertFalse(matches_posted(undated, "30d", publication, self.now_ts))

        # Future clock skew up to 3600s is allowed; beyond 3600s is rejected.
        self.assertTrue(matches_posted(future_30m, "24h", publication, self.now_ts))
        self.assertTrue(matches_posted(future_1h_exact, "24h", publication, self.now_ts))
        self.assertFalse(matches_posted(future_2h, "30d", publication, self.now_ts))

    def test_is_fresh_listing_requires_real_published_tier_within_max_days(self):
        pub_1d = {"published_at": "2026-06-14T12:00:00Z"}
        pub_3d_exact = {"published_at": "2026-06-12T12:00:00Z"}
        pub_3d_plus_1s = {"published_at": "2026-06-12T11:59:59Z"}
        pub_future_30m = {"published_at": "2026-06-15T12:30:00Z"}
        pub_future_2h = {"published_at": "2026-06-15T14:00:00Z"}
        updated_1h = {"source_updated_at": "2026-06-15T11:00:00Z"}
        first_seen_1h = {"first_seen": "2026-06-15T11:00:00Z"}
        undated = {"title": "Undated"}

        self.assertTrue(is_fresh_listing(pub_1d, publication, self.now_ts))
        self.assertTrue(is_fresh_listing(pub_3d_exact, publication, self.now_ts))
        self.assertFalse(is_fresh_listing(pub_3d_plus_1s, publication, self.now_ts))
        self.assertTrue(is_fresh_listing(pub_3d_plus_1s, publication, self.now_ts, max_days=7))
        self.assertFalse(is_fresh_listing(pub_1d, publication, self.now_ts, max_days=0.5))
        self.assertTrue(is_fresh_listing(pub_future_30m, publication, self.now_dt))
        self.assertFalse(is_fresh_listing(pub_future_2h, publication, self.now_ts))

        # Tier 1 (source_updated_at), Tier 2 (first_seen), and undated must NOT be fresh.
        self.assertFalse(is_fresh_listing(updated_1h, publication, self.now_ts))
        self.assertFalse(is_fresh_listing(first_seen_1h, publication, self.now_ts))
        self.assertFalse(is_fresh_listing(undated, publication, self.now_ts))
        self.assertFalse(is_fresh_listing(None, publication, self.now_ts))

    def test_filters_upwork_subsidiaries_ai_training_tasks_and_contract_instructors(self):
        from internship_finder.classify import is_low_quality_listing

        rejected = [
            ("Senior Salesforce AI Integration Engineer", "Lifted (an Upwork Company)"),
            ("AI Training Python Coding Specialist", "Rise Data Labs"),
            ("AI Red-Teaming Research Task Author, Web Research (USD 60/task)", "RustLabs"),
            ("Cybersecurity Analyst, AI Training (Junior and Senior)", "RustLabs"),
            ("AI Agent Evaluator", "Anyone AI"),
            ("Software Developer - AI Coding Assistant Evaluation", "Example"),
            ("Claude AI Engineer Technical Mentor - Independent Contractor", "Udacity"),
            ("Cybersecurity Contract IT Instructor", "Pluralsight"),
            ("Tech AI Data Delivery Manager", "TransPerfect"),
        ]
        for title, company in rejected:
            with self.subTest(title=title, company=company):
                self.assertTrue(is_low_quality_listing(title, company))


if __name__ == "__main__":
    unittest.main()
