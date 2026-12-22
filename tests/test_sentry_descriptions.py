import unittest

from app.sentry_descriptions import DESCRIPTIONS
from app.sentrybox import SAFE_CODES


class SentryDescriptionTests(unittest.TestCase):
    def test_every_safe_code_has_a_description(self):
        self.assertSetEqual(set(DESCRIPTIONS), set(SAFE_CODES))
        for code, (title, explanation) in DESCRIPTIONS.items():
            with self.subTest(code=code):
                self.assertTrue(title.strip())
                self.assertTrue(explanation.strip())
