"""Policy, compliance and control checks (10.04).

Contract: apex/10_governance/04_policy_compliance/CONTEXT.md

Pure Python, stdlib only, deterministic. It answers one question:

    "is the system, right now, ready under policy and compliance for live
     trading — and what is missing?"

Rules that never bend:

    fail-closed           every check is pass / fail / unavailable; missing
                          evidence is unavailable, never pass
    live-ready needs all  live_ready is true only when every live-relevant
                          check passes; today false
    no legal advice       checks report facts about policy evidence; the report
                          carries a disclaimer and claims no legal opinion
    human sign-off        compliance sign-off and legal review need a human
                          signed record; llm/agent/service actors are rejected
    immutable obligations obligations are create-only; a differing collision is
                          refused, never overwritten
    no look-ahead         sources and records dated after as_of are ignored
    no execution          Layer 10 authorizes and reports; it never trades,
                          promotes or flips mode

Today on disk: policy docs + 4 source notes + entitlement ledger + mode paper +
hash-chained audit ledger (5 events); broker terms are incomplete and there are
0 obligations and 0 sign-offs -> status `paper_only`, `live_ready: false`.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import date as _date
from pathlib import Path

from records import (
    COMPLIANCE_CHECK,
    COMPLIANCE_OBLIGATION,
    COMPLIANCE_REPORT,
    stamp,
    validate,
)

_AUDIT_MODULE_DIR = Path(__file__).resolve().parent.parent.parent / "08_risk_execution" / "10_audit"
if str(_AUDIT_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_AUDIT_MODULE_DIR))

from audit_ledger import verify_ledger  # noqa: E402

COMPONENT_DIR = "10_governance/04_policy_compliance"

AREAS = ("recordkeeping", "reporting", "market_conduct", "data_licence", "operational", "broker_contract")
OBLIGATION_STATUSES = ("open", "met", "waived")
CHECK_STATUSES = ("pass", "fail", "unavailable")
REPORT_STATUSES = ("paper_only", "fail", "unavailable", "compliant")

CHECK_ORDER = (
    "policy_docs_present",
    "source_approvals_present",
    "recordkeeping_chain_ok",
    "mode_is_paper",
    "broker_terms_complete",
    "obligations_register",
    "compliance_signoff",
    "legal_review",
)

LIVE_RELEVANT_CHECKS = (
    "obligations_register",
    "compliance_signoff",
    "legal_review",
    "broker_terms_complete",
    "recordkeeping_chain_ok",
)

VIOLATION_CHECKS = (
    "policy_docs_present",
    "source_approvals_present",
    "recordkeeping_chain_ok",
    "mode_is_paper",
    "obligations_register",
    "compliance_signoff",
    "legal_review",
)

NON_HUMAN_ACTORS = (
    "llm",
    "agent",
    "auto",
    "system",
    "bot",
    "strategy",
    "capy",
    "particle",
    "model",
    "service",
)
_ACTOR_BOUNDARY = (":", "/", "@", "-", "_", ".", " ")

POLICY_DOCS = ("_shared/policies/security.md", "_shared/policies/data-rights.md")
SOURCE_DIR = "00_acquisition/01_source_registry/sources"
ENTITLEMENT_DIR = "01_integrity/10_entitlement_cost/ledger"
MODE_PATH = "08_risk_execution/09_mode_gate/state/mode.json"
AUDIT_DIR = "08_risk_execution/10_audit/audit"
BROKER_PATH = "01_integrity/07_instrument_intel/instruments/brokers/exness.json"
SIGNOFF_DIR = "10_governance/10_governance_board/board/signoffs"
CHANGES_DIR = "10_governance/08_change_management/changes"

REQUIRED_SOURCE_FIELDS = ("licence", "permitted_use", "redistribution")
REQUIRED_BROKER_TERMS = (
    "account_currency",
    "leverage",
    "margin_rate",
    "margin_call_level",
    "stop_out_level",
    "commission_schedule",
)
REQUIRED_SYMBOL_TERMS = ("contract_size", "swap_long_points", "swap_short_points")

APPROVED_CHANGE_STATUSES = ("approved", "applied", "completed", "active")

SUBJECT_KEYS = (
    "kind",
    "subject",
    "scope",
    "domain",
    "area",
    "topic",
    "signoff_type",
    "type",
    "category",
    "subjects",
    "applies_to",
)
SIGNER_KEYS = ("signed_by", "signer", "actor", "approved_by", "authorized_by")
DECISION_KEYS = ("decision", "status", "outcome", "state")
DATE_KEYS = ("signed_at", "signed_on", "approved_at", "as_of", "created_at", "signed_at_utc")
EXPIRES_KEYS = ("expires_at", "expires_on", "valid_until")
APPROVING_DECISIONS = ("approved", "signed", "granted", "active", "accepted", "pass")
NEGATIVE_DECISIONS = ("denied", "rejected", "revoked", "withdrawn", "failed", "expired")

POLICY_REFS = {
    "policy_docs_present": "_shared/policies/security.md; _shared/policies/data-rights.md",
    "source_approvals_present": "_shared/policies/data-rights.md",
    "recordkeeping_chain_ok": "08_risk_execution/10_audit/CONTEXT.md",
    "mode_is_paper": "08_risk_execution/09_mode_gate/CONTEXT.md",
    "broker_terms_complete": "notion_research/layer10.md §7 (broker contract obligations)",
    "obligations_register": "10_governance/04_policy_compliance/CONTEXT.md",
    "compliance_signoff": "10_governance/10_governance_board/CONTEXT.md",
    "legal_review": "notion_research/layer10.md §7 (qualified legal review before live)",
}

DISCLAIMER = (
    "Policy compliance checks report facts about policy evidence on disk; they are not legal "
    "advice. A generic regulation text is not jurisdiction-specific advice. A qualified human "
    "legal and compliance review is required before any live deployment."
)

LIMITS = {
    "fail_closed": "every check is pass / fail / unavailable; missing evidence is unavailable, never pass",
    "live_ready_rule": "live_ready true only when obligations_register, compliance_signoff, legal_review, broker_terms_complete and recordkeeping_chain_ok all pass",
    "no_legal_advice": "report carries a disclaimer; checks state compliance facts, not a legal opinion",
    "human_signoff_only": "compliance_signoff and legal_review accept only human signers; llm/agent/service actors are rejected",
    "human_waiver_only": "an obligation waiver (status: waived) needs a human owner; an agent/service cannot waive a requirement",
    "immutable_obligations": "obligations are create-only; same id same content -> skip, same id different content -> conflict, never overwritten",
    "no_look_ahead": "sources dated after as_of are ignored; sign-offs, mode state, broker config, policy docs and prior checks are sliced to as_of",
    "no_execution": "this component authorizes and reports only; order, risk, kill switch and mode gate stay with Layer 08, promotion with 09.06",
    "empty_is_honest": "0 obligations / 0 sign-offs today -> unavailable and live_ready false; no number is invented",
    "policy_change_needs_approval": "a policy doc digest that changed since the previous check set needs an approved change record, otherwise fail",
    "entitlement_is_evidence": "entitlement ledger presence/counts are recorded in sources_checked; they are evidence, not a compliance gate",
}


class PolicyError(RuntimeError):
    """Raised when a component record cannot be trusted or immutability would break (exit 1)."""


class PolicyInputError(PolicyError):
    """Raised when an input feed or --date is unusable (exit 2)."""


@dataclass(frozen=True)
class ComplianceSpec:
    areas: tuple = AREAS
    obligation_statuses: tuple = OBLIGATION_STATUSES
    check_statuses: tuple = CHECK_STATUSES
    report_statuses: tuple = REPORT_STATUSES
    check_order: tuple = CHECK_ORDER
    live_relevant_checks: tuple = LIVE_RELEVANT_CHECKS
    violation_checks: tuple = VIOLATION_CHECKS
    non_human_actors: tuple = NON_HUMAN_ACTORS
    dir_policy: str = "policy"
    file_obligations: str = "obligations.json"

    def to_dict(self):
        return {
            "component": "10.04 policy_compliance",
            "areas": list(self.areas),
            "obligation_statuses": list(self.obligation_statuses),
            "check_statuses": list(self.check_statuses),
            "report_statuses": list(self.report_statuses),
            "check_order": list(self.check_order),
            "live_relevant_checks": list(self.live_relevant_checks),
            "violation_checks": list(self.violation_checks),
            "non_human_actors": list(self.non_human_actors),
            "dir_policy": self.dir_policy,
            "file_obligations": self.file_obligations,
            "schemas": [COMPLIANCE_OBLIGATION, COMPLIANCE_CHECK, COMPLIANCE_REPORT],
            "owner": "10.04 policy_compliance",
            "consumers": ["10.08", "10.10"],
        }


def build_spec():
    return ComplianceSpec().to_dict()


# --------------------------------------------------------------------- helpers


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_hex(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def short_digest(value, length=16):
    text = value if isinstance(value, str) else canonical_json(value)
    return sha256_hex(text)[:length]


def file_digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_day(text):
    if text is None:
        return None
    if isinstance(text, _date):
        return text
    raw = str(text).strip()
    if not raw:
        return None
    try:
        return _date.fromisoformat(raw[:10])
    except ValueError:
        return None


def parse_day_str(text):
    parsed = parse_day(text)
    return parsed.isoformat() if parsed else None


def is_human_actor(actor):
    if not isinstance(actor, str):
        return False
    text = actor.strip().lower()
    if not text:
        return False
    for word in NON_HUMAN_ACTORS:
        if text == word:
            return False
        if text.startswith(word) and len(text) > len(word) and text[len(word)] in _ACTOR_BOUNDARY:
            return False
    return True


def parse_front_matter(text):
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    meta = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            meta[key] = value
    return meta


def make_check_id(name):
    return "chk-" + short_digest(name)


def make_check(name, status, evidence_ref=None, reason=None):
    if name not in POLICY_REFS:
        raise PolicyError(f"unknown check {name!r}")
    if status not in CHECK_STATUSES:
        raise PolicyError(f"invalid check status {status!r}")
    payload = {
        "check_id": make_check_id(name),
        "name": name,
        "policy_ref": POLICY_REFS[name],
        "status": status,
        "evidence_ref": evidence_ref,
        "reason": reason,
    }
    return validate(stamp(payload, COMPLIANCE_CHECK))


# ------------------------------------------------------------------ policy docs


def load_policy_docs(root):
    docs = []
    root = Path(root)
    for rel in POLICY_DOCS:
        path = root / rel
        item = {"path": rel, "name": path.name, "present": False, "digest": None, "meta": {}, "size": 0, "error": None}
        if path.exists() and path.is_file():
            try:
                text = path.read_text(encoding="utf-8")
            except OSError as exc:
                item["error"] = str(exc)
            else:
                item.update(present=True, digest=file_digest(path), meta=parse_front_matter(text), size=len(text))
        docs.append(item)
    return docs


def policy_evidence(docs):
    parts = []
    for doc in docs:
        if doc["digest"]:
            parts.append(f"{doc['path']}=sha256:{doc['digest'][:16]}")
        else:
            parts.append(f"{doc['path']}=missing")
    return "policies:" + ",".join(parts)


_DIGEST_RE = re.compile(r"([A-Za-z0-9_./\-]+)=sha256:([0-9a-f]{16})")


def parse_policy_evidence(evidence_ref):
    if not isinstance(evidence_ref, str):
        return {}
    return {match.group(1): match.group(2) for match in _DIGEST_RE.finditer(evidence_ref)}


def load_prior_checks(policy_dir, as_of):
    """Latest check set from a strict earlier date (< as_of), for digest drift."""
    checks_dir = Path(policy_dir) / "checks"
    if not checks_dir.exists():
        return None, None
    candidates = []
    for path in sorted(checks_dir.glob("*.json")):
        day = parse_day(path.stem)
        if day is None or day >= as_of:
            continue
        candidates.append((day, path))
    if not candidates:
        return None, None
    day, path = candidates[-1]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PolicyError(f"prior check record unreadable: {path.name} ({exc})") from exc
    if not isinstance(raw, list):
        raise PolicyError(f"prior check record {path.name} is not a list")
    for record in raw:
        if not isinstance(record, dict) or record.get("schema") != COMPLIANCE_CHECK:
            raise PolicyError(f"prior check record {path.name} has an unexpected entry")
        try:
            validate(record)
        except ValueError as exc:
            raise PolicyError(f"prior check record {path.name}: {exc}") from exc
    return day, raw


def approved_policy_change(root, rel_path, as_of):
    folder = Path(root) / CHANGES_DIR
    if not folder.exists():
        return None
    needle = rel_path.replace("\\", "/")
    for path in sorted(folder.glob("*.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict):
            continue
        status = str(doc.get("status") or doc.get("decision") or "").strip().lower()
        if status not in APPROVED_CHANGE_STATUSES:
            continue
        day = parse_day(doc.get("as_of") or doc.get("approved_at") or doc.get("changed_at") or doc.get("created_at"))
        if day is not None and day > as_of:
            continue
        if needle in canonical_json(doc).replace("\\\\", "/"):
            return path.name
    return None


def check_policy_docs(root, as_of, prior_checks=None):
    name = "policy_docs_present"
    docs = load_policy_docs(root)
    evidence = policy_evidence(docs)
    missing = [doc["path"] for doc in docs if not doc["present"] and not doc["error"]]
    unreadable = [doc["path"] for doc in docs if doc["error"]]
    if missing or unreadable:
        problems = missing + [f"{path}(unreadable)" for path in unreadable]
        return make_check(name, "fail", evidence, "policy_doc_missing: " + ", ".join(problems))
    invalid = []
    for doc in docs:
        meta = doc["meta"]
        if doc["size"] <= 0 or meta.get("type") != "policy":
            invalid.append(f"{doc['path']}(invalid)")
            continue
        updated = parse_day(meta.get("updated"))
        if updated is not None and updated > as_of:
            invalid.append(f"{doc['path']}(future_updated)")
    if invalid:
        return make_check(name, "fail", evidence, "policy_doc_invalid: " + ", ".join(invalid))
    changed = []
    if prior_checks:
        prior = next((record for record in prior_checks if record.get("name") == name), None)
        prior_digests = parse_policy_evidence(prior.get("evidence_ref")) if prior else {}
        new_digests = {doc["path"]: doc["digest"][:16] for doc in docs}
        for path, digest in new_digests.items():
            old = prior_digests.get(path)
            if old and old != digest:
                changed.append(path)
    if changed:
        unapproved = [path for path in changed if not approved_policy_change(root, path, as_of)]
        if unapproved:
            return make_check(
                name,
                "fail",
                evidence,
                "policy_doc_changed_without_change: " + ", ".join(unapproved),
            )
        return make_check(name, "pass", evidence, "policy_doc_changed_with_approved_change")
    return make_check(name, "pass", evidence, None)


# -------------------------------------------------------------- source approvals


def load_source_notes(root):
    folder = Path(root) / SOURCE_DIR
    notes = []
    if not folder.exists():
        return notes
    for path in sorted(folder.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            text = None
        meta = parse_front_matter(text or "")
        notes.append(
            {
                "path": f"{SOURCE_DIR}/{path.name}",
                "source_id": meta.get("source_id") or path.stem,
                "meta": meta,
                "readable": text is not None,
            }
        )
    return notes


def check_source_approvals(root):
    name = "source_approvals_present"
    notes = load_source_notes(root)
    if not notes:
        return make_check(name, "unavailable", None, "no_source_approvals")
    problems = []
    for note in notes:
        if not note["readable"]:
            problems.append(f"{note['source_id']}:unreadable")
            continue
        missing = [field for field in REQUIRED_SOURCE_FIELDS if not note["meta"].get(field)]
        if missing:
            problems.append(f"{note['source_id']} missing {','.join(missing)}")
    summary = ", ".join(f"{note['source_id']}={note['meta'].get('licence') or 'none'}" for note in notes)
    evidence = f"sources:{len(notes)} ({summary})"
    if problems:
        return make_check(name, "fail", evidence, "source_licence_incomplete: " + "; ".join(problems))
    return make_check(name, "pass", evidence, None)


# ----------------------------------------------------------------- recordkeeping


def count_visible_events(audit_dir, as_of):
    count = 0
    for path in sorted(Path(audit_dir).glob("*.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            day = parse_day(record.get("ts"))
            if day is not None and day <= as_of:
                count += 1
    return count


def check_recordkeeping(root, as_of):
    name = "recordkeeping_chain_ok"
    audit_dir = Path(root) / AUDIT_DIR
    files = sorted(audit_dir.glob("*.jsonl")) if audit_dir.exists() else []
    if not files:
        return make_check(name, "unavailable", None, "audit_ledger_missing")
    report = verify_ledger(audit_dir)
    problems = report.get("problems") or []
    if not report.get("ok"):
        first = problems[0] if problems else {}
        evidence = f"audit:files={len(files)};problems={len(problems)}"
        return make_check(name, "fail", evidence, f"audit_chain_broken: {first.get('code', 'unknown')}")
    events = report.get("events", 0)
    if events == 0:
        return make_check(name, "unavailable", f"audit:files={len(files)};events=0", "audit_ledger_empty")
    visible = count_visible_events(audit_dir, as_of)
    head = str(report.get("head_hash") or "")[:12]
    evidence = f"audit:files={len(files)};events={events};head={head};visible_le_{as_of.isoformat()}={visible}"
    return make_check(name, "pass", evidence, None)


# ------------------------------------------------------------------------- mode


def load_mode_state(root):
    path = Path(root) / MODE_PATH
    if not path.exists():
        return None, "mode_state_missing"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "mode_state_unreadable"
    if not isinstance(doc, dict):
        return None, "mode_state_unreadable"
    return doc, None


def check_mode(root, as_of):
    name = "mode_is_paper"
    doc, problem = load_mode_state(root)
    if problem:
        return make_check(name, "unavailable", None, problem)
    state_day = parse_day(doc.get("as_of"))
    if state_day is not None and state_day > as_of:
        return make_check(name, "unavailable", MODE_PATH, "mode_state_future")
    if doc.get("available") is False:
        return make_check(name, "unavailable", MODE_PATH, "mode_state_unavailable")
    mode = doc.get("mode")
    live_allowed = doc.get("live_allowed")
    evidence = (
        f"mode:{mode};live_allowed={str(live_allowed).lower()};"
        f"manual_approval_required={str(doc.get('manual_approval_required')).lower()};as_of={doc.get('as_of')}"
    )
    if mode == "paper" and live_allowed is False:
        return make_check(name, "pass", evidence, None)
    if mode in ("micro_live", "live"):
        return make_check(name, "fail", evidence, f"mode_not_paper: {mode}")
    if live_allowed is True:
        return make_check(name, "fail", evidence, "live_allowed_true")
    return make_check(name, "unavailable", evidence, f"mode_unrecognised: {mode!r}")


# ----------------------------------------------------------------------- broker


def check_broker_terms(root, as_of):
    name = "broker_terms_complete"
    path = Path(root) / BROKER_PATH
    if not path.exists():
        return make_check(name, "unavailable", None, "broker_config_missing")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return make_check(name, "unavailable", BROKER_PATH, "broker_config_unreadable")
    if not isinstance(doc, dict):
        return make_check(name, "unavailable", BROKER_PATH, "broker_config_unreadable")
    verified = parse_day(doc.get("verified_at"))
    if verified is not None and verified > as_of:
        return make_check(name, "unavailable", BROKER_PATH, "broker_config_future")
    missing = []
    for field in REQUIRED_BROKER_TERMS:
        if doc.get(field) in (None, "", [], {}):
            missing.append(field)
    symbols = doc.get("symbols")
    if not isinstance(symbols, dict) or not symbols:
        missing.append("symbols")
    else:
        for symbol in sorted(symbols):
            spec = symbols[symbol] if isinstance(symbols[symbol], dict) else {}
            for field in REQUIRED_SYMBOL_TERMS:
                if spec.get(field) in (None, "", [], {}):
                    missing.append(f"{symbol}.{field}")
    if missing:
        return make_check(name, "fail", BROKER_PATH, "broker_terms_missing: " + ", ".join(missing))
    return make_check(name, "pass", BROKER_PATH, None)


# ------------------------------------------------------------------ obligations


def make_obligation_id(jurisdiction, area, requirement, source_ref):
    key = "|".join(str(part or "") for part in (jurisdiction, area, requirement, source_ref))
    return "obl-" + short_digest(key)


def _require_text(item, key):
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise PolicyInputError(f"obligation missing {key}")
    return value.strip()


def build_obligation(item):
    if not isinstance(item, dict):
        raise PolicyInputError("obligation must be a JSON object")
    jurisdiction = _require_text(item, "jurisdiction")
    area = _require_text(item, "area")
    if area not in AREAS:
        raise PolicyInputError(f"obligation has unknown area {area!r}; expected one of {list(AREAS)}")
    requirement = _require_text(item, "requirement")
    source_ref = _require_text(item, "source_ref")
    owner = _require_text(item, "owner")
    status = item.get("status") or "open"
    if status not in OBLIGATION_STATUSES:
        raise PolicyInputError(f"obligation has unknown status {status!r}; expected one of {list(OBLIGATION_STATUSES)}")
    if status == "waived" and not is_human_actor(owner):
        raise PolicyInputError("obligation waiver needs a human owner; llm/agent/service cannot waive a requirement")
    review_due = item.get("review_due")
    if review_due is not None:
        parsed = parse_day_str(review_due)
        if parsed is None:
            raise PolicyInputError(f"obligation review_due is not a date: {review_due!r}")
        review_due = parsed
    payload = {
        "obligation_id": make_obligation_id(jurisdiction, area, requirement, source_ref),
        "jurisdiction": jurisdiction,
        "area": area,
        "requirement": requirement,
        "source_ref": source_ref,
        "owner": owner,
        "status": status,
        "review_due": review_due,
    }
    return validate(stamp(payload, COMPLIANCE_OBLIGATION))


def load_obligations(path):
    path = Path(path)
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PolicyError(f"obligations register unreadable: {exc}") from exc
    if not isinstance(raw, list):
        raise PolicyError("obligations register must be a JSON list")
    out = []
    for entry in raw:
        if not isinstance(entry, dict) or entry.get("schema") != COMPLIANCE_OBLIGATION:
            raise PolicyError("obligations register entry has an unexpected schema")
        try:
            validate(entry)
        except ValueError as exc:
            raise PolicyError(f"obligations register entry: {exc}") from exc
        out.append(entry)
    return out


def merge_obligations(existing, feed_items):
    merged = {record["obligation_id"]: record for record in existing}
    new_records = []
    for item in feed_items:
        record = build_obligation(item)
        prior = merged.get(record["obligation_id"])
        if prior is not None:
            if prior != record:
                raise PolicyError(
                    f"conflicting obligation {record['obligation_id']}: existing record differs — nothing written"
                )
            continue
        merged[record["obligation_id"]] = record
        new_records.append(record)
    ordered = sorted(merged.values(), key=lambda record: record["obligation_id"])
    return ordered, new_records


def check_obligations(obligations, as_of):
    name = "obligations_register"
    if not obligations:
        return make_check(name, "unavailable", None, "obligations_register_empty")
    open_count = sum(1 for record in obligations if record["status"] == "open")
    met = sum(1 for record in obligations if record["status"] == "met")
    waived = sum(1 for record in obligations if record["status"] == "waived")
    overdue = []
    for record in obligations:
        if record["status"] != "open":
            continue
        due = parse_day(record.get("review_due"))
        if due is not None and due < as_of:
            overdue.append(record["obligation_id"])
    evidence = (
        f"obligations:{len(obligations)};open:{open_count};met:{met};waived:{waived};overdue:{len(overdue)}"
    )
    if overdue:
        return make_check(name, "fail", evidence, f"overdue_obligations: {len(overdue)}")
    return make_check(name, "pass", evidence, None)


# ---------------------------------------------------------------------- signoffs


def _subject_text(doc):
    parts = []
    for key in SUBJECT_KEYS:
        value = doc.get(key)
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, list):
            parts.extend(str(item) for item in value)
        elif isinstance(value, dict):
            parts.append(canonical_json(value))
    return " ".join(parts).lower()


def _first_present(doc, keys):
    for key in keys:
        value = doc.get(key)
        if value not in (None, ""):
            return value
    return None


def load_signoffs(root):
    folder = Path(root) / SIGNOFF_DIR
    records = []
    if not folder.exists():
        return records
    for path in sorted(folder.glob("*.json")):
        rel = f"{SIGNOFF_DIR}/{path.name}"
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PolicyError(f"signoff record unreadable: {path.name} ({exc})") from exc
        if isinstance(doc, dict):
            records.append((rel, doc))
    return records


def check_signoff(signoffs, as_of, name, needles):
    matches = []
    for rel, doc in signoffs:
        subject = _subject_text(doc)
        if any(needle in subject for needle in needles):
            matches.append((rel, doc))
    if not matches:
        return make_check(name, "unavailable", None, f"no_{name}")
    non_human = []
    valid = []
    inactive = []
    for rel, doc in matches:
        decision = _first_present(doc, DECISION_KEYS)
        if isinstance(decision, str):
            text = decision.strip().lower()
            if text in NEGATIVE_DECISIONS or text not in APPROVING_DECISIONS:
                inactive.append(rel)
                continue
        signer = _first_present(doc, SIGNER_KEYS)
        if signer is None:
            inactive.append(rel)
            continue
        if not is_human_actor(signer):
            non_human.append((rel, str(signer)))
            continue
        day = parse_day(_first_present(doc, DATE_KEYS))
        if day is None or day > as_of:
            inactive.append(rel)
            continue
        expires = parse_day(_first_present(doc, EXPIRES_KEYS))
        if expires is not None and expires <= as_of:
            inactive.append(rel)
            continue
        valid.append(rel)
    if non_human:
        text = ", ".join(f"{rel} ({signer})" for rel, signer in non_human)
        return make_check(name, "fail", non_human[0][0], f"non_human_signoff: {text}")
    if valid:
        return make_check(name, "pass", valid[0], None)
    return make_check(name, "unavailable", inactive[0], f"{name}_expired_or_undated")


# ------------------------------------------------------------------- checks/report


def run_checks(root, as_of, obligations, prior_checks=None, signoffs=None):
    if signoffs is None:
        signoffs = load_signoffs(root)
    checks = [
        check_policy_docs(root, as_of, prior_checks=prior_checks),
        check_source_approvals(root),
        check_recordkeeping(root, as_of),
        check_mode(root, as_of),
        check_broker_terms(root, as_of),
        check_obligations(obligations, as_of),
        check_signoff(signoffs, as_of, "compliance_signoff", ("compliance",)),
        check_signoff(signoffs, as_of, "legal_review", ("legal_review", "legal-review", "legal review", "legal")),
    ]
    return checks


def live_ready_for(checks_by_name):
    return all(checks_by_name[name]["status"] == "pass" for name in LIVE_RELEVANT_CHECKS)


def report_status(checks_by_name, live_ready):
    violations = []
    for name in VIOLATION_CHECKS:
        check = checks_by_name[name]
        if check["status"] != "fail":
            continue
        if name == "mode_is_paper" and live_ready:
            continue
        violations.append(name)
    if violations:
        return "fail", violations
    if live_ready:
        return "compliant", []
    if checks_by_name["mode_is_paper"]["status"] == "unavailable":
        return "unavailable", []
    return "paper_only", []


def collect_sources(root, obligations, signoffs):
    root = Path(root)
    docs = load_policy_docs(root)
    notes = load_source_notes(root)
    entitlement_dir = root / ENTITLEMENT_DIR
    ledger_files = sorted(entitlement_dir.glob("*.jsonl")) if entitlement_dir.exists() else []
    records = 0
    allowed = 0
    for path in ledger_files:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                records += 1
                if record.get("allowed") is True:
                    allowed += 1
    mode_doc, mode_problem = load_mode_state(root)
    audit_dir = root / AUDIT_DIR
    audit_files = sorted(audit_dir.glob("*.jsonl")) if audit_dir.exists() else []
    broker_path = root / BROKER_PATH
    return [
        {
            "name": "policy_docs",
            "path": "_shared/policies",
            "available": all(doc["present"] for doc in docs),
            "detail": policy_evidence(docs),
        },
        {
            "name": "source_approvals",
            "path": SOURCE_DIR,
            "available": bool(notes),
            "detail": f"notes={len(notes)}",
        },
        {
            "name": "entitlement_ledger",
            "path": ENTITLEMENT_DIR,
            "available": bool(ledger_files),
            "detail": f"files={len(ledger_files)} records={records} allowed={allowed} denied={records - allowed}",
        },
        {
            "name": "mode_state",
            "path": MODE_PATH,
            "available": mode_doc is not None,
            "detail": mode_problem or f"mode={mode_doc.get('mode')} live_allowed={mode_doc.get('live_allowed')}",
        },
        {
            "name": "audit_ledger",
            "path": AUDIT_DIR,
            "available": bool(audit_files),
            "detail": f"files={len(audit_files)}",
        },
        {
            "name": "broker_config",
            "path": BROKER_PATH,
            "available": broker_path.exists(),
            "detail": "present" if broker_path.exists() else "missing",
        },
        {
            "name": "obligations_register",
            "path": "policy/obligations.json",
            "available": bool(obligations),
            "detail": f"obligations={len(obligations)}",
        },
        {
            "name": "governance_signoffs",
            "path": SIGNOFF_DIR,
            "available": bool(signoffs),
            "detail": f"signoffs={len(signoffs)}",
        },
    ]


def build_report(as_of, checks, obligations, signoffs=None, sources_checked=None):
    checks_by_name = {check["name"]: check for check in checks}
    live_ready = live_ready_for(checks_by_name)
    status, violations = report_status(checks_by_name, live_ready)
    open_issues = sum(1 for record in obligations if record["status"] == "open")
    if status == "fail":
        pieces = [f"{name}: {checks_by_name[name]['reason']}" for name in violations]
        reason = "violation: " + "; ".join(pieces)
    elif status == "compliant":
        reason = "all live-relevant checks pass"
    elif status == "unavailable":
        reason = f"mode_is_paper: {checks_by_name['mode_is_paper']['reason']}"
    else:
        missing = [
            f"{name}={checks_by_name[name]['status']}"
            for name in LIVE_RELEVANT_CHECKS
            if checks_by_name[name]["status"] != "pass"
        ]
        reason = "live_ready false: " + ", ".join(missing)
    if sources_checked is None:
        sources_checked = []
    payload = {
        "as_of": as_of.isoformat(),
        "status": status,
        "live_ready": live_ready,
        "checks": checks,
        "obligations_count": len(obligations),
        "open_issues": open_issues,
        "reason": reason,
        "disclaimer": DISCLAIMER,
        "sources_checked": sources_checked,
        "spec": build_spec(),
        "limits": dict(LIMITS),
    }
    return validate(stamp(payload, COMPLIANCE_REPORT))


# ------------------------------------------------------------------------ writes


def write_obligations(path, obligations):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for record in obligations:
        validate(record)
    path.write_text(json.dumps(obligations, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def write_checks(path, checks):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for record in checks:
        validate(record)
    path.write_text(json.dumps(checks, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def write_report(path, report):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    validate(report)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


# ----------------------------------------------------------------- orchestration


def run_compliance(root, as_of, obligation_feed=None, out_dir=None):
    root = Path(root)
    component = Path(out_dir) if out_dir else root / COMPONENT_DIR
    policy_dir = component / "policy"
    obligations_path = policy_dir / "obligations.json"
    checks_path = policy_dir / "checks" / f"{as_of.isoformat()}.json"
    report_path = policy_dir / "report" / f"{as_of.isoformat()}.json"

    existing = load_obligations(obligations_path)
    obligations, new_obligations = merge_obligations(existing, obligation_feed or [])
    prior_day, prior_checks = load_prior_checks(policy_dir, as_of)
    signoffs = load_signoffs(root)
    checks = run_checks(root, as_of, obligations, prior_checks=prior_checks, signoffs=signoffs)
    report = build_report(
        as_of,
        checks,
        obligations,
        signoffs=signoffs,
        sources_checked=collect_sources(root, obligations, signoffs),
    )

    write_obligations(obligations_path, obligations)
    write_checks(checks_path, checks)
    write_report(report_path, report)

    return {
        "as_of": as_of.isoformat(),
        "checks": checks,
        "report": report,
        "obligations": obligations,
        "new_obligations": new_obligations,
        "prior_check_day": prior_day.isoformat() if prior_day else None,
        "obligations_path": str(obligations_path),
        "checks_path": str(checks_path),
        "report_path": str(report_path),
    }
