"""Tests for 09_learning_eval/06_retraining_queue.

Things that matter most:

    * deterministic ids — trigger / candidate / promotion ids are canonical digests
    * shadow delta computed first — missing champion / metric / data -> shadow.ok false,
      champion_delta null, no invented number
    * human approval is a hard gate — llm/agent/auto/system/bot/strategy/model rejected,
      future-dated approval rejected, reject decision -> rejected
    * Layer 10 boundary — a gate-passing candidate without a registry record is
      promotion status `unavailable`, never promoted
    * rollback pointer + champion_before/after on a promotion record
    * immutable candidates/promotions — differing collision refused
    * no look-ahead — sources and training windows after as_of are ignored
    * real capture today: 0 triggers -> queue_empty, 0 candidates, 0 promotions
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "09_learning_eval" / "06_retraining_queue"))

from records import (  # noqa: E402
    NULLABLE_BY_SCHEMA,
    RETRAIN_CANDIDATE,
    RETRAIN_PROMOTION,
    RETRAIN_QUEUE,
    SCHEMAS,
    stamp,
    validate,
)
from retraining_queue import (  # noqa: E402
    CANDIDATE_KINDS,
    CANDIDATE_STATUSES,
    LIMITS,
    PROMOTION_STATUSES,
    TRIGGER_TYPES,
    RetrainError,
    RetrainingSpec,
    build_candidate,
    build_queue,
    build_training_window,
    build_trigger,
    canonical_json,
    check_conflicts,
    collect_triggers,
    compute_shadow,
    evaluate_promotion,
    is_human_actor,
    load_approvals,
    load_candidates,
    load_promotions,
    load_state,
    make_candidate_id,
    make_promotion_id,
    make_trigger_id,
    manual_trigger_from_request,
    resolve_candidate_metric,
    resolve_champion,
    validate_approval,
    validate_manual_request,
    write_candidate,
    write_immutable,
    write_promotion,
    write_queue,
)

COMPONENT = APEX / "09_learning_eval" / "06_retraining_queue"
RUN_TOOL = APEX / "_tools" / "run_retraining_queue.py"


def run_tool(args, cwd=None):
    return subprocess.run(
        [sys.executable, str(RUN_TOOL)] + list(args),
        cwd=str(cwd or APEX),
        capture_output=True,
        text=True,
    )


def candidate_feed(tmpdir, payload):
    path = Path(tmpdir) / "candidate.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def approval_feed(tmpdir, payload, name="approval.json"):
    path = Path(tmpdir) / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def make_state(champion_metric=100.0, candidate_metric=120.0, registry=False, champion=True):
    strategies = {}
    if champion:
        strategies["strat-eurusd"] = {
            "row": {
                "id": "strat-eurusd",
                "version": 1,
                "state": "active",
                "instrument": "EURUSD",
                "horizon": "1w",
                "hypothesis_ids": ["hyp-eurusd"],
            },
            "record": {"id": "strat-eurusd", "metrics": {"net_edge_bps": champion_metric}},
            "path": "07_strategy/04_strategy_library/library/strat-eurusd.json",
        }
    replay = {
        "replay_id": "replay-cand",
        "strategy_id": "cand-strategy",
        "hypothesis_id": "cand-hyp",
        "as_of": "2026-12-20",
        "status": "completed",
        "metrics": {"net_edge_bps": candidate_metric},
        "_path": "09_learning_eval/03_backtest_replay/replays/replay-cand.json",
    }
    model_registry = None
    if registry:
        model_registry = {
            "models": [
                {
                    "model_id": "strat-eurusd",
                    "version": 1,
                    "metrics": {"net_edge_bps": champion_metric},
                }
            ]
        }
    return {
        "drift": [],
        "decay": [],
        "questions": [],
        "strategies": strategies,
        "model_registry": model_registry,
        "model_registry_available": bool(registry),
        "replays_by_id": {"replay-cand": replay},
        "replays_by_strategy": {},
        "eval_runs": {},
        "problems": [],
    }


def manual_trigger(day="2026-12-29"):
    return build_trigger(
        "manual",
        "manual:test#m1",
        "m1",
        "EURUSD",
        "manual retraining request",
        "medium",
        "strategy",
        day,
    )


def candidate_request(**overrides):
    request = {
        "kind": "strategy",
        "instrument": "EURUSD",
        "horizon": "1w",
        "strategy_id": "strat-eurusd",
        "replay_id": "replay-cand",
        "config": {"test": True},
        "reason": "test candidate",
    }
    request.update(overrides)
    return request


class SchemaTests(unittest.TestCase):
    def test_schemas_registered(self):
        self.assertIn(RETRAIN_QUEUE, SCHEMAS)
        self.assertIn(RETRAIN_CANDIDATE, SCHEMAS)
        self.assertIn(RETRAIN_PROMOTION, SCHEMAS)
        self.assertIn("queue_hash", SCHEMAS[RETRAIN_QUEUE])
        self.assertIn("shadow", SCHEMAS[RETRAIN_CANDIDATE])
        for key in ("candidate_id", "champion_version", "training_window", "shadow", "status", "rollback_ref"):
            self.assertIn(key, SCHEMAS[RETRAIN_CANDIDATE])
        for key in ("promotion_id", "approved_by", "approved_at", "champion_before", "champion_after", "rollback"):
            self.assertIn(key, SCHEMAS[RETRAIN_PROMOTION])

    def test_nullable_fields(self):
        self.assertTrue({"instrument", "champion_version", "approval", "rollback_ref", "trigger"} <= NULLABLE_BY_SCHEMA[RETRAIN_CANDIDATE])
        self.assertTrue({"approved_by", "champion_before", "champion_after", "rollback"} <= NULLABLE_BY_SCHEMA[RETRAIN_PROMOTION])

    def test_validate_rejects_missing_field(self):
        state = make_state()
        candidate = build_candidate(candidate_request(), manual_trigger(), state, "2026-12-29", APEX)
        stripped = dict(candidate)
        stripped.pop("candidate_id")
        with self.assertRaises(ValueError):
            validate(stripped)

    def test_stamp_unknown_schema_raises(self):
        with self.assertRaises(ValueError):
            stamp({"a": 1}, "apex.retrain.unknown/v1")

    def test_contract_enums(self):
        self.assertEqual(tuple(TRIGGER_TYPES), ("drift", "decay", "research", "manual"))
        self.assertEqual(tuple(CANDIDATE_KINDS), ("strategy", "model"))
        self.assertIn("awaiting_approval", CANDIDATE_STATUSES)
        self.assertIn("approved", CANDIDATE_STATUSES)
        self.assertIn("promoted", PROMOTION_STATUSES)
        self.assertIn("unavailable", PROMOTION_STATUSES)


class IdTests(unittest.TestCase):
    def test_trigger_id_deterministic(self):
        a = make_trigger_id("drift", "alerts/2026-12-29.jsonl#a1", "EURUSD", "Drift on EURUSD")
        b = make_trigger_id("drift", "alerts/2026-12-29.jsonl#a1", "EURUSD", "  Drift   on EURUSD ")
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("trg-"))

    def test_candidate_id_deterministic(self):
        a = make_candidate_id("strategy", "EURUSD", "1w", "strat-1", "abc", "2026-12-29", "deadbeef")
        b = make_candidate_id("strategy", "EURUSD", "1w", "strat-1", "abc", "2026-12-29", "deadbeef")
        self.assertEqual(a, b)
        c = make_candidate_id("strategy", "EURUSD", "1w", "strat-1", "abc", "2026-12-29", "cafebabe")
        self.assertNotEqual(a, c)

    def test_promotion_id_deterministic_and_changes_with_actor(self):
        a = make_promotion_id("rc-1", "abubakar", "2026-12-29", "approve")
        b = make_promotion_id("rc-1", "abubakar", "2026-12-29", "approve")
        c = make_promotion_id("rc-1", "other", "2026-12-29", "approve")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertTrue(a.startswith("prom-"))


class HumanActorTests(unittest.TestCase):
    def test_human_actors_accepted(self):
        for actor in ("abubakar", "human:abubakar", "Human:Abubakar"):
            self.assertTrue(is_human_actor(actor), actor)

    def test_non_human_actors_rejected(self):
        for actor in ("llm", "llm:gpt", "agent:judge", "auto", "system", "bot", "strategy:x", "model:v1", "capy", "particle-1"):
            self.assertFalse(is_human_actor(actor), actor)

    def test_blank_and_non_string_rejected(self):
        self.assertFalse(is_human_actor(""))
        self.assertFalse(is_human_actor(None))
        self.assertFalse(is_human_actor(123))


class TrainingWindowTests(unittest.TestCase):
    def test_real_bars_window(self):
        window = build_training_window(APEX, "EURUSD", None, "2026-12-18", "2026-12-29")
        self.assertEqual(window["rows"], 1500)
        self.assertEqual(window["start"], "2022-03-02")
        self.assertEqual(window["end"], "2026-12-18")
        self.assertEqual(len(window["data_hash"]), 64)

    def test_window_is_point_in_time(self):
        window = build_training_window(APEX, "EURUSD", None, "2026-12-17", "2026-12-29")
        self.assertEqual(window["rows"], 1499)
        self.assertEqual(window["end"], "2026-12-17")

    def test_window_look_ahead_refused(self):
        window = build_training_window(APEX, "EURUSD", None, "2026-12-30", "2026-12-29")
        self.assertEqual(window["rows"], 0)
        self.assertIsNone(window["data_hash"])
        self.assertEqual(window["reason"], "training_window_look_ahead")

    def test_missing_instrument_data(self):
        window = build_training_window(APEX, "NZDJPY", None, "2026-12-29", "2026-12-29")
        self.assertEqual(window["rows"], 0)
        self.assertIsNone(window["data_hash"])
        self.assertEqual(window["reason"], "training_data_unavailable")


class ShadowTests(unittest.TestCase):
    def test_shadow_delta_computed_first(self):
        state = make_state(champion_metric=100.0, candidate_metric=120.0)
        candidate = build_candidate(candidate_request(), manual_trigger(), state, "2026-12-29", APEX)
        self.assertTrue(candidate["shadow"]["ok"])
        self.assertEqual(candidate["shadow"]["champion_delta"], 20.0)
        self.assertEqual(candidate["shadow"]["metric"], "net_edge_bps")
        self.assertEqual(candidate["shadow"]["metrics"], {"candidate": 120.0, "champion": 100.0})
        self.assertEqual(candidate["status"], "awaiting_approval")
        self.assertEqual(candidate["candidate_id"][:3], "rc-")

    def test_delta_below_threshold_not_promotable(self):
        state = make_state(champion_metric=100.0, candidate_metric=90.0)
        candidate = build_candidate(candidate_request(), manual_trigger(), state, "2026-12-29", APEX)
        self.assertFalse(candidate["shadow"]["ok"])
        self.assertEqual(candidate["shadow"]["champion_delta"], -10.0)
        self.assertEqual(candidate["status"], "shadow_evaluated")
        self.assertIn("champion_delta_below_threshold", candidate["gate"]["blocked_by"])

    def test_threshold_strictly_greater(self):
        state = make_state(champion_metric=100.0, candidate_metric=110.0)
        spec = RetrainingSpec(threshold=10.0)
        candidate = build_candidate(candidate_request(), manual_trigger(), state, "2026-12-29", APEX, spec)
        self.assertFalse(candidate["shadow"]["ok"])
        self.assertEqual(candidate["status"], "shadow_evaluated")

    def test_missing_champion_blocks(self):
        state = make_state(champion=False)
        candidate = build_candidate(candidate_request(), manual_trigger(), state, "2026-12-29", APEX)
        self.assertIsNone(candidate["champion_version"])
        self.assertFalse(candidate["shadow"]["ok"])
        self.assertIsNone(candidate["shadow"]["champion_delta"])
        self.assertEqual(candidate["shadow"]["reason"], "champion_unavailable")
        self.assertEqual(candidate["status"], "blocked")
        self.assertIn("champion_unavailable", candidate["gate"]["blocked_by"])

    def test_missing_metric_no_number_invented(self):
        state = make_state(champion_metric=100.0)
        request = candidate_request()
        request.pop("replay_id")
        candidate = build_candidate(request, manual_trigger(), state, "2026-12-29", APEX)
        self.assertFalse(candidate["eval_result"]["available"])
        self.assertIsNone(candidate["shadow"]["champion_delta"])
        self.assertIsNone(candidate["shadow"]["metrics"]["candidate"])
        self.assertEqual(candidate["status"], "blocked")

    def test_missing_training_data_blocks(self):
        state = make_state()
        request = candidate_request(instrument="NZDJPY")
        candidate = build_candidate(request, manual_trigger(), state, "2026-12-29", APEX)
        self.assertEqual(candidate["training_window"]["rows"], 0)
        self.assertIn("training_data_unavailable", candidate["gate"]["blocked_by"])
        self.assertEqual(candidate["status"], "blocked")

    def test_resolve_candidate_metric_replay_not_found(self):
        state = make_state()
        result = resolve_candidate_metric({"replay_id": "missing"}, state, "2026-12-29")
        self.assertFalse(result["available"])
        self.assertEqual(result["reason"], "replay_not_found")
        self.assertIsNone(result["value"])

    def test_resolve_champion_model_registry(self):
        state = make_state(registry=True)
        champion = resolve_champion(state, "model", model_id="strat-eurusd")
        self.assertIsNotNone(champion)
        self.assertEqual(champion["kind"], "model_registry")
        self.assertIsNone(resolve_champion(state, "model", model_id="other"))
        self.assertIsNone(resolve_champion(make_state(champion=False), "strategy", strategy_id="strat-eurusd"))


class GateTests(unittest.TestCase):
    def setUp(self):
        self.state = make_state(champion_metric=100.0, candidate_metric=120.0)
        self.candidate = build_candidate(candidate_request(), manual_trigger(), self.state, "2026-12-29", APEX)

    def approval(self, **overrides):
        record = {
            "candidate_id": self.candidate["candidate_id"],
            "approved_by": "human:abubakar",
            "approved_at": "2026-12-29",
            "decision": "approve",
            "reason": "looks good",
        }
        record.update(overrides)
        return record

    def test_no_approval_leaves_awaiting_approval(self):
        promotion, updated = evaluate_promotion(self.candidate, None, self.state, "2026-12-29")
        self.assertIsNone(promotion)
        self.assertEqual(self.candidate["status"], "awaiting_approval")
        self.assertEqual(updated, self.candidate)

    def test_human_approve_without_registry_is_unavailable(self):
        approval = validate_approval(self.approval(), "2026-12-29")
        promotion, updated = evaluate_promotion(self.candidate, approval, self.state, "2026-12-29")
        self.assertEqual(promotion["status"], "unavailable")
        self.assertEqual(promotion["gate"]["blocked_by"], ["layer10_registry_present"])
        self.assertEqual(updated["status"], "blocked")
        self.assertEqual(updated["reason"], "layer10_registry_unavailable")

    def test_full_gate_promotes_with_rollback(self):
        state = make_state(champion_metric=100.0, candidate_metric=120.0, registry=True)
        candidate = build_candidate(candidate_request(), manual_trigger(), state, "2026-12-29", APEX)
        approval = validate_approval(self.approval(candidate_id=candidate["candidate_id"]), "2026-12-29")
        promotion, updated = evaluate_promotion(candidate, approval, state, "2026-12-29")
        self.assertEqual(promotion["status"], "promoted")
        self.assertTrue(promotion["gate"]["passed"])
        self.assertEqual(updated["status"], "approved")
        self.assertEqual(promotion["champion_before"]["version"], "strat-eurusd@v1")
        self.assertEqual(promotion["champion_after"]["version"], candidate["version"])
        self.assertEqual(promotion["rollback"]["previous_version"], "strat-eurusd@v1")
        self.assertIsNotNone(promotion["approved_by"])
        self.assertIsNotNone(promotion["approved_at"])

    def test_reject_decision_is_rejected(self):
        state = make_state(registry=True)
        approval = validate_approval(self.approval(decision="reject"), "2026-12-29")
        promotion, updated = evaluate_promotion(self.candidate, approval, state, "2026-12-29")
        self.assertEqual(promotion["status"], "rejected")
        self.assertEqual(updated["status"], "rejected")
        self.assertEqual(promotion["champion_after"], promotion["champion_before"])

    def test_non_human_approval_refused_by_validation(self):
        with self.assertRaises(RetrainError):
            validate_approval(self.approval(approved_by="llm:gpt"), "2026-12-29")
        with self.assertRaises(RetrainError):
            validate_approval(self.approval(approved_by="agent:judge"), "2026-12-29")

    def test_non_human_approval_fails_gate_even_if_unvalidated(self):
        state = make_state(registry=True)
        raw = self.approval(approved_by="auto")
        promotion, updated = evaluate_promotion(self.candidate, raw, state, "2026-12-29")
        self.assertEqual(promotion["status"], "blocked")
        self.assertIn("approval_human", promotion["gate"]["blocked_by"])
        self.assertEqual(updated["status"], "blocked")

    def test_future_approval_refused(self):
        with self.assertRaises(RetrainError):
            validate_approval(self.approval(approved_at="2026-12-30"), "2026-12-29")

    def test_future_approval_fails_gate_if_unvalidated(self):
        state = make_state(registry=True)
        raw = self.approval(approved_at="2026-12-30")
        promotion, _updated = evaluate_promotion(self.candidate, raw, state, "2026-12-29")
        self.assertEqual(promotion["status"], "blocked")
        self.assertIn("approval_not_future", promotion["gate"]["blocked_by"])

    def test_gate_still_refuses_when_shadow_failed(self):
        state = make_state(champion_metric=100.0, candidate_metric=90.0, registry=True)
        candidate = build_candidate(candidate_request(), manual_trigger(), state, "2026-12-29", APEX)
        approval = validate_approval(self.approval(candidate_id=candidate["candidate_id"]), "2026-12-29")
        promotion, updated = evaluate_promotion(candidate, approval, state, "2026-12-29")
        self.assertEqual(promotion["status"], "blocked")
        self.assertIn("shadow_ok", promotion["gate"]["blocked_by"])
        self.assertEqual(updated["status"], "blocked")

    def test_approval_validation_requires_fields(self):
        with self.assertRaises(RetrainError):
            validate_approval({"candidate_id": "", "approved_by": "a", "decision": "approve"}, "2026-12-29")
        with self.assertRaises(RetrainError):
            validate_approval({"candidate_id": "rc-1", "approved_by": "a", "decision": "maybe"}, "2026-12-29")


class TriggerTests(unittest.TestCase):
    def test_manual_trigger_and_dedupe(self):
        item = {"kind": "strategy", "instrument": "eurusd", "reason": "retrain after decay"}
        trigger = manual_trigger_from_request(item, "feed.json", "2026-12-29")
        self.assertEqual(trigger["type"], "manual")
        self.assertEqual(trigger["instrument"], "EURUSD")
        self.assertIn("trg-", trigger["trigger_id"])

    def test_manual_trigger_validation(self):
        with self.assertRaises(RetrainError):
            manual_trigger_from_request({"kind": "bogus", "instrument": "EURUSD"}, "f", "2026-12-29")
        with self.assertRaises(RetrainError):
            manual_trigger_from_request({"kind": "strategy"}, "f", "2026-12-29")
        with self.assertRaises(RetrainError):
            validate_manual_request({"kind": "strategy", "instrument": "EURUSD", "eval": {"metric": "x"}})

    def test_drift_alert_triggers_only_on_alert_or_review(self):
        alert = {
            "alert_id": "a1",
            "as_of": "2026-12-29",
            "instrument": "EURUSD",
            "level": "alert",
            "affected_components": ["06.09_calibration"],
            "action": "review_retraining",
            "reason": "calibration drift",
        }
        state = {"drift": [(alert, APEX / "09_learning_eval" / "04_drift_detection" / "alerts" / "2026-12-29.jsonl")],
                 "decay": [], "questions": []}
        triggers = collect_triggers(state, "2026-12-29", APEX)
        self.assertEqual(len(triggers), 1)
        self.assertEqual(triggers[0]["type"], "drift")
        self.assertEqual(triggers[0]["kind"], "model")
        watch = dict(alert, level="watch", action="notify")
        state["drift"] = [(watch, state["drift"][0][1])]
        self.assertEqual(collect_triggers(state, "2026-12-29", APEX), [])

    def test_decay_signal_triggers_only_when_decaying(self):
        signal = {"monitor_id": "m1", "as_of": "2026-12-29", "instrument": "EURUSD", "strategy_id": "s1", "status": "decaying"}
        state = {"drift": [], "decay": [(signal, APEX / "09_learning_eval" / "05_decay_monitor" / "decay" / "2026-12-29.json")],
                 "questions": []}
        triggers = collect_triggers(state, "2026-12-29", APEX)
        self.assertEqual(len(triggers), 1)
        self.assertEqual(triggers[0]["type"], "decay")
        self.assertEqual(triggers[0]["kind"], "strategy")
        state["decay"] = [(dict(signal, status="stable"), state["decay"][0][1])]
        self.assertEqual(collect_triggers(state, "2026-12-29", APEX), [])

    def test_research_question_requires_explicit_request(self):
        plain = {"question_id": "q-1", "source": "calibration_gap", "question": "why?", "created_as_of": "2026-12-29"}
        state = {"drift": [], "decay": [], "questions": [(plain, APEX / "09_learning_eval" / "10_research_question_queue" / "questions" / "q-1.json")]}
        self.assertEqual(collect_triggers(state, "2026-12-29", APEX), [])
        explicit = dict(plain, source="decay", question="refit after decay")
        state["questions"] = [(explicit, state["questions"][0][1])]
        triggers = collect_triggers(state, "2026-12-29", APEX)
        self.assertEqual(len(triggers), 1)
        self.assertEqual(triggers[0]["type"], "research")


class QueueTests(unittest.TestCase):
    def test_empty_queue(self):
        queue = build_queue([], [], "2026-12-29")
        validate(queue)
        self.assertEqual(queue["status"], "queue_empty")
        self.assertEqual(queue["counts"]["triggers"], 0)
        self.assertEqual(queue["counts"]["candidates"], 0)
        self.assertEqual(queue["schema"], RETRAIN_QUEUE)
        self.assertIn("no retraining trigger", queue["reason"])

    def test_queue_with_candidate(self):
        state = make_state()
        trigger = manual_trigger()
        candidate = build_candidate(candidate_request(), trigger, state, "2026-12-29", APEX)
        queue = build_queue([trigger], [candidate], "2026-12-29")
        self.assertEqual(queue["status"], "queued")
        self.assertEqual(queue["counts"]["candidates"], 1)
        self.assertEqual(queue["candidates"][0]["candidate_id"], candidate["candidate_id"])
        self.assertEqual(queue["candidates"][0]["status"], "awaiting_approval")
        self.assertEqual(queue["candidates"][0]["champion_delta"], 20.0)
        self.assertTrue(queue["candidates"][0]["shadow_ok"])


class PersistenceTests(unittest.TestCase):
    def test_write_immutable_and_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "candidates"
            record = {"candidate_id": "rc-1", "schema": RETRAIN_CANDIDATE, "x": 1}
            self.assertEqual(write_immutable(folder, record, "rc-1.json"), "written")
            self.assertEqual(write_immutable(folder, record, "rc-1.json"), "duplicate")
            with self.assertRaises(RetrainError):
                write_immutable(folder, dict(record, x=2), "rc-1.json")

    def test_check_conflicts(self):
        existing = [{"candidate_id": "rc-1", "x": 1}]
        self.assertEqual(check_conflicts(existing, [{"candidate_id": "rc-1", "x": 1}], "candidate"), [])
        self.assertEqual(len(check_conflicts(existing, [{"candidate_id": "rc-1", "x": 2}], "candidate")), 1)

    def test_load_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = make_state(registry=True)
            candidate = build_candidate(candidate_request(), manual_trigger(), state, "2026-12-29", APEX)
            approval = validate_approval(
                {
                    "candidate_id": candidate["candidate_id"],
                    "approved_by": "human:abubakar",
                    "approved_at": "2026-12-29",
                    "decision": "approve",
                },
                "2026-12-29",
            )
            promotion, _ = evaluate_promotion(candidate, approval, state, "2026-12-29")
            write_candidate(Path(tmp) / "candidates", candidate)
            write_promotion(Path(tmp) / "promotions", promotion)
            loaded = load_candidates(Path(tmp) / "candidates")
            loaded_promotions = load_promotions(Path(tmp) / "promotions")
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["candidate_id"], candidate["candidate_id"])
            self.assertEqual(loaded_promotions[0]["promotion_id"], promotion["promotion_id"])

    def test_load_approvals_and_queue_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            approvals_dir = Path(tmp) / "approvals"
            approvals_dir.mkdir()
            (approvals_dir / "rc-1.json").write_text(
                json.dumps({"candidate_id": "rc-1", "approved_by": "human:abubakar", "approved_at": "2026-12-29", "decision": "approve"}),
                encoding="utf-8",
            )
            approvals = load_approvals(approvals_dir)
            self.assertIn("rc-1", approvals)
            queue = build_queue([], [], "2026-12-29")
            path = write_queue(Path(tmp) / "queue", queue)
            self.assertTrue(path.exists())
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["status"], "queue_empty")


class LookAheadTests(unittest.TestCase):
    def test_future_dated_drift_alert_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            alerts_dir = root / "09_learning_eval" / "04_drift_detection" / "alerts"
            alerts_dir.mkdir(parents=True)
            alert = {
                "alert_id": "a-future",
                "as_of": "2026-12-30",
                "instrument": "EURUSD",
                "level": "alert",
                "action": "review_retraining",
                "reason": "future drift",
            }
            (alerts_dir / "2026-12-30.jsonl").write_text(json.dumps(alert) + "\n", encoding="utf-8")
            before = load_state(root, "2026-12-29")
            self.assertEqual(before["drift"], [])
            self.assertEqual(collect_triggers(before, "2026-12-29", root), [])
            after = load_state(root, "2026-12-30")
            self.assertEqual(len(after["drift"]), 1)
            self.assertEqual(len(collect_triggers(after, "2026-12-30", root)), 1)

    def test_future_replay_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            replay_dir = root / "09_learning_eval" / "03_backtest_replay" / "replays"
            replay_dir.mkdir(parents=True)
            replay = {
                "replay_id": "r-future",
                "strategy_id": "s1",
                "as_of": "2026-12-30",
                "status": "completed",
                "metrics": {"net_edge_bps": 50.0},
            }
            (replay_dir / "r-future.json").write_text(json.dumps(replay), encoding="utf-8")
            self.assertEqual(load_state(root, "2026-12-29")["replays_by_id"], {})
            self.assertIn("r-future", load_state(root, "2026-12-30")["replays_by_id"])


class RealCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.day = "2026-12-29"
        cls.state = load_state(APEX, cls.day)
        cls.triggers = collect_triggers(cls.state, cls.day, APEX)

    def test_state_loads_real_sources(self):
        self.assertEqual(self.state["problems"], [])
        self.assertEqual(len(self.state["questions"]), 31)
        self.assertEqual(len(self.state["replays_by_id"]), 2)
        self.assertEqual(self.state["strategies"], {})
        self.assertFalse(self.state["model_registry_available"])

    def test_no_retraining_trigger_today(self):
        self.assertEqual(self.triggers, [])

    def test_queue_is_empty_today(self):
        queue = build_queue(self.triggers, [], self.day)
        validate(queue)
        self.assertEqual(queue["status"], "queue_empty")
        self.assertEqual(queue["counts"]["triggers"], 0)
        self.assertEqual(queue["counts"]["candidates"], 0)
        self.assertEqual(queue["counts"]["by_status"], {})

    def test_real_run_tool_empty(self):
        res = run_tool(["--date", self.day, "--no-write"])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("status queue_empty", res.stdout)
        self.assertIn("triggers 0 | candidates 0", res.stdout)
        self.assertIn("queue_empty:", res.stdout)

    def test_real_run_writes_into_temp_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = run_tool(["--date", self.day, "--out-dir", tmp])
            self.assertEqual(res.returncode, 0, res.stderr)
            queue_path = Path(tmp) / "queue" / f"{self.day}.json"
            self.assertTrue(queue_path.exists())
            queue = json.loads(queue_path.read_text(encoding="utf-8"))
            validate(queue)
            self.assertEqual(queue["status"], "queue_empty")


class RunToolTests(unittest.TestCase):
    def test_manual_candidate_blocks_without_champion_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = candidate_feed(
                tmp,
                {
                    "kind": "strategy",
                    "instrument": "EURUSD",
                    "horizon": "1w",
                    "config": {"note": "manual"},
                    "eval": {"metric": "net_edge_bps", "value": 12.0},
                    "reason": "manual retraining request",
                },
            )
            args = ["--date", "2026-12-29", "--out-dir", tmp, "--candidate", str(feed)]
            first = run_tool(args)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn("candidate(s) written +1", first.stdout)
            self.assertIn("status blocked", first.stdout)
            candidates = list((Path(tmp) / "candidates").glob("*.json"))
            self.assertEqual(len(candidates), 1)
            record = json.loads(candidates[0].read_text(encoding="utf-8"))
            validate(record)
            self.assertEqual(record["schema"], RETRAIN_CANDIDATE)
            self.assertEqual(record["training_window"]["rows"], 1500)
            self.assertEqual(record["shadow"]["reason"], "champion_unavailable")
            self.assertIsNone(record["shadow"]["champion_delta"])
            self.assertEqual(len(list((Path(tmp) / "promotions").glob("*.json"))), 0)
            second = run_tool(args)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn("candidate(s) written +0 | 1 duplicate(s) skipped", second.stdout)

    def test_bad_candidate_feed_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = candidate_feed(tmp, {"kind": "bogus", "instrument": "EURUSD"})
            res = run_tool(["--date", "2026-12-29", "--out-dir", tmp, "--candidate", str(feed)])
            self.assertEqual(res.returncode, 2)
            self.assertFalse((Path(tmp) / "candidates").exists())

    def test_bad_threshold_and_date_exit_2(self):
        res = run_tool(["--date", "2026-12-29", "--threshold", "-1", "--no-write"])
        self.assertEqual(res.returncode, 2)
        res = run_tool(["--date", "not-a-date", "--no-write"])
        self.assertEqual(res.returncode, 2)

    def test_non_human_approval_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            approval = approval_feed(
                tmp,
                {"candidate_id": "rc-1", "approved_by": "llm:gpt", "approved_at": "2026-12-29", "decision": "approve"},
            )
            res = run_tool(["--date", "2026-12-29", "--out-dir", tmp, "--approval", str(approval)])
            self.assertEqual(res.returncode, 2)
            self.assertFalse((Path(tmp) / "promotions").exists())

    def test_future_approval_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            approval = approval_feed(
                tmp,
                {"candidate_id": "rc-1", "approved_by": "human:abubakar", "approved_at": "2026-12-30", "decision": "approve"},
            )
            res = run_tool(["--date", "2026-12-29", "--out-dir", tmp, "--approval", str(approval)])
            self.assertEqual(res.returncode, 2)

    def test_no_write_does_not_create_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = run_tool(["--date", "2026-12-29", "--out-dir", tmp, "--no-write"])
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse((Path(tmp) / "queue").exists())


class RealQueueFileTests(unittest.TestCase):
    def test_component_queue_file_if_present(self):
        path = COMPONENT / "queue" / "2026-12-29.json"
        if not path.exists():
            self.skipTest("real queue file not written yet")
        record = json.loads(path.read_text(encoding="utf-8"))
        validate(record)
        self.assertEqual(record["schema"], RETRAIN_QUEUE)
        self.assertEqual(record["as_of"], "2026-12-29")


if __name__ == "__main__":
    unittest.main()
