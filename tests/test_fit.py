import unittest

from internship_finder.fit import assess


class FitTests(unittest.TestCase):
    def test_explicit_skills_experience_and_degree(self):
        result = assess(
            "Built services in Python.\n3 years of Python experience.\n"
            "B.S. in Computer Science",
            "Required qualifications:\n- Proficiency in Python\n"
            "- At least 2 years of experience with Python\n"
            "- Bachelor's degree in computer science\nPreferred: Docker",
        )
        self.assertEqual(len(result["required_matches"]), 3)
        self.assertEqual(result["preferred_gaps"], ["docker"])
        self.assertEqual(result["score"], 0.75)
        self.assertEqual(result["evidence"]["proficiency in python"], [
            "Built services in Python.", "3 years of Python experience.",
        ])

    def test_absence_and_generic_wording(self):
        result = assess(
            "Experienced Python developer. Worked on computer science projects.",
            "Required: Python, SQL\n- 2 years of Python experience\n"
            "- Bachelor's degree in computer science",
        )
        self.assertEqual(result["required_matches"], ["python"])
        self.assertEqual(result["required_gaps"], ["sql"])
        self.assertEqual(len(result["uncertainty"]), 2)
        self.assertEqual(result["score"], 0.5)

    def test_negation_and_unfinished_credentials_are_uncertain(self):
        result = assess(
            "No Python experience.\nLearning Docker.\n"
            "Pursuing a B.S. in Computer Science.\n"
            "I do not have 3 years of SQL experience.",
            "Required: Python, 2 years of SQL experience\n"
            "- Bachelor's degree in computer science\nPreferred: Docker",
        )
        self.assertEqual(result["required_matches"], [])
        self.assertEqual(result["preferred_matches"], [])
        self.assertEqual(result["score"], None)
        self.assertEqual(len(result["unknowns"]), 4)
        self.assertEqual(result["evidence"], {})

    def test_ambiguous_role_language_and_unscoped_duration(self):
        result = assess(
            "Python.\n3 years of work experience.\nUsed Docker.",
            "Requirements:\n- Python or Ruby\n- 2 years of Python experience\n"
            "Responsibilities:\n- Docker",
        )
        self.assertEqual(result["unknowns"], [
            "python or ruby", "2 years of python experience",
        ])
        self.assertIsNone(result["score"])

    def test_aliases_and_inline_priority(self):
        result = assess(
            "Built a PostgreSQL database and deployed to Amazon Web Services.",
            "SQL required.\nAWS preferred.",
        )
        self.assertEqual(result["required_matches"], ["sql"])
        self.assertEqual(result["preferred_matches"], ["aws"])
        self.assertEqual(result["score"], 1)

    def test_lower_explicit_duration_is_a_gap_with_evidence(self):
        result = assess("1 year of Python experience.", "Required: 2+ years of Python experience")
        self.assertEqual(result["required_gaps"], ["2+ years of python experience"])
        self.assertEqual(result["evidence"]["2+ years of python experience"], [
            "1 year of Python experience.",
        ])
        self.assertEqual(result["score"], 0)

    def test_lower_bound_does_not_establish_a_gap(self):
        result = assess("1+ years of Python experience.", "Required: 2 years of Python experience")
        self.assertEqual(result["required_gaps"], [])
        self.assertEqual(result["unknowns"], ["2 years of python experience"])

    def test_aliases_do_not_double_count_or_match_inside_other_skills(self):
        result = assess(
            "TypeScript, JS and C++",
            "Required: JavaScript, Java, C\nPreferred: JS",
        )
        self.assertEqual(result["required_matches"], ["javascript"])
        self.assertEqual(result["required_gaps"], ["java", "c"])
        self.assertEqual(result["preferred_matches"], [])
        self.assertAlmostEqual(result["score"], 1 / 3)
