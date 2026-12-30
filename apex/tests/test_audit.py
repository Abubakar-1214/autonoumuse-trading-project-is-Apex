"""Tests for 08_risk_execution/10_audit.

Sab se ahem baatein:

    * hash chain: hash = sha256(prev_hash + canonical_json(line without hash));
      pehli line ka prev_hash = genesis; seq 1, 2, 3 ... poore ledger mein
    * append-only: existing line kabhi badalti nahi; tamper/gap par verify fail
    * fail-closed: broken ledger par append AuditError deta hai — order path block
    * actor sirf human:/service:/broker: — LLM/model actor reject
    * event_id deterministic; dobara ingest duplicate skip karta hai
    * month rotation par prev_hash purane file ke last hash se, seq continue
    * real captures: 07.10 no_trade x2 + 08.09 mode paper baseline -> 3 events
"""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "10_audit"))

from records import AUDIT_EVENT, SCHEMAS, NULLABLE_BY_SCHEMA, stamp, validate  # noqa: E402
from audit_ledger import (  # noqa: E402
    AuditError,
    AuditSpec,
    EVENT_TYPES,
    GENESIS,
    append_event,
    append_events,
    actor_kind,
    canonical_json,
    event_hash,
    ingest_decision,
    ingest_feed,
    ingest_kill_switch_audit,
    ingest_kill_switch_state,
    ingest_mode_state,
    ingest_pretrade,
    ledger_files,
    ledger_health,
    ledger_tail,
    read_events,
    sort_events,
    verify_ledger,
)

TS = "2026-12-29T10:00:00Z"


def event_payload(**overrides):
    payload = {
        "type": "order_planned",
        "ts": TS,
        "actor": "service:order_construction",
        "payload": {"order_id": "ord-1", "instrument": "EURUSD", "lots": 0.01},
        "order_id": "ord-1",
    }
    payload.update(overrides)
    return payload


def rewrite_lines(path, mutate):
    lines = path.read_text(encoding="utf-8").splitlines()
    lines = mutate(lines)
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


class AppendAndChainTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_first_line_uses_genesis_and_schema_fields(self):
        record = append_event(
            self.dir,
            type="order_planned",
            ts=TS,
            actor="service:order_construction",
            payload={"order_id": "ord-1"},
            order_id="ord-1",
        )
        self.assertEqual(record["seq"], 1)
        self.assertEqual(record["prev_hash"], GENESIS)
        self.assertEqual(record["schema"], "apex.audit.event/v1")
        self.assertEqual(record["schema_version"], 1)
        self.assertIsNone(record["trade_id"])
        self.assertEqual(record["mode"], "paper")
        body = {key: value for key, value in record.items() if key != "hash"}
        expected = hashlib.sha256((GENESIS + canonical_json(body)).encode("utf-8")).hexdigest()
        self.assertEqual(record["hash"], expected)
        self.assertEqual(record["hash"], event_hash(GENESIS, body))
        self.assertTrue((self.dir / "2026-12.jsonl").exists())

    def test_chain_links_consecutive_events(self):
        first = append_event(self.dir, type="intent_seen", ts=TS, actor="service:decision_gate", payload={})
        second = append_event(self.dir, type="pretrade_verdict", ts=TS, actor="service:pre_trade_risk", payload={})
        self.assertEqual(second["seq"], 2)
        self.assertEqual(second["prev_hash"], first["hash"])
        report = verify_ledger(self.dir)
        self.assertTrue(report["ok"], report["problems"])
        self.assertEqual(report["events"], 2)
        self.assertEqual(report["last_seq"], 2)
        self.assertEqual(report["head_hash"], second["hash"])
        self.assertEqual(report["types"], {"intent_seen": 1, "pretrade_verdict": 1})
        self.assertEqual(report["actor_kinds"], {"service": 2})

    def test_event_id_is_deterministic_per_order_type_seq(self):
        first = append_event(
            self.dir, type="order_planned", ts=TS, actor="service:order_construction", payload={}, order_id="ord-1"
        )
        second = append_event(
            self.dir, type="order_planned", ts=TS, actor="service:order_construction", payload={}, order_id="ord-1"
        )
        self.assertTrue(first["event_id"].startswith("evt-"))
        self.assertEqual(len(first["event_id"]), 20)
        self.assertNotEqual(first["event_id"], second["event_id"])
        probe = "evt-" + hashlib.sha256(b"ord-1|order_planned|1").hexdigest()[:16]
        self.assertEqual(first["event_id"], probe)

    def test_explicit_event_id_duplicate_is_skipped(self):
        written = append_event(
            self.dir, type="fill_recorded", ts=TS, actor="broker:mt5", payload={}, event_id="fill-001"
        )
        self.assertIsNotNone(written)
        again = append_event(
            self.dir, type="fill_recorded", ts=TS, actor="broker:mt5", payload={}, event_id="fill-001"
        )
        self.assertIsNone(again)
        self.assertEqual(len(read_events(self.dir)), 1)

    def test_batch_append_skips_duplicates_and_orders_as_given(self):
        events = [
            {"type": "order_planned", "ts": TS, "actor": "service:order_construction", "payload": {}, "event_id": "e-1"},
            {"type": "send_attempt", "ts": TS, "actor": "service:order_routing", "payload": {}, "event_id": "e-2"},
        ]
        first = append_events(self.dir, events)
        self.assertEqual([row["event_id"] for row in first], ["e-1", "e-2"])
        second = append_events(self.dir, events)
        self.assertEqual(second, [])
        self.assertEqual(len(read_events(self.dir)), 2)

    def test_append_events_empty_batch(self):
        self.assertEqual(append_events(self.dir, []), [])
        self.assertFalse((self.dir / "2026-12.jsonl").exists())

    def test_actor_kinds(self):
        self.assertEqual(actor_kind("human:abubakar"), "human")
        self.assertEqual(actor_kind("service:order_routing"), "service")
        self.assertEqual(actor_kind("broker:mt5"), "broker")
        for bad in ("llm:gpt", "agent:trader", "strategy:momentum", "model:x", "capy", "human:", "service:", "", None, 42):
            self.assertIsNone(actor_kind(bad), bad)

    def test_llm_actor_is_rejected_on_append(self):
        for actor in ("llm:gpt", "agent:trader", "strategy:momentum", "capy:assistant"):
            with self.assertRaises(AuditError):
                append_event(self.dir, type="order_planned", ts=TS, actor=actor, payload={})
        self.assertEqual(read_events(self.dir), [])

    def test_invalid_event_is_rejected_whole_batch(self):
        with self.assertRaises(AuditError):
            append_event(self.dir, type="not_a_type", ts=TS, actor="service:x", payload={})
        with self.assertRaises(AuditError):
            append_event(self.dir, type="order_planned", ts="yesterday", actor="service:x", payload={})
        with self.assertRaises(AuditError):
            append_event(self.dir, type="order_planned", ts=TS, actor="service:x", payload=[1, 2])
        with self.assertRaises(AuditError):
            append_event(self.dir, type="order_planned", ts=TS, actor="service:x", payload={}, mode="live2")
        good = {"type": "order_planned", "ts": TS, "actor": "service:x", "payload": {}, "event_id": "ok-1"}
        bad = {"type": "order_planned", "ts": TS, "actor": "llm:gpt", "payload": {}, "event_id": "bad-1"}
        with self.assertRaises(AuditError):
            append_events(self.dir, [good, bad])
        self.assertEqual(read_events(self.dir), [])

    def test_append_refuses_tampered_ledger(self):
        append_event(self.dir, type="intent_seen", ts=TS, actor="service:decision_gate", payload={})
        path = self.dir / "2026-12.jsonl"
        record = json.loads(path.read_text(encoding="utf-8"))
        record["payload"]["tampered"] = True
        path.write_text(json.dumps(record) + "\n", encoding="utf-8")
        before = path.read_text(encoding="utf-8")
        with self.assertRaises(AuditError) as ctx:
            append_event(self.dir, type="pretrade_verdict", ts=TS, actor="service:pre_trade_risk", payload={})
        self.assertIn("verification failed", str(ctx.exception))
        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_cross_month_rotation_keeps_chain_and_seq(self):
        first = append_event(self.dir, type="intent_seen", ts="2026-12-31T23:00:00Z", actor="service:decision_gate", payload={})
        second = append_event(self.dir, type="mode_change", ts="2027-01-01T00:00:05Z", actor="service:mode_gate", payload={"to": "paper"})
        self.assertEqual([p.name for p in ledger_files(self.dir)], ["2026-12.jsonl", "2027-01.jsonl"])
        self.assertEqual(second["seq"], 2)
        self.assertEqual(second["prev_hash"], first["hash"])
        report = verify_ledger(self.dir)
        self.assertTrue(report["ok"], report["problems"])
        self.assertEqual(report["events"], 2)
        self.assertEqual(report["files"], ["2026-12.jsonl", "2027-01.jsonl"])

    def test_append_into_older_month_is_refused(self):
        append_event(self.dir, type="intent_seen", ts="2027-01-02T00:00:00Z", actor="service:decision_gate", payload={})
        with self.assertRaises(AuditError) as ctx:
            append_event(self.dir, type="intent_seen", ts="2026-12-31T00:00:00Z", actor="service:decision_gate", payload={})
        self.assertIn("after ledger month 2027-01", str(ctx.exception))

    def test_ledger_tail_and_health(self):
        self.assertEqual(ledger_tail(self.dir), (0, GENESIS, None))
        ok, reason, report = ledger_health(self.dir)
        self.assertTrue(ok)
        self.assertIsNone(reason)
        self.assertEqual(report["events"], 0)
        first = append_event(self.dir, type="intent_seen", ts=TS, actor="service:decision_gate", payload={})
        self.assertEqual(ledger_tail(self.dir), (1, first["hash"], "2026-12"))
        path = self.dir / "2026-12.jsonl"
        path.write_text(path.read_text(encoding="utf-8").replace('"seq": 1', '"seq": 7'), encoding="utf-8")
        ok, reason, report = ledger_health(self.dir)
        self.assertFalse(ok)
        self.assertTrue(reason.startswith("audit_ledger_"))
        self.assertFalse(report["ok"])


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        append_event(self.dir, type="intent_seen", ts="2026-12-24T23:59:59Z", actor="service:decision_gate", payload={"i": 0})
        append_event(self.dir, type="order_planned", ts="2026-12-29T10:00:00Z", actor="service:order_construction", payload={"i": 1}, order_id="ord-1")
        append_event(self.dir, type="fill_recorded", ts="2026-12-29T10:01:00Z", actor="broker:mt5", payload={"i": 2}, order_id="ord-1", trade_id="trd-1")
        self.path = self.dir / "2026-12.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def codes(self, report):
        return [problem["code"] for problem in report["problems"]]

    def test_clean_ledger_verifies(self):
        report = verify_ledger(self.dir)
        self.assertTrue(report["ok"], report["problems"])
        self.assertEqual(report["events"], 3)
        self.assertEqual(report["first_seq"], 1)
        self.assertEqual(report["last_seq"], 3)
        self.assertEqual(report["actor_kinds"], {"broker": 1, "service": 2})

    def test_modified_payload_fails_hash(self):
        def mutate(lines):
            record = json.loads(lines[1])
            record["payload"]["i"] = 99
            lines[1] = json.dumps(record)
            return lines

        rewrite_lines(self.path, mutate)
        report = verify_ledger(self.dir)
        self.assertFalse(report["ok"])
        self.assertIn("hash_mismatch", self.codes(report))
        self.assertEqual(report["problems"][0]["line"], 2)

    def test_recomputed_hash_with_chain_break_fails_prev_hash(self):
        def mutate(lines):
            record = json.loads(lines[0])
            record["payload"]["i"] = 99
            body = {key: value for key, value in record.items() if key != "hash"}
            record["hash"] = event_hash(record["prev_hash"], body)
            lines[0] = json.dumps(record)
            return lines

        rewrite_lines(self.path, mutate)
        report = verify_ledger(self.dir)
        self.assertFalse(report["ok"])
        self.assertIn("prev_hash_mismatch", self.codes(report))
        self.assertEqual(report["problems"][0]["line"], 2)

    def test_deleted_middle_line_fails(self):
        rewrite_lines(self.path, lambda lines: [lines[0], lines[2]])
        report = verify_ledger(self.dir)
        self.assertFalse(report["ok"])
        codes = self.codes(report)
        self.assertIn("prev_hash_mismatch", codes)
        self.assertIn("seq_gap", codes)

    def test_deleted_first_line_fails(self):
        rewrite_lines(self.path, lambda lines: lines[1:])
        report = verify_ledger(self.dir)
        self.assertFalse(report["ok"])
        self.assertIn("prev_hash_mismatch", self.codes(report))
        self.assertIn("seq_gap", self.codes(report))

    def test_reordered_lines_fail(self):
        rewrite_lines(self.path, lambda lines: [lines[1], lines[0], lines[2]])
        report = verify_ledger(self.dir)
        self.assertFalse(report["ok"])

    def test_unreadable_json_line_fails(self):
        rewrite_lines(self.path, lambda lines: [lines[0], "{broken json", lines[2]])
        report = verify_ledger(self.dir)
        self.assertFalse(report["ok"])
        self.assertIn("json_error", self.codes(report))

    def test_missing_key_line_fails(self):
        def mutate(lines):
            record = json.loads(lines[0])
            del record["payload"]
            lines[0] = json.dumps(record)
            return lines

        rewrite_lines(self.path, mutate)
        report = verify_ledger(self.dir)
        self.assertFalse(report["ok"])
        self.assertIn("missing_keys", self.codes(report))

    def test_unknown_type_and_bad_actor_in_a_well_chained_line_fail(self):
        record = {
            "event_id": "forged-1",
            "ts": "2026-12-30T00:00:00Z",
            "seq": 4,
            "type": "llm_decided",
            "order_id": None,
            "trade_id": None,
            "actor": "llm:gpt",
            "mode": "paper",
            "payload": {},
            "prev_hash": json.loads(self.path.read_text(encoding="utf-8").splitlines()[-1])["hash"],
        }
        record = stamp(record, AUDIT_EVENT)
        record["hash"] = event_hash(record["prev_hash"], record)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
        report = verify_ledger(self.dir)
        self.assertFalse(report["ok"])
        codes = self.codes(report)
        self.assertIn("unknown_type", codes)
        self.assertIn("bad_actor", codes)

    def test_head_anchor_detects_truncated_tail(self):
        report = verify_ledger(self.dir)
        expected = {"seq": report["last_seq"], "hash": report["head_hash"]}
        self.assertTrue(verify_ledger(self.dir, expected_head=expected)["ok"])
        rewrite_lines(self.path, lambda lines: lines[:-1])
        truncated = verify_ledger(self.dir, expected_head=expected)
        self.assertFalse(truncated["ok"])
        self.assertIn("head_mismatch", self.codes(truncated))
        self.assertTrue(verify_ledger(self.dir)["ok"])

    def test_cross_file_chain_break_is_detected(self):
        append_event(self.dir, type="mode_change", ts="2027-01-01T00:00:05Z", actor="service:mode_gate", payload={"to": "paper"})
        first = self.dir / "2026-12.jsonl"
        rewrite_lines(first, lambda lines: lines[:-1])
        report = verify_ledger(self.dir)
        self.assertFalse(report["ok"])
        self.assertIn("prev_hash_mismatch", self.codes(report))
        self.assertEqual(report["problems"][0]["file"], "2027-01.jsonl")

    def test_empty_directory_verifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = verify_ledger(tmp)
            self.assertTrue(report["ok"])
            self.assertEqual(report["events"], 0)
            self.assertEqual(report["head_hash"], GENESIS)

    def test_missing_directory_verifies_empty(self):
        report = verify_ledger(self.dir / "does_not_exist")
        self.assertTrue(report["ok"])
        self.assertEqual(report["events"], 0)


class SchemaTests(unittest.TestCase):
    def test_schema_registered(self):
        self.assertIn(AUDIT_EVENT, SCHEMAS)
        self.assertEqual(AUDIT_EVENT, "apex.audit.event/v1")
        self.assertEqual(NULLABLE_BY_SCHEMA[AUDIT_EVENT], {"order_id", "trade_id"})

    def test_event_validates_with_nulls_and_fails_without_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = append_event(Path(tmp), type="intent_seen", ts=TS, actor="service:decision_gate", payload={})
        self.assertIsNone(record["order_id"])
        self.assertIsNone(record["trade_id"])
        recorded = validate(record)
        self.assertEqual(recorded["schema_version"], 1)
        broken = {key: value for key, value in record.items() if key != "payload"}
        with self.assertRaises(ValueError):
            validate(broken)

    def test_spec_lists_event_types(self):
        spec = AuditSpec().to_dict()
        self.assertEqual(spec["schema"], AUDIT_EVENT)
        self.assertEqual(spec["genesis"], "genesis")
        for kind in ("order_planned", "fill_recorded", "kill_switch_armed", "mode_change", "lifecycle_transition"):
            self.assertIn(kind, spec["event_types"])
        self.assertEqual(list(spec["event_types"]), list(EVENT_TYPES))


class IngestTests(unittest.TestCase):
    def decision(self, **overrides):
        record = {
            "instrument": "EURUSD",
            "as_of": "2026-12-24",
            "available": True,
            "decision": "no_trade",
            "reason": "no_validated_strategy",
            "intents": [],
        }
        record.update(overrides)
        return record

    def mode_state(self, mode="paper", as_of="2026-12-29T10:11:51+00:00", armed_by=None):
        return {
            "as_of": as_of,
            "mode": mode,
            "mode_record_present": True,
            "live_allowed": False,
            "arm": {"armed": bool(armed_by), "armed_by": armed_by},
        }

    def test_decision_ingest_no_trade_still_recorded(self):
        events = ingest_decision(self.decision())
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["type"], "intent_seen")
        self.assertEqual(event["ts"], "2026-12-24T23:59:59Z")
        self.assertEqual(event["actor"], "service:decision_gate")
        self.assertEqual(event["payload"]["instrument"], "EURUSD")
        self.assertEqual(event["payload"]["decision"], "no_trade")
        self.assertEqual(event["payload"]["intents"], 0)
        self.assertTrue(event["event_id"].startswith("intent-"))
        self.assertEqual(ingest_decision(self.decision())[0]["event_id"], event["event_id"])
        proposed = ingest_decision(self.decision(intents=[{"direction": "long"}]))
        self.assertEqual(proposed[0]["payload"]["intents"], 1)
        self.assertNotEqual(proposed[0]["event_id"], event["event_id"])

    def test_decision_ingest_skips_incomplete_record(self):
        self.assertEqual(ingest_decision({"instrument": "EURUSD"}), [])
        self.assertEqual(ingest_decision(None), [])

    def test_pretrade_ingest_only_evaluated_records(self):
        record = {
            "order_id": "ord-1",
            "intent_ref": "EURUSD|1w|s1|long|2026-12-24",
            "instrument": "EURUSD",
            "as_of": "2026-12-24",
            "status": "evaluated",
            "verdict": "rejected",
            "reason_codes": ["account_unavailable"],
            "approved_lots": None,
            "evaluated_at": "2026-12-24T12:00:00Z",
        }
        events = ingest_pretrade(record)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["type"], "pretrade_verdict")
        self.assertEqual(events[0]["order_id"], "ord-1")
        self.assertEqual(events[0]["payload"]["verdict"], "rejected")
        self.assertEqual(events[0]["ts"], "2026-12-24T12:00:00Z")
        self.assertEqual(ingest_pretrade(dict(record, status="no_intents")), [])
        self.assertEqual(ingest_pretrade(record, mode="live")[0]["mode"], "live")

    def test_mode_state_baseline_then_change(self):
        first = ingest_mode_state(self.mode_state())
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["type"], "mode_change")
        self.assertEqual(first[0]["payload"]["from"], None)
        self.assertEqual(first[0]["payload"]["to"], "paper")
        self.assertEqual(first[0]["actor"], "service:mode_gate")
        self.assertEqual(first[0]["ts"], "2026-12-29T10:11:51Z")
        self.assertEqual(ingest_mode_state(self.mode_state(), last_mode="paper"), [])
        moved = ingest_mode_state(self.mode_state(mode="micro_live", armed_by="abubakar"), last_mode="paper")
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0]["payload"]["from"], "paper")
        self.assertEqual(moved[0]["payload"]["to"], "micro_live")
        self.assertEqual(moved[0]["actor"], "human:abubakar")
        self.assertEqual(ingest_mode_state(None), [])
        self.assertEqual(ingest_mode_state({"mode": "yolo", "as_of": TS}), [])

    def test_kill_switch_state_events(self):
        armed = {
            "available": True,
            "armed": True,
            "trigger": "daily_loss",
            "armed_at": "2026-12-29T09:55:00Z",
            "disarmed_at": None,
            "actor": "service:kill_switch",
            "sequence": 1,
            "reason": "auto trip: daily_loss",
        }
        events = ingest_kill_switch_state(armed)
        self.assertEqual([e["type"] for e in events], ["kill_switch_armed"])
        self.assertEqual(events[0]["payload"]["trigger"], "daily_loss")
        self.assertEqual(events[0]["actor"], "service:kill_switch")
        clear = {
            "available": True,
            "armed": False,
            "armed_at": None,
            "disarmed_at": "2026-12-29T10:05:00Z",
            "actor": "human:abubakar",
            "sequence": 2,
            "reason": "manual disarm",
        }
        disarmed = ingest_kill_switch_state(clear)
        self.assertEqual([e["type"] for e in disarmed], ["kill_switch_disarmed"])
        self.assertEqual(disarmed[0]["actor"], "human:abubakar")
        idle = {"available": True, "armed": False, "armed_at": None, "disarmed_at": None}
        self.assertEqual(ingest_kill_switch_state(idle), [])
        self.assertEqual(ingest_kill_switch_state(None), [])

    def test_kill_switch_audit_lines_ingest_with_prefixed_ids(self):
        lines = [
            {"event_id": "ks-000001", "ts": "2026-12-29T09:55:00Z", "type": "kill_switch_armed", "actor": "human:abubakar", "payload": {"trigger": "manual"}},
            {"event_id": "ks-000002", "ts": "2026-12-29T10:05:00Z", "type": "kill_switch_disarmed", "actor": "service:kill_switch", "payload": {}},
            {"event_id": "ks-000003", "ts": TS, "type": "kill_switch_armed", "actor": "llm:gpt", "payload": {}},
            {"event_id": "ks-000004", "ts": TS, "type": "unknown", "actor": "service:x", "payload": {}},
        ]
        events = ingest_kill_switch_audit(lines)
        self.assertEqual([e["event_id"] for e in events], ["ksfile-ks-000001", "ksfile-ks-000002"])
        self.assertEqual([e["type"] for e in events], ["kill_switch_armed", "kill_switch_disarmed"])

    def test_feed_event_id_is_deterministic_and_honours_supplied(self):
        feed = [{"type": "send_attempt", "ts": TS, "actor": "service:order_routing", "payload": {"order_id": "ord-1"}, "order_id": "ord-1"}]
        first = ingest_feed(feed)
        second = ingest_feed(feed)
        self.assertEqual(first[0]["event_id"], second[0]["event_id"])
        self.assertTrue(first[0]["event_id"].startswith("feed-"))
        supplied = ingest_feed([dict(feed[0], event_id="my-id")])
        self.assertEqual(supplied[0]["event_id"], "my-id")

    def test_sort_events_is_deterministic(self):
        events = [
            {"ts": "2026-12-29T10:00:00Z", "type": "fill_recorded", "event_id": "b"},
            {"ts": "2026-12-24T23:59:59Z", "type": "intent_seen", "event_id": "a"},
            {"ts": "2026-12-29T10:00:00Z", "type": "broker_response", "event_id": "c"},
        ]
        ordered = sort_events(events)
        self.assertEqual([e["event_id"] for e in ordered], ["a", "c", "b"])

    def test_reingest_is_idempotent_on_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            events = ingest_decision(self.decision()) + ingest_mode_state(self.mode_state())
            first = append_events(Path(tmp), sort_events(events))
            second = append_events(Path(tmp), sort_events(events))
            self.assertEqual(len(first), 2)
            self.assertEqual(second, [])
            self.assertEqual(len(read_events(Path(tmp))), 2)
            self.assertEqual(verify_ledger(Path(tmp))["last_mode"], "paper")


class RunToolTests(unittest.TestCase):
    def _run(self, *extra):
        script = APEX / "_tools" / "run_audit.py"
        return subprocess.run(
            [sys.executable, str(script), *extra],
            cwd=str(APEX),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_real_capture_writes_three_events_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = self._run("--date", "2026-12-29", "--audit-dir", tmp)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("+3 event(s) written", proc.stdout)
            report = verify_ledger(tmp)
            self.assertTrue(report["ok"], report["problems"])
            self.assertEqual(report["files"], ["2026-12.jsonl"])
            self.assertEqual(report["events"], 3)
            self.assertEqual(report["first_seq"], 1)
            self.assertEqual(report["last_seq"], 3)
            self.assertEqual(report["types"], {"intent_seen": 2, "mode_change": 1})
            self.assertEqual(report["last_mode"], "paper")
            lines = read_events(tmp)
            self.assertEqual(lines[0]["prev_hash"], "genesis")
            self.assertEqual(lines[1]["prev_hash"], lines[0]["hash"])
            self.assertEqual(lines[2]["prev_hash"], lines[1]["hash"])
            for line in lines:
                self.assertEqual(line["schema"], "apex.audit.event/v1")
                self.assertEqual(line["mode"], "paper")
            intents = [line for line in lines if line["type"] == "intent_seen"]
            self.assertEqual(sorted(line["payload"]["instrument"] for line in intents), ["EURUSD", "XAUUSD"])
            for line in intents:
                self.assertEqual(line["payload"]["decision"], "no_trade")
                self.assertEqual(line["payload"]["intents"], 0)
            self.assertFalse(any(line["type"].startswith("kill_switch") for line in lines))

            second = self._run("--date", "2026-12-29", "--audit-dir", tmp)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn("+0 event(s) written", second.stdout)
            self.assertEqual(len(read_events(tmp)), 3)

    def test_verify_command_passes_and_prints_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._run("--date", "2026-12-29", "--audit-dir", tmp)
            proc = self._run("--verify", "--audit-dir", tmp)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("verify: OK", proc.stdout)
            self.assertIn("events 3", proc.stdout)
            self.assertIn("types: intent_seen=2 mode_change=1", proc.stdout)

    def test_tampered_ledger_blocks_run_and_verify_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._run("--date", "2026-12-29", "--audit-dir", tmp)
            path = Path(tmp) / "2026-12.jsonl"
            record = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
            record["payload"]["decision"] = "propose"
            lines = path.read_text(encoding="utf-8").splitlines()
            lines[0] = json.dumps(record)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            before = path.read_text(encoding="utf-8")

            verify = self._run("--verify", "--audit-dir", tmp)
            self.assertEqual(verify.returncode, 1)
            self.assertIn("hash_mismatch", verify.stdout)

            blocked = self._run("--date", "2026-12-29", "--audit-dir", tmp)
            self.assertEqual(blocked.returncode, 2)
            self.assertIn("refusing to append", blocked.stdout)
            self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_expect_head_anchor(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._run("--date", "2026-12-29", "--audit-dir", tmp)
            report = verify_ledger(tmp)
            anchor = f"{report['last_seq']}:{report['head_hash']}"
            ok = self._run("--verify", "--audit-dir", tmp, "--expect-head", anchor)
            self.assertEqual(ok.returncode, 0, ok.stdout)
            bad = self._run("--verify", "--audit-dir", tmp, "--expect-head", "9:deadbeef")
            self.assertEqual(bad.returncode, 1)
            self.assertIn("head_mismatch", bad.stdout)

    def test_events_feed_is_appended_with_order_and_trade_ids(self):
        feed = [
            {
                "type": "order_planned",
                "ts": "2026-12-29T10:20:00Z",
                "actor": "service:order_construction",
                "order_id": "ord-abc",
                "payload": {"instrument": "EURUSD", "lots": 0.01},
            },
            {
                "type": "fill_recorded",
                "ts": "2026-12-29T10:21:00Z",
                "actor": "broker:mt5",
                "order_id": "ord-abc",
                "trade_id": "trd-abc",
                "payload": {"lots": 0.01, "price": 1.085},
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            feed_path = Path(tmp) / "feed.jsonl"
            feed_path.write_text("\n".join(json.dumps(row) for row in feed) + "\n", encoding="utf-8")
            audit_dir = Path(tmp) / "audit"
            proc = self._run("--date", "2026-12-29", "--audit-dir", str(audit_dir), "--events", str(feed_path))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            lines = read_events(audit_dir)
            self.assertEqual(len(lines), 5)
            fills = [line for line in lines if line["type"] == "fill_recorded"]
            self.assertEqual(len(fills), 1)
            self.assertEqual(fills[0]["order_id"], "ord-abc")
            self.assertEqual(fills[0]["trade_id"], "trd-abc")
            self.assertEqual(fills[0]["actor"], "broker:mt5")
            self.assertTrue(verify_ledger(audit_dir)["ok"])

    def test_bad_feed_event_is_rejected_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed_path = Path(tmp) / "bad.jsonl"
            feed_path.write_text(
                json.dumps({"type": "order_planned", "ts": TS, "actor": "llm:gpt", "payload": {}}) + "\n",
                encoding="utf-8",
            )
            audit_dir = Path(tmp) / "audit"
            proc = self._run("--date", "2026-12-29", "--audit-dir", str(audit_dir), "--events", str(feed_path))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("fail-closed", proc.stdout)
            self.assertEqual(read_events(audit_dir), [])


if __name__ == "__main__":
    unittest.main()
