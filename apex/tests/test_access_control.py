"""Tests for 10_governance/02_access_control.

Real-capture: 5 audit ledger events (3 service actors), 2 agent decision briefs
(1 agent actor), 0 human actors, 0 grants -> default_deny, 7 denied decisions.

Sab se ahem baatein:

    * default deny: unknown actor, missing grant, expired/revoked/future grant -> deny
    * human grants only: non-human granted_by, self-grant, human-only role for agent refused
    * live:order human-only, requires expiry, effective only in live mode with mode_gate live_allowed
    * grants create-only immutable (differing collision refused), log append-only + dedupe
    * no look-ahead: events/grants after as_of ignored / refused
    * real data run on 2026-12-30: 6 roles, 4 actors, 0 grants, 0 allows / 7 denies, default_deny
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "10_governance" / "02_access_control"))

from records import (  # noqa: E402
    ACCESS_ACTOR,
    ACCESS_GRANT,
    ACCESS_LOG,
    ACCESS_REPORT,
    ACCESS_ROLE,
    SCHEMAS,
)
from access_control import (  # noqa: E402
    AccessError,
    append_log,
    as_of_instant,
    build_actor_record,
    build_grant,
    build_log_entry,
    build_roles,
    canonical_json,
    evaluate_access,
    grant_id_for,
    grant_is_effective,
    is_allowed,
    is_human_actor,
    log_entry_id,
    observe,
    record_actor,
    record_grant,
    roles_by_name,
    safe_filename,
)

RUN_TOOL = APEX / "_tools" / "run_access_control.py"
AS_OF = "2026-12-30"


def run_tool(*extra):
    return subprocess.run(
        [sys.executable, str(RUN_TOOL), "--date", AS_OF, *extra],
        cwd=str(APEX),
        capture_output=True,
        text=True,
    )


def make_roles():
    return roles_by_name(build_roles(AS_OF))


def paper_grant(**overrides):
    item = {
        "actor_id": "service:decision_gate",
        "role": "paper_trader",
        "scopes": ["paper:order"],
        "granted_by": "human:abubakar",
        "granted_at": "2026-12-20T00:00:00Z",
        "expires_at": "2027-01-20T00:00:00Z",
        "reason": "paper testing",
    }
    item.update(overrides)
    return item


def live_grant(**overrides):
    item = {
        "actor_id": "human:trader",
        "role": "live_trader",
        "scopes": ["live:order"],
        "granted_by": "human:boss",
        "granted_at": "2026-12-30T00:00:00Z",
        "expires_at": "2027-01-05T00:00:00Z",
        "reason": "manual live window",
    }
    item.update(overrides)
    return item


class SchemaAndRoleCatalogueTests(unittest.TestCase):
    def test_schemas_registered(self):
        for schema in (ACCESS_ROLE, ACCESS_ACTOR, ACCESS_GRANT, ACCESS_LOG, ACCESS_REPORT):
            self.assertIn(schema, SCHEMAS)

    def test_role_catalogue_shape(self):
        roles = make_roles()
        self.assertEqual(len(roles), 6)
        self.assertEqual(
            set(roles),
            {"reader", "researcher", "paper_trader", "operator", "governance", "live_trader"},
        )
        self.assertTrue(roles["live_trader"]["human_only"])
        self.assertTrue(roles["governance"]["human_only"])
        self.assertEqual(roles["live_trader"]["max_mode"], "live")
        self.assertIn("live:order", roles["live_trader"]["scopes"])
        self.assertFalse(roles["reader"]["human_only"])
        for role in roles.values():
            self.assertEqual(role["schema"], ACCESS_ROLE)
            self.assertTrue(role["scopes"])

    def test_role_feed_rejects_unknown_scope(self):
        with self.assertRaises(AccessError):
            build_roles(AS_OF, [{"name": "reader", "scopes": ["data:read", "root:everything"]}])

    def test_role_feed_refuses_non_human_live_trader(self):
        with self.assertRaises(AccessError):
            build_roles(AS_OF, [{"name": "live_trader", "scopes": ["live:order"], "max_mode": "live", "human_only": False}])

    def test_role_feed_extends_catalogue(self):
        roles = roles_by_name(build_roles(AS_OF, [{"name": "auditor", "scopes": ["data:read"], "max_mode": "paper", "human_only": False, "description": "read only audit"}]))
        self.assertIn("auditor", roles)
        self.assertEqual(len(roles), 7)


class ActorIdentityTests(unittest.TestCase):
    def test_is_human_actor(self):
        self.assertTrue(is_human_actor("human:abubakar"))
        self.assertTrue(is_human_actor("abubakar"))
        for actor in ("llm:planner", "agent:reviewer", "system:cron", "auto:x", "bot:1", "strategy:momentum", "model:gpt"):
            self.assertFalse(is_human_actor(actor), actor)
        self.assertFalse(is_human_actor(""))
        self.assertFalse(is_human_actor(None))

    def test_observe_real_data(self):
        actors, events = observe(APEX, AS_OF)
        self.assertEqual(
            set(actors),
            {
                "service:decision_gate",
                "service:mode_gate",
                "service:position_reconciliation",
                "agent:abstention_reviewer",
            },
        )
        self.assertEqual(actors["service:decision_gate"]["kind"], "service")
        self.assertEqual(actors["agent:abstention_reviewer"]["kind"], "agent")
        self.assertEqual(actors["service:decision_gate"]["first_seen"], "2026-12-24T23:59:59Z")
        self.assertEqual(actors["service:mode_gate"]["first_seen"], "2026-12-29T10:11:51Z")
        self.assertEqual(len(events), 7)
        self.assertFalse(any(actor.startswith("human:") for actor in actors))

    def test_observe_no_look_ahead(self):
        actors, events = observe(APEX, "2026-12-25")
        self.assertEqual(set(actors), {"service:decision_gate", "agent:abstention_reviewer"})
        self.assertEqual(len(events), 4)

    def test_safe_filename_windows_safe(self):
        self.assertEqual(safe_filename("service:decision_gate"), "service_decision_gate")
        self.assertNotIn(":", safe_filename("service:decision_gate"))


class GrantValidationTests(unittest.TestCase):
    def setUp(self):
        self.roles = make_roles()

    def test_valid_paper_grant(self):
        grant = build_grant(paper_grant(), AS_OF, self.roles)
        self.assertEqual(grant["schema"], ACCESS_GRANT)
        self.assertEqual(grant["status"], "active")
        self.assertEqual(grant["grant_id"], grant_id_for("service:decision_gate", "paper_trader", ["paper:order"]))

    def test_grant_id_deterministic(self):
        a = build_grant(paper_grant(), AS_OF, self.roles)
        b = build_grant(paper_grant(reason="different reason"), AS_OF, self.roles)
        self.assertEqual(a["grant_id"], b["grant_id"])

    def test_rejects_non_human_granted_by(self):
        for actor in ("llm:planner", "agent:reviewer", "service:mode_gate"):
            with self.assertRaises(AccessError):
                build_grant(paper_grant(granted_by=actor), AS_OF, self.roles)

    def test_rejects_self_grant(self):
        with self.assertRaises(AccessError):
            build_grant(paper_grant(actor_id="human:abubakar", role="paper_trader", scopes=["paper:order"]), AS_OF, self.roles)

    def test_rejects_scope_outside_role(self):
        with self.assertRaises(AccessError):
            build_grant(paper_grant(scopes=["data:read", "live:order"]), AS_OF, self.roles)

    def test_rejects_unknown_role_and_scope(self):
        with self.assertRaises(AccessError):
            build_grant(paper_grant(role="root"), AS_OF, self.roles)
        with self.assertRaises(AccessError):
            build_grant(paper_grant(scopes=["root:everything"]), AS_OF, self.roles)

    def test_live_grant_to_non_human_refused(self):
        with self.assertRaises(AccessError):
            build_grant(
                live_grant(actor_id="service:decision_gate", role="live_trader", scopes=["live:order"]),
                AS_OF,
                self.roles,
            )
        with self.assertRaises(AccessError):
            build_grant(
                live_grant(actor_id="agent:abstention_reviewer", role="governance", scopes=["governance:sign"]),
                AS_OF,
                self.roles,
            )

    def test_live_grant_requires_expiry(self):
        with self.assertRaises(AccessError):
            build_grant(live_grant(expires_at=None), AS_OF, self.roles)
        ok = build_grant(live_grant(), AS_OF, self.roles)
        self.assertEqual(ok["status"], "active")

    def test_rejects_future_granted_at(self):
        with self.assertRaises(AccessError):
            build_grant(paper_grant(granted_at="2026-12-31T00:00:00Z"), AS_OF, self.roles)

    def test_expired_and_revoked_status(self):
        self.assertEqual(build_grant(paper_grant(expires_at="2026-12-29T00:00:00Z"), AS_OF, self.roles)["status"], "expired")
        revoked = build_grant(
            paper_grant(revoked_at="2026-12-29T12:00:00Z", revoked_by="human:boss"),
            AS_OF,
            self.roles,
        )
        self.assertEqual(revoked["status"], "revoked")

    def test_revocation_needs_human_revoker(self):
        with self.assertRaises(AccessError):
            build_grant(paper_grant(revoked_at="2026-12-29T12:00:00Z", revoked_by="agent:reviewer"), AS_OF, self.roles)

    def test_expiry_must_follow_grant(self):
        with self.assertRaises(AccessError):
            build_grant(paper_grant(expires_at="2026-12-19T00:00:00Z"), AS_OF, self.roles)


class PermissionDecisionTests(unittest.TestCase):
    def setUp(self):
        self.roles = make_roles()
        self.service = {"actor_id": "service:decision_gate", "kind": "service"}
        self.human = {"actor_id": "human:trader", "kind": "human"}
        self.paper = build_grant(paper_grant(), AS_OF, self.roles)

    def test_default_deny_unknown_actor(self):
        result = evaluate_access(None, "intent_seen", "paper:order", "paper", AS_OF, [])
        self.assertEqual(result, {"decision": "deny", "reason": "unknown_actor", "grant_id": None})

    def test_unknown_scope_and_mode_denied(self):
        self.assertEqual(evaluate_access(self.service, "x", "root:all", "paper", AS_OF, [])["reason"], "unknown_scope")
        self.assertEqual(evaluate_access(self.service, "x", "paper:order", "turbo", AS_OF, [])["reason"], "unknown_mode")

    def test_no_grant_denied(self):
        self.assertEqual(evaluate_access(self.service, "intent_seen", "paper:order", "paper", AS_OF, [])["reason"], "no_grant")

    def test_matching_grant_allows(self):
        verdict = evaluate_access(self.service, "intent_seen", "paper:order", "paper", AS_OF, [self.paper])
        self.assertEqual(verdict["decision"], "allow")
        self.assertEqual(verdict["grant_id"], self.paper["grant_id"])
        self.assertTrue(is_allowed(self.service, "intent_seen", "paper:order", "paper", AS_OF, [self.paper]))

    def test_wrong_scope_still_denied(self):
        verdict = evaluate_access(self.service, "mode_change", "ops:control", "paper", AS_OF, [self.paper])
        self.assertEqual(verdict["decision"], "deny")
        self.assertEqual(verdict["reason"], "no_grant")

    def test_expired_grant_denied(self):
        expired = build_grant(paper_grant(expires_at="2026-12-29T00:00:00Z"), AS_OF, self.roles)
        verdict = evaluate_access(self.service, "intent_seen", "paper:order", "paper", AS_OF, [expired])
        self.assertEqual(verdict["decision"], "deny")
        self.assertEqual(verdict["reason"], "grant_expired")

    def test_revoked_grant_denied(self):
        revoked = build_grant(
            paper_grant(revoked_at="2026-12-29T00:00:00Z", revoked_by="human:boss"), AS_OF, self.roles
        )
        verdict = evaluate_access(self.service, "intent_seen", "paper:order", "paper", AS_OF, [revoked])
        self.assertEqual(verdict["decision"], "deny")
        self.assertEqual(verdict["reason"], "grant_revoked")

    def test_future_grant_not_yet_valid(self):
        raw = dict(self.paper, granted_at="2026-12-31T00:00:00Z", expires_at="2027-01-31T00:00:00Z")
        verdict = evaluate_access(self.service, "intent_seen", "paper:order", "paper", AS_OF, [raw])
        self.assertEqual(verdict["decision"], "deny")
        self.assertEqual(verdict["reason"], "grant_not_yet_valid")

    def test_live_scope_in_paper_mode_denied(self):
        live = build_grant(live_grant(), AS_OF, self.roles)
        verdict = evaluate_access(self.human, "order", "live:order", "paper", AS_OF, [live])
        self.assertEqual(verdict["decision"], "deny")
        self.assertEqual(verdict["reason"], "mode_not_allowed")

    def test_live_scope_needs_mode_gate_live_allowed(self):
        live = build_grant(live_grant(), AS_OF, self.roles)
        denied = evaluate_access(
            self.human, "order", "live:order", "live", AS_OF, [live], mode_state={"live_allowed": False}
        )
        self.assertEqual(denied["decision"], "deny")
        self.assertEqual(denied["reason"], "live_not_allowed")
        allowed = evaluate_access(
            self.human, "order", "live:order", "live", AS_OF, [live], mode_state={"live_allowed": True}
        )
        self.assertEqual(allowed["decision"], "allow")

    def test_non_human_live_grant_never_allowed(self):
        forged = {
            "grant_id": "grant-forged",
            "actor_id": "service:decision_gate",
            "role": "live_trader",
            "scopes": ["live:order"],
            "granted_by": "human:boss",
            "granted_at": "2026-12-30T00:00:00Z",
            "expires_at": "2027-01-05T00:00:00Z",
            "status": "active",
        }
        verdict = evaluate_access(
            self.service, "order", "live:order", "live", AS_OF, [forged], mode_state={"live_allowed": True}
        )
        self.assertEqual(verdict["decision"], "deny")
        self.assertEqual(verdict["reason"], "non_human_live_grant")

    def test_human_live_grant_without_expiry_denied(self):
        raw = dict(build_grant(live_grant(), AS_OF, self.roles))
        raw["expires_at"] = None
        raw["status"] = "active"
        verdict = evaluate_access(
            self.human, "order", "live:order", "live", AS_OF, [raw], mode_state={"live_allowed": True}
        )
        self.assertEqual(verdict["decision"], "deny")
        self.assertIn(verdict["reason"], {"live_grant_needs_expiry", "grant_expired"})


class ImmutableWriteTests(unittest.TestCase):
    def test_grant_create_only_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            grant_dir = Path(tmp) / "grants"
            roles = make_roles()
            first = build_grant(paper_grant(), AS_OF, roles)
            self.assertEqual(record_grant(grant_dir, first), "written")
            same = build_grant(paper_grant(), AS_OF, roles)
            self.assertEqual(record_grant(grant_dir, same), "duplicate")
            different = dict(first)
            different["expires_at"] = "2027-02-01T00:00:00Z"
            with self.assertRaises(AccessError):
                record_grant(grant_dir, different)

    def test_actor_kind_is_immutable(self):
        with tempfile.TemporaryDirectory() as tmp:
            actor_dir = Path(tmp) / "actors"
            actor = build_actor_record("service:decision_gate", "service", "2026-12-24T23:59:59Z", "2026-12-24T23:59:59Z", ["a.jsonl"], [], AS_OF)
            self.assertEqual(record_actor(actor_dir, actor), "written")
            self.assertEqual(record_actor(actor_dir, actor), "unchanged")
            changed = dict(actor)
            changed["kind"] = "human"
            with self.assertRaises(AccessError):
                record_actor(actor_dir, changed)

    def test_log_append_only_dedupes(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "log.jsonl"
            event = {
                "ts": "2026-12-24T23:59:59Z",
                "actor": "service:decision_gate",
                "action": "intent_seen",
                "scope": "paper:order",
                "mode": "paper",
                "ref": "audit.jsonl#seq=1",
            }
            entry = build_log_entry(event, "deny", "no_grant")
            self.assertTrue(entry["entry_id"].startswith("acc-"))
            self.assertEqual(len(append_log(log_path, [entry])), 1)
            self.assertEqual(len(append_log(log_path, [entry])), 0)
            lines = log_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            self.assertEqual(json.loads(lines[0])["schema"], ACCESS_LOG)

    def test_log_entry_id_deterministic(self):
        a = log_entry_id({"ts": "t", "actor": "a", "action": "x", "scope": "s", "decision": "deny", "reason": "r", "ref": "f"})
        b = log_entry_id({"ts": "t", "actor": "a", "action": "x", "scope": "s", "decision": "deny", "reason": "r", "ref": "f"})
        self.assertEqual(a, b)


class RunToolRealDataTests(unittest.TestCase):
    def test_real_data_default_deny(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_tool("--out-dir", tmp)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("4 actor(s) observed", result.stdout)
            self.assertIn("0 allow / 7 deny", result.stdout)
            self.assertIn("status: default_deny", result.stdout)
            access = Path(tmp) / "access"
            report = json.loads((access / "report" / f"{AS_OF}.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "default_deny")
            self.assertEqual(report["actors_observed"], 4)
            self.assertEqual(len(report["grants"]), 0)
            self.assertEqual(report["live_grants"], 0)
            self.assertEqual(len(report["denied"]), 7)
            self.assertEqual(len(report["role_catalogue"]), 6)
            self.assertTrue(all(check["status"] == "pass" for check in report["checks"]))
            log_lines = (access / "log" / f"{AS_OF}.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(log_lines), 7)

            again = run_tool("--out-dir", tmp)
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertIn("+0 line(s) (7 duplicate(s) skipped)", again.stdout)
            self.assertEqual(len((access / "log" / f"{AS_OF}.jsonl").read_text(encoding="utf-8").splitlines()), 7)

    def test_paper_grant_feed(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "grants.json"
            feed.write_text(json.dumps([paper_grant()]), encoding="utf-8")
            result = run_tool("--out-dir", tmp, "--grants", str(feed))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("+1 grant(s) written", result.stdout)
            access = Path(tmp) / "access"
            report = json.loads((access / "report" / f"{AS_OF}.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "available")
            self.assertEqual(len(report["grants"]), 1)
            self.assertEqual(report["live_grants"], 0)
            actor_path = access / "actors" / "human_abubakar.json"
            self.assertTrue(actor_path.exists())
            human_actor = json.loads(actor_path.read_text(encoding="utf-8"))
            self.assertEqual(human_actor["kind"], "human")
            self.assertEqual(human_actor["roles"], [])
            grant = report["grants"][0]
            self.assertEqual(grant["actor_id"], "service:decision_gate")
            self.assertEqual(grant["status"], "active")

    def test_human_live_grant_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "grants.json"
            feed.write_text(json.dumps([live_grant()]), encoding="utf-8")
            result = run_tool("--out-dir", tmp, "--grants", str(feed))
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((Path(tmp) / "access" / "report" / f"{AS_OF}.json").read_text(encoding="utf-8"))
            self.assertEqual(report["live_grants"], 1)
            self.assertEqual(report["status"], "available")

    def test_expired_live_grant_not_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "grants.json"
            feed.write_text(json.dumps([live_grant(granted_at="2026-12-20T00:00:00Z", expires_at="2026-12-29T00:00:00Z")]), encoding="utf-8")
            result = run_tool("--out-dir", tmp, "--grants", str(feed))
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((Path(tmp) / "access" / "report" / f"{AS_OF}.json").read_text(encoding="utf-8"))
            self.assertEqual(report["live_grants"], 0)
            self.assertEqual(report["grants"][0]["status"], "expired")

    def test_invalid_grant_feed_exit_2_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "grants.json"
            feed.write_text(json.dumps([paper_grant(granted_by="agent:reviewer")]), encoding="utf-8")
            result = run_tool("--out-dir", tmp, "--grants", str(feed))
            self.assertEqual(result.returncode, 2)
            self.assertIn("nothing written", result.stdout.lower())
            self.assertFalse((Path(tmp) / "access").exists())

    def test_invalid_roles_feed_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "roles.json"
            feed.write_text(json.dumps([{"name": "reader", "scopes": ["nope:scope"]}]), encoding="utf-8")
            result = run_tool("--out-dir", tmp, "--roles", str(feed))
            self.assertEqual(result.returncode, 2)
            self.assertFalse((Path(tmp) / "access").exists())

    def test_grant_conflict_exit_1_keeps_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "grants.json"
            feed.write_text(json.dumps([paper_grant()]), encoding="utf-8")
            first = run_tool("--out-dir", tmp, "--grants", str(feed))
            self.assertEqual(first.returncode, 0, first.stderr)
            grant_dir = Path(tmp) / "access" / "grants"
            files = list(grant_dir.glob("*.json"))
            self.assertEqual(len(files), 1)
            original = files[0].read_text(encoding="utf-8")
            feed.write_text(json.dumps([paper_grant(expires_at="2027-06-01T00:00:00Z")]), encoding="utf-8")
            second = run_tool("--out-dir", tmp, "--grants", str(feed))
            self.assertEqual(second.returncode, 1)
            self.assertEqual(files[0].read_text(encoding="utf-8"), original)

    def test_existing_grants_reloaded_without_feed(self):
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / "grants.json"
            feed.write_text(json.dumps([paper_grant()]), encoding="utf-8")
            self.assertEqual(run_tool("--out-dir", tmp, "--grants", str(feed)).returncode, 0)
            second = run_tool("--out-dir", tmp)
            self.assertEqual(second.returncode, 0, second.stderr)
            report = json.loads((Path(tmp) / "access" / "report" / f"{AS_OF}.json").read_text(encoding="utf-8"))
            self.assertEqual(len(report["grants"]), 1)


if __name__ == "__main__":
    unittest.main()
