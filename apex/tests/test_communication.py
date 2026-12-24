"""Layer 03 — communication tests: the diff, the comparability guard, the conflict.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

Two guards are asserted here because both would otherwise produce confident
nonsense: a diff between documents of different structure is marked incomparable,
and a statement that contradicts the rate series is reported as a conflict rather
than silently resolved in favour of either side.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "_shared"))

import apexpath

apexpath.bootstrap(ROOT)

from comms import (  # noqa: E402
    CONFLICT,
    CONSISTENT,
    CUT,
    CommsSpec,
    HOLD,
    RAISE,
    UNREADABLE,
    UNKNOWN,
    clean,
    cross_check,
    decision,
    diff,
    run,
    sentences,
    themes,
    tone,
)
from records import COMMS_STATE, validate  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
AS_OF = "2026-12-19"

PREVIOUS = (FIXTURES / "ecb_statement_2026_10_29.txt").read_text(encoding="utf-8")
CURRENT = (FIXTURES / "ecb_statement_2026_12_17.txt").read_text(encoding="utf-8")


class TestText(unittest.TestCase):
    def test_markdown_and_links_are_stripped(self):
        text = clean("[a link](http://x) **bold** ## heading")
        self.assertNotIn("http", text)
        self.assertNotIn("*", text)

    def test_very_short_fragments_are_dropped(self):
        self.assertEqual(sentences("Too short. Also short."), [])
        self.assertEqual(len(sentences("This sentence is long enough to carry a claim about policy.")), 1)


class TestDecision(unittest.TestCase):
    def test_a_raise_with_basis_points(self):
        text = "The Governing Council today decided to raise the three key interest rates by 25 basis points."
        result = decision(text)
        self.assertEqual(result["action"], RAISE)
        self.assertEqual(result["basis_points"], 25)
        self.assertIn("decided", result["quote"])

    def test_a_cut(self):
        text = "The Governing Council today decided to cut interest rates by 50 basis points."
        self.assertEqual(decision(text)["action"], CUT)

    def test_a_hold(self):
        text = "The Governing Council today decided to keep the key interest rates unchanged."
        self.assertEqual(decision(text)["action"], HOLD)

    def test_no_decision_is_unknown_without_a_quote(self):
        result = decision("Inflation is expected to remain around target over the horizon.")
        self.assertEqual(result["action"], UNKNOWN)
        self.assertIsNone(result["quote"])


class TestThemes(unittest.TestCase):
    def test_a_theme_carries_the_sentence_that_justifies_it(self):
        found = themes("Inflation is expected to remain above the target for some time because of energy markets.")
        self.assertIn("inflation", found)
        self.assertIn("energy", found)
        self.assertTrue(found["inflation"]["quotes"][0].startswith("Inflation"))

    def test_quote_count_is_capped(self):
        text = " ".join(["Inflation remains a concern for the council today here."] * 6)
        found = themes(text, CommsSpec(max_quotes_per_theme=2))
        self.assertLessEqual(len(found["inflation"]["quotes"]), 2)


class TestDiff(unittest.TestCase):
    def test_an_identical_statement_has_no_changes(self):
        result = diff(CURRENT, CURRENT)
        self.assertEqual(result["added"], [])
        self.assertEqual(result["removed"], [])
        self.assertEqual(result["change_score"], 0.0)

    def test_one_new_sentence_shows_up_as_added(self):
        base = "The council decided to keep rates unchanged at this meeting today for now."
        extended = base + " Energy prices have risen sharply since the spring of this year."
        result = diff(base, extended)
        self.assertTrue(any("Energy prices" in sentence for sentence in result["added"]))

    def test_a_reworded_sentence_is_neither_added_nor_removed(self):
        base = "Inflation is expected to remain above the target for a considerable period of time."
        changed = "Inflation is expected to stay above the target for a considerable period of time."
        result = diff(base, changed)
        self.assertEqual(result["added"], [])
        self.assertEqual(result["removed"], [])
        self.assertEqual(len(result["reworded"]), 1)


class TestTone(unittest.TestCase):
    def test_tone_is_a_word_count_never_a_label(self):
        result = tone("We decided to raise rates and remain vigilant about persistent inflation.")
        self.assertFalse(result["is_a_label"])
        self.assertIn("not a stance", result["caveat"])


class TestCrossCheck(unittest.TestCase):
    def test_a_raise_with_rates_up_is_consistent(self):
        self.assertEqual(cross_check(RAISE, 25.0)["status"], CONSISTENT)

    def test_a_raise_with_flat_rates_is_a_conflict(self):
        result = cross_check(RAISE, 0.0)
        self.assertEqual(result["status"], CONFLICT)
        self.assertIn("one of the two is wrong", result["reason"])

    def test_a_hold_with_moving_rates_is_a_conflict(self):
        self.assertEqual(cross_check(HOLD, 25.0)["status"], CONFLICT)

    def test_a_missing_side_is_unreadable(self):
        self.assertEqual(cross_check(UNKNOWN, 0.0)["status"], UNREADABLE)


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = run(PREVIOUS, CURRENT, AS_OF, rate_change=0.0)

    def test_the_december_decision_is_read_from_the_text(self):
        self.assertEqual(self.report["decision"]["action"], RAISE)
        self.assertEqual(self.report["decision"]["basis_points"], 25)

    def test_the_documents_are_marked_incomparable(self):
        self.assertFalse(self.report["documents"]["comparable"])
        self.assertIn("differ in structure", self.report["documents"]["comparability_reason"])

    def test_the_statement_and_the_rate_series_are_in_conflict(self):
        self.assertEqual(self.report["cross_check"]["status"], CONFLICT)

    def test_every_theme_has_a_quote(self):
        for theme, bucket in self.report["themes"].items():
            self.assertTrue(bucket["quotes"], f"{theme} has no supporting sentence")

    def test_the_report_declares_its_truncation(self):
        self.assertEqual(self.report["documents"]["truncated_at_bytes"], 10000)
        self.assertIn("truncated", self.report["documents"]["note"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.report, schema=COMMS_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
