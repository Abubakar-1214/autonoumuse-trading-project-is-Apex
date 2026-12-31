"""Tests for 10_governance/06_observability_tracing.

Sab se ahem baatein:

    * observe-only: traces and health never approve, block or mutate anything
    * deterministic: same input -> same run_id, same record; run_id derives from
      source + source_ref + started_at + actor
    * audit-derived runs: events grouped by (actor, ts); 5 real events -> 3 runs;
      2 agent briefs -> 2 agent_brief runs
    * no invented metrics: latency/cost stay null and telemetry says unavailable
    * no secrets: tool-call args are scrubbed and stored as sha256 digest only
    * immutability: existing run file is never overwritten; a different record
      for the same run_id is a conflict (exit 1)
    * look-ahead: only inputs dated <= as_of are read
    * health fail-closed: audit_chain fail, broker unavailable, kill switch
      armed, partial telemetry -> health partial/unavailable, never green
    * real captures: audit ledger + agent briefs + recon/account + mode + kill
      switch + eval run on disk today
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "10_governance" / "06_observability_tracing"))
sys.path.insert(0, str(APEX / "08_risk_execution" / "10_audit"))

import audit_ledger  # noqa: E402
from records import (  # noqa: E402
    NULLABLE_BY_SCHEMA,
    OBS_HEALTH,
    SCHEMAS,
    TRACE_INDEX,
    TRACE_RUN,
    stamp,
    validate,
)
from observability_tracing import (  # noqa: E402
    AUDIT_DIR,
    BRIEFS_DIR,
    KILL_PATH,
    MODE_PATH,
    RECON_DIR,
    TraceConflict,
    TraceError,
    args_digest,
    audit_runs,
    brief_runs,
    build_health,
    build_index,
    canonical_json,
    date_part,
    default_as_of,
    derive_runs,
    feed_runs,
    load_audit,
    normalise_tool_call,
    parse_ts,
    run_identity,
    run_tracing,
    scrub_value,
    write_run,
    within_as_of,
)

RUN_TOOL = APEX / "_tools" / "run_observability_tracing.py"
AS_OF = "2026-12-30"


def run_cli(*args, cwd=None):
    return subprocess.run(
        [sys.executable, str(RUN_TOOL)] + list(args),
        cwd=str(cwd or APEX),
        capture_output=True,
        text=True,
    )


def write_json(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


BRIEF_DOC = {
    "instrument": "EURUSD",
    "as_of": "2026-12-20",
    "available": True,
    "decision": "no_trade",
    "reason": "abstention_gate",
    "workflow": {
        "name": "decision_cycle",
        "runtime": "agno",
        "steps": [
            {"step": "observe", "stopped": False},
            {"step": "review", "stopped": False},
            {"step": "gate", "stopped": True},
        ],
        "review_meta": {"runtime": "dry_run", "model_id": None},
    },
}

AUDIT_EVENTS = [
    {
        "type": "intent_seen",
        "ts": "2026-12-24T23:59:59Z",
        "actor": "service:decision_gate",
        "mode": "paper",
        "payload": {"instrument": "XAUUSD", "decision": "no_trade", "intents": 0},
    },
    {
        "type": "intent_seen",
        "ts": "2026-12-24T23:59:59Z",
        "actor": "service:decision_gate",
        "mode": "paper",
        "payload": {"instrument": "EURUSD", "decision": "no_trade", "intents": 0},
    },
    {
        "type": "mode_change",
        "ts": "2026-12-29T10:11:51Z",
        "actor": "service:mode_gate",
        "mode": "paper",
        "payload": {"from": None, "to": "paper", "live_allowed": False},
    },
    {
        "type": "reconciliation",
        "ts": "2026-12-29T23:59:59Z",
        "actor": "service:position_reconciliation",
        "mode": "paper",
        "payload": {"as_of": "2026-12-29", "status": "unavailable", "broker_available": False},
    },
    {
        "type": "reconciliation",
        "ts": "2026-12-29T23:59:59Z",
        "actor": "service:position_reconciliation",
        "mode": "paper",
        "payload": {"as_of": "2026-12-29", "status": "no_book", "broker_available": True},
    },
]


def make_root(tmp, *, events=None, brief=True, recon=True, mode=True, kill=True):
    root = Path(tmp)
    if events is not None:
        audit_ledger.append_events(root / AUDIT_DIR, events)
    if brief:
        write_json(root / BRIEFS_DIR / "EURUSD" / "2026-12-20.json", BRIEF_DOC)
        xau = dict(BRIEF_DOC)
        xau["instrument"] = "XAUUSD"
        write_json(root / BRIEFS_DIR / "XAUUSD" / "2026-12-20.json", xau)
    if recon:
        write_json(
            root / RECON_DIR / "2026-12-29.json",
            {
                "as_of": "2026-12-29",
                "available": True,
                "status": "no_book",
                "mismatch_count": 0,
                "account": {
                    "as_of": "2026-12-29T23:59:59Z",
                    "available": True,
                    "connected": True,
                    "source": "mt5.live",
                },
            },
        )
        write_json(
            root / RECON_DIR / "account" / "2026-12-29.json",
            {
                "as_of": "2026-12-29T23:59:59Z",
                "available": True,
                "connected": True,
                "source": "mt5.live",
                "equity": 100.0,
                "currency": "USD",
            },
        )
    if mode:
        write_json(
            root / MODE_PATH,
            {
                "as_of": "2026-12-29T10:11:51+00:00",
                "available": True,
                "mode": "paper",
                "live_allowed": False,
                "manual_approval_required": True,
                "arm": {"armed": False},
            },
        )
    if kill:
        write_json(
            root / KILL_PATH,
            {
                "as_of": "2026-12-29",
                "available": True,
                "status": "clear",
                "armed": False,
                "trigger": None,
                "armed_at": None,
                "sequence": 0,
            },
        )
    return root


def write_feed(path, items):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(item) for item in items) + "\n", encoding="utf-8")
    return path


# ------------------------------------------------------------------- schema


class SchemaTests(unittest.TestCase):
    def test_schemas_registered(self):
        self.assertIn(TRACE_RUN, SCHEMAS)
        self.assertIn(TRACE_INDEX, SCHEMAS)
        self.assertIn(OBS_HEALTH, SCHEMAS)
        for key in ("run_id", "kind", "actor", "source", "source_ref", "started_at", "status", "steps", "tool_calls", "errors"):
            self.assertIn(key, SCHEMAS[TRACE_RUN])
        for key in ("as_of", "status", "runs", "counts", "telemetry", "spec", "limits"):
            self.assertIn(key, SCHEMAS[TRACE_INDEX])
        for key in ("as_of", "status", "sources_checked", "checks", "last_event_at", "reason"):
            self.assertIn(key, SCHEMAS[OBS_HEALTH])

    def test_nullable_fields(self):
        self.assertEqual(NULLABLE_BY_SCHEMA[TRACE_RUN], {"ended_at", "duration_ms", "cost"})
        self.assertEqual(NULLABLE_BY_SCHEMA[OBS_HEALTH], {"last_event_at", "reason"})
        self.assertNotIn(TRACE_INDEX, NULLABLE_BY_SCHEMA)

    def test_validate_rejects_missing_run_id(self):
        record = stamp(
            {
                "kind": "manual",
                "actor": "service:x",
                "source": "run_feed",
                "source_ref": "x",
                "started_at": "2026-12-29T00:00:00Z",
                "ended_at": None,
                "duration_ms": None,
                "cost": None,
                "status": "ok",
                "steps": [],
                "tool_calls": [],
                "errors": [],
                "telemetry": {},
                "caveats": [],
            },
            TRACE_RUN,
        )
        with self.assertRaises(ValueError):
            validate(record)

    def test_validate_rejects_null_non_nullable(self):
        record = stamp(
            {
                "run_id": "run-0000000000000000",
                "kind": "manual",
                "actor": "service:x",
                "source": "run_feed",
                "source_ref": "x",
                "started_at": None,
                "ended_at": None,
                "duration_ms": None,
                "cost": None,
                "status": "ok",
                "steps": [],
                "tool_calls": [],
                "errors": [],
                "telemetry": {},
                "caveats": [],
            },
            TRACE_RUN,
        )
        with self.assertRaises(ValueError):
            validate(record)


# ------------------------------------------------------------------ scrubber


class ScrubberTests(unittest.TestCase):
    def test_secret_key_redacted(self):
        digest, redacted = args_digest({"api_key": "sk-live-supersecret1234567890", "symbol": "EURUSD"})
        self.assertIn("api_key", redacted)
        self.assertNotIn("supersecret", digest)
        scrubbed, _ = scrub_value({"api_key": "sk-live-supersecret1234567890", "symbol": "EURUSD"})
        self.assertEqual(scrubbed["api_key"], "<redacted>")
        self.assertEqual(scrubbed["symbol"], "EURUSD")

    def test_secret_pattern_inside_text_masked(self):
        scrubbed, redacted = scrub_value({"note": "use token ghp_abcdefghijklmnopqrstuvwxyz123456 now"})
        self.assertNotIn("ghp_", scrubbed["note"])
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", scrubbed["note"])
        self.assertTrue(redacted)

    def test_args_digest_deterministic(self):
        first, _ = args_digest({"b": 2, "a": 1})
        second, _ = args_digest({"a": 1, "b": 2})
        third, _ = args_digest({"a": 1, "b": 3})
        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)
        self.assertNotEqual(first, third)

    def test_normalise_tool_call_stores_digest_only(self):
        call = normalise_tool_call({"name": "fred.fetch", "args": {"series": "DGS10", "api_key": "sk-abc123456789012345678"}, "status": "ok"})
        self.assertEqual(call["name"], "fred.fetch")
        self.assertEqual(call["status"], "ok")
        self.assertEqual(len(call["args_digest"]), 64)
        self.assertIn("redacted_fields", call)
        self.assertNotIn("sk-abc", json.dumps(call))
        self.assertFalse(any("series" in key for key in call))

    def test_normalise_tool_call_rejects_bad_input(self):
        with self.assertRaises(TraceError):
            normalise_tool_call("not-an-object")
        with self.assertRaises(TraceError):
            normalise_tool_call({"args": {}})
        with self.assertRaises(TraceError):
            normalise_tool_call({"name": "x", "status": "weird"})


# ------------------------------------------------------------------ identity


class IdentityTests(unittest.TestCase):
    def test_run_identity_deterministic(self):
        first = run_identity("audit_ledger", "a.jsonl", "2026-12-29T10:11:51Z", "service:mode_gate")
        second = run_identity("audit_ledger", "a.jsonl", "2026-12-29T10:11:51Z", "service:mode_gate")
        third = run_identity("audit_ledger", "a.jsonl", "2026-12-29T10:11:52Z", "service:mode_gate")
        self.assertEqual(first, second)
        self.assertNotEqual(first, third)
        self.assertTrue(first.startswith("run-"))
        self.assertEqual(len(first), 20)

    def test_date_helpers(self):
        self.assertEqual(date_part("2026-12-29T23:59:59Z"), "2026-12-29")
        self.assertEqual(date_part("2026-12-29"), "2026-12-29")
        self.assertIsNone(date_part("not-a-date"))
        self.assertIsNone(date_part("2026-13-40"))
        self.assertIsNotNone(parse_ts("2026-12-29T10:11:51+00:00"))
        self.assertIsNone(parse_ts("nope"))
        self.assertTrue(within_as_of("2026-12-29T23:59:59Z", "2026-12-30"))
        self.assertFalse(within_as_of("2026-12-31T00:00:00Z", "2026-12-30"))


# ------------------------------------------------------- audit-derived runs


class AuditDerivedTests(unittest.TestCase):
    def test_grouping_by_actor_and_ts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=AUDIT_EVENTS, brief=False, recon=False, mode=False, kill=False)
            runs = derive_runs(root, AS_OF)
            kinds = sorted(run["kind"] for run in runs)
            self.assertEqual(kinds, ["decision_gate", "mode_gate", "reconciliation"])
            by_kind = {run["kind"]: run for run in runs}
            self.assertEqual(len(by_kind["decision_gate"]["steps"]), 2)
            self.assertEqual(len(by_kind["reconciliation"]["steps"]), 2)
            self.assertEqual(by_kind["decision_gate"]["status"], "ok")
            self.assertEqual(by_kind["mode_gate"]["status"], "ok")
            self.assertEqual(by_kind["reconciliation"]["status"], "unknown")
            outcomes = sorted(step.get("outcome") for step in by_kind["reconciliation"]["steps"])
            self.assertEqual(outcomes, ["no_book", "unavailable"])
            for run in runs:
                self.assertIsNone(run["duration_ms"])
                self.assertIsNone(run["cost"])
                self.assertFalse(run["telemetry"]["latency"])
                self.assertFalse(run["telemetry"]["cost"])
                self.assertTrue(run["caveats"])
                for step in run["steps"]:
                    self.assertIsNone(step["latency_ms"])
                    self.assertIsNone(step["cost"])
                    self.assertTrue(step["evidence_ref"].startswith(AUDIT_DIR))

    def test_different_actors_split_runs(self):
        events = [
            {"type": "reconciliation", "ts": "2026-12-29T23:59:59Z", "actor": "service:a", "payload": {"status": "no_book"}},
            {"type": "reconciliation", "ts": "2026-12-29T23:59:59Z", "actor": "service:b", "payload": {"status": "no_book"}},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=events, brief=False, recon=False, mode=False, kill=False)
            runs = derive_runs(root, AS_OF)
            self.assertEqual(len(runs), 2)
            self.assertEqual({run["actor"] for run in runs}, {"service:a", "service:b"})

    def test_error_event_makes_error_run(self):
        events = [
            {
                "type": "error",
                "ts": "2026-12-29T12:00:00Z",
                "actor": "service:order_routing",
                "payload": {"code": "broker_down", "reason": "mt5 bridge did not answer"},
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=events, brief=False, recon=False, mode=False, kill=False)
            runs = derive_runs(root, AS_OF)
            self.assertEqual(len(runs), 1)
            run = runs[0]
            self.assertEqual(run["status"], "error")
            self.assertEqual(run["kind"], "error")
            self.assertEqual(run["errors"][0]["code"], "broker_down")
            self.assertFalse(any(step["status"] == "ok" for step in run["steps"]))

    def test_derived_run_validates_and_is_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=AUDIT_EVENTS, brief=False, recon=False, mode=False, kill=False)
            first = derive_runs(root, AS_OF)
            second = derive_runs(root, AS_OF)
            self.assertEqual(canonical_json(first), canonical_json(second))
            for run in first:
                validate(run)
                self.assertEqual(run["schema"], TRACE_RUN)

    def test_look_ahead_excludes_future_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=AUDIT_EVENTS, brief=False, recon=False, mode=False, kill=False)
            runs = derive_runs(root, "2026-12-28")
            self.assertEqual([run["kind"] for run in runs], ["decision_gate"])
            self.assertEqual(runs[0]["started_at"], "2026-12-24T23:59:59Z")


# -------------------------------------------------------------- briefs


class BriefTests(unittest.TestCase):
    def test_brief_becomes_agent_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=None, brief=True, recon=False, mode=False, kill=False)
            runs = [run for run in brief_runs(root, AS_OF) if run["attributes"]["instrument"] == "EURUSD"]
            self.assertEqual(len(runs), 1)
            run = runs[0]
            self.assertEqual(run["kind"], "agent_brief")
            self.assertEqual(run["actor"], "agent:decision_cycle")
            self.assertEqual(run["status"], "ok")
            self.assertIsNone(run["ended_at"])
            self.assertIsNone(run["duration_ms"])
            self.assertEqual([step["step"] for step in run["steps"]], ["observe", "review", "gate"])
            self.assertEqual(run["steps"][2]["status"], "stopped")
            self.assertEqual(run["attributes"]["instrument"], "EURUSD")
            self.assertEqual(run["attributes"]["runtime"], "dry_run")
            self.assertTrue(run["steps"][0]["evidence_ref"].startswith(BRIEFS_DIR))

    def test_brief_unavailable_is_unknown(self):
        doc = dict(BRIEF_DOC)
        doc["available"] = False
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_json(root / BRIEFS_DIR / "EURUSD" / "2026-12-20.json", doc)
            runs = brief_runs(root, AS_OF)
            self.assertEqual(runs[0]["status"], "unknown")

    def test_brief_after_as_of_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=None, brief=True, recon=False, mode=False, kill=False)
            self.assertEqual(brief_runs(root, "2026-12-19"), [])


# ------------------------------------------------------------- run feed


class FeedTests(unittest.TestCase):
    def test_feed_run_with_timing_cost_and_tool_calls(self):
        item = {
            "kind": "schedule",
            "started_at": "2026-12-29T06:00:00Z",
            "ended_at": "2026-12-29T06:00:02Z",
            "duration_ms": 2000,
            "cost": 0.03,
            "actor": "service:agentos",
            "status": "ok",
            "tool_calls": [
                {"name": "fred.fetch", "args": {"series": "DGS10", "api_key": "sk-live-1234567890abcdef"}, "status": "ok"}
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            feed = write_feed(Path(tmp) / "runs.jsonl", [item])
            runs = feed_runs(feed, AS_OF)
            self.assertEqual(len(runs), 1)
            run = runs[0]
            self.assertEqual(run["kind"], "schedule")
            self.assertEqual(run["duration_ms"], 2000)
            self.assertEqual(run["cost"], 0.03)
            self.assertTrue(run["telemetry"]["latency"])
            self.assertTrue(run["telemetry"]["cost"])
            self.assertEqual(run["telemetry"]["tool_calls"], 1)
            call = run["tool_calls"][0]
            self.assertEqual(call["name"], "fred.fetch")
            self.assertEqual(len(call["args_digest"]), 64)
            self.assertIn("redacted_fields", call)
            raw = json.dumps(run)
            self.assertNotIn("sk-live", raw)
            self.assertNotIn("1234567890abcdef", raw)

    def test_feed_steps_and_error_status(self):
        item = {
            "kind": "retraining_gate",
            "started_at": "2026-12-29T07:00:00Z",
            "actor": "service:retraining_queue",
            "steps": [
                {"step": "collect", "status": "ok", "latency_ms": 12.5},
                {"step": "promote", "status": "error", "latency_ms": 3.0},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            feed = write_feed(Path(tmp) / "runs.jsonl", [item])
            runs = feed_runs(feed, AS_OF)
            run = runs[0]
            self.assertEqual(run["status"], "error")
            self.assertEqual(len(run["steps"]), 2)
            self.assertEqual(run["steps"][0]["latency_ms"], 12.5)
            self.assertTrue(run["telemetry"]["latency"])
            self.assertFalse(run["telemetry"]["cost"])
            self.assertEqual(run["errors"][0]["step"], "promote")

    def test_feed_future_item_skipped(self):
        item = {"kind": "schedule", "started_at": "2026-12-31T00:00:00Z", "status": "ok", "duration_ms": 1}
        with tempfile.TemporaryDirectory() as tmp:
            feed = write_feed(Path(tmp) / "runs.jsonl", [item])
            self.assertEqual(feed_runs(feed, AS_OF), [])

    def test_feed_rejects_bad_lines(self):
        bad_items = [
            {"kind": "nope", "started_at": "2026-12-29T00:00:00Z"},
            {"kind": "schedule"},
            {"kind": "schedule", "started_at": "yesterday"},
            {"kind": "schedule", "started_at": "2026-12-29T00:00:00Z", "ended_at": "2026-12-28T00:00:00Z"},
            {"kind": "schedule", "started_at": "2026-12-29T00:00:00Z", "status": "weird"},
            {"kind": "schedule", "started_at": "2026-12-29T00:00:00Z", "duration_ms": -5},
            {"kind": "schedule", "started_at": "2026-12-29T00:00:00Z", "cost": "lots"},
            {"kind": "schedule", "started_at": "2026-12-29T00:00:00Z", "tool_calls": [{"args": {}}]},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for index, item in enumerate(bad_items):
                feed = write_feed(Path(tmp) / f"bad_{index}.jsonl", [item])
                with self.assertRaises(TraceError):
                    feed_runs(feed, AS_OF)
            broken = Path(tmp) / "broken.jsonl"
            broken.write_text("{not json}\n", encoding="utf-8")
            with self.assertRaises(TraceError):
                feed_runs(broken, AS_OF)
            with self.assertRaises(TraceError):
                feed_runs(Path(tmp) / "missing.jsonl", AS_OF)


# --------------------------------------------------------------- index


class IndexTests(unittest.TestCase):
    def test_index_partial_without_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=AUDIT_EVENTS, brief=True, recon=False, mode=False, kill=False)
            runs = derive_runs(root, AS_OF)
            index = build_index(runs, AS_OF)
            validate(index)
            self.assertEqual(index["status"], "partial")
            self.assertEqual(index["counts"]["total"], 5)
            self.assertEqual(
                index["counts"]["by_kind"],
                {"agent_brief": 2, "decision_gate": 1, "mode_gate": 1, "reconciliation": 1},
            )
            self.assertEqual(index["counts"]["by_status"], {"ok": 4, "unknown": 1})
            self.assertEqual(index["telemetry"]["latency"], "unavailable")
            self.assertEqual(index["telemetry"]["cost"], "unavailable")
            self.assertEqual(index["telemetry"]["tool_calls"], 0)
            for row in index["runs"]:
                self.assertIn("run_id", row)
                self.assertIn("started_at", row)

    def test_index_available_when_latency_and_cost_present(self):
        item = {
            "kind": "schedule",
            "started_at": "2026-12-29T06:00:00Z",
            "duration_ms": 1500,
            "cost": 0.01,
            "status": "ok",
            "tool_calls": [{"name": "x", "args": {}, "status": "ok"}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            feed = write_feed(Path(tmp) / "runs.jsonl", [item])
            runs = feed_runs(feed, AS_OF)
            index = build_index(runs, AS_OF)
            self.assertEqual(index["status"], "available")
            self.assertEqual(index["telemetry"]["latency"], "available")
            self.assertEqual(index["telemetry"]["cost"], "available")
            self.assertEqual(index["telemetry"]["tool_calls"], 1)

    def test_index_empty(self):
        index = build_index([], AS_OF)
        self.assertEqual(index["status"], "empty")
        self.assertEqual(index["counts"]["total"], 0)
        self.assertEqual(index["telemetry"]["latency"], "unavailable")


# --------------------------------------------------------------- health


class HealthTests(unittest.TestCase):
    def test_empty_root_is_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = run_tracing(root, AS_OF, write=False)
            health = result["health"]
            self.assertEqual(health["status"], "unavailable")
            self.assertTrue(health["reason"])
            checks = {check["name"]: check["status"] for check in health["checks"]}
            self.assertEqual(checks["audit_chain"], "unavailable")
            self.assertEqual(checks["broker_available"], "unavailable")
            self.assertEqual(checks["latency_available"], "unavailable")
            self.assertEqual(checks["cost_available"], "unavailable")
            self.assertEqual(checks["scheduler"], "unavailable")
            self.assertEqual(result["index"]["status"], "empty")

    def test_partial_health_on_real_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=AUDIT_EVENTS, brief=True, recon=True, mode=True, kill=True)
            result = run_tracing(root, AS_OF, write=False)
            health = result["health"]
            validate(health)
            self.assertEqual(health["status"], "partial")
            checks = {check["name"]: check["status"] for check in health["checks"]}
            self.assertEqual(checks["audit_chain"], "pass")
            self.assertEqual(checks["trace_coverage"], "pass")
            self.assertEqual(checks["broker_available"], "pass")
            self.assertEqual(checks["mode"], "pass")
            self.assertEqual(checks["kill_switch"], "pass")
            self.assertEqual(checks["latency_available"], "unavailable")
            self.assertEqual(checks["cost_available"], "unavailable")
            self.assertEqual(checks["scheduler"], "unavailable")
            self.assertEqual(health["last_event_at"], "2026-12-29T23:59:59Z")
            names = [source["name"] for source in health["sources_checked"]]
            for name in ("audit_ledger", "agent_briefs", "reconciliation", "account_snapshot", "mode_gate", "kill_switch", "cost_ledger", "scheduler"):
                self.assertIn(name, names)

    def test_available_health_requires_full_telemetry(self):
        item = {
            "kind": "schedule",
            "started_at": "2026-12-29T06:00:00Z",
            "duration_ms": 1500,
            "cost": 0.01,
            "actor": "service:agentos",
            "status": "ok",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=AUDIT_EVENTS, brief=True, recon=True, mode=True, kill=True)
            feed = write_feed(Path(tmp) / "runs.jsonl", [item])
            result = run_tracing(root, AS_OF, write=False, runs_feed=feed)
            self.assertEqual(result["index"]["status"], "available")
            self.assertEqual(result["health"]["status"], "available")
            self.assertIsNone(result["health"]["reason"])
            checks = {check["name"]: check["status"] for check in result["health"]["checks"]}
            self.assertEqual(checks["latency_available"], "pass")
            self.assertEqual(checks["cost_available"], "pass")
            self.assertEqual(checks["scheduler"], "pass")

    def test_tampered_audit_chain_fails_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=AUDIT_EVENTS, brief=False, recon=False, mode=False, kill=False)
            ledger = root / AUDIT_DIR / "2026-12.jsonl"
            lines = ledger.read_text(encoding="utf-8").splitlines()
            first = json.loads(lines[0])
            first["payload"]["decision"] = "tampered"
            lines[0] = json.dumps(first)
            ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")
            result = run_tracing(root, AS_OF, write=False)
            checks = {check["name"]: check["status"] for check in result["health"]["checks"]}
            self.assertEqual(checks["audit_chain"], "fail")
            self.assertTrue(result["audit_report"]["ok"] is False)

    def test_broker_unavailable_and_armed_kill_switch_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=AUDIT_EVENTS, brief=False, recon=False, mode=False, kill=True)
            write_json(
                root / RECON_DIR / "2026-12-29.json",
                {
                    "as_of": "2026-12-29",
                    "available": True,
                    "status": "unavailable",
                    "account": {"available": False, "connected": False, "source": None},
                },
            )
            write_json(
                root / KILL_PATH,
                {"as_of": "2026-12-29", "available": True, "status": "armed", "armed": True, "trigger": "daily_loss", "armed_at": "2026-12-29T12:00:00Z"},
            )
            result = run_tracing(root, AS_OF, write=False)
            checks = {check["name"]: check["status"] for check in result["health"]["checks"]}
            self.assertEqual(checks["broker_available"], "fail")
            self.assertEqual(checks["kill_switch"], "fail")
            self.assertEqual(result["health"]["status"], "partial")

    def test_mode_live_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=AUDIT_EVENTS, brief=False, recon=False, mode=False, kill=False)
            write_json(
                root / MODE_PATH,
                {
                    "as_of": "2026-12-29T10:11:51+00:00",
                    "available": True,
                    "mode": "micro_live",
                    "live_allowed": True,
                    "arm": {"armed": True},
                },
            )
            result = run_tracing(root, AS_OF, write=False)
            checks = {check["name"]: check["status"] for check in result["health"]["checks"]}
            self.assertEqual(checks["mode"], "warn")

    def test_mode_after_as_of_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=AUDIT_EVENTS, brief=False, recon=False, mode=True, kill=False)
            result = run_tracing(root, "2026-12-28", write=False)
            checks = {check["name"]: check["status"] for check in result["health"]["checks"]}
            self.assertEqual(checks["mode"], "unavailable")
            self.assertEqual(checks["broker_available"], "unavailable")


# --------------------------------------------------------- writing / dedupe


class WriteTests(unittest.TestCase):
    def test_write_and_duplicate_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=AUDIT_EVENTS, brief=True, recon=True, mode=True, kill=True)
            out = Path(tmp) / "out"
            first = run_tracing(root, AS_OF, write=True, out_root=out)
            self.assertEqual(first["written"], 5)
            self.assertEqual(first["duplicates"], 0)
            for path in first["run_paths"]:
                self.assertTrue(Path(path).exists())
            self.assertTrue((out / "tracing" / "index.json").exists())
            self.assertTrue((out / "observability" / "health" / f"{AS_OF}.json").exists())
            second = run_tracing(root, AS_OF, write=True, out_root=out)
            self.assertEqual(second["written"], 0)
            self.assertEqual(second["duplicates"], 5)

    def test_conflicting_run_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp, events=AUDIT_EVENTS, brief=False, recon=False, mode=False, kill=False)
            out = Path(tmp) / "out"
            runs = derive_runs(root, AS_OF)
            write_run(out, runs[0])
            tampered = json.loads(json.dumps(runs[0]))
            tampered["status"] = "error"
            with self.assertRaises(TraceConflict):
                write_run(out, tampered)
            # same content is a duplicate, not a conflict
            again = write_run(out, runs[0])
            self.assertTrue(again["duplicate"])

    def test_run_tool_conflict_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            first = run_cli("--date", AS_OF, "--out", str(out))
            self.assertEqual(first.returncode, 0, first.stderr)
            runs_dir = out / "tracing" / "runs"
            target = sorted(runs_dir.glob("*.json"))[0]
            doc = json.loads(target.read_text(encoding="utf-8"))
            doc["status"] = "error" if doc["status"] != "error" else "ok"
            target.write_text(json.dumps(doc), encoding="utf-8")
            second = run_cli("--date", AS_OF, "--out", str(out))
            self.assertEqual(second.returncode, 1)
            self.assertIn("conflict", second.stdout.lower())


# ------------------------------------------------------------- run tool


class RunToolTests(unittest.TestCase):
    def test_dry_run_reports_real_captures(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_cli("--date", AS_OF, "--out", str(Path(tmp) / "out"), "--dry-run")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("health: status partial", result.stdout)
            self.assertIn("audit_chain pass", result.stdout)
            self.assertIn("latency unavailable", result.stdout)
            self.assertIn("cost unavailable", result.stdout)
            self.assertIn("runs 5", result.stdout)
            self.assertFalse((Path(tmp) / "out").exists())

    def test_default_date_and_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            result = run_cli("--out", str(out))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            import re

            match = re.search(r"as_of (\d{4}-\d{2}-\d{2})", result.stdout)
            self.assertIsNotNone(match, result.stdout)
            as_of = match.group(1)
            self.assertGreaterEqual(as_of, "2026-12-29")
            health = json.loads((out / "observability" / "health" / f"{as_of}.json").read_text(encoding="utf-8"))
            self.assertEqual(health["schema"], OBS_HEALTH)
            index = json.loads((out / "tracing" / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(index["schema"], TRACE_INDEX)
            self.assertEqual(index["counts"]["total"], 5)

    def test_bad_feed_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "feed.jsonl"
            feed.write_text(json.dumps({"kind": "nope", "started_at": AS_OF + "T00:00:00Z"}) + "\n", encoding="utf-8")
            result = run_cli("--date", AS_OF, "--runs", str(feed), "--out", str(Path(tmp) / "out"), "--dry-run")
            self.assertEqual(result.returncode, 2)
            self.assertIn("run feed unusable", result.stdout)

    def test_bad_date_exit_2(self):
        result = run_cli("--date", "not-a-date", "--dry-run")
        self.assertEqual(result.returncode, 2)


# ------------------------------------------------------- real captures


class RealCaptureTests(unittest.TestCase):
    def test_real_runs_from_audit_and_briefs(self):
        runs = derive_runs(APEX, AS_OF)
        self.assertEqual(len(runs), 5)
        by_kind = {}
        for run in runs:
            by_kind.setdefault(run["kind"], []).append(run)
        self.assertEqual(len(by_kind["agent_brief"]), 2)
        self.assertEqual(len(by_kind["decision_gate"]), 1)
        self.assertEqual(len(by_kind["mode_gate"]), 1)
        self.assertEqual(len(by_kind["reconciliation"]), 1)
        decision = by_kind["decision_gate"][0]
        self.assertEqual(decision["status"], "ok")
        self.assertEqual(len(decision["steps"]), 2)
        self.assertEqual(len(decision["event_ids"]), 2)
        mode = by_kind["mode_gate"][0]
        self.assertEqual(mode["steps"][0]["outcome"], "mode:paper")
        recon = by_kind["reconciliation"][0]
        self.assertEqual(recon["status"], "unknown")
        self.assertEqual(sorted(step["outcome"] for step in recon["steps"]), ["no_book", "unavailable"])
        for run in runs:
            validate(run)
            self.assertIsNone(run["duration_ms"])
            self.assertIsNone(run["cost"])
            self.assertFalse(run["telemetry"]["latency"])
            self.assertFalse(run["telemetry"]["cost"])
            self.assertEqual(run["telemetry"]["tool_calls"], 0)
            for step in run["steps"]:
                self.assertIsNone(step["latency_ms"])
                self.assertIsNone(step["cost"])
        brief_runs_list = by_kind["agent_brief"]
        self.assertEqual({run["attributes"]["instrument"] for run in brief_runs_list}, {"EURUSD", "XAUUSD"})
        self.assertTrue(all(run["actor"] == "agent:decision_cycle" for run in brief_runs_list))
        self.assertTrue(all(run["steps"][-1]["status"] == "stopped" for run in brief_runs_list))

    def test_real_index_and_health(self):
        result = run_tracing(APEX, AS_OF, write=False)
        index = result["index"]
        self.assertEqual(index["status"], "partial")
        self.assertEqual(index["counts"]["total"], 5)
        self.assertEqual(index["telemetry"]["latency"], "unavailable")
        self.assertEqual(index["telemetry"]["cost"], "unavailable")
        health = result["health"]
        self.assertEqual(health["status"], "partial")
        checks = {check["name"]: check["status"] for check in health["checks"]}
        self.assertEqual(checks["audit_chain"], "pass")
        self.assertEqual(checks["trace_coverage"], "pass")
        self.assertEqual(checks["broker_available"], "pass")
        self.assertEqual(checks["mode"], "pass")
        self.assertEqual(checks["kill_switch"], "pass")
        self.assertEqual(checks["latency_available"], "unavailable")
        self.assertEqual(checks["cost_available"], "unavailable")
        self.assertEqual(checks["scheduler"], "unavailable")
        self.assertGreaterEqual(health["last_event_at"], "2026-12-29T23:59:59Z")
        audit_source = {source["name"]: source for source in health["sources_checked"]}["audit_ledger"]
        self.assertEqual(audit_source["last_event_at"], "2026-12-29T23:59:59Z")
        self.assertEqual(audit_source["status"], "pass")

    def test_real_determinism(self):
        first = derive_runs(APEX, AS_OF)
        second = derive_runs(APEX, AS_OF)
        self.assertEqual(canonical_json(first), canonical_json(second))
        self.assertEqual(canonical_json(build_index(first, AS_OF)), canonical_json(build_index(second, AS_OF)))

    def test_real_as_of_2026_12_28_slices_audit_and_state(self):
        result = run_tracing(APEX, "2026-12-28", write=False)
        kinds = sorted(run["kind"] for run in result["runs"])
        self.assertEqual(kinds, ["agent_brief", "agent_brief", "decision_gate"])
        checks = {check["name"]: check["status"] for check in result["health"]["checks"]}
        self.assertEqual(checks["mode"], "unavailable")
        self.assertEqual(checks["broker_available"], "unavailable")
        self.assertEqual(checks["kill_switch"], "unavailable")

    def test_real_audit_ledger_verifies(self):
        events, report = load_audit(APEX, AS_OF)
        self.assertTrue(report["ok"])
        self.assertEqual(len(events), 5)
        self.assertEqual(report["events"], 5)

    def test_real_default_as_of(self):
        latest = default_as_of(APEX)
        self.assertEqual(date_part(latest), latest)
        self.assertGreaterEqual(latest, "2026-12-29")


if __name__ == "__main__":
    unittest.main()
