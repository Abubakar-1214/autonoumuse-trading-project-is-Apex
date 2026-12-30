"""Tests for 07_strategy/04_strategy_library.

Sab se ahem baatein:

    * strategy spec sirf validation.verdict == validated se banti hai — proposed,
      rejected, thin ya unavailable kabhi library mein nahi aate
    * record mein rule, horizon, cost assumption aur evidence pointer sab maujood;
      cost missing ya instrument universe se bahar -> suspended (library mein rehti hai)
    * versioned immutable: rule/parameter badle to version bump aur purana version
      archive hota hai; tamper digest pakadta hai
    * state change version nahi badalta; retired terminal hai
    * real captures par aaj 0 validated hain -> library khali, reason + how_to_add ke saath
"""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "07_strategy" / "04_strategy_library"))

from records import STRATEGY_LIBRARY_INDEX, STRATEGY_SPEC, stamp, validate  # noqa: E402
from strategy_library import (  # noqa: E402
    ACTIVE,
    IMMUTABLE_FIELDS,
    RETIRED,
    SUSPENDED,
    LibrarySpec,
    build_library,
    build_spec,
    eligibility,
    next_version,
    publish_strategy,
    set_state,
    spec_digest,
    strategy_id,
    verify_immutable,
)

AS_OF = "2026-12-24"
VAL_DAY = "2026-12-20"
REGISTRY = APEX / "07_strategy" / "01_hypothesis_registry" / "registry"
VALIDATION = APEX / "07_strategy" / "02_research_protocol" / "validation"
COST = APEX / "07_strategy" / "06_cost_model" / "cost"

HYP_ID = "eurusd_1w_momentum_persistence_two_sided"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def real_hypothesis(hyp_id=HYP_ID):
    return read_json(REGISTRY / f"{hyp_id}.json")


def real_cost(instrument="EURUSD", day="2026-12-20"):
    return read_json(COST / instrument / f"{day}.json")


def real_validation(hyp_id=HYP_ID):
    return read_json(VALIDATION / hyp_id / f"{VAL_DAY}.json")


def validated_validation(hyp_id=HYP_ID):
    record = copy.deepcopy(real_validation(hyp_id))
    record["available"] = True
    record["verdict"] = "validated"
    record["reason"] = ""
    record["metrics"] = {
        "n": 120,
        "effective_n": 24.0,
        "hit_rate_net": 0.62,
        "mean_net_pct": 0.35,
        "net_sharpe_annualised": 1.5,
        "max_drawdown_pct": 6.0,
        "cost_bps_round_trip_median": 5.74,
    }
    record["multiple_testing"] = {"tests_family": 33, "corrected_p": 0.01, "alpha": 0.05}
    record["checks"] = {
        "sample": True,
        "net_edge": True,
        "beats_random_walk": True,
        "beats_unconditional": True,
        "second_half_same_side": True,
        "significant": True,
    }
    return record


def make_spec(**kwargs):
    return build_spec(
        kwargs.pop("hypothesis", real_hypothesis()),
        kwargs.pop("validation", validated_validation()),
        kwargs.pop("validation_day", VAL_DAY),
        kwargs.pop("cost", real_cost()),
        kwargs.pop("cost_day", "2026-12-20"),
        kwargs.pop("as_of", AS_OF),
        kwargs.pop("spec", LibrarySpec()),
    )


class TestEligibility(unittest.TestCase):
    def test_only_validated_verdict_is_eligible(self):
        for verdict in ("rejected", "thin", "unavailable"):
            record = validated_validation()
            record["verdict"] = verdict
            ok, why = eligibility(record)
            self.assertFalse(ok, verdict)
            self.assertIn(verdict, why)

    def test_unavailable_record_is_not_eligible(self):
        record = validated_validation()
        record["available"] = False
        record["reason"] = "bars kam"
        ok, why = eligibility(record)
        self.assertFalse(ok)
        self.assertIn("unavailable", why)

    def test_validated_is_eligible(self):
        ok, why = eligibility(validated_validation())
        self.assertTrue(ok)
        self.assertIn("validated", why)

    def test_no_record_is_not_eligible(self):
        ok, why = eligibility(None)
        self.assertFalse(ok)
        self.assertIn("koi validation", why)

    def test_non_validated_validation_raises_in_build(self):
        record = real_validation()
        self.assertEqual(record["verdict"], "rejected")
        with self.assertRaises(ValueError):
            make_spec(validation=record)


class TestStrategyIdentity(unittest.TestCase):
    def test_single_hypothesis_id_is_stable(self):
        self.assertEqual(strategy_id([HYP_ID]), f"strat_{HYP_ID}")

    def test_composite_id_is_order_independent(self):
        a = strategy_id([HYP_ID, "xauusd_1w_reversal_two_sided"])
        b = strategy_id(["xauusd_1w_reversal_two_sided", HYP_ID])
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("strat_composite_"))

    def test_empty_hypothesis_list_raises(self):
        with self.assertRaises(ValueError):
            strategy_id([])


class TestSpecRecord(unittest.TestCase):
    def test_active_spec_has_rule_horizon_cost_and_evidence(self):
        record = make_spec()
        self.assertEqual(record["state"], ACTIVE)
        self.assertEqual(record["version"], 1)
        self.assertEqual(record["hypothesis_ids"], [HYP_ID])
        self.assertEqual(record["instrument"], "EURUSD")
        self.assertEqual(record["horizon"], "1w")
        self.assertEqual(record["horizon_days"], 5)
        self.assertEqual(record["direction_rule"], "two_sided")
        self.assertEqual(record["entry_rule"]["type"], "bar_close")
        self.assertEqual(record["entry_rule"]["signal_rule"], "momentum_persistence")
        self.assertEqual(record["exit_rule"]["type"], "time_exit")
        self.assertEqual(record["exit_rule"]["exit_after_bars"], 5)
        self.assertEqual(record["max_holding_days"], 5)
        self.assertEqual(record["invalidation"]["time"]["max_holding_days"], 5)
        self.assertFalse(record["invalidation"]["price"]["defined"])
        cost = record["cost_assumption"]
        self.assertTrue(cost["available"])
        self.assertEqual(cost["record"], "07_strategy/06_cost_model/cost/EURUSD/2026-12-20.json")
        self.assertEqual(set(cost["sides"]), {"long", "short"})
        self.assertAlmostEqual(cost["sides"]["long"]["min_edge_bps"], 7.176)
        self.assertAlmostEqual(cost["sides"]["short"]["min_edge_bps"], 2.5)
        evidence = record["evidence"]
        self.assertEqual(evidence["verdict"], "validated")
        self.assertEqual(
            evidence["validation_record"],
            f"07_strategy/02_research_protocol/validation/{HYP_ID}/2026-12-20.json",
        )
        self.assertEqual(
            evidence["hypothesis_record"],
            f"07_strategy/01_hypothesis_registry/registry/{HYP_ID}.json",
        )
        validate(stamp(record, STRATEGY_SPEC))

    def test_missing_cost_suspends_but_keeps_record(self):
        record = make_spec(cost=None, cost_day=None)
        self.assertEqual(record["state"], SUSPENDED)
        self.assertFalse(record["cost_assumption"]["available"])
        self.assertIn("cost", record["state_reason"])
        validate(stamp(record, STRATEGY_SPEC))

    def test_out_of_universe_instrument_suspends(self):
        hypothesis = real_hypothesis()
        hypothesis["instrument"] = "GBPUSD"
        record = make_spec(hypothesis=hypothesis)
        self.assertEqual(record["state"], SUSPENDED)
        self.assertFalse(record["universe"]["in_universe"])
        self.assertEqual(record["universe"]["instruments"], ["EURUSD", "XAUUSD"])
        self.assertIn("GBPUSD", record["state_reason"])

    def test_direction_up_is_long_only_with_long_cost(self):
        hypothesis = real_hypothesis()
        hypothesis["direction"] = "up"
        validation = validated_validation()
        validation["hypothesis"]["direction"] = "up"
        record = make_spec(hypothesis=hypothesis, validation=validation)
        self.assertEqual(record["direction_rule"], "long_only")
        self.assertEqual(set(record["cost_assumption"]["sides"]), {"long"})
        self.assertAlmostEqual(record["cost_assumption"]["sides"]["long"]["round_trip_bps"], 5.7408)

    def test_direction_down_is_short_only_with_short_cost(self):
        hypothesis = real_hypothesis()
        hypothesis["direction"] = "down"
        validation = validated_validation()
        validation["hypothesis"]["direction"] = "down"
        record = make_spec(hypothesis=hypothesis, validation=validation)
        self.assertEqual(record["direction_rule"], "short_only")
        self.assertEqual(set(record["cost_assumption"]["sides"]), {"short"})
        self.assertAlmostEqual(record["cost_assumption"]["sides"]["short"]["round_trip_bps"], 2.0)

    def test_horizon_days_follows_horizon(self):
        hypothesis = real_hypothesis()
        hypothesis["horizon"] = "1m"
        hypothesis["horizon_days"] = 21
        validation = validated_validation()
        validation["horizon"] = "1m"
        record = make_spec(hypothesis=hypothesis, validation=validation)
        self.assertEqual(record["horizon"], "1m")
        self.assertEqual(record["horizon_days"], 21)
        self.assertEqual(record["max_holding_days"], 21)
        self.assertEqual(record["exit_rule"]["exit_after_bars"], 21)

    def test_blackout_states_calendar_data_gaps(self):
        record = make_spec()
        blackout = record["blackout"]
        self.assertIn("fx_market_open", blackout["calendar"]["function"])
        self.assertEqual(blackout["currency_holidays"]["currencies"], ["EUR", "USD"])
        self.assertFalse(blackout["currency_holidays"]["available"])
        self.assertFalse(blackout["event_blackouts"]["available"])

    def test_sizing_pending_until_07_07(self):
        record = make_spec()
        self.assertFalse(record["sizing_model"]["implemented"])
        self.assertEqual(record["sizing_model"]["source"], "07_strategy/07_position_sizing")

    def test_digest_is_deterministic(self):
        self.assertEqual(make_spec()["spec_digest"], make_spec()["spec_digest"])

    def test_evidence_change_does_not_change_digest(self):
        first = make_spec()
        validation = validated_validation()
        validation["metrics"]["n"] = 999
        second = make_spec(validation=validation)
        self.assertNotEqual(first["evidence"]["metrics"]["n"], second["evidence"]["metrics"]["n"])
        self.assertEqual(first["spec_digest"], second["spec_digest"])

    def test_rule_change_changes_digest(self):
        hypothesis = real_hypothesis()
        hypothesis["mechanism"]["key"] = "trend_continuation"
        changed = make_spec(hypothesis=hypothesis)
        self.assertNotEqual(make_spec()["spec_digest"], changed["spec_digest"])

    def test_missing_horizon_raises(self):
        hypothesis = real_hypothesis()
        hypothesis.pop("horizon")
        hypothesis.pop("horizon_days")
        validation = validated_validation()
        validation.pop("horizon")
        validation["data"].pop("horizon_days", None)
        with self.assertRaises(ValueError):
            make_spec(hypothesis=hypothesis, validation=validation)


class TestImmutability(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.library = Path(self.tmp.name) / "library"

    def tearDown(self):
        self.tmp.cleanup()

    def test_publish_writes_valid_schema(self):
        record = make_spec()
        publish_strategy(record, self.library)
        on_disk = read_json(self.library / f"{record['id']}.json")
        self.assertEqual(on_disk["spec_digest"], record["spec_digest"])
        validate(on_disk)
        self.assertEqual(on_disk["schema"], STRATEGY_SPEC)

    def test_tampering_with_rule_breaks_digest(self):
        record = make_spec()
        publish_strategy(record, self.library)
        path = self.library / f"{record['id']}.json"
        on_disk = read_json(path)
        on_disk["entry_rule"]["signal_rule"] = "reversal"
        write_json(path, on_disk)
        with self.assertRaises(ValueError):
            verify_immutable(read_json(path))

    def test_republishing_same_spec_keeps_version(self):
        record = make_spec()
        publish_strategy(record, self.library)
        again = publish_strategy(make_spec(), self.library)
        self.assertEqual(again["version"], 1)
        self.assertEqual(len(again["state_history"]), 1)

    def test_changed_rule_with_same_version_raises(self):
        record = make_spec()
        publish_strategy(record, self.library)
        hypothesis = real_hypothesis()
        hypothesis["mechanism"]["key"] = "trend_continuation"
        changed = make_spec(hypothesis=hypothesis)
        self.assertNotEqual(changed["spec_digest"], record["spec_digest"])
        with self.assertRaises(ValueError):
            publish_strategy(changed, self.library)

    def test_version_bump_archives_previous_immutably(self):
        first = make_spec()
        publish_strategy(first, self.library)
        existing = read_json(self.library / f"{first['id']}.json")
        hypothesis = real_hypothesis()
        hypothesis["mechanism"]["key"] = "trend_continuation"
        changed = make_spec(hypothesis=hypothesis)
        bumped = next_version(changed, existing, "2026-12-25")
        self.assertEqual(bumped["version"], 2)
        self.assertEqual(len(bumped["version_history"]), 2)
        published = publish_strategy(bumped, self.library)
        self.assertEqual(published["version"], 2)
        archived = read_json(self.library / "versions" / first["id"] / "v1.json")
        self.assertEqual(archived["spec_digest"], first["spec_digest"])
        self.assertEqual(archived["version"], 1)
        self.assertEqual(archived["entry_rule"]["signal_rule"], "momentum_persistence")
        self.assertEqual(published["entry_rule"]["signal_rule"], "trend_continuation")
        self.assertNotEqual(published["spec_digest"], archived["spec_digest"])

    def test_evidence_refresh_keeps_version_and_updates_pointer(self):
        publish_strategy(make_spec(), self.library)
        refreshed = make_spec(validation_day="2026-12-21", as_of="2026-12-25")
        published = publish_strategy(refreshed, self.library)
        self.assertEqual(published["version"], 1)
        self.assertEqual(
            published["evidence"]["validation_record"],
            f"07_strategy/02_research_protocol/validation/{HYP_ID}/2026-12-21.json",
        )

    def test_retired_strategy_is_not_resurrected_by_rebuild(self):
        record = make_spec()
        publish_strategy(record, self.library)
        set_state(self.library, record["id"], RETIRED, "edge decay", "2026-12-26")
        published = publish_strategy(make_spec(as_of="2026-12-27"), self.library)
        self.assertEqual(published["state"], RETIRED)


class TestStateTransitions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.library = Path(self.tmp.name) / "library"
        self.record = make_spec()
        publish_strategy(self.record, self.library)

    def tearDown(self):
        self.tmp.cleanup()

    def test_active_to_suspended_to_retired(self):
        suspended = set_state(self.library, self.record["id"], SUSPENDED, "cost spike", "2026-12-25")
        self.assertEqual(suspended["state"], SUSPENDED)
        self.assertEqual(suspended["version"], 1)
        self.assertEqual(suspended["spec_digest"], self.record["spec_digest"])
        self.assertEqual(len(suspended["state_history"]), 2)
        retired = set_state(self.library, self.record["id"], RETIRED, "edge gone", "2026-12-26")
        self.assertEqual(retired["state"], RETIRED)
        self.assertEqual(len(retired["state_history"]), 3)

    def test_retired_is_terminal(self):
        set_state(self.library, self.record["id"], RETIRED, "edge gone", "2026-12-26")
        with self.assertRaises(ValueError):
            set_state(self.library, self.record["id"], ACTIVE, "wapas", "2026-12-27")

    def test_reason_required(self):
        with self.assertRaises(ValueError):
            set_state(self.library, self.record["id"], SUSPENDED, "  ", "2026-12-25")

    def test_unknown_state_raises(self):
        with self.assertRaises(ValueError):
            set_state(self.library, self.record["id"], "paused", "x", "2026-12-25")

    def test_cannot_activate_failed_gate(self):
        failed = make_spec(cost=None, cost_day=None)
        failed_library = self.library.parent / "library_failed"
        publish_strategy(failed, failed_library)
        with self.assertRaises(ValueError):
            set_state(failed_library, failed["id"], ACTIVE, "activate", "2026-12-25")

    def test_missing_strategy_raises(self):
        with self.assertRaises(FileNotFoundError):
            set_state(self.library, "strat_nope", RETIRED, "x", "2026-12-25")


class TestLibraryBuild(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.library = self.root / "library"

    def tearDown(self):
        self.tmp.cleanup()

    def test_real_capture_library_is_empty_with_reason(self):
        index, built = build_library(REGISTRY, VALIDATION, COST, self.library, AS_OF)
        self.assertEqual(built, [])
        self.assertEqual(index["total"], 0)
        self.assertEqual(index["library_state"], "empty")
        self.assertEqual(index["counts"], {"active": 0, "suspended": 0, "retired": 0})
        self.assertEqual(index["registered"]["total"], 33)
        self.assertEqual(index["registered"]["by_status"]["proposed"], 26)
        self.assertEqual(index["registered"]["by_status"]["rejected"], 2)
        self.assertEqual(index["registered"]["by_status"]["blocked"], 5)
        self.assertEqual(index["validation"]["records"], 33)
        self.assertEqual(
            index["validation"]["by_verdict"],
            {"validated": 0, "rejected": 8, "thin": 10, "unavailable": 15},
        )
        self.assertEqual(index["validation"]["validated_ids"], [])
        self.assertIn("0 validated hypotheses", index["reason"])
        self.assertIn("rejected=8", index["reason"])
        self.assertIn("library/<strategy_id>.json", index["how_to_add"]["library_path"])
        self.assertEqual(len(index["how_to_add"]["steps"]), 4)
        validate(stamp(index, STRATEGY_LIBRARY_INDEX))
        on_disk = read_json(self.library / "index.json")
        validate(on_disk)
        self.assertEqual(on_disk["schema"], STRATEGY_LIBRARY_INDEX)
        self.assertEqual(list(self.library.glob("strat_*.json")), [])

    def test_validation_before_capture_date_is_empty(self):
        index, _ = build_library(REGISTRY, VALIDATION, COST, self.library, "2026-12-19")
        self.assertEqual(index["validation"]["records"], 0)
        self.assertEqual(index["registered"]["total"], 0)
        self.assertEqual(index["library_state"], "empty")
        self.assertIn("0 validation records", index["reason"])

    def test_registry_created_after_as_of_is_not_visible(self):
        index, _ = build_library(REGISTRY, VALIDATION, COST, self.library, "2026-12-23")
        self.assertEqual(index["registered"]["total"], 0)
        self.assertEqual(index["validation"]["records"], 33)
        self.assertEqual(index["library_state"], "empty")

    def _write_workspace(self, hypothesis, validation, cost, day=VAL_DAY):
        registry = self.root / "registry"
        validation_dir = self.root / "validation"
        cost_dir = self.root / "cost"
        write_json(registry / f"{hypothesis['id']}.json", hypothesis)
        write_json(validation_dir / hypothesis["id"] / f"{day}.json", validation)
        if cost:
            instrument = hypothesis["instrument"]
            write_json(cost_dir / instrument / f"{day}.json", cost)
        return registry, validation_dir, cost_dir

    def test_validated_hypothesis_builds_active_spec(self):
        registry, validation_dir, cost_dir = self._write_workspace(
            real_hypothesis(), validated_validation(), real_cost()
        )
        index, built = build_library(
            registry, validation_dir, cost_dir, self.library, AS_OF
        )
        self.assertEqual(index["total"], 1)
        self.assertEqual(index["library_state"], "populated")
        self.assertEqual(index["counts"], {"active": 1, "suspended": 0, "retired": 0})
        self.assertEqual(index["strategies"][0]["id"], f"strat_{HYP_ID}")
        on_disk = read_json(self.library / f"strat_{HYP_ID}.json")
        self.assertEqual(on_disk["state"], ACTIVE)
        self.assertEqual(on_disk["evidence"]["verdict"], "validated")
        validate(on_disk)
        validate(stamp(index, STRATEGY_LIBRARY_INDEX))

    def test_only_validated_hypotheses_are_promoted(self):
        registry, validation_dir, cost_dir = self._write_workspace(
            real_hypothesis(), validated_validation(), real_cost()
        )
        other_id = "xauusd_1w_reversal_two_sided"
        other_hyp = read_json(REGISTRY / f"{other_id}.json")
        other_val = read_json(VALIDATION / other_id / f"{VAL_DAY}.json")
        write_json(registry / f"{other_id}.json", other_hyp)
        write_json(validation_dir / other_id / f"{VAL_DAY}.json", other_val)
        write_json(cost_dir / "XAUUSD" / f"{VAL_DAY}.json", real_cost("XAUUSD"))
        index, built = build_library(
            registry, validation_dir, cost_dir, self.library, AS_OF
        )
        self.assertEqual(index["total"], 1)
        self.assertEqual([record["id"] for record in built], [f"strat_{HYP_ID}"])

    def test_missing_cost_record_suspends(self):
        registry, validation_dir, cost_dir = self._write_workspace(
            real_hypothesis(), validated_validation(), None
        )
        index, built = build_library(
            registry, validation_dir, cost_dir, self.library, AS_OF
        )
        self.assertEqual(index["total"], 1)
        self.assertEqual(index["counts"], {"active": 0, "suspended": 1, "retired": 0})
        self.assertEqual(built[0]["state"], SUSPENDED)
        self.assertIn("cost", built[0]["state_reason"])

    def test_rebuild_is_idempotent(self):
        registry, validation_dir, cost_dir = self._write_workspace(
            real_hypothesis(), validated_validation(), real_cost()
        )
        build_library(registry, validation_dir, cost_dir, self.library, AS_OF)
        index, built = build_library(registry, validation_dir, cost_dir, self.library, AS_OF)
        self.assertEqual(index["total"], 1)
        self.assertEqual(built[0]["version"], 1)
        self.assertEqual(len(built[0]["state_history"]), 1)


class TestRealCapture(unittest.TestCase):
    def test_real_validation_captures_have_zero_validated(self):
        files = sorted(VALIDATION.glob("*/*.json"))
        self.assertEqual(len(files), 33)
        verdicts = {}
        for path in files:
            verdict = read_json(path)["verdict"]
            verdicts[verdict] = verdicts.get(verdict, 0) + 1
        self.assertNotIn("validated", verdicts)
        self.assertEqual(verdicts, {"rejected": 8, "thin": 10, "unavailable": 15})

    def test_real_registry_has_no_validated_hypothesis(self):
        statuses = {}
        for path in sorted(REGISTRY.glob("*.json")):
            if path.name == "index.json":
                continue
            status = read_json(path)["status"]
            statuses[status] = statuses.get(status, 0) + 1
        self.assertEqual(statuses, {"proposed": 26, "rejected": 2, "blocked": 5})
        self.assertNotIn("validated", statuses)

    def test_real_eurusd_1w_capture_builds_with_real_cost(self):
        record = make_spec()
        self.assertEqual(record["state"], ACTIVE)
        cost = record["cost_assumption"]
        self.assertEqual(cost["record"], "07_strategy/06_cost_model/cost/EURUSD/2026-12-20.json")
        self.assertEqual(cost["estimated"], True)
        self.assertEqual(cost["sides"]["long"]["round_trip_bps"], 5.7408)
        self.assertEqual(cost["sides"]["short"]["round_trip_bps"], 2.0)
        self.assertEqual(cost["sides"]["long"]["min_edge_bps"], 7.176)
        self.assertEqual(cost["sides"]["short"]["min_edge_bps"], 2.5)
        evidence = record["evidence"]
        self.assertEqual(evidence["tests_family"], 33)
        self.assertEqual(evidence["data_through"], "2026-12-18")
        self.assertEqual(evidence["metrics"]["cost_bps_round_trip_median"], 5.74)
        self.assertEqual(record["sizing_model"]["implemented"], False)
        validate(stamp(record, STRATEGY_SPEC))


if __name__ == "__main__":
    unittest.main()
