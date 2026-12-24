"""Layer 01 — event and news acquisition tests.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The two behaviours worth defending here: an official source outranks an
aggregator even when the aggregator is faster, and a source that claims the
number before the release window is not allowed to corroborate anything.
"""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "01_integrity" / "09_event_news"))

import apexpath

apexpath.bootstrap(ROOT)

from events import (
    TIER_AGGREGATOR,
    TIER_OFFICIAL,
    Candidate,
    Ranking,
    accuracy_by_source,
    deduplicate,
    duplicate_report,
    event_id_for,
    is_early,
    publication_lag,
)

RANKING = Ranking.load(
    {
        "tiers": {"official": 1, "major_newswire": 2, "aggregator": 3, "social": 4},
        "sources": {
            "bls": "official",
            "ecb": "official",
            "reuters": "major_newswire",
            "tradingeconomics": "aggregator",
            "twitter": "social",
        },
    }
)

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "events_sample.json").read_text(encoding="utf-8")
)
CANDIDATES = [Candidate(**row) for row in FIXTURE["candidates"]]


def candidate(**overrides):
    base = dict(
        source_id="reuters",
        event_type="cpi_yoy",
        currency="USD",
        period="2026-11",
        scheduled_at="2026-12-10T13:30:00Z",
        published_at="2026-12-10T13:30:05Z",
        actual="3.4",
        consensus="3.3",
        previous="3.1",
    )
    base.update(overrides)
    return Candidate(**base)


class TestRanking(unittest.TestCase):
    def test_official_ranks_first(self):
        self.assertEqual(RANKING.rank_of("bls"), 1)

    def test_aggregator_ranks_after_newswire(self):
        self.assertGreater(RANKING.rank_of("tradingeconomics"), RANKING.rank_of("reuters"))

    def test_unknown_source_ranks_last(self):
        self.assertEqual(RANKING.rank_of("someblog"), 4)

    def test_confidence_follows_the_tier(self):
        self.assertGreater(RANKING.confidence_of("bls"), RANKING.confidence_of("twitter"))


class TestDeduplication(unittest.TestCase):
    def setUp(self):
        self.events = deduplicate(CANDIDATES, RANKING)
        self.by_type = {e.event_type: e for e in self.events}

    def test_four_reports_of_one_release_become_one_event(self):
        self.assertEqual(len(self.events), 2)
        self.assertEqual(len([e for e in self.events if e.event_type == "cpi_yoy"]), 1)

    def test_official_wins_even_though_the_aggregator_was_faster(self):
        cpi = self.by_type["cpi_yoy"]
        self.assertEqual(cpi.primary_source, "bls")
        self.assertEqual(cpi.primary_tier, TIER_OFFICIAL)
        self.assertEqual(cpi.actual, "3.4")

    def test_the_aggregator_number_is_not_lost(self):
        cpi = self.by_type["cpi_yoy"]
        self.assertEqual(len(cpi.conflicts), 1)
        self.assertEqual(cpi.conflicts[0]["source_id"], "tradingeconomics")
        self.assertEqual(cpi.conflicts[0]["actual"], "3.2")

    def test_unrelated_release_stays_separate(self):
        self.assertEqual(self.by_type["policy_rate"].currency, "EUR")
        self.assertEqual(self.by_type["policy_rate"].primary_source, "ecb")

    def test_an_official_primary_does_not_need_review(self):
        self.assertFalse(self.by_type["cpi_yoy"].requires_review)

    def test_collapsed_count_is_auditable(self):
        report = duplicate_report(CANDIDATES, self.events)
        self.assertEqual(report["candidates"], 5)
        self.assertEqual(report["events"], 2)
        self.assertEqual(report["collapsed"], 3)


class TestEarlyPublication(unittest.TestCase):
    def test_candidate_before_the_release_window_is_early(self):
        self.assertTrue(is_early(candidate(published_at="2026-12-10T13:29:40Z")))

    def test_a_few_seconds_early_is_tolerated(self):
        self.assertFalse(is_early(candidate(published_at="2026-12-10T13:29:55Z")))

    def test_candidate_after_the_release_is_not_early(self):
        self.assertFalse(is_early(candidate(published_at="2026-12-10T13:31:00Z")))

    def test_early_source_is_excluded_from_corroboration(self):
        events = deduplicate(CANDIDATES, RANKING)
        cpi = next(e for e in events if e.event_type == "cpi_yoy")
        self.assertNotIn("twitter", cpi.corroborating_sources)
        self.assertEqual([s["source_id"] for s in cpi.early_sources], ["twitter"])

    def test_early_primary_forces_review(self):
        events = deduplicate(
            [
                candidate(source_id="twitter", published_at="2026-12-10T13:29:00Z"),
            ],
            RANKING,
        )
        self.assertTrue(events[0].requires_review)


class TestReviewEscalation(unittest.TestCase):
    def test_conflict_without_an_official_source_needs_review(self):
        events = deduplicate(
            [
                candidate(source_id="tradingeconomics", actual="3.2"),
                candidate(source_id="reuters", actual="3.4"),
            ],
            RANKING,
        )
        self.assertEqual(events[0].primary_source, "reuters")
        self.assertTrue(events[0].requires_review)

    def test_agreement_without_conflict_does_not_need_review(self):
        events = deduplicate(
            [
                candidate(source_id="tradingeconomics"),
                candidate(source_id="reuters"),
            ],
            RANKING,
        )
        self.assertFalse(events[0].requires_review)
        self.assertEqual(events[0].conflicts, [])


class TestAccuracy(unittest.TestCase):
    def test_conflicting_source_shows_a_conflict_rate(self):
        events = deduplicate(CANDIDATES, RANKING)
        stats = accuracy_by_source(CANDIDATES, events)
        self.assertEqual(stats["tradingeconomics"]["conflict_rate"], 1.0)
        self.assertEqual(stats["bls"]["conflict_rate"], 0.0)

    def test_primary_is_counted_as_matching(self):
        events = deduplicate(CANDIDATES, RANKING)
        stats = accuracy_by_source(CANDIDATES, events)
        self.assertEqual(stats["bls"]["matched_primary"], 1)


class TestIdentity(unittest.TestCase):
    def test_event_id_is_deterministic(self):
        key = ("cpi_yoy", "USD", "2026-11")
        self.assertEqual(event_id_for(key), event_id_for(key))
        self.assertNotEqual(event_id_for(key), event_id_for(("cpi_yoy", "USD", "2026-10")))

    def test_sources_sharing_a_key_share_an_event(self):
        same = deduplicate(
            [candidate(source_id="bls"), candidate(source_id="reuters")], RANKING
        )
        self.assertEqual(len(same), 1)

    def test_different_periods_do_not_collapse(self):
        different = deduplicate(
            [
                candidate(source_id="bls", period="2026-11"),
                candidate(source_id="bls", period="2026-10"),
            ],
            RANKING,
        )
        self.assertEqual(len(different), 2)

    def test_publication_lag_is_measured_not_assumed(self):
        entry = candidate(published_at="2026-12-10T13:30:11Z")
        self.assertEqual(publication_lag(entry, None), 11.0)


if __name__ == "__main__":
    unittest.main()
