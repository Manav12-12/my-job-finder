"""Unit tests for experience classification, pay extraction, and catalog sorting."""

import json
import unittest

from internship_finder.classify import (
    EXPERIENCE_FILTER_OPTIONS,
    PAY_FILTER_OPTIONS,
    SORT_OPTIONS,
    apply_cursor,
    experience_level,
    matches_experience,
    matches_pay,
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
            ("entry-level", "non-entry", "mid-level", "senior", "unspecified"),
        )
        entry = {"title": "Junior Engineer"}
        mid = {"title": "Mid-Level Engineer"}
        senior = {"title": "Senior Engineer"}
        unknown = {"title": "Software Engineer"}

        for job in (entry, mid, senior, unknown):
            self.assertTrue(matches_experience(job, ""))
            self.assertTrue(matches_experience(job, None))

        self.assertTrue(matches_experience(entry, "entry-level"))
        self.assertFalse(matches_experience(entry, "non-entry"))

        for job, level in ((mid, "mid-level"), (senior, "senior"), (unknown, "unspecified")):
            self.assertTrue(matches_experience(job, level))
            self.assertTrue(matches_experience(job, "non-entry"))
            self.assertFalse(matches_experience(job, "entry-level"))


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
        ]

    def test_sort_options_contract(self):
        self.assertEqual(
            SORT_OPTIONS,
            {
                "newest": "Newest first",
                "oldest": "Oldest first",
                "source": "Source (A-Z)",
                "source-desc": "Source (Z-A)",
                "pay-desc": "Pay (highest first)",
                "experience": "Experience (entry level first)",
                "experience-desc": "Experience (senior first)",
            },
        )

    def test_newest_preserves_exact_legacy_cursor_behavior(self):
        entries = sort_entries(self.jobs, "newest", publication)
        urls = [job["url"] for _, job in entries]
        # 2025-05-03T12:00Z ties break by url descending (6 before 2),
        # then 2025-05-02T21:00Z (3), 2025-05-02T12:00Z (5), 2025-05-01T12:00Z (1), undated (4).
        self.assertEqual(
            urls,
            [
                "https://example.org/jobs/6",
                "https://example.org/jobs/2",
                "https://example.org/jobs/3",
                "https://example.org/jobs/5",
                "https://example.org/jobs/1",
                "https://example.org/jobs/4",
            ],
        )
        # Keys are exact 2-string tuples (stamp, url).
        for key, job in entries:
            self.assertIsInstance(key, tuple)
            self.assertEqual(len(key), 2)
            self.assertTrue(all(isinstance(part, str) for part in key))
            self.assertEqual(key[1], job["url"])

        page1, cursor_fn = apply_cursor(entries, "newest", "")
        legacy_cursor = json.dumps(page1[2][0], separators=(",", ":"))
        self.assertEqual(cursor_fn(page1[2]), legacy_cursor)
        self.assertEqual(cursor_fn(page1[2][0]), legacy_cursor)

        page2, _ = apply_cursor(entries, "newest", legacy_cursor)
        self.assertEqual([job["url"] for _, job in page2], urls[3:])

    def test_all_sort_modes_order_deterministically(self):
        oldest = [job["url"] for _, job in sort_entries(self.jobs, "oldest", publication)]
        self.assertEqual(
            oldest,
            [
                "https://example.org/jobs/1",
                "https://example.org/jobs/5",
                "https://example.org/jobs/3",
                "https://example.org/jobs/2",
                "https://example.org/jobs/6",
                "https://example.org/jobs/4",  # undated last
            ],
        )

        by_source = [job["url"] for _, job in sort_entries(self.jobs, "source", publication)]
        self.assertEqual(
            by_source,
            [
                "https://example.org/jobs/2",  # ashby:alpha
                "https://example.org/jobs/6",  # ashby:alpha
                "https://example.org/jobs/3",  # greenhouse:gamma
                "https://example.org/jobs/1",  # lever:beta
                "https://example.org/jobs/4",  # lever:beta
                "https://example.org/jobs/5",  # missing source last
            ],
        )

        by_source_desc = [job["url"] for _, job in sort_entries(self.jobs, "source-desc", publication)]
        self.assertEqual(
            by_source_desc,
            [
                "https://example.org/jobs/4",  # lever:beta
                "https://example.org/jobs/1",  # lever:beta
                "https://example.org/jobs/3",  # greenhouse:gamma
                "https://example.org/jobs/6",  # ashby:alpha
                "https://example.org/jobs/2",  # ashby:alpha
                "https://example.org/jobs/5",  # missing source last
            ],
        )

        by_pay = [job["url"] for _, job in sort_entries(self.jobs, "pay-desc", publication)]
        self.assertEqual(
            by_pay,
            [
                "https://example.org/jobs/2",  # $180k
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
                "https://example.org/jobs/1",  # entry-level
                "https://example.org/jobs/4",  # entry-level (internship in description)
                "https://example.org/jobs/3",  # mid-level
                "https://example.org/jobs/2",  # senior
                "https://example.org/jobs/5",  # unspecified
                "https://example.org/jobs/6",  # unspecified
            ],
        )

        by_exp_desc = [job["url"] for _, job in sort_entries(self.jobs, "experience-desc", publication)]
        self.assertEqual(
            by_exp_desc,
            [
                "https://example.org/jobs/2",  # senior
                "https://example.org/jobs/3",  # mid-level
                "https://example.org/jobs/1",  # entry-level
                "https://example.org/jobs/4",  # entry-level
                "https://example.org/jobs/5",  # unspecified
                "https://example.org/jobs/6",  # unspecified
            ],
        )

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
            "newest": ["not-json", "{}", '["only-one"]', '[1, "url"]', '["a", "b", "c"]', '["a", null]'],
            "oldest": ['["a", "b"]', '[2, "a", "b"]', '[true, "a", "b"]', '[0, 123, "b"]'],
            "source": ['["a", "b"]', '[-1, "a", "b"]', '[false, "a", "b"]'],
            "source-desc": ['["only-one"]', '[0, "a", "b"]', '[1, "url"]'],
            "pay-desc": ['[0, 100, "url"]', '[4, 0, "url"]', '[1, -50, "url"]', '[true, 0, "url"]', '[0, -10.5, "url"]'],
            "experience": ['[4, "url"]', '[-1, "url"]', '[true, "url"]', '["0", "url"]', '[0, "url", "extra"]'],
            "experience-desc": ['[4, "url"]', '[false, "url"]', '[0]'],
        }
        for mode, cursors in malformed_by_mode.items():
            mode_entries = sort_entries(self.jobs, mode, publication)
            for bad in cursors:
                with self.subTest(mode=mode, cursor=bad):
                    with self.assertRaises(ValueError):
                        apply_cursor(mode_entries, mode, bad)
            with self.assertRaises(ValueError):
                apply_cursor(mode_entries, mode, ["not", "a", "string"])


if __name__ == "__main__":
    unittest.main()
