"""Tests for 07_strategy/03_signal_fusion.

Sab se ahem baatein:

    * sirf `validated` signals fusion mein aate hain; rejected/thin/unavailable sirf gine jate hain
    * correlated signals ek cluster (ek vote) hain; |r| >= threshold par merge, anti-correlated bhi
    * weights evidence se aate hain, capped, sum = 1; akela cluster poora weight 1.0
    * opposing share + conflict flag record mein; conflict composite ko flat karta hai
    * horizons alag rehte hain; koi merged score nahi
    * aaj ke real captures par 0 validated -> available: false, no_validated_signals
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
for rel in (
    "_shared",
    "07_strategy/03_signal_fusion",
    "07_strategy/02_research_protocol",
    "06_forecasting/04_trend_momentum",
    "06_forecasting/02_market_regime",
):
    sys.path.insert(0, str(APEX / rel))

from records import FUSION_VIEW, validate  # noqa: E402
from signal_fusion import (  # noqa: E402
    FusionSpec,
    _cap_weights,
    cluster_signals,
    fusion_state,
    fuse_horizon,
    fuse_instrument,
    load_bars,
    load_validations,
    signal_series,
)

AS_OF = "2026-12-20"
HORIZONS = ("1w", "1m", "3m")


def make_entry(
    hid,
    instrument="EURUSD",
    horizon="1w",
    rule="momentum_persistence",
    direction="two_sided",
    verdict="validated",
    sharpe=1.0,
    n=120,
    effective_n=24.0,
    mean_net=0.05,
    hit=0.55,
    date=AS_OF,
):
    record = {
        "hypothesis_id": hid,
        "instrument": instrument,
        "horizon": horizon,
        "verdict": verdict,
        "hypothesis": {"rule": rule, "direction": direction},
        "metrics": {
            "n": n,
            "effective_n": effective_n,
            "mean_net_pct": mean_net,
            "hit_rate_net": hit,
            "net_sharpe_annualised": sharpe,
        },
    }
    return {"path": Path("validation") / hid / f"{date}.json", "date": date, "record": record}


def pseudo_series(seed, length=252, last=1):
    """Deterministic pseudo-random ±1 series (no random module needed)."""
    state = (seed & 0x7FFFFFFF) or 1
    out = []
    for _ in range(length):
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        out.append(1 if (state >> 7) % 2 == 0 else -1)
    if last is not None:
        out[-1] = last
    return out


def fuse(entries, series=None, spec=None, instrument="EURUSD", rows=None):
    return fuse_instrument(
        instrument, entries, rows or [], AS_OF, spec=spec or FusionSpec(), series_override=series or {}
    )


def horizon_of(state, name="1w"):
    return state["horizons"][name]


class TestValidatedOnly(unittest.TestCase):
    def test_only_validated_signals_enter_fusion(self):
        entries = [
            make_entry("a_valid", sharpe=1.2),
            make_entry("b_rejected", verdict="rejected", sharpe=5.0),
            make_entry("c_thin", verdict="thin", sharpe=5.0),
            make_entry("d_unavailable", verdict="unavailable", sharpe=5.0),
        ]
        state = fuse(entries, series={"a_valid": pseudo_series(1)})
        h = horizon_of(state)
        self.assertEqual(h["validated_n"], 1)
        self.assertEqual([s["hypothesis_id"] for s in h["contributing_signals"]], ["a_valid"])
        self.assertEqual(state["validation_counts"]["validated"], 1)
        self.assertEqual(state["validation_counts"]["rejected"], 1)
        self.assertEqual(state["validation_counts"]["thin"], 1)
        self.assertEqual(state["validation_counts"]["unavailable"], 1)
        self.assertEqual(len(state["signals"]), 1)

    def test_validation_counts_record_every_verdict(self):
        entries = [make_entry(f"v{i}", verdict=v) for i, v in enumerate(("validated", "rejected", "thin", "unavailable"))]
        state = fuse(entries, series={"v0": pseudo_series(1)})
        counts = state["validation_counts"]
        self.assertEqual(counts["records"], 4)
        self.assertEqual(
            counts["validated"] + counts["rejected"] + counts["thin"] + counts["unavailable"], 4
        )

    def test_single_sided_filter_blocks_opposite_signal(self):
        entries = [make_entry("long_only", direction="up")]
        state = fuse(entries, series={"long_only": pseudo_series(1, last=-1)})
        h = horizon_of(state)
        self.assertEqual(h["validated_n"], 1)
        self.assertEqual(h["active_n"], 0)
        self.assertEqual(h["status"], "no_active_signal")
        signal = state["signals"][0]
        self.assertEqual(signal["reason"], "filtered_by_direction")
        self.assertEqual(signal["status"], "inactive")

    def test_single_sided_filter_allows_matching_signal(self):
        entries = [make_entry("short_only", direction="down")]
        state = fuse(entries, series={"short_only": pseudo_series(1, last=-1)})
        h = horizon_of(state)
        self.assertEqual(h["active_n"], 1)
        self.assertEqual(h["direction"], "down")
        self.assertEqual(h["score"], -1.0)

    def test_two_sided_without_rule_series_is_not_guessed(self):
        entries = [make_entry("carry_two_sided", rule="carry_premium", direction="two_sided")]
        state = fuse(entries)
        h = horizon_of(state)
        self.assertEqual(h["active_n"], 0)
        self.assertEqual(h["status"], "no_active_signal")
        self.assertEqual(state["signals"][0]["reason"], "no_executable_rule")
        self.assertEqual(state["signals"][0]["current_direction"], 0)

    def test_single_sided_without_series_uses_fixed_side(self):
        entries = [make_entry("mech_down", rule="real_yield", direction="down")]
        state = fuse(entries)
        h = horizon_of(state)
        self.assertEqual(h["active_n"], 1)
        self.assertEqual(h["direction"], "down")
        self.assertEqual(state["signals"][0]["reason"], "fixed_direction_no_rule_series")

    def test_unknown_horizon_is_not_fused(self):
        entries = [make_entry("odd", horizon="6m")]
        state = fuse(entries, series={"odd": pseudo_series(1)})
        self.assertEqual(state["signals"], [])
        for name in HORIZONS:
            self.assertEqual(state["horizons"][name]["effective_signals"], 0)

    def test_evidence_is_positive_net_sharpe(self):
        entries = [make_entry("pos", sharpe=1.75), make_entry("neg", sharpe=-2.0, horizon="1w")]
        state = fuse(entries, series={"pos": pseudo_series(1), "neg": pseudo_series(2, last=-1)})
        evidence = {s["hypothesis_id"]: s["evidence"] for s in state["signals"]}
        self.assertEqual(evidence["pos"], 1.75)
        self.assertEqual(evidence["neg"], 0.0)

    def test_missing_metrics_is_zero_evidence(self):
        entry = make_entry("no_metrics")
        entry["record"]["metrics"] = {}
        state = fuse([entry], series={"no_metrics": pseudo_series(1)})
        self.assertEqual(state["signals"][0]["evidence"], 0.0)
        self.assertEqual(horizon_of(state)["direction"], "up")


class TestRedundancy(unittest.TestCase):
    def test_identical_signals_are_one_cluster(self):
        series = pseudo_series(1)
        entries = [make_entry("a", sharpe=1.0), make_entry("b", sharpe=1.0)]
        state = fuse(entries, series={"a": list(series), "b": list(series)})
        h = horizon_of(state)
        self.assertEqual(h["effective_signals"], 1)
        self.assertEqual(len(h["clusters"]), 1)
        self.assertEqual(h["clusters"][0]["members"], ["a", "b"])
        self.assertEqual(h["clusters"][0]["weight"], 1.0)
        pair = state["redundancy"]["pairs"][0]
        self.assertTrue(pair["available"])
        self.assertEqual(pair["correlation"], 1.0)
        self.assertTrue(pair["same_cluster"])

    def test_five_copies_of_one_bet_count_once(self):
        series = pseudo_series(7)
        entries = [make_entry(f"copy{i}", sharpe=1.0) for i in range(5)]
        state = fuse(entries, series={f"copy{i}": list(series) for i in range(5)})
        h = horizon_of(state)
        self.assertEqual(h["validated_n"], 5)
        self.assertEqual(h["effective_signals"], 1)
        self.assertEqual(len(h["contributing_signals"]), 5)
        self.assertAlmostEqual(h["weights_sum"], 1.0, places=4)
        for signal in h["contributing_signals"]:
            self.assertAlmostEqual(signal["weight"], 0.2, places=4)

    def test_anti_correlated_signals_are_one_cluster(self):
        series = pseudo_series(1)
        entries = [make_entry("a", sharpe=1.0), make_entry("b", sharpe=1.0)]
        state = fuse(entries, series={"a": list(series), "b": [-x for x in series]})
        h = horizon_of(state)
        self.assertEqual(h["effective_signals"], 1)
        self.assertEqual(h["clusters"][0]["members"], ["a", "b"])
        self.assertEqual(state["redundancy"]["pairs"][0]["correlation"], -1.0)
        self.assertEqual(h["clusters"][0]["vote"], 0.0)
        self.assertEqual(h["direction"], "flat")

    def test_uncorrelated_signals_are_distinct_clusters(self):
        entries = [make_entry("a"), make_entry("b"), make_entry("c")]
        state = fuse(
            entries,
            series={"a": pseudo_series(11), "b": pseudo_series(12), "c": pseudo_series(13)},
        )
        h = horizon_of(state)
        self.assertEqual(h["effective_signals"], 3)
        for pair in state["redundancy"]["pairs"]:
            self.assertTrue(pair["available"])
            self.assertLess(abs(pair["correlation"]), 0.7)
            self.assertFalse(pair["same_cluster"])

    def test_short_series_pair_is_unverified_and_not_merged(self):
        entries = [make_entry("a"), make_entry("b")]
        state = fuse(entries, series={"a": [1] * 30, "b": [1] * 30})
        h = horizon_of(state)
        self.assertEqual(h["effective_signals"], 2)
        pair = state["redundancy"]["pairs"][0]
        self.assertFalse(pair["available"])
        self.assertEqual(pair["reason"], "bars_short")
        self.assertFalse(pair["same_cluster"])
        self.assertEqual(len(state["redundancy"]["unverified_pairs"]), 1)

    def test_sparse_series_pair_is_unverified(self):
        sparse = [0] * 247 + [1, 1, 1, 1, 1]
        entries = [make_entry("a"), make_entry("b")]
        state = fuse(entries, series={"a": list(sparse), "b": list(sparse)})
        h = horizon_of(state)
        self.assertEqual(h["effective_signals"], 2)
        self.assertEqual(state["redundancy"]["pairs"][0]["reason"], "insufficient_series")

    def test_missing_series_pair_is_unverified(self):
        entries = [make_entry("a"), make_entry("b", direction="down")]
        state = fuse(entries, series={"a": pseudo_series(1, last=-1)})
        reasons = {p["reason"] for p in state["redundancy"]["pairs"]}
        self.assertIn("series_unavailable", reasons)
        self.assertEqual(horizon_of(state)["effective_signals"], 2)

    def test_transitive_clustering_merges_chain(self):
        base = pseudo_series(1)
        near = list(base)
        near[-3] = -near[-3]
        entries = [make_entry("a"), make_entry("b"), make_entry("c")]
        state = fuse(entries, series={"a": list(base), "b": near, "c": list(base)})
        h = horizon_of(state)
        self.assertEqual(h["effective_signals"], 1)
        self.assertEqual(h["clusters"][0]["members"], ["a", "b", "c"])


class TestWeightsAndCap(unittest.TestCase):
    def test_weights_sum_to_one(self):
        entries = [make_entry("a", sharpe=3.0), make_entry("b", sharpe=1.0), make_entry("c", sharpe=0.5)]
        state = fuse(
            entries,
            series={"a": pseudo_series(21), "b": pseudo_series(22), "c": pseudo_series(23)},
        )
        h = horizon_of(state)
        self.assertEqual(h["weights_sum"], 1.0)
        self.assertAlmostEqual(sum(c["weight"] for c in h["clusters"]), 1.0, places=4)
        self.assertAlmostEqual(
            sum(s["weight"] for s in h["contributing_signals"]), 1.0, places=4
        )

    def test_weights_are_capped_at_max_weight(self):
        entries = [make_entry("a", sharpe=9.0), make_entry("b", sharpe=1.0), make_entry("c", sharpe=1.0)]
        state = fuse(
            entries,
            series={"a": pseudo_series(31), "b": pseudo_series(32), "c": pseudo_series(33)},
        )
        h = horizon_of(state)
        weights = [c["weight"] for c in h["clusters"]]
        self.assertEqual(weights, [0.5, 0.25, 0.25])
        self.assertLessEqual(max(weights), 0.5 + 1e-9)
        self.assertTrue(all(c["capped"] for c in h["clusters"]))
        for signal in h["contributing_signals"]:
            self.assertLessEqual(signal["weight"], 0.5 + 1e-9)

    def test_two_clusters_always_split_evenly_under_cap(self):
        entries = [make_entry("a", sharpe=10.0), make_entry("b", sharpe=1.0)]
        state = fuse(entries, series={"a": pseudo_series(41), "b": pseudo_series(42)})
        weights = [c["weight"] for c in horizon_of(state)["clusters"]]
        self.assertEqual(weights, [0.5, 0.5])

    def test_single_cluster_carries_full_weight_and_is_not_capped(self):
        entries = [make_entry("a", sharpe=0.4)]
        state = fuse(entries, series={"a": pseudo_series(51)})
        h = horizon_of(state)
        cluster = h["clusters"][0]
        self.assertEqual(cluster["weight"], 1.0)
        self.assertFalse(cluster["capped"])
        self.assertEqual(h["weights_sum"], 1.0)

    def test_zero_evidence_gives_equal_weights(self):
        entries = [make_entry("a", sharpe=0.0), make_entry("b", sharpe=0.0)]
        state = fuse(entries, series={"a": pseudo_series(61), "b": pseudo_series(62)})
        weights = [c["weight"] for c in horizon_of(state)["clusters"]]
        self.assertEqual(weights, [0.5, 0.5])

    def test_signal_weight_never_exceeds_cluster_weight(self):
        entries = [
            make_entry("a", sharpe=2.0),
            make_entry("b", sharpe=1.0),
            make_entry("c", sharpe=0.5),
            make_entry("d", sharpe=0.5),
        ]
        series_a = pseudo_series(71)
        series = {
            "a": list(series_a),
            "b": list(series_a),
            "c": pseudo_series(72),
            "d": pseudo_series(73),
        }
        state = fuse(entries, series=series)
        h = horizon_of(state)
        cluster_weight = {c["cluster_id"]: c["weight"] for c in h["clusters"]}
        for signal in h["contributing_signals"]:
            self.assertLessEqual(signal["weight"], cluster_weight[signal["cluster_id"]] + 1e-9)

    def test_cap_weights_helper_handles_single_and_empty(self):
        self.assertEqual(_cap_weights([], 0.5), [])
        self.assertEqual(_cap_weights([3.0], 0.5), [1.0])
        self.assertEqual(_cap_weights([0.8, 0.1, 0.1], 0.5), [0.5, 0.25, 0.25])


class TestCompositeAndConflict(unittest.TestCase):
    def test_composite_direction_follows_vote(self):
        entries = [make_entry("a")]
        state = fuse(entries, series={"a": pseudo_series(1, last=1)})
        h = horizon_of(state)
        self.assertEqual(h["direction"], "up")
        self.assertEqual(h["score"], 1.0)
        self.assertEqual(h["status"], "composite_signal")
        self.assertFalse(h["conflict"])

    def test_conflict_forces_flat(self):
        entries = [make_entry("a", sharpe=1.0), make_entry("b", sharpe=1.0)]
        state = fuse(
            entries,
            series={"a": pseudo_series(1, last=1), "b": pseudo_series(2, last=-1)},
        )
        h = horizon_of(state)
        self.assertTrue(h["conflict"])
        self.assertEqual(h["opposing_share"], 0.5)
        self.assertEqual(h["direction"], "flat")
        self.assertEqual(h["status"], "composite_flat")
        self.assertIn("conflict", h["reason"])

    def test_small_opposing_share_is_not_conflict(self):
        entries = [make_entry("a"), make_entry("b"), make_entry("c")]
        state = fuse(
            entries,
            series={
                "a": pseudo_series(11, last=1),
                "b": pseudo_series(12, last=1),
                "c": pseudo_series(13, last=-1),
            },
        )
        h = horizon_of(state)
        self.assertFalse(h["conflict"])
        self.assertAlmostEqual(h["opposing_share"], 0.3333, places=3)
        self.assertEqual(h["direction"], "up")
        self.assertEqual(h["status"], "composite_signal")

    def test_opposing_share_is_recorded_even_without_conflict(self):
        entries = [make_entry("a", sharpe=1.0), make_entry("b", sharpe=1.0)]
        state = fuse(
            entries,
            series={"a": pseudo_series(1, last=1), "b": pseudo_series(2, last=-1)},
        )
        h = horizon_of(state)
        self.assertIn("opposing_share", h)
        self.assertGreater(h["opposing_share"], 0.0)

    def test_score_below_threshold_is_flat(self):
        entries = [make_entry("a", sharpe=1.0), make_entry("b", sharpe=1.0)]
        series = pseudo_series(1)
        state = fuse(
            entries,
            series={"a": list(series), "b": list(series[:-1]) + [-1]},
        )
        h = horizon_of(state)
        self.assertEqual(h["effective_signals"], 1)
        self.assertLess(abs(h["score"]), 0.1)
        self.assertEqual(h["direction"], "flat")
        self.assertEqual(h["status"], "composite_flat")


class TestHorizons(unittest.TestCase):
    def test_horizons_kept_separate(self):
        entries = [
            make_entry("weekly_up", horizon="1w", sharpe=1.0),
            make_entry("monthly_down", horizon="1m", sharpe=1.0),
        ]
        state = fuse(
            entries,
            series={
                "weekly_up": pseudo_series(1, last=1),
                "monthly_down": pseudo_series(2, last=-1),
            },
        )
        self.assertEqual(state["horizons"]["1w"]["direction"], "up")
        self.assertEqual(state["horizons"]["1m"]["direction"], "down")
        self.assertEqual(state["horizons"]["1w"]["effective_signals"], 1)
        self.assertEqual(state["horizons"]["1m"]["effective_signals"], 1)
        self.assertEqual(state["horizons"]["3m"]["status"], "no_validated_signals")

    def test_no_merged_overall_score(self):
        entries = [make_entry("a", horizon="1w")]
        state = fuse(entries, series={"a": pseudo_series(1)})
        self.assertNotIn("score", state)
        self.assertNotIn("direction", state)
        self.assertNotIn("effective_signals", state)

    def test_empty_horizon_does_not_affect_other(self):
        entries = [make_entry("a", horizon="3m")]
        state = fuse(entries, series={"a": pseudo_series(1, last=1)})
        self.assertEqual(state["horizons"]["1w"]["status"], "no_validated_signals")
        self.assertEqual(state["horizons"]["3m"]["direction"], "up")
        self.assertEqual(state["horizons"]["1m"]["weights_sum"], 0.0)

    def test_no_validated_signals_record_shape(self):
        state = fuse([make_entry("r", verdict="rejected"), make_entry("t", verdict="thin")])
        self.assertFalse(state["available"])
        self.assertEqual(state["status"], "no_validated_signals")
        self.assertIn("no validated signals", state["reason"])
        for name in HORIZONS:
            h = state["horizons"][name]
            self.assertEqual(h["status"], "no_validated_signals")
            self.assertEqual(h["direction"], "flat")
            self.assertEqual(h["score"], 0.0)
            self.assertEqual(h["weights_sum"], 0.0)
        self.assertEqual(state["validation_counts"]["validated"], 0)
        self.assertEqual(state["signals"], [])

    def test_empty_validation_set_is_not_a_signal(self):
        state = fuse([])
        self.assertFalse(state["available"])
        self.assertEqual(state["status"], "no_validated_signals")
        self.assertEqual(state["validation_counts"]["records"], 0)
        self.assertEqual(len(state["redundancy"]["pairs"]), 0)

    def test_deterministic(self):
        entries = [make_entry("a", sharpe=1.5), make_entry("b", sharpe=1.0)]
        series = {"a": pseudo_series(81), "b": pseudo_series(82)}
        self.assertEqual(fuse(entries, series=series), fuse(entries, series=series))


class TestSchemaAndPointInTime(unittest.TestCase):
    def test_record_matches_schema(self):
        state = fuse(
            [make_entry("a")], series={"a": pseudo_series(1)}
        )
        state.update(
            {
                "inputs": [],
                "context": {},
                "spec": FusionSpec().to_dict(),
                "limits": {},
            }
        )
        record = dict(state, schema=FUSION_VIEW, schema_version=1)
        validate(record)

    def test_load_validations_respects_as_of(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "07_strategy" / "02_research_protocol" / "validation" / "hyp_a"
            folder.mkdir(parents=True)
            entry = make_entry("hyp_a", date="2026-12-20")
            (folder / "2026-12-20.json").write_text(json.dumps(entry["record"]), encoding="utf-8")
            self.assertEqual(load_validations(root, "2026-12-19"), [])
            found = load_validations(root, "2026-12-20")
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["date"], "2026-12-20")
            future = dict(entry["record"], verdict="rejected")
            (folder / "2026-12-21.json").write_text(json.dumps(future), encoding="utf-8")
            found = load_validations(root, "2026-12-20")
            self.assertEqual(found[0]["record"]["verdict"], "validated")

    def test_signal_series_is_online(self):
        rows = load_bars(APEX, "EURUSD", AS_OF)
        full = signal_series(rows, "momentum_persistence")
        for cut in (400, 800, 1200):
            prefix = signal_series(rows[:cut], "momentum_persistence")
            self.assertEqual(prefix[-1], full[cut - 1])
            self.assertEqual(prefix, full[:cut])

    def test_bars_are_cut_at_as_of(self):
        rows = load_bars(APEX, "EURUSD", "2026-06-30")
        self.assertTrue(rows)
        self.assertTrue(all(row["date"] <= "2026-06-30" for row in rows))
        full = load_bars(APEX, "EURUSD", AS_OF)
        self.assertGreater(len(full), len(rows))

    def test_context_records_respect_as_of(self):
        early = fusion_state(APEX, "EURUSD", "2026-12-18")
        self.assertEqual(early["validation_counts"]["records"], 0)
        for kind in ("cross_asset", "spillover", "timeframe", "regime"):
            self.assertFalse(early["context"][kind]["available"], kind)
        later = fusion_state(APEX, "EURUSD", "2026-12-19")
        self.assertTrue(later["context"]["cross_asset"]["available"])
        self.assertTrue(later["context"]["spillover"]["available"])
        self.assertFalse(later["context"]["timeframe"]["available"])
        self.assertFalse(later["context"]["regime"]["available"])


class TestRealCapture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eurusd = fusion_state(APEX, "EURUSD", AS_OF)
        cls.xauusd = fusion_state(APEX, "XAUUSD", AS_OF)

    def test_eurusd_has_no_validated_signals(self):
        counts = self.eurusd["validation_counts"]
        self.assertFalse(self.eurusd["available"])
        self.assertEqual(self.eurusd["status"], "no_validated_signals")
        self.assertEqual(counts["records"], 18)
        self.assertEqual(counts["validated"], 0)
        self.assertEqual(counts["rejected"], 4)
        self.assertEqual(counts["thin"], 5)
        self.assertEqual(counts["unavailable"], 9)

    def test_xauusd_has_no_validated_signals(self):
        counts = self.xauusd["validation_counts"]
        self.assertFalse(self.xauusd["available"])
        self.assertEqual(self.xauusd["status"], "no_validated_signals")
        self.assertEqual(counts["records"], 15)
        self.assertEqual(counts["validated"], 0)
        self.assertEqual(counts["rejected"], 4)
        self.assertEqual(counts["thin"], 5)
        self.assertEqual(counts["unavailable"], 6)

    def test_totals_across_instruments_match_validation_reports(self):
        total = sum(self.eurusd["validation_counts"][k] for k in ("validated", "rejected", "thin", "unavailable"))
        total += sum(self.xauusd["validation_counts"][k] for k in ("validated", "rejected", "thin", "unavailable"))
        self.assertEqual(total, 33)
        self.assertEqual(self.eurusd["validation_counts"]["validated"] + self.xauusd["validation_counts"]["validated"], 0)

    def test_real_context_availability(self):
        self.assertTrue(self.eurusd["context"]["cross_asset"]["available"])
        self.assertFalse(self.xauusd["context"]["cross_asset"]["available"])
        self.assertTrue(self.eurusd["context"]["spillover"]["available"])
        self.assertTrue(self.xauusd["context"]["spillover"]["available"])
        self.assertEqual(self.xauusd["context"]["spillover"]["node"], "GOLD")
        self.assertTrue(self.xauusd["context"]["spillover"]["node_present"])
        self.assertTrue(self.eurusd["context"]["regime"]["available"])
        self.assertTrue(self.eurusd["context"]["timeframe"]["available"])

    def test_real_records_validate(self):
        for state in (self.eurusd, self.xauusd):
            validate(dict(state, schema=FUSION_VIEW, schema_version=1))

    def test_real_capture_is_deterministic(self):
        self.assertEqual(self.eurusd, fusion_state(APEX, "EURUSD", AS_OF))

    def test_earlier_as_of_reads_no_validation_records(self):
        earlier = fusion_state(APEX, "EURUSD", "2026-12-19")
        self.assertEqual(earlier["validation_counts"]["records"], 0)
        self.assertEqual(earlier["status"], "no_validated_signals")

    def test_validated_override_fuses_real_rule_signals(self):
        entries = load_validations(APEX, AS_OF)
        rows = load_bars(APEX, "EURUSD", AS_OF)
        weekly = [
            entry
            for entry in entries
            if entry["record"]["instrument"] == "EURUSD"
            and entry["record"]["horizon"] == "1w"
            and entry["record"]["hypothesis"].get("rule") in ("momentum_persistence", "trend_continuation", "reversal")
        ]
        self.assertEqual(len(weekly), 3)
        for entry in weekly:
            entry["record"] = dict(entry["record"], verdict="validated")
        state = fuse_instrument("EURUSD", weekly, rows, AS_OF)
        h = state["horizons"]["1w"]
        self.assertEqual(h["validated_n"], 3)
        self.assertEqual(h["active_n"], 1)
        self.assertEqual(h["effective_signals"], 1)
        self.assertEqual(h["direction"], "down")
        self.assertAlmostEqual(h["score"], -1.0, places=4)
        active = [s for s in state["signals"] if s["status"] == "active"]
        self.assertEqual(active[0]["rule"], "momentum_persistence")
        self.assertEqual(active[0]["current_direction"], -1)
        self.assertEqual(len(state["redundancy"]["pairs"]), 3)
        for pair in state["redundancy"]["pairs"]:
            self.assertTrue(pair["available"])
            self.assertLess(abs(pair["correlation"]), 0.7)
            self.assertFalse(pair["same_cluster"])


if __name__ == "__main__":
    unittest.main()
