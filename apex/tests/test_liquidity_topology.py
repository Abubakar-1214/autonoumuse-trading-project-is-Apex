"""Layer 02 — liquidity topology tests, including the single-venue honesty check.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The map's job is to keep us from mistaking one counterparty for a market. So the
tests assert that a reference fixing never counts as tradable liquidity, that a
broker whose own book is the trade is flagged as a single dealer, and that an edge
only becomes `observed` when data has actually landed.
"""

import json
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "_shared"))

import apexpath

apexpath.bootstrap(ROOT)

from records import TOPOLOGY_MAP, validate  # noqa: E402
from topology import (  # noqa: E402
    MULTI_VENUE,
    NO_TRADABLE_VENUE,
    SINGLE_DEALER_ONLY,
    build,
    coverage,
    freshness,
    hidden_liquidity,
    load_sources,
    load_venues,
    observed_sources,
    parse_front_matter,
)

TOPOLOGY = ROOT / "02_microstructure" / "03_liquidity_topology"
OBJECTS = ROOT / "00_acquisition" / "04_raw_landing" / "objects"
SOURCES = ROOT / "00_acquisition" / "01_source_registry" / "sources"


def venue(venue_id, tradable=True, role="principal_counterparty", instruments=("XAUUSD",), internalisation="unknown"):
    return {
        "venue_id": venue_id,
        "venue_type": "retail_broker",
        "dealer_role": role,
        "tradable": tradable,
        "instruments": list(instruments),
        "internalisation": internalisation,
        "last_verified": "2026-12-18",
    }


class TestFrontMatter(unittest.TestCase):
    def test_real_source_file_parses(self):
        meta = parse_front_matter((SOURCES / "ecb.md").read_text(encoding="utf-8"))
        self.assertEqual(meta["source_id"], "ecb")
        self.assertEqual(meta["instruments"], ["EUR", "EURUSD"])
        self.assertEqual(meta["licence"], "cc_by")

    def test_a_file_without_front_matter_returns_nothing(self):
        self.assertEqual(parse_front_matter("# title\n\nbody"), {})


class TestCoverage(unittest.TestCase):
    def test_one_principal_venue_is_a_single_dealer(self):
        table = coverage({"a": venue("a")}, ["XAUUSD"], {})
        self.assertEqual(table["XAUUSD"]["verdict"], SINGLE_DEALER_ONLY)

    def test_a_reference_fixing_never_counts_as_tradable(self):
        venues = {
            "a": venue("a"),
            "r": venue("r", tradable=False, role="none"),
        }
        table = coverage(venues, ["XAUUSD"], {})
        self.assertEqual(table["XAUUSD"]["tradable_venues"], 1)
        self.assertEqual(table["XAUUSD"]["reference_only"], ["r"])
        self.assertEqual(table["XAUUSD"]["verdict"], SINGLE_DEALER_ONLY)

    def test_two_independent_tradable_venues_are_multi_venue(self):
        venues = {
            "a": venue("a"),
            "b": venue("b", role="none"),
        }
        self.assertEqual(coverage(venues, ["XAUUSD"], {})["XAUUSD"]["verdict"], MULTI_VENUE)

    def test_no_tradable_venue_is_said_out_loud(self):
        table = coverage({"r": venue("r", tradable=False, role="none")}, ["XAUUSD"], {})
        self.assertEqual(table["XAUUSD"]["verdict"], NO_TRADABLE_VENUE)

    def test_edge_is_assumed_until_data_lands(self):
        venues = {"a": venue("a")}
        self.assertEqual(coverage(venues, ["XAUUSD"], {})["XAUUSD"]["edges"][0]["evidence"], "assumed")
        self.assertEqual(
            coverage(venues, ["XAUUSD"], {"a": "2026-12-18"})["XAUUSD"]["edges"][0]["evidence"],
            "observed",
        )

    def test_landing_is_matched_through_the_source_id(self):
        venues = {"ex": dict(venue("ex"), source_id="mt5")}
        edges = coverage(venues, ["XAUUSD"], {"mt5": "2026-12-18"})["XAUUSD"]["edges"]
        self.assertEqual(edges[0]["evidence"], "observed")
        self.assertEqual(edges[0]["observed_through"], "2026-12-18")


class TestMapQuality(unittest.TestCase):
    def test_staleness_is_measured_not_assumed(self):
        rows = freshness({"a": venue("a")}, "2027-02-01", max_age_days=30)
        self.assertTrue(rows[0]["stale"])
        self.assertGreater(rows[0]["age_days"], 30)

    def test_unknown_internalisation_is_counted_not_ignored(self):
        result = hidden_liquidity({"a": venue("a"), "b": venue("b", internalisation="not_applicable")})
        self.assertEqual(result["venues_with_unknown_internalisation"], ["a"])
        self.assertTrue(result["coverage_is_a_floor"])

    def test_observed_sources_reports_the_landing_date(self):
        seen = observed_sources(OBJECTS)
        self.assertIn("mt5", seen)
        self.assertRegex(seen["mt5"], r"^\d{4}-\d{2}-\d{2}$")


class TestRealMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.venues = load_venues(TOPOLOGY / "venues")
        cls.report = build(
            load_sources(SOURCES),
            cls.venues,
            ["XAUUSD", "EURUSD"],
            observed_sources(OBJECTS),
            "2026-12-18",
        )

    def test_gold_has_exactly_one_tradable_venue(self):
        row = self.report["instruments"]["XAUUSD"]
        self.assertEqual(row["verdict"], SINGLE_DEALER_ONLY)
        self.assertEqual(row["tradable_venues"], 1)
        self.assertEqual(row["independent_tradable"], 0)

    def test_the_broker_is_named_as_the_counterparty(self):
        edge = self.report["instruments"]["XAUUSD"]["edges"][0]
        self.assertEqual(edge["venue_id"], "exness")
        self.assertEqual(edge["dealer_role"], "principal_counterparty")
        self.assertEqual(edge["internalisation"], "unknown")

    def test_eurusd_has_a_reference_price_but_no_second_venue(self):
        row = self.report["instruments"]["EURUSD"]
        self.assertEqual(row["reference_only"], ["ecb"])
        self.assertEqual(row["verdict"], SINGLE_DEALER_ONLY)

    def test_coverage_is_reported_as_zero_and_not_dressed_up(self):
        self.assertEqual(self.report["coverage_pct"], 0.0)
        self.assertEqual(self.report["multi_venue_instruments"], [])

    def test_map_satisfies_the_record_schema(self):
        validate(dict(self.report, schema=TOPOLOGY_MAP, schema_version=1))

    def test_the_map_says_what_it_cannot_see(self):
        self.assertIn("a view of interbank liquidity", self.report["what_this_is_not"])


if __name__ == "__main__":
    unittest.main()
