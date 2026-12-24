"""Tests for 05_positioning/07_narrative_topics."""

import json
import sys
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "05_positioning" / "07_narrative_topics"))

from narrative import (  # noqa: E402
    INFLATION,
    INLINE,
    NEGATIVE,
    OTHER,
    POLICY,
    POSITIVE,
    NarrativeSpec,
    credibility,
    event_key,
    load_jsonl,
    narrative_state,
    normalise_headline,
    repeated_headlines,
    surprise,
    topic_of,
)
from records import NARRATIVE_STATE, validate  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
EVENTS = APEX / "01_integrity" / "09_event_news" / "events" / "2026-12-10.jsonl"
AS_OF = "2026-12-19"

OFFICIAL = {
    "event_id": "a1",
    "event_type": "cpi_yoy",
    "currency": "USD",
    "period": "2026-11",
    "actual": "3.4",
    "consensus": "3.3",
    "previous": "3.1",
    "primary_tier": "official",
    "primary_source": "bls",
    "conflicts": [],
    "corroborating_sources": ["reuters"],
    "requires_review": False,
    "published_at": "2026-12-10T13:30:11Z",
}


class TestTopics(unittest.TestCase):
    def test_known_types_map_to_their_theme(self):
        self.assertEqual(topic_of("cpi_yoy"), INFLATION)
        self.assertEqual(topic_of("policy_rate"), POLICY)

    def test_unknown_types_are_not_forced_into_a_theme(self):
        self.assertEqual(topic_of("mystery_release"), OTHER)


class TestSurprise(unittest.TestCase):
    def test_a_higher_actual_is_a_positive_surprise(self):
        result = surprise(OFFICIAL)
        self.assertEqual(result["direction"], POSITIVE)
        self.assertAlmostEqual(result["delta"], 0.1, places=6)

    def test_a_lower_actual_is_a_negative_surprise(self):
        self.assertEqual(surprise(dict(OFFICIAL, actual="3.0"))["direction"], NEGATIVE)

    def test_a_match_is_in_line(self):
        self.assertEqual(surprise(dict(OFFICIAL, actual="3.3"))["direction"], INLINE)

    def test_missing_consensus_is_unavailable(self):
        self.assertFalse(surprise(dict(OFFICIAL, consensus=None))["available"])


class TestCredibility(unittest.TestCase):
    def test_an_official_source_scores_highest(self):
        self.assertEqual(credibility(OFFICIAL)["score"], 1.0)

    def test_a_conflict_costs_the_source_something(self):
        penalty = credibility(dict(OFFICIAL, conflicts=[{"source_id": "aggregator"}]))
        self.assertLess(penalty["score"], 1.0)
        self.assertTrue(penalty["needs_human"])

    def test_an_aggregator_always_needs_a_human(self):
        result = credibility(dict(OFFICIAL, primary_tier="aggregator"))
        self.assertEqual(result["weight"], 0.6)
        self.assertTrue(result["needs_human"])

    def test_an_unregistered_tier_cannot_be_scored(self):
        self.assertFalse(credibility(dict(OFFICIAL, primary_tier="blog"))["available"])


class TestNovelty(unittest.TestCase):
    def test_headline_normalisation_ignores_numbers(self):
        self.assertEqual(
            normalise_headline("US CPI rises 3.2% in November"),
            normalise_headline("US CPI rises 3.4% in November"),
        )

    def test_the_same_story_from_three_sources_is_one_cluster(self):
        candidates = [
            {"source_id": "a", "headline": "US CPI rises 3.2% in November"},
            {"source_id": "b", "headline": "US CPI rises 3.3% in November"},
            {"source_id": "c", "headline": "ECB holds rates"},
        ]
        result = repeated_headlines(candidates)
        self.assertEqual(result["headlines"], 2)
        self.assertEqual(result["repeated_clusters"], 1)

    def test_the_event_key_ignores_the_source(self):
        self.assertEqual(event_key(OFFICIAL), event_key(dict(OFFICIAL, primary_source="reuters")))


class TestState(unittest.TestCase):
    def test_no_events_is_unavailable(self):
        self.assertFalse(narrative_state([], AS_OF)["available"])

    def test_a_repeated_period_is_flagged_as_not_new(self):
        state = narrative_state([OFFICIAL, dict(OFFICIAL, event_id="a2")], AS_OF)
        self.assertEqual(state["duplicates"]["count"], 1)

    def test_narrative_shift_is_withheld_on_a_short_capture(self):
        state = narrative_state([OFFICIAL], AS_OF, spec=NarrativeSpec(min_windows=5))
        self.assertFalse(state["narrative_shift"]["available"])
        self.assertIn("windows", state["narrative_shift"]["reason"])

    def test_topics_aggregate_their_surprises(self):
        state = narrative_state([OFFICIAL], AS_OF)
        inflation = next(row for row in state["topics"] if row["topic"] == INFLATION)
        self.assertEqual(inflation["events"], 1)
        self.assertEqual(inflation["surprises"][0]["direction"], POSITIVE)


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        events = load_jsonl(EVENTS.read_text(encoding="utf-8"))
        candidates = json.loads((FIXTURES / "events_sample.json").read_text(encoding="utf-8"))[
            "candidates"
        ]
        cls.state = narrative_state(events, AS_OF, candidates)

    def test_the_real_capture_is_parsed(self):
        self.assertTrue(self.state["available"])
        self.assertEqual(self.state["event_count"], 2)

    def test_the_conflicting_cpi_event_goes_to_a_human(self):
        self.assertEqual(len(self.state["needs_human"]), 1)

    def test_the_policy_event_is_in_line_and_official(self):
        policy = next(row for row in self.state["topics"] if row["topic"] == POLICY)
        self.assertEqual(policy["surprises"][0]["direction"], INLINE)
        self.assertEqual(policy["credibility_mean"], 1.0)

    def test_headline_dedupe_is_reported_even_when_it_finds_nothing(self):
        self.assertEqual(self.state["headlines"]["headlines"], 5)
        self.assertEqual(self.state["headlines"]["repeated_clusters"], 0)

    def test_no_sentiment_score_is_claimed(self):
        self.assertIn("sentiment", self.state["limits"]["no_sentiment"])

    def test_report_satisfies_the_record_schema(self):
        validate(dict(self.state, schema=NARRATIVE_STATE, schema_version=1))


if __name__ == "__main__":
    unittest.main()
