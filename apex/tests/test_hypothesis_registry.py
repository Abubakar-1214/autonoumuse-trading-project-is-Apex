"""Tests for 07_strategy/01_hypothesis_registry.

Sab se ahem baatein:

    * har hypothesis ke saath mechanism (economic wajah) aur falsifiable claim
      lazmi hai — bina mechanism wala candidate refused
    * claim/mechanism/horizon/direction/falsification immutable hain (`claim_digest`);
      status badal sakta hai, claim nahi
    * wahi instrument + horizon + mechanism + direction dobara aaye to naya id
      nahi banta — duplicate `duplicate_of` ke saath index mein
    * rejected hypotheses registry mein rehti hain (tests_family ka hissa)
    * discovery sirf as_of tak ke records padhti hai; missing data -> blocked
"""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "07_strategy" / "01_hypothesis_registry"))

from hypothesis_registry import (  # noqa: E402
    HypothesisSpec,
    apply_status,
    build_registry,
    canonical_key,
    claim_digest,
    discover,
    hypothesis_id,
    make_hypothesis,
    update_status,
    verify_claim_immutable,
)
from records import (  # noqa: E402
    HYPOTHESIS_INDEX,
    HYPOTHESIS_RECORD,
    validate,
)

AS_OF = "2026-12-24"


def candidate(**overrides):
    payload = dict(
        instrument="EURUSD",
        horizon="1m",
        direction="down",
        family="mechanism",
        mechanism_key="real_yield",
        rationale="US real yield rise lifts the dollar discount rate and lowers EURUSD.",
        mechanism_source="06_forecasting/07_mechanism",
        claim="USD real yield rise pushes EURUSD lower over the next 21 trading bars.",
        prediction="When US real yield rises over the month, next-month EURUSD return is negative.",
        falsification_condition="Correlation >= +0.20 over 24+ months (opposite sign).",
        falsification_status="pending",
        inputs=["06_forecasting/07_mechanism/mechanism/EURUSD/2026-12-24.json"],
        data_required=[{"name": "channel_proxy:real_yield", "available": True, "detail": "DFII10"}],
        created_from=[{"record": "mechanism/EURUSD", "field": "channels.real_yield"}],
        created_as_of=AS_OF,
    )
    payload.update(overrides)
    return make_hypothesis(**payload)


def build_temp(root):
    temp = tempfile.mkdtemp(prefix="apex_hyp_")
    return temp, Path(temp) / "registry"


class TestMechanismFirst(unittest.TestCase):
    def test_hypothesis_without_rationale_is_refused(self):
        with self.assertRaises(ValueError):
            candidate(rationale="")

    def test_hypothesis_without_falsification_is_refused(self):
        with self.assertRaises(ValueError):
            candidate(falsification_condition="   ")

    def test_hypothesis_without_prediction_is_refused(self):
        with self.assertRaises(ValueError):
            candidate(prediction="")

    def test_hypothesis_without_claim_is_refused(self):
        with self.assertRaises(ValueError):
            candidate(claim="too short")

    def test_unknown_horizon_or_direction_is_refused(self):
        with self.assertRaises(ValueError):
            candidate(horizon="2y")
        with self.assertRaises(ValueError):
            candidate(direction="sideways")

    def test_thin_rationale_is_refused(self):
        with self.assertRaises(ValueError):
            candidate(rationale="carry good")


class TestIdentity(unittest.TestCase):
    def test_id_is_deterministic_slug(self):
        first = candidate()
        second = candidate()
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(first["id"], "eurusd_1m_real_yield_down")
        self.assertEqual(
            hypothesis_id("XAUUSD", "1m", "risk_appetite", "up"),
            "xauusd_1m_risk_appetite_up",
        )

    def test_duplicate_key_is_instrument_horizon_mechanism_direction(self):
        self.assertEqual(
            canonical_key("EURUSD", "1m", "real_yield", "down"),
            ("EURUSD", "1m", "real_yield", "down"),
        )
        self.assertNotEqual(
            canonical_key("EURUSD", "1m", "real_yield", "down"),
            canonical_key("EURUSD", "1m", "real_yield", "up"),
        )

    def test_claim_digest_changes_with_claim(self):
        first = candidate()
        second = candidate(claim="USD real yield rise pushes EURUSD lower over 63 bars.")
        self.assertNotEqual(first["claim_digest"], second["claim_digest"])

    def test_tampered_claim_is_refused(self):
        record = candidate()
        record["claim"] = "A different claim written after seeing the test."
        with self.assertRaises(ValueError):
            verify_claim_immutable(record)
        with self.assertRaises(ValueError):
            apply_status(record, "testing", "start walk-forward", AS_OF)

    def test_claim_digest_is_stable(self):
        record = candidate()
        self.assertEqual(claim_digest(record), record["claim_digest"])


class TestStatusLifecycle(unittest.TestCase):
    def test_legal_transition_increments_version_and_history(self):
        record = candidate()
        testing = apply_status(record, "testing", "walk-forward started", "2026-12-25")
        self.assertEqual(testing["status"], "testing")
        self.assertEqual(testing["version"], 2)
        self.assertEqual(len(testing["status_history"]), 2)
        self.assertEqual(testing["status_history"][-1]["status"], "testing")
        validated = apply_status(testing, "validated", "passed walk-forward", "2026-12-26")
        self.assertEqual(validated["status"], "validated")
        self.assertEqual(validated["version"], 3)
        self.assertEqual(record["status"], "proposed")

    def test_illegal_transition_is_refused(self):
        record = candidate()
        with self.assertRaises(ValueError):
            apply_status(record, "validated", "no testing step", AS_OF)

    def test_status_change_needs_reason(self):
        with self.assertRaises(ValueError):
            apply_status(candidate(), "testing", "  ", AS_OF)

    def test_rejected_is_terminal_except_retired(self):
        rejected = apply_status(candidate(), "rejected", "falsified on walk-forward", AS_OF)
        with self.assertRaises(ValueError):
            apply_status(rejected, "proposed", "retry the same claim", AS_OF)
        with self.assertRaises(ValueError):
            apply_status(rejected, "validated", "flip", AS_OF)
        retired = apply_status(rejected, "retired", "archived", AS_OF)
        self.assertEqual(retired["status"], "retired")

    def test_blocked_cannot_become_proposed_while_data_missing(self):
        blocked = candidate(
            data_required=[{"name": "fx_options_surface", "available": False, "detail": "absent"}]
        )
        self.assertEqual(blocked["status"], "blocked")
        self.assertFalse(blocked["data_ready"])
        with self.assertRaises(ValueError):
            apply_status(blocked, "proposed", "pretend we have it", AS_OF)

    def test_blocked_becomes_proposed_when_data_is_present(self):
        blocked = candidate(
            data_required=[{"name": "fx_options_surface", "available": False, "detail": "absent"}]
        )
        with self.assertRaises(ValueError):
            apply_status(blocked, "proposed", "still missing", AS_OF)
        patched = dict(blocked)
        patched["data_required"] = [{"name": "fx_options_surface", "available": True, "detail": "now"}]
        patched["claim_digest"] = claim_digest(patched)
        proposed = apply_status(patched, "proposed", "data now available", AS_OF)
        self.assertEqual(proposed["status"], "proposed")


class TestBuildRegistry(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="apex_hyp_")
        self.registry = Path(self.temp) / "registry"

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def test_real_capture_build_has_expected_families(self):
        result = build_registry(APEX, AS_OF, HypothesisSpec(), self.registry)
        index = result["index"]
        self.assertEqual(index["total"], 33)
        self.assertEqual(index["families"]["mechanism"]["total"], 9)
        self.assertEqual(index["families"]["trend_momentum"]["total"], 18)
        self.assertEqual(index["families"]["carry"]["total"], 3)
        self.assertEqual(index["families"]["volatility"]["total"], 2)
        self.assertEqual(index["families"]["cross_section"]["total"], 1)
        self.assertEqual(index["counts"]["rejected"], 2)
        self.assertEqual(index["counts"]["blocked"], 5)
        self.assertEqual(index["counts"]["proposed"], 26)

    def test_every_record_has_mechanism_and_falsifiable_claim(self):
        result = build_registry(APEX, AS_OF, HypothesisSpec(), self.registry)
        for record in result["records"]:
            self.assertTrue(record["mechanism"]["key"])
            self.assertGreaterEqual(len(record["mechanism"]["rationale"]), 20)
            self.assertTrue(record["claim"])
            self.assertTrue(record["prediction"])
            self.assertTrue(record["falsification"]["condition"])
            self.assertEqual(record["claim_digest"], claim_digest(record))

    def test_every_record_validates_against_schema(self):
        build_registry(APEX, AS_OF, HypothesisSpec(), self.registry)
        files = [path for path in self.registry.glob("*.json") if path.name != "index.json"]
        self.assertEqual(len(files), 33)
        for path in files:
            record = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(validate(record)["schema"], HYPOTHESIS_RECORD)
        index = json.loads((self.registry / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(validate(index)["schema"], HYPOTHESIS_INDEX)

    def test_rejected_hypotheses_are_kept_with_reason(self):
        build_registry(APEX, AS_OF, HypothesisSpec(), self.registry)
        for name in ("xauusd_1m_risk_appetite_up", "xauusd_1m_positioning_down"):
            record = json.loads((self.registry / f"{name}.json").read_text(encoding="utf-8"))
            self.assertEqual(record["status"], "rejected")
            self.assertIn("falsified_in_capture", record["status_reason"])
            self.assertTrue(record["status_history"])
        index = json.loads((self.registry / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["families"]["mechanism"]["by_status"]["rejected"], 2)

    def test_blocked_hypotheses_carry_missing_data(self):
        build_registry(APEX, AS_OF, HypothesisSpec(), self.registry)
        expectations = {
            "eurusd_3m_uncovered_interest_parity_up": "interbank_forward_points",
            "eurusd_1m_implied_vol_surface_two_sided": "fx_options_surface",
            "xauusd_1m_implied_vol_surface_two_sided": "fx_options_surface",
            "eurusd_1m_cross_sectional_momentum_two_sided": "multi_pair_panel",
            "xauusd_1m_carry_premium_down": "rate_benchmark",
        }
        for name, missing in expectations.items():
            record = json.loads((self.registry / f"{name}.json").read_text(encoding="utf-8"))
            self.assertEqual(record["status"], "blocked", name)
            self.assertFalse(record["data_ready"], name)
            missing_names = [
                item["name"] for item in record["data_required"] if not item["available"]
            ]
            self.assertIn(missing, missing_names, name)

    def test_index_counts_match_records(self):
        result = build_registry(APEX, AS_OF, HypothesisSpec(), self.registry)
        index = json.loads((self.registry / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["total"], len(index["hypotheses"]))
        self.assertEqual(sum(index["counts"].values()), index["total"])
        self.assertEqual(len(result["records"]), index["total"])
        self.assertEqual(index["families"]["mechanism"]["total"], 9)

    def test_rebuild_is_idempotent(self):
        first = build_registry(APEX, AS_OF, HypothesisSpec(), self.registry)
        second = build_registry(APEX, AS_OF, HypothesisSpec(), self.registry)
        self.assertEqual(len(first["created"]), 33)
        self.assertEqual(second["created"], [])
        self.assertEqual(second["changed"], [])
        self.assertEqual(second["index"]["total"], 33)

    def test_duplicate_claim_for_same_key_gets_no_new_id(self):
        duplicate = candidate(
            instrument="EURUSD",
            horizon="1m",
            direction="down",
            mechanism_key="carry_premium",
            family="carry",
            mechanism_source="07_strategy/test_duplicate",
            claim="EURUSD short carry earns positive net return over the next 21 bars.",
            prediction="Short carry side returns positive net carry.",
            falsification_condition="Net carry side return <= 0 over 21 bars after cost.",
        )
        from records import HYPOTHESIS_RECORD as record_schema, publish_one

        publish_one(duplicate, record_schema, self.registry / f"{duplicate['id']}.json")
        result = build_registry(APEX, AS_OF, HypothesisSpec(), self.registry)
        self.assertEqual(result["index"]["total"], 33)
        self.assertEqual(len(result["duplicates"]), 1)
        dup = result["duplicates"][0]
        self.assertEqual(dup["duplicate_of"], duplicate["id"])
        self.assertEqual(dup["key"], ["EURUSD", "1m", "carry_premium", "down"])
        on_disk = json.loads(
            (self.registry / f"{duplicate['id']}.json").read_text(encoding="utf-8")
        )
        self.assertEqual(on_disk["claim"], duplicate["claim"])

    def test_status_update_persists_and_updates_index(self):
        build_registry(APEX, AS_OF, HypothesisSpec(), self.registry)
        updated = update_status(
            APEX,
            "eurusd_1m_real_yield_down",
            "testing",
            "walk-forward started",
            "2026-12-25",
            registry_dir=self.registry,
        )
        self.assertEqual(updated["status"], "testing")
        self.assertEqual(updated["version"], 2)
        index = json.loads((self.registry / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["counts"]["testing"], 1)
        # rebuild preserves the tested status and never resets the claim
        build_registry(APEX, "2026-12-25", HypothesisSpec(), self.registry)
        on_disk = json.loads(
            (self.registry / "eurusd_1m_real_yield_down.json").read_text(encoding="utf-8")
        )
        self.assertEqual(on_disk["status"], "testing")

    def test_rejected_entry_survives_status_rebuild(self):
        build_registry(APEX, AS_OF, HypothesisSpec(), self.registry)
        build_registry(APEX, AS_OF, HypothesisSpec(), self.registry)
        record = json.loads(
            (self.registry / "xauusd_1m_positioning_down.json").read_text(encoding="utf-8")
        )
        self.assertEqual(record["status"], "rejected")


class TestPointInTime(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="apex_hyp_")
        self.registry = Path(self.temp) / "registry"

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def test_future_mechanism_record_is_not_read_before_its_date(self):
        discovery = discover(APEX, "2026-12-20")
        ids = [item["id"] for item in discovery["candidates"]]
        self.assertFalse(any("real_yield" in name for name in ids))
        self.assertFalse(any("risk_appetite" in name for name in ids))
        self.assertEqual(len(ids), 24)
        statuses = {item["source"]: item for item in discovery["sources"]}
        mechanism_eur = statuses["06_forecasting/07_mechanism:EURUSD"]
        self.assertFalse(mechanism_eur["available"])
        trend_eur = statuses["06_forecasting/04_trend_momentum:EURUSD"]
        self.assertTrue(trend_eur["available"])
        self.assertEqual(trend_eur["candidates"], 9)

    def test_as_of_before_all_records_registers_nothing(self):
        result = build_registry(APEX, "2026-12-01", HypothesisSpec(), self.registry)
        self.assertEqual(result["index"]["total"], 0)
        self.assertTrue(all(not item["available"] for item in result["index"]["source_status"]))

    def test_strength_vs_mechanism_availability_changes_with_date(self):
        result_20 = build_registry(APEX, "2026-12-20", HypothesisSpec(), self.registry)
        result_24 = build_registry(APEX, "2026-12-24", HypothesisSpec(), self.registry)
        self.assertLess(result_20["index"]["total"], result_24["index"]["total"])
        self.assertEqual(result_24["index"]["total"], 33)

    def test_timeframe_context_is_recorded_not_triggered(self):
        discovery = discover(APEX, AS_OF)
        context = discovery["context"]["timeframe"]
        self.assertIn("EURUSD", context)
        self.assertIn("1m", context["EURUSD"]["states"])
        self.assertEqual(context["EURUSD"]["states"]["1m"], "down")
        self.assertTrue(discovery["context"]["bars"]["EURUSD"]["available"])

    def test_seasonality_edgeless_registers_nothing(self):
        discovery = discover(APEX, AS_OF)
        seasonal = [
            item for item in discovery["sources"] if "06_seasonality" in item["source"]
        ]
        self.assertEqual(len(seasonal), 2)
        self.assertTrue(all(item["candidates"] == 0 for item in seasonal))
        self.assertFalse(
            any(item["family"] == "seasonality" for item in discovery["candidates"])
        )

    def test_rejected_is_not_proposed_again_on_rebuild(self):
        build_registry(APEX, AS_OF, HypothesisSpec(), self.registry)
        result = build_registry(APEX, AS_OF, HypothesisSpec(), self.registry)
        self.assertEqual(result["index"]["counts"]["rejected"], 2)
        self.assertEqual(result["index"]["counts"]["proposed"], 26)

    def test_daily_bars_date_does_not_exceed_as_of_for_context(self):
        discovery = discover(APEX, AS_OF)
        for pair, cell in discovery["context"]["bars"].items():
            self.assertTrue(cell["available"], pair)
            self.assertTrue(cell["latest_bar"] <= AS_OF, pair)


if __name__ == "__main__":
    unittest.main()
