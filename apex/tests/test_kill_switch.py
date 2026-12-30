"""Tests for 08_risk_execution/08_kill_switch.

Sab se ahem baatein:

    * automatic trip sirf armed true karta hai — dis-arm nahi
    * dis-arm sirf human:<id> manual record se; service/LLM attempt rejected + audited
    * unverified trigger kabhi breach nahi banta — unverified_triggers[] mein rehta hai
    * pehla trigger jeeta; ek hi breach par baar baar trip sequence nahi barhata
    * state missing / corrupt / digest mismatch -> trading_allowed fail-closed
    * real captures: aaj koi account/recon/margin data nahi -> clear, 6 unverified triggers
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "08_kill_switch"))

from records import KILLSWITCH_STATE, SCHEMAS, publish_one, stamp, validate  # noqa: E402
from kill_switch import (  # noqa: E402
    KillSwitchSpec,
    TRIGGER_PRIORITY,
    append_audit,
    effective_limits,
    evaluate_triggers,
    kill_switch_state,
    read_state,
    state_digest,
    trading_allowed,
    trigger_contexts,
    verify_audit,
)

AS_OF = "2026-12-29"
NOW = "2026-12-29T10:00:00Z"
SPEC = KillSwitchSpec()


def account_record(**overrides):
    record = {
        "as_of": "2026-12-29T09:50:00Z",
        "available": True,
        "equity": 10000.0,
        "balance": 10000.0,
        "day_pnl_pct": 0.5,
        "drawdown_pct": 1.0,
        "margin_level_pct": 800.0,
        "connected": True,
    }
    record.update(overrides)
    return record


def manual_record(action, actor="human:abubakar", at="2026-12-29T09:55:00Z", reason="test", **extra):
    record = {"action": action, "actor": actor, "reason": reason, "at": at}
    record.update(extra)
    return record


def rules(state):
    return {row["name"]: row for row in state["triggers"]}


class KillSwitchStateTests(unittest.TestCase):
    def test_initial_state_clear_with_all_triggers_unverified(self):
        state, events = kill_switch_state(as_of=AS_OF, now=NOW)
        self.assertEqual(state["status"], "clear")
        self.assertFalse(state["armed"])
        self.assertIsNone(state["trigger"])
        self.assertEqual(state["sequence"], 0)
        self.assertEqual(state["unverified_triggers"], list(TRIGGER_PRIORITY))
        self.assertEqual(events, [])
        self.assertFalse(state["cancel_open_orders"])
        self.assertEqual(len(state["triggers"]), len(TRIGGER_PRIORITY))
        for row in state["triggers"]:
            self.assertEqual(row["status"], "unavailable")
            self.assertIsNone(row["value"])
        self.assertEqual(state["digest"], state_digest(state))

    def test_schema_registered_and_validates(self):
        self.assertIn(KILLSWITCH_STATE, SCHEMAS)
        state, _ = kill_switch_state(as_of=AS_OF, now=NOW)
        record = validate(stamp(state, KILLSWITCH_STATE))
        self.assertEqual(record["schema"], "apex.killswitch.state/v1")
        self.assertEqual(record["schema_version"], 1)

    def test_daily_loss_breach_trips_automatically(self):
        state, events = kill_switch_state(
            as_of=AS_OF, now=NOW, account=account_record(day_pnl_pct=-2.5)
        )
        self.assertTrue(state["armed"])
        self.assertEqual(state["trigger"], "daily_loss")
        self.assertEqual(state["actor"], "service:kill_switch")
        self.assertEqual(state["armed_at"], NOW)
        self.assertEqual(state["sequence"], 1)
        self.assertTrue(state["cancel_open_orders"])
        self.assertTrue(state["cancel_signal"]["requested"])
        self.assertEqual(rules(state)["daily_loss"]["status"], "breach")
        self.assertEqual(rules(state)["daily_loss"]["value"], -2.5)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["type"], "kill_switch_armed")
        self.assertEqual(events[0]["payload"]["mode"], "auto")

    def test_daily_loss_boundary_is_inclusive(self):
        state, _ = kill_switch_state(
            as_of=AS_OF, now=NOW, account=account_record(day_pnl_pct=-2.0)
        )
        self.assertEqual(state["trigger"], "daily_loss")

    def test_daily_loss_within_limit_stays_clear(self):
        state, _ = kill_switch_state(
            as_of=AS_OF, now=NOW, account=account_record(day_pnl_pct=-1.99)
        )
        self.assertFalse(state["armed"])
        self.assertEqual(rules(state)["daily_loss"]["status"], "ok")

    def test_drawdown_breach_trips(self):
        state, _ = kill_switch_state(
            as_of=AS_OF, now=NOW, account=account_record(drawdown_pct=8.0)
        )
        self.assertTrue(state["armed"])
        self.assertEqual(state["trigger"], "drawdown")
        self.assertEqual(rules(state)["drawdown"]["status"], "breach")

    def test_priority_daily_loss_beats_drawdown(self):
        state, _ = kill_switch_state(
            as_of=AS_OF,
            now=NOW,
            account=account_record(day_pnl_pct=-3.0, drawdown_pct=9.0),
        )
        self.assertEqual(state["trigger"], "daily_loss")
        self.assertEqual(rules(state)["drawdown"]["status"], "breach")

    def test_margin_level_breach_from_margin_record(self):
        margin = {"as_of": AS_OF, "available": True, "margin_level_pct": 140.0}
        state, _ = kill_switch_state(as_of=AS_OF, now=NOW, margin=margin)
        self.assertTrue(state["armed"])
        self.assertEqual(state["trigger"], "margin_level")
        self.assertEqual(rules(state)["margin_level"]["value"], 140.0)

    def test_margin_level_breach_from_account_snapshot(self):
        state, _ = kill_switch_state(
            as_of=AS_OF, now=NOW, account=account_record(margin_level_pct=120.0)
        )
        self.assertEqual(state["trigger"], "margin_level")
        self.assertEqual(rules(state)["margin_level"]["status"], "breach")

    def test_reconciliation_mismatch_trips(self):
        recon = {"as_of": AS_OF, "available": True, "status": "mismatch", "mismatch_count": 2}
        state, _ = kill_switch_state(as_of=AS_OF, now=NOW, recon=recon)
        self.assertTrue(state["armed"])
        self.assertEqual(state["trigger"], "reconciliation_mismatch")
        self.assertEqual(rules(state)["reconciliation_mismatch"]["value"], 2)

    def test_reconciliation_clean_stays_clear(self):
        recon = {"as_of": AS_OF, "available": True, "status": "clean", "mismatch_count": 0}
        state, _ = kill_switch_state(as_of=AS_OF, now=NOW, recon=recon)
        self.assertFalse(state["armed"])
        self.assertEqual(rules(state)["reconciliation_mismatch"]["status"], "ok")

    def test_reconciliation_unrecognizable_is_unavailable(self):
        recon = {"as_of": AS_OF, "available": True}
        state, _ = kill_switch_state(as_of=AS_OF, now=NOW, recon=recon)
        self.assertFalse(state["armed"])
        self.assertEqual(rules(state)["reconciliation_mismatch"]["status"], "unavailable")
        self.assertIn("reconciliation_mismatch", state["unverified_triggers"])

    def test_stale_account_snapshot_trips_broker_unavailable(self):
        state, _ = kill_switch_state(
            as_of=AS_OF,
            now=NOW,
            account=account_record(as_of="2026-12-29T08:00:00Z"),
        )
        self.assertTrue(state["armed"])
        self.assertEqual(state["trigger"], "broker_unavailable")
        # stale snapshot cannot verify P&L limits either
        self.assertEqual(rules(state)["daily_loss"]["status"], "unavailable")
        self.assertIn("daily_loss", state["unverified_triggers"])

    def test_disconnected_account_trips_broker_unavailable(self):
        state, _ = kill_switch_state(
            as_of=AS_OF, now=NOW, account=account_record(connected=False)
        )
        self.assertEqual(state["trigger"], "broker_unavailable")

    def test_future_account_snapshot_is_unavailable_not_breach(self):
        state, _ = kill_switch_state(
            as_of=AS_OF,
            now=NOW,
            account=account_record(as_of="2026-12-30T00:00:00Z"),
        )
        self.assertFalse(state["armed"])
        self.assertEqual(rules(state)["daily_loss"]["status"], "unavailable")
        self.assertEqual(rules(state)["broker_unavailable"]["status"], "unavailable")

    def test_repeated_broker_rejects_trip_at_threshold(self):
        records = [
            {"verdict": "rejected", "reason_codes": ["broker_unavailable"]} for _ in range(2)
        ]
        state, _ = kill_switch_state(as_of=AS_OF, now=NOW, pretrade_records=records)
        self.assertFalse(state["armed"])
        self.assertEqual(rules(state)["broker_rejects"]["status"], "ok")
        records.append({"verdict": "rejected", "reason_codes": ["broker_reject"]})
        state, _ = kill_switch_state(as_of=AS_OF, now=NOW, pretrade_records=records)
        self.assertTrue(state["armed"])
        self.assertEqual(state["trigger"], "broker_rejects")
        self.assertEqual(rules(state)["broker_rejects"]["value"], 3)

    def test_non_broker_pretrade_rejects_do_not_count(self):
        records = [{"verdict": "rejected", "reason_codes": ["spread_too_wide"]} for _ in range(5)]
        state, _ = kill_switch_state(as_of=AS_OF, now=NOW, pretrade_records=records)
        self.assertFalse(state["armed"])
        self.assertEqual(rules(state)["broker_rejects"]["value"], 0)

    def test_policy_thresholds_override_spec(self):
        policy = {"policy": {"daily_loss_limit_pct": 1.5, "max_drawdown_pct": 6.0, "digest": "abc"}}
        limits = effective_limits(policy, SPEC)
        self.assertEqual(limits["daily_loss_limit_pct"], 1.5)
        self.assertEqual(limits["max_drawdown_pct"], 6.0)
        self.assertEqual(limits["source"], "07_strategy/09_risk_limits")
        state, _ = kill_switch_state(
            as_of=AS_OF, now=NOW, account=account_record(day_pnl_pct=-1.6), policy=policy
        )
        self.assertEqual(state["trigger"], "daily_loss")
        self.assertEqual(state["spec"]["thresholds"]["daily_loss_limit_pct"], 1.5)

    def test_first_trigger_is_kept_on_later_breach(self):
        first, _ = kill_switch_state(
            as_of=AS_OF, now=NOW, account=account_record(drawdown_pct=9.0)
        )
        self.assertEqual(first["trigger"], "drawdown")
        second, events = kill_switch_state(
            as_of=AS_OF,
            now="2026-12-29T11:00:00Z",
            previous=first,
            account=account_record(day_pnl_pct=-5.0, drawdown_pct=9.0),
        )
        self.assertEqual(second["trigger"], "drawdown")
        self.assertEqual(second["armed_at"], first["armed_at"])
        self.assertEqual(second["sequence"], first["sequence"])
        self.assertEqual(events, [])

    def test_repeated_breach_is_idempotent(self):
        account = account_record(day_pnl_pct=-3.0)
        first, _ = kill_switch_state(as_of=AS_OF, now=NOW, account=account)
        second, events = kill_switch_state(as_of=AS_OF, now=NOW, previous=first, account=account)
        self.assertEqual(second["sequence"], first["sequence"])
        self.assertEqual(second["trigger"], first["trigger"])
        self.assertEqual(second["digest"], first["digest"])
        self.assertEqual(events, [])


class ManualAndDisarmTests(unittest.TestCase):
    def test_human_manual_arm(self):
        state, events = kill_switch_state(
            as_of=AS_OF, now=NOW, manual=manual_record("arm", reason="news storm")
        )
        self.assertTrue(state["armed"])
        self.assertEqual(state["trigger"], "manual")
        self.assertEqual(state["actor"], "human:abubakar")
        self.assertEqual(state["armed_at"], "2026-12-29T09:55:00Z")
        self.assertEqual(state["sequence"], 1)
        self.assertEqual([event["type"] for event in events], ["kill_switch_armed"])

    def test_manual_arm_idempotent(self):
        manual = manual_record("arm", id="m-1")
        first, _ = kill_switch_state(as_of=AS_OF, now=NOW, manual=manual)
        second, events = kill_switch_state(as_of=AS_OF, now=NOW, previous=first, manual=manual)
        self.assertEqual(second["sequence"], first["sequence"])
        self.assertEqual(events, [])

    def test_human_disarm_after_auto_trip(self):
        armed, _ = kill_switch_state(
            as_of=AS_OF, now=NOW, account=account_record(day_pnl_pct=-3.0)
        )
        clear, events = kill_switch_state(
            as_of=AS_OF,
            now=NOW,
            previous=armed,
            manual=manual_record("disarm", at="2026-12-29T10:05:00Z", reason="loss booked, flat"),
            account=account_record(day_pnl_pct=0.0),
        )
        self.assertFalse(clear["armed"])
        self.assertIsNone(clear["trigger"])
        self.assertIsNone(clear["armed_at"])
        self.assertEqual(clear["disarmed_at"], "2026-12-29T10:05:00Z")
        self.assertEqual(clear["sequence"], armed["sequence"] + 1)
        self.assertEqual([event["type"] for event in events], ["kill_switch_disarmed"])
        self.assertEqual(events[0]["actor"], "human:abubakar")
        self.assertEqual(events[0]["payload"]["previous_trigger"], "daily_loss")

    def test_disarm_rearmed_if_breach_still_verified(self):
        armed, _ = kill_switch_state(
            as_of=AS_OF, now=NOW, account=account_record(day_pnl_pct=-3.0)
        )
        state, events = kill_switch_state(
            as_of=AS_OF,
            now=NOW,
            previous=armed,
            manual=manual_record("disarm", at="2026-12-29T10:05:00Z"),
            account=account_record(day_pnl_pct=-3.0),
        )
        self.assertTrue(state["armed"])
        self.assertEqual(state["trigger"], "daily_loss")
        self.assertEqual([event["type"] for event in events], ["kill_switch_disarmed", "kill_switch_armed"])

    def test_llm_disarm_attempt_is_rejected(self):
        armed, _ = kill_switch_state(
            as_of=AS_OF, now=NOW, account=account_record(day_pnl_pct=-3.0)
        )
        for actor in ("llm:gpt", "strategy:momentum", "service:pre_trade", "agent:trader"):
            state, events = kill_switch_state(
                as_of=AS_OF,
                now=NOW,
                previous=armed,
                manual=manual_record("disarm", actor=actor, at=f"2026-12-29T10:0{len(actor) % 9}:00Z"),
            )
            self.assertTrue(state["armed"], actor)
            self.assertEqual(state["sequence"], armed["sequence"])
            self.assertEqual([event["type"] for event in events], ["kill_switch_disarm_rejected"])

    def test_non_human_arm_attempt_is_rejected(self):
        state, events = kill_switch_state(
            as_of=AS_OF, now=NOW, manual=manual_record("arm", actor="llm:gpt")
        )
        self.assertFalse(state["armed"])
        self.assertEqual(state["sequence"], 0)
        self.assertEqual([event["type"] for event in events], ["kill_switch_request_rejected"])

    def test_unknown_action_is_rejected(self):
        record = {"action": "reset", "actor": "human:abubakar", "at": "2026-12-29T09:55:00Z"}
        state, events = kill_switch_state(as_of=AS_OF, now=NOW, manual=record)
        self.assertFalse(state["armed"])
        self.assertEqual([event["type"] for event in events], ["kill_switch_request_rejected"])

    def test_disarm_while_clear_is_noop(self):
        state, events = kill_switch_state(
            as_of=AS_OF, now=NOW, manual=manual_record("disarm")
        )
        self.assertFalse(state["armed"])
        self.assertEqual(state["sequence"], 0)
        self.assertEqual(events, [])

    def test_bare_human_prefix_is_not_a_person(self):
        state, events = kill_switch_state(
            as_of=AS_OF, now=NOW, manual=manual_record("arm", actor="human:")
        )
        self.assertFalse(state["armed"])
        self.assertEqual([event["type"] for event in events], ["kill_switch_request_rejected"])


class ReadContractTests(unittest.TestCase):
    def test_missing_state_is_unavailable_and_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kill_switch.json"
            state = read_state(path)
            self.assertFalse(state["available"])
            self.assertEqual(state["status"], "unavailable")
            self.assertTrue(state["blocked"])
            allowed, code, _ = trading_allowed(path)
            self.assertFalse(allowed)
            self.assertEqual(code, "kill_switch_unavailable")

    def test_clear_state_allows_trading(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kill_switch.json"
            state, _ = kill_switch_state(as_of=AS_OF, now=NOW)
            publish_one(state, KILLSWITCH_STATE, path)
            read = read_state(path)
            self.assertTrue(read["available"])
            self.assertFalse(read["armed"])
            self.assertFalse(read["blocked"])
            allowed, code, _ = trading_allowed(path)
            self.assertTrue(allowed)
            self.assertIsNone(code)

    def test_armed_state_blocks_trading(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kill_switch.json"
            state, _ = kill_switch_state(as_of=AS_OF, now=NOW, manual=manual_record("arm"))
            publish_one(state, KILLSWITCH_STATE, path)
            allowed, code, _ = trading_allowed(path)
            self.assertFalse(allowed)
            self.assertEqual(code, "kill_switch_armed")

    def test_corrupt_state_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kill_switch.json"
            path.write_text("{not json", encoding="utf-8")
            state = read_state(path)
            self.assertFalse(state["available"])
            self.assertTrue(state["blocked"])
            self.assertIn("unreadable", state["reason"])

    def test_tampered_state_digest_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kill_switch.json"
            state, _ = kill_switch_state(as_of=AS_OF, now=NOW, manual=manual_record("arm"))
            tampered = dict(state)
            tampered["armed"] = False
            path.write_text(json.dumps(tampered), encoding="utf-8")
            read = read_state(path)
            self.assertFalse(read["available"])
            self.assertTrue(read["blocked"])
            self.assertIn("digest", read["reason"])

    def test_corrupt_previous_state_refuses_next_evaluation(self):
        broken = {"armed": True, "digest": "deadbeef"}
        with self.assertRaises(ValueError):
            kill_switch_state(as_of=AS_OF, now=NOW, previous=broken)


class AuditTests(unittest.TestCase):
    def test_audit_chain_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "2026-12.jsonl"
            first, events = kill_switch_state(
                as_of=AS_OF, now=NOW, manual=manual_record("arm")
            )
            append_audit(path, events, mode="paper")
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            line = json.loads(lines[0])
            self.assertEqual(line["type"], "kill_switch_armed")
            self.assertEqual(line["prev_hash"], "genesis")
            self.assertEqual(line["mode"], "paper")

            second, events = kill_switch_state(
                as_of=AS_OF,
                now="2026-12-29T10:05:00Z",
                previous=first,
                manual=manual_record("disarm", at="2026-12-29T10:05:00Z"),
            )
            append_audit(path, events, mode="paper")
            ok, events_read, problem = verify_audit(path)
            self.assertTrue(ok, problem)
            self.assertEqual(len(events_read), 2)
            self.assertEqual(events_read[1]["prev_hash"], events_read[0]["hash"])
            self.assertEqual(events_read[1]["seq"], 2)

            raw = path.read_text(encoding="utf-8").splitlines()
            tampered = json.loads(raw[0])
            tampered["payload"]["trigger"] = "nothing"
            raw[0] = json.dumps(tampered)
            path.write_text("\n".join(raw) + "\n", encoding="utf-8")
            ok, _, problem = verify_audit(path)
            self.assertFalse(ok)
            self.assertIn("hash", problem)


class RunToolTests(unittest.TestCase):
    def _run(self, *extra):
        script = APEX / "_tools" / "run_kill_switch.py"
        return subprocess.run(
            [sys.executable, str(script), *extra],
            cwd=str(APEX),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_real_capture_default_state_is_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "kill_switch.json"
            audit_dir = Path(tmp) / "audit"
            proc = self._run(
                "--date", "2026-12-24",
                "--now", "2026-12-24T23:59:59Z",
                "--state", str(state_path),
                "--manual", str(Path(tmp) / "no_manual.json"),
                "--account", str(Path(tmp) / "no_account.json"),
                "--audit-dir", str(audit_dir),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            record = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(record["schema"], "apex.killswitch.state/v1")
            self.assertEqual(record["status"], "clear")
            self.assertFalse(record["armed"])
            self.assertIsNone(record["trigger"])
            self.assertEqual(record["unverified_triggers"], list(TRIGGER_PRIORITY))
            self.assertEqual(record["spec"]["thresholds_source"], "07_strategy/09_risk_limits")
            self.assertEqual(record["spec"]["thresholds"]["daily_loss_limit_pct"], 2.0)
            self.assertEqual(record["spec"]["thresholds"]["max_drawdown_pct"], 8.0)
            self.assertEqual(record["sequence"], 0)
            self.assertFalse(audit_dir.exists() and any(audit_dir.iterdir()))
            self.assertIn("status clear", proc.stdout)

    def test_tool_trips_on_account_snapshot_and_audits(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "kill_switch.json"
            manual_path = Path(tmp) / "manual.json"
            account_path = Path(tmp) / "account.json"
            audit_dir = Path(tmp) / "audit"
            account_path.write_text(
                json.dumps(account_record(day_pnl_pct=-2.4, as_of="2026-12-29T09:50:00Z")),
                encoding="utf-8",
            )
            proc = self._run(
                "--date", AS_OF,
                "--now", NOW,
                "--state", str(state_path),
                "--manual", str(manual_path),
                "--account", str(account_path),
                "--audit-dir", str(audit_dir),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            record = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertTrue(record["armed"])
            self.assertEqual(record["trigger"], "daily_loss")
            audit_files = list(audit_dir.glob("*.jsonl"))
            self.assertEqual(len(audit_files), 1)
            ok, events, problem = verify_audit(audit_files[0])
            self.assertTrue(ok, problem)
            self.assertEqual([event["type"] for event in events], ["kill_switch_armed"])
            allowed, code, _ = trading_allowed(state_path)
            self.assertFalse(allowed)
            self.assertEqual(code, "kill_switch_armed")

    def test_tool_refuses_to_overwrite_corrupt_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "kill_switch.json"
            state_path.write_text("{broken", encoding="utf-8")
            proc = self._run(
                "--date", AS_OF,
                "--state", str(state_path),
                "--manual", str(Path(tmp) / "no_manual.json"),
                "--account", str(Path(tmp) / "no_account.json"),
                "--audit-dir", str(Path(tmp) / "audit"),
            )
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(state_path.read_text(encoding="utf-8"), "{broken")


if __name__ == "__main__":
    unittest.main()
