"""Entitlement and cost governance: the consumption gate.

Contract: apex/01_integrity/10_entitlement_cost/CONTEXT.md

Layer 00 already refuses to build a connector for an unlicensed source. This is
the second gate: a licensed dataset can still be read by the wrong service, for
the wrong purpose, after its subscription lapsed. Every decision here is
default-deny — an unknown source, an unknown consumer, or an unknown use is a
refusal, never an assumption.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

ALLOW = "allow"
DENY = "deny"

# Uses that move data outside the organisation.
REDISTRIBUTIVE_USES = frozenset({"redistribution", "publication"})

EXPIRY_WARNING_DAYS = 14


def parse_simple_yaml(text):
    """Read the two-level `key:` / indented `key: value` shape our configs use.

    Deliberately small: this is not a YAML parser, and it should not grow into
    one. If a config needs lists or nesting, it becomes JSON instead.
    """
    root = {}
    current = None

    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue

        if not line.startswith((" ", "\t")):
            key, _, value = line.partition(":")
            key = key.strip()
            if value.strip():
                root[key] = _scalar(value)
                current = None
            else:
                root[key] = {}
                current = root[key]
            continue

        if current is None:
            continue
        key, _, value = line.strip().partition(":")
        current[key.strip()] = _scalar(value)

    return root


def _scalar(value):
    text = value.strip()
    if not text:
        return None
    if text in ("null", "~", "None"):
        return None
    if text.lower() in ("true", "false"):
        return text.lower() == "true"
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_scalar(part) for part in inner.split(",")]
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    try:
        return int(text)
    except ValueError:
        return text


def to_date(value):
    if value is None or isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


@dataclass
class Grant:
    source_id: str
    granted: date | None = None
    expires: date | None = None
    seats: int | None = None
    status: str = "active"

    def is_active(self, today):
        if self.status != "active":
            return False, f"status is {self.status}"
        if self.expires and today > self.expires:
            return False, f"expired on {self.expires.isoformat()}"
        return True, None

    def days_until_expiry(self, today):
        if not self.expires:
            return None
        return (self.expires - today).days


@dataclass
class Decision:
    allowed: bool
    source_id: str
    consumer: str
    use: str
    reasons: list = field(default_factory=list)

    def to_dict(self):
        return {
            "allowed": self.allowed,
            "decision": ALLOW if self.allowed else DENY,
            "source_id": self.source_id,
            "consumer": self.consumer,
            "use": self.use,
            "reasons": self.reasons,
        }


class EntitlementRegistry:
    """Grants (from ops) joined with licence terms (from the source record)."""

    def __init__(self, grants, sources, consumers):
        self.grants = grants
        self.sources = sources
        self.consumers = consumers

    @classmethod
    def load(cls, entitlements_text, sources, consumers):
        raw = parse_simple_yaml(entitlements_text)
        grants = {
            source_id: Grant(
                source_id=source_id,
                granted=to_date(spec.get("granted")),
                expires=to_date(spec.get("expires")),
                seats=spec.get("seats"),
                status=spec.get("status") or "active",
            )
            for source_id, spec in raw.items()
            if isinstance(spec, dict)
        }
        return cls(grants, sources, consumers)

    # --- checks ------------------------------------------------------------

    def check(self, source_id, consumer, use, today=None):
        today = today or date.today()
        reasons = []

        source = self.sources.get(source_id)
        if source is None:
            reasons.append(f"unknown source {source_id!r}; default deny")
            return Decision(False, source_id, consumer, use, reasons)

        grant = self.grants.get(source_id)
        if grant is None:
            reasons.append(f"no entitlement recorded for {source_id!r}; default deny")
            return Decision(False, source_id, consumer, use, reasons)

        active, why = grant.is_active(today)
        if not active:
            reasons.append(why)

        spec = self.consumers.get(consumer)
        if spec is None:
            reasons.append(f"unknown consumer {consumer!r}; default deny")
            return Decision(False, source_id, consumer, use, reasons)

        allowed_uses = spec.get("permitted_uses") or []
        if use not in allowed_uses:
            reasons.append(f"consumer {consumer!r} may not use data for {use!r}")

        source_use = source.get("permitted_use")
        if source_use and use != source_use:
            reasons.append(f"source licence permits {source_use!r} only, not {use!r}")

        if use in REDISTRIBUTIVE_USES:
            if not spec.get("can_redistribute"):
                reasons.append(f"consumer {consumer!r} is not a redistribution point")
            redistribution = str(source.get("redistribution") or "prohibited")
            if redistribution != "allowed_with_attribution":
                reasons.append(
                    f"source redistribution is {redistribution!r}, not permitted"
                )

        return Decision(not reasons, source_id, consumer, use, reasons)

    def access_matrix(self, consumers=None, today=None):
        rows = []
        names = consumers or list(self.consumers)
        for source_id in self.grants:
            for consumer in names:
                for use in self.consumers.get(consumer, {}).get("permitted_uses", []):
                    rows.append(self.check(source_id, consumer, use, today).to_dict())
        return rows

    def expiring_soon(self, today=None, within_days=EXPIRY_WARNING_DAYS):
        today = today or date.today()
        alerts = []
        for source_id, grant in self.grants.items():
            remaining = grant.days_until_expiry(today)
            if remaining is None:
                continue
            if remaining <= within_days:
                alerts.append(
                    {
                        "source_id": source_id,
                        "expires": grant.expires.isoformat(),
                        "days_remaining": remaining,
                        "severity": "expired" if remaining < 0 else "warning",
                    }
                )
        return sorted(alerts, key=lambda a: a["days_remaining"])


def expiry_report(registry, today=None):
    return {"as_of": (today or date.today()).isoformat(),
            "alerts": registry.expiring_soon(today)}


def retention_candidates(objects, source, today=None):
    """Objects older than the licence's retention limit.

    `objects` is a list of {path, received_at}. A source with no retention_days
    keeps everything, so an absent field means "no limit recorded", not "delete".
    """
    limit = source.get("retention_days")
    if not limit:
        return {"retention_days": None, "candidates": [], "checked": len(objects)}

    today = today or date.today()
    cutoff = today - timedelta(days=int(limit))
    candidates = [
        obj for obj in objects
        if obj.get("received_at") and date.fromisoformat(obj["received_at"][:10]) < cutoff
    ]
    return {
        "retention_days": int(limit),
        "cutoff": cutoff.isoformat(),
        "checked": len(objects),
        "candidates": candidates,
    }


def spend_summary(actuals, budget=None):
    """Actuals and variance per vendor. No invoice data means no claim either way."""
    total = sum(entry.get("amount", 0) for entry in actuals)
    by_vendor = {}
    for entry in actuals:
        vendor = entry.get("vendor") or entry.get("source_id") or "unknown"
        by_vendor[vendor] = by_vendor.get(vendor, 0) + entry.get("amount", 0)

    summary = {
        "entries": len(actuals),
        "total": total,
        "by_vendor": by_vendor,
        "budget": budget,
        "variance": (budget - total) if budget is not None else None,
        "over_budget": bool(budget is not None and total > budget),
        "data_available": bool(actuals),
    }
    return summary


def ledger_line(decision, at=None):
    """One append-only audit line per access decision."""
    moment = at or datetime.now().astimezone()
    return {
        "at": moment.isoformat(timespec="seconds"),
        "source_id": decision.source_id,
        "consumer": decision.consumer,
        "use": decision.use,
        "allowed": decision.allowed,
        "reasons": decision.reasons,
    }
