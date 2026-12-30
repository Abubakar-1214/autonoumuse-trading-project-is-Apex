"""Tests for 08_risk_execution/09_mode_gate.

Ahem baatein:

    * default paper: mode record missing/corrupt -> paper; live kabhi default nahi
    * live_allowed sirf tab jab mode micro_live/live ho aur saare live checks pass hon;
      koi bhi unavailable -> live_allowed false (fail-closed)
    * arm insaan ka ho, digest match kare, armed_at fresh ho, mode match kare
    * HITL confirmation order digest se pinned aur TTL ke andar ho
    * micro_live lot cap enforce; live par cap nahi
    * promotion evidence missing -> promotion_unavailable; evidence poora -> eligible
    * record apex.mode.gate/v1 schema se validate hota hai
    * real captures: library_state empty, broker config mein trade_allowed field nahi
"""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "09_mode_gate"))

from records import MODE_GATE, SCHEMAS, publish_one, validate  # noqa: E402
from mode_gate import (  # noqa: E402
    LIVE,
    MICRO_LIVE,
    PAPER,
    REASON_CODES,
    ModeGateSpec,
    arm_digest,
    gate_state,
    is_human_actor,
    library_context,
    library_valid,
    make_arm,
    promotion_block,
)

AS_OF = "2026-12-24T21:00:00Z"
ARMED_AT = "2026-12-24T19:00:00Z"
ORDER_DIGEST = "ord-abc123"


def micro_arm(**overrides):
    arm = make_arm(MICRO_LIVE, "abubakar", ARMED_AT, "paper evidence ok")
    arm.update(overrides)
    return arm


def valid_request(**overrides):
    req = {"order_digest": ORDER_DIGEST, "lots": 0.01, "intent_decision": "propose"}
    req.update(overrides)
    return req


def valid_confirmation(**overrides):
    rec = {
        "order_id": "ord-1",
        "order_digest": ORDER_DIGEST,
        "confirmed_by": "abubakar",
        "confirmed_at": "2026-12-24T20:50:00Z",
        "expires_at": "2026-12-24T21:05:00Z",
        "decision": "approve",
        "note": "",
        "mode": MICRO_LIVE,
    }
    rec.update(overrides)
    return rec


def kill_clear():
    return {"available": True, "armed": False, "status": "clear", "trigger": None}


def kill_armed():
    return {"available": True, "armed": True, "status": "armed", "trigger": "manual"}


def library_populated():
    return {
        "library_state": "active",
        "total": 1,
        "counts": {"active": 1, "suspended": 0, "retired": 0},
        "validation": {"validated_ids": ["H-001"]},
    }


def library_empty():
    return {
        "library_state": "empty",
        "total": 0,
        "counts": {"active": 0, "suspended": 0, "retired": 0},
        "validation": {"validated_ids": []},
    }


def broker_on():
    return {"trade_allowed": True, "observed_at": "2026-12-24T20:00:00Z", "source": "test"}


def account_ok():
    return {"available": True, "equity": 10000.0, "as_of": "2026-12-24"}


def margin_ok():
    return {"available": True, "as_of": "2026-12-24"}


def evidence_ok(**overrides):
    ev = {
        "available": True,
        "paper_trades": 25,
        "live_trades": 0,
        "kill_switch_trips": 0,
        "reconciliation_clean": True,
    }
    ev.update(overrides)
    return ev


def live_kwargs(mode=MICRO_LIVE, arm=None):
    return {
        "mode_record": {"mode": mode, "arm": arm if arm is not None else micro_arm()},
        "request": valid_request(),
        "confirmation": valid_confirmation(),
        "kill_switch": kill_clear(),
        "library": library_populated(),
        "broker_status": broker_on(),
        "account": account_ok(),
        "margin": margin_ok(),
        "evidence": evidence_ok(),
    }


def reasons(state):
    return state["reason_codes"]


def check(state, name):
    return next(c for c in state["checks"] if c["name"] == name)


class DefaultPaperTests(unittest.TestCase):
    def test_missing_mode_record_defaults_paper(self):
        state = gate_state(AS_OF, library=library_empty())
        self.assertEqual(state["mode"], PAPER)
        self.assertFalse(state["mode_record_present"])
        self.assertFalse(state["live_allowed"])
        self.assertIn("mode_missing_default_paper", reasons(state))

    def test_paper_record_stays_paper(self):
        state = gate_state(AS_OF, mode_record={"mode": PAPER, "arm": None})
        self.assertEqual(state["mode"], PAPER)
        self.assertTrue(state["mode_record_present"])
        self.assertIn("mode_paper", reasons(state))
        self.assertFalse(state["live_allowed"])

    def test_unknown_mode_defaults_paper(self):
        state = gate_state(AS_OF, mode_record={"mode": "yolo", "arm": None})
        self.assertEqual(state["mode"], PAPER)
        self.assertFalse(state["live_allowed"])

    def test_paper_arm_block_not_armed(self):
        state = gate_state(AS_OF, mode_record={"mode": PAPER, "arm": micro_arm()})
        self.assertEqual(state["mode"], PAPER)
        self.assertFalse(state["arm"]["armed"])
        self.assertFalse(state["live_allowed"])
        self.assertIn("mode_not_armed", reasons(state))

    def test_default_paper_even_with_everything_else_valid(self):
        kwargs = live_kwargs(mode=PAPER, arm=None)
        kwargs["mode_record"] = {"mode": PAPER, "arm": None}
        state = gate_state(AS_OF, **kwargs)
        self.assertEqual(state["mode"], PAPER)
        self.assertFalse(state["live_allowed"])


class ArmTests(unittest.TestCase):
    def test_missing_arm_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["mode_record"] = {"mode": MICRO_LIVE, "arm": None}
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("mode_not_armed", reasons(state))

    def test_stale_arm_blocks_live(self):
        arm = make_arm(MICRO_LIVE, "abubakar", "2026-12-23T10:00:00Z", "old")
        state = gate_state(AS_OF, **live_kwargs(arm=arm))
        self.assertFalse(state["live_allowed"])
        self.assertIn("mode_arm_stale", reasons(state))

    def test_future_arm_blocks_live(self):
        arm = make_arm(MICRO_LIVE, "abubakar", "2026-12-24T22:00:00Z", "from the future")
        state = gate_state(AS_OF, **live_kwargs(arm=arm))
        self.assertFalse(state["live_allowed"])
        self.assertIn("mode_not_armed", reasons(state))

    def test_tampered_arm_digest_blocks_live(self):
        arm = micro_arm()
        arm["max_lots_micro_live"] = 50.0
        state = gate_state(AS_OF, **live_kwargs(arm=arm))
        self.assertFalse(state["live_allowed"])
        self.assertIn("arm_digest_mismatch", reasons(state))

    def test_arm_mode_mismatch_blocks_live(self):
        arm = micro_arm()
        kwargs = live_kwargs(mode=LIVE, arm=arm)
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("mode_not_armed", reasons(state))

    def test_make_arm_rejects_non_human_actor(self):
        for actor in ("llm", "agent:gpt", "system", "auto-trader", "bot", "strategy_runner"):
            with self.assertRaises(ValueError):
                make_arm(MICRO_LIVE, actor, ARMED_AT, "nope")

    def test_non_human_arm_in_record_is_rejected(self):
        arm = micro_arm()
        arm["armed_by"] = "llm:planner"
        arm["digest"] = arm_digest(arm)
        state = gate_state(AS_OF, **live_kwargs(arm=arm))
        self.assertFalse(state["live_allowed"])
        self.assertIn("arm_actor_not_human", reasons(state))

    def test_make_arm_rejects_paper_mode(self):
        with self.assertRaises(ValueError):
            make_arm(PAPER, "abubakar", ARMED_AT, "paper arm not a thing")

    def test_make_arm_digest_is_deterministic(self):
        first = make_arm(MICRO_LIVE, "abubakar", ARMED_AT, "same")
        second = make_arm(MICRO_LIVE, "abubakar", ARMED_AT, "same")
        self.assertEqual(first, second)
        self.assertEqual(first["digest"], arm_digest(first))

    def test_human_actor_boundaries(self):
        self.assertTrue(is_human_actor("abubakar"))
        self.assertTrue(is_human_actor("systematic_trader"))
        self.assertFalse(is_human_actor("llm"))
        self.assertFalse(is_human_actor("agent:gpt"))
        self.assertFalse(is_human_actor(""))
        self.assertFalse(is_human_actor(None))

    def test_arm_block_stored_roundtrip_keeps_digest(self):
        state = gate_state(AS_OF, **live_kwargs())
        stored_arm = state["arm"]
        record = {"mode": state["mode"], "arm": stored_arm}
        again = gate_state(AS_OF, **{**live_kwargs(), "mode_record": record})
        self.assertTrue(again["live_allowed"])
        self.assertTrue(again["arm"]["armed"])


class LiveChecksTests(unittest.TestCase):
    def test_full_valid_micro_live_allows_live(self):
        state = gate_state(AS_OF, **live_kwargs())
        self.assertEqual(state["mode"], MICRO_LIVE)
        self.assertTrue(state["live_allowed"])
        self.assertTrue(state["arm"]["armed"])
        self.assertTrue(all(c["passed"] for c in state["checks"]))

    def test_live_mode_with_valid_arm_allows_live(self):
        arm = make_arm(LIVE, "abubakar", ARMED_AT, "promoted")
        kwargs = live_kwargs(mode=LIVE, arm=arm)
        kwargs["request"] = valid_request(lots=0.5)
        state = gate_state(AS_OF, **kwargs)
        self.assertTrue(state["live_allowed"])

    def test_kill_switch_missing_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["kill_switch"] = None
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("kill_switch_unavailable", reasons(state))

    def test_kill_switch_armed_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["kill_switch"] = kill_armed()
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("kill_switch_armed", reasons(state))

    def test_confirmation_missing_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["confirmation"] = None
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("confirmation_missing", reasons(state))

    def test_confirmation_digest_mismatch_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["confirmation"] = valid_confirmation(order_digest="other-digest")
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("confirmation_digest_mismatch", reasons(state))

    def test_confirmation_expired_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["confirmation"] = valid_confirmation(
            confirmed_at="2026-12-24T20:00:00Z", expires_at="2026-12-24T20:15:00Z"
        )
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("confirmation_expired", reasons(state))

    def test_confirmation_default_ttl_applied_without_expires_at(self):
        kwargs = live_kwargs()
        kwargs["confirmation"] = valid_confirmation(confirmed_at="2026-12-24T20:50:00Z", expires_at=None)
        state = gate_state(AS_OF, **kwargs)
        self.assertTrue(check(state, "hitl_confirmation")["passed"])

    def test_confirmation_not_approved_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["confirmation"] = valid_confirmation(decision="reject")
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("confirmation_not_approved", reasons(state))

    def test_confirmation_non_human_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["confirmation"] = valid_confirmation(confirmed_by="llm:planner")
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("confirmation_actor_not_human", reasons(state))

    def test_library_empty_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["library"] = library_empty()
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("no_validated_strategy", reasons(state))

    def test_library_missing_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["library"] = None
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("no_validated_strategy", reasons(state))

    def test_intent_no_trade_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["request"] = valid_request(intent_decision="no_trade")
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("intent_not_propose", reasons(state))

    def test_broker_trade_not_allowed_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["broker_status"] = {"trade_allowed": False, "observed_at": "2026-12-24T20:00:00Z"}
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("broker_trade_not_allowed", reasons(state))

    def test_broker_status_missing_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["broker_status"] = None
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("broker_status_unavailable", reasons(state))

    def test_broker_status_stale_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["broker_status"] = {"trade_allowed": True, "observed_at": "2026-12-20T00:00:00Z"}
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("broker_status_unavailable", reasons(state))

    def test_account_unavailable_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["account"] = {"available": False, "equity": None, "as_of": "2026-12-24"}
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("account_unavailable", reasons(state))

    def test_account_stale_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["account"] = {"available": True, "equity": 10000.0, "as_of": "2026-12-20"}
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("account_unavailable", reasons(state))

    def test_margin_unavailable_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["margin"] = {"available": False, "as_of": "2026-12-24"}
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("margin_unavailable", reasons(state))

    def test_micro_live_lot_cap_exceeded_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["request"] = valid_request(lots=0.02)
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("lot_cap_exceeded", reasons(state))

    def test_micro_live_lot_at_cap_passes(self):
        kwargs = live_kwargs()
        kwargs["request"] = valid_request(lots=0.01)
        state = gate_state(AS_OF, **kwargs)
        self.assertTrue(check(state, "lot_cap")["passed"])
        self.assertTrue(state["live_allowed"])

    def test_micro_live_custom_arm_cap(self):
        arm = make_arm(MICRO_LIVE, "abubakar", ARMED_AT, "cap", max_lots_micro_live=0.05)
        kwargs = live_kwargs(arm=arm)
        kwargs["request"] = valid_request(lots=0.05)
        state = gate_state(AS_OF, **kwargs)
        self.assertTrue(state["live_allowed"])

    def test_live_mode_ignores_micro_cap(self):
        arm = make_arm(LIVE, "abubakar", ARMED_AT, "promoted")
        kwargs = live_kwargs(mode=LIVE, arm=arm)
        kwargs["request"] = valid_request(lots=0.5)
        state = gate_state(AS_OF, **kwargs)
        self.assertTrue(check(state, "lot_cap")["passed"])
        self.assertTrue(state["live_allowed"])

    def test_missing_order_request_blocks_live(self):
        kwargs = live_kwargs()
        kwargs["request"] = None
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["live_allowed"])
        self.assertIn("order_request_missing", reasons(state))

    def test_any_single_failure_blocks_live(self):
        mutations = [
            ("kill_switch", None),
            ("confirmation", None),
            ("library", library_empty()),
            ("broker_status", None),
            ("account", {"available": False, "equity": None, "as_of": "2026-12-24"}),
            ("margin", {"available": False, "as_of": "2026-12-24"}),
        ]
        for key, value in mutations:
            with self.subTest(key=key):
                kwargs = live_kwargs()
                kwargs[key] = value
                state = gate_state(AS_OF, **kwargs)
                self.assertFalse(state["live_allowed"])
                self.assertTrue(any(not c["passed"] for c in state["checks"]))


class PromotionTests(unittest.TestCase):
    def test_paper_promotion_unavailable_without_evidence(self):
        state = gate_state(AS_OF, mode_record={"mode": PAPER, "arm": None}, library=library_empty())
        self.assertEqual(state["promotion"]["next"], MICRO_LIVE)
        self.assertFalse(state["promotion"]["eligible"])
        self.assertIn("promotion_unavailable", state["promotion"]["blockers"])
        self.assertIn("promotion_unavailable", reasons(state))

    def test_paper_promotion_eligible_with_evidence(self):
        state = gate_state(
            AS_OF,
            mode_record={"mode": PAPER, "arm": None},
            library=library_populated(),
            evidence=evidence_ok(paper_trades=25, live_trades=0),
        )
        self.assertTrue(state["promotion"]["eligible"])
        self.assertEqual(state["promotion"]["blockers"], [])

    def test_paper_insufficient_trades(self):
        state = gate_state(
            AS_OF,
            mode_record={"mode": PAPER, "arm": None},
            library=library_populated(),
            evidence=evidence_ok(paper_trades=5),
        )
        self.assertFalse(state["promotion"]["eligible"])
        self.assertIn("insufficient_paper_trades", state["promotion"]["blockers"])

    def test_paper_reconciliation_not_clean(self):
        state = gate_state(
            AS_OF,
            mode_record={"mode": PAPER, "arm": None},
            library=library_populated(),
            evidence=evidence_ok(reconciliation_clean=False),
        )
        self.assertIn("reconciliation_not_clean", state["promotion"]["blockers"])

    def test_paper_kill_switch_trips_in_window(self):
        state = gate_state(
            AS_OF,
            mode_record={"mode": PAPER, "arm": None},
            library=library_populated(),
            evidence=evidence_ok(kill_switch_trips=1),
        )
        self.assertIn("kill_switch_trips_in_window", state["promotion"]["blockers"])

    def test_paper_promotion_needs_validated_strategy(self):
        state = gate_state(
            AS_OF,
            mode_record={"mode": PAPER, "arm": None},
            library=library_empty(),
            evidence=evidence_ok(),
        )
        self.assertIn("no_validated_strategy", state["promotion"]["blockers"])

    def test_micro_live_to_live_requires_100_live_trades(self):
        state = gate_state(AS_OF, **live_kwargs())
        self.assertEqual(state["promotion"]["next"], LIVE)
        self.assertFalse(state["promotion"]["eligible"])
        self.assertIn("insufficient_live_trades", state["promotion"]["blockers"])

    def test_micro_live_to_live_eligible_with_evidence(self):
        kwargs = live_kwargs()
        kwargs["evidence"] = evidence_ok(live_trades=100, paper_trades=25)
        state = gate_state(AS_OF, **kwargs)
        self.assertEqual(state["promotion"]["next"], LIVE)
        self.assertTrue(state["promotion"]["eligible"])
        self.assertEqual(state["promotion"]["blockers"], [])

    def test_micro_live_to_live_needs_account(self):
        kwargs = live_kwargs()
        kwargs["evidence"] = evidence_ok(live_trades=100)
        kwargs["account"] = {"available": False, "equity": None, "as_of": "2026-12-24"}
        state = gate_state(AS_OF, **kwargs)
        self.assertIn("account_unavailable", state["promotion"]["blockers"])

    def test_micro_live_to_live_needs_margin(self):
        kwargs = live_kwargs()
        kwargs["evidence"] = evidence_ok(live_trades=100)
        kwargs["margin"] = {"available": False, "as_of": "2026-12-24"}
        state = gate_state(AS_OF, **kwargs)
        self.assertIn("margin_unavailable", state["promotion"]["blockers"])

    def test_live_promotion_complete(self):
        arm = make_arm(LIVE, "abubakar", ARMED_AT, "promoted")
        kwargs = live_kwargs(mode=LIVE, arm=arm)
        kwargs["request"] = valid_request(lots=0.5)
        state = gate_state(AS_OF, **kwargs)
        self.assertIsNone(state["promotion"]["next"])
        self.assertTrue(state["promotion"]["complete"])
        self.assertEqual(state["promotion"]["blockers"], ["already_live"])

    def test_promotion_block_direct_evidence_missing(self):
        lib = library_context(library_populated())
        block = promotion_block(PAPER, {}, lib, account_ok(), margin_ok(), None, ModeGateSpec())
        self.assertIn("promotion_unavailable", block["blockers"])


class CountersTests(unittest.TestCase):
    def test_manual_approval_required_when_count_unknown(self):
        state = gate_state(AS_OF, mode_record={"mode": PAPER, "arm": None}, library=library_empty())
        self.assertTrue(state["manual_approval_required"])
        self.assertIsNone(state["counters"]["live_trades_completed"])
        self.assertIsNone(state["counters"]["manual_approval_remaining"])

    def test_manual_approval_required_below_100(self):
        state = gate_state(AS_OF, **live_kwargs())
        self.assertTrue(state["manual_approval_required"])
        self.assertEqual(state["counters"]["manual_approval_remaining"], 100)

    def test_manual_approval_not_required_at_100(self):
        kwargs = live_kwargs()
        kwargs["evidence"] = evidence_ok(live_trades=100)
        state = gate_state(AS_OF, **kwargs)
        self.assertFalse(state["manual_approval_required"])
        self.assertEqual(state["counters"]["manual_approval_remaining"], 0)

    def test_counters_surface_evidence(self):
        state = gate_state(AS_OF, **live_kwargs())
        counters = state["counters"]
        self.assertTrue(counters["evidence_available"])
        self.assertEqual(counters["paper_trades"], 25)
        self.assertEqual(counters["kill_switch_trips"], 0)
        self.assertTrue(counters["reconciliation_clean"])


class RecordTests(unittest.TestCase):
    def test_schema_registered(self):
        self.assertIn(MODE_GATE, SCHEMAS)
        self.assertEqual(MODE_GATE, "apex.mode.gate/v1")

    def test_record_validates(self):
        state = gate_state(AS_OF, **live_kwargs())
        state["schema"] = MODE_GATE
        state["schema_version"] = 1
        validate(state)

    def test_publish_one_roundtrip(self):
        state = gate_state(AS_OF, **live_kwargs())
        with tempfile.TemporaryDirectory() as tmp:
            path = publish_one(state, MODE_GATE, Path(tmp) / "state" / "mode.json")
            stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(stored["schema"], MODE_GATE)
        self.assertEqual(stored["schema_version"], 1)
        self.assertTrue(stored["live_allowed"])

    def test_deterministic_same_inputs(self):
        first = gate_state(AS_OF, **live_kwargs())
        second = gate_state(AS_OF, **live_kwargs())
        self.assertEqual(first, second)

    def test_reason_codes_from_known_set(self):
        state = gate_state(AS_OF, library=library_empty())
        for code in reasons(state):
            self.assertIn(code, REASON_CODES)

    def test_inputs_not_mutated(self):
        kwargs = live_kwargs()
        snapshot = copy.deepcopy(kwargs)
        gate_state(AS_OF, **kwargs)
        self.assertEqual(kwargs, snapshot)

    def test_invalid_as_of_fails_closed(self):
        kwargs = live_kwargs()
        state = gate_state("not-a-date", **kwargs)
        self.assertFalse(state["live_allowed"])


class RealCaptureTests(unittest.TestCase):
    def test_real_library_is_empty(self):
        path = APEX / "07_strategy" / "04_strategy_library" / "library" / "index.json"
        if not path.exists():
            self.skipTest("real library index not present")
        library = json.loads(path.read_text(encoding="utf-8"))
        ctx = library_context(library)
        self.assertTrue(ctx["available"])
        self.assertEqual(ctx["library_state"], "empty")
        self.assertEqual(ctx["validated"], 0)
        self.assertFalse(library_valid(ctx))

    def test_real_broker_config_has_no_trade_allowed_field(self):
        path = APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json"
        if not path.exists():
            self.skipTest("real broker config not present")
        broker = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotIn("trade_allowed", broker)

    def test_real_capture_gate_is_paper_live_blocked(self):
        library_path = APEX / "07_strategy" / "04_strategy_library" / "library" / "index.json"
        if not library_path.exists():
            self.skipTest("real library index not present")
        library = json.loads(library_path.read_text(encoding="utf-8"))
        state = gate_state(
            "2026-12-24T23:59:59Z",
            mode_record=None,
            kill_switch=None,
            library=library,
            broker_status=None,
            account={"available": False, "equity": None, "as_of": "2026-12-24"},
            margin=None,
            evidence={},
        )
        self.assertEqual(state["mode"], PAPER)
        self.assertFalse(state["live_allowed"])
        self.assertTrue(state["manual_approval_required"])
        for code in (
            "mode_missing_default_paper",
            "no_validated_strategy",
            "account_unavailable",
            "margin_unavailable",
            "broker_status_unavailable",
            "kill_switch_unavailable",
            "promotion_unavailable",
        ):
            self.assertIn(code, reasons(state))
        state["schema"] = MODE_GATE
        state["schema_version"] = 1
        validate(state)


if __name__ == "__main__":
    unittest.main()
