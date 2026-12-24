"""Quality validation: turn a landed raw object into a verdict.

Contract: apex/_shared/contracts/quality-verdict.md

The validator never repairs data. It decides: pass, warn, or quarantine. A
record that fails any check goes to quarantine with the full check list, and
the raw object stays on disk untouched.

Two payload shapes exist in this system — macro `observations` keyed by date and
market `bars` keyed by timestamp — so the checks normalise first and then apply
the same rules. Bars get one extra check: open and close must sit inside the
high/low, which a date-keyed series has no equivalent for.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

VERDICT_PASS = "pass"
VERDICT_WARN = "warn"
VERDICT_QUARANTINE = "quarantine"


def _parse_ts(value):
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    if len(text) == 10:
        text += "T00:00:00+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _check(name, result, detail):
    return {"name": name, "result": result, "detail": detail}


class QualityValidator:
    def __init__(self, ruleset):
        self.ruleset = ruleset
        self.name = ruleset["ruleset"]
        self.version = ruleset.get("version", 1)
        self.shape = (ruleset.get("applies_to") or {}).get("payload_shape", "observations")

    # --- shape handling ----------------------------------------------------

    def _rows(self, payload):
        """Normalise either payload shape into ordered rows of label and value."""
        if self.shape == "bars":
            return [
                {"label": bar.get("time"), "value": bar.get("close")}
                for bar in payload.get("bars", [])
            ]
        return [
            {"label": obs.get("date"), "value": obs.get("value")}
            for obs in payload.get("observations", [])
        ]

    def _series_key(self):
        return "bars" if self.shape == "bars" else "observations"

    # --- individual checks -------------------------------------------------

    def check_completeness(self, payload):
        cfg = self.ruleset.get("completeness", {})
        key = self._series_key()

        if payload.get(key) is None:
            return _check("completeness", "fail", f"payload has no {key} array")

        rows = self._rows(payload)
        min_rows = cfg.get("min_observations", 1)
        if len(rows) < min_rows:
            return _check("completeness", "fail", f"{len(rows)} {key}, minimum {min_rows}")

        nulls = sum(1 for r in rows if r["value"] is None)
        ratio = nulls / len(rows) if rows else 1.0
        max_ratio = cfg.get("max_null_ratio", 0.5)
        detail = f"{len(rows)} {key}, {nulls} null ({ratio:.0%})"
        if ratio > max_ratio:
            return _check("completeness", "fail", f"{detail}, limit {max_ratio:.0%}")
        if nulls:
            return _check("completeness", "warn", detail)
        return _check("completeness", "pass", detail)

    def check_value_range(self, payload):
        cfg = self.ruleset.get("value_range", {})
        rows = [r for r in self._rows(payload) if r["value"] is not None]
        if not rows:
            return _check("value_range", "warn", "no non-null values to range-check")

        lo, hi = cfg.get("min"), cfg.get("max")
        outside = [
            (r["label"], r["value"])
            for r in rows
            if (lo is not None and r["value"] < lo) or (hi is not None and r["value"] > hi)
        ]
        if outside:
            return _check(
                "value_range",
                "fail",
                f"{len(outside)} values outside [{lo}, {hi}]: {outside[:3]}",
            )

        max_jump = cfg.get("max_jump_pct")
        if max_jump is not None:
            jumps = []
            for prev, cur in zip(rows, rows[1:]):
                if prev["value"] == 0:
                    continue
                pct = abs(cur["value"] - prev["value"]) / abs(prev["value"]) * 100.0
                if pct > max_jump:
                    jumps.append((cur["label"], round(pct, 2)))
            if jumps:
                return _check(
                    "value_range",
                    "warn",
                    f"jump over {max_jump}%: {jumps[:3]} — verify before trusting",
                )

        return _check("value_range", "pass", f"{len(rows)} values within band")

    def check_consistency(self, payload):
        cfg = self.ruleset.get("consistency", {})
        if self.shape == "bars":
            return self._check_bars(payload, cfg)

        dates = [r["label"] for r in self._rows(payload) if r["label"]]

        if cfg.get("unique_dates", True):
            dupes = {d for d in dates if dates.count(d) > 1}
            if dupes:
                return _check("consistency", "fail", f"duplicate dates: {sorted(dupes)[:5]}")

        if cfg.get("require_monotonic_dates", True) and dates != sorted(dates):
            return _check(
                "consistency", "fail", "observation dates are not in ascending order"
            )

        return _check("consistency", "pass", f"{len(dates)} dates ordered and unique")

    def _check_bars(self, payload, cfg):
        bars = payload.get("bars", [])
        times = [b.get("time") for b in bars if b.get("time")]

        dupes = {t for t in times if times.count(t) > 1}
        if dupes:
            return _check("consistency", "fail", f"duplicate bar times: {sorted(dupes)[:5]}")

        if cfg.get("require_monotonic_dates", True) and times != sorted(times):
            return _check("consistency", "fail", "bar times are not in ascending order")

        if cfg.get("ohlc_bounds", True):
            bad = [
                b["time"]
                for b in bars
                if not (
                    b["low"] <= b["open"] <= b["high"]
                    and b["low"] <= b["close"] <= b["high"]
                )
            ]
            if bad:
                return _check(
                    "consistency",
                    "fail",
                    f"{len(bad)} bars with open/close outside their high/low",
                )

        return _check("consistency", "pass", f"{len(times)} bar times ordered and unique")

    def check_staleness(self, meta):
        cfg = self.ruleset.get("staleness", {})
        max_lag = cfg.get("max_lag_days")
        pet = _parse_ts(meta.get("provider_event_time"))
        received = _parse_ts(meta.get("received_at"))

        if pet is None:
            return _check("staleness", "warn", "no provider_event_time; lag unknown")
        if received is None:
            return _check("staleness", "fail", "received_at missing from the envelope")

        lag_days = (received - pet).total_seconds() / 86400.0
        detail = (
            f"provider_event_time {pet.date()}, received {received.date()}, "
            f"lag {lag_days:.1f}d"
        )
        if max_lag is not None and lag_days > max_lag:
            return _check("staleness", "fail", f"{detail}, limit {max_lag}d")
        return _check("staleness", "pass", detail)

    # --- verdict -----------------------------------------------------------

    def validate(self, meta, payload):
        checks = [
            self.check_completeness(payload),
            self.check_value_range(payload),
            self.check_consistency(payload),
            self.check_staleness(meta),
        ]

        failures = [c for c in checks if c["result"] == "fail"]
        warnings = [c for c in checks if c["result"] == "warn"]

        if failures:
            verdict, score = VERDICT_QUARANTINE, 0.0
        elif warnings:
            verdict, score = VERDICT_WARN, round(max(0.0, 1.0 - 0.1 * len(warnings)), 2)
        else:
            verdict, score = VERDICT_PASS, 1.0

        return {
            "record_id": meta.get("event_id"),
            "source_id": meta.get("source_id"),
            "instrument_id": meta.get("instrument_id"),
            "verified_at": datetime.now(timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z"),
            "verdict": verdict,
            "score": score,
            "ruleset": self.name,
            "ruleset_version": self.version,
            "checks": checks,
            "review": {
                "required": verdict == VERDICT_QUARANTINE,
                "reason": failures[0]["detail"] if failures else None,
            },
        }


def load_ruleset(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def ruleset_for_domain(domain, ruleset_dir):
    """Pick a ruleset by data_domain, never by guessing from the payload."""
    wanted = (domain or "macro").lower()
    for path in sorted(Path(ruleset_dir).glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        applies = (doc.get("applies_to") or {}).get("data_domain")
        if applies and applies.lower() == wanted:
            return path, doc
    raise FileNotFoundError(f"no ruleset in {ruleset_dir} applies to domain {domain!r}")


class VerdictWriter:
    """Append-only verdict log, sharded by the day the verdict was made."""

    def __init__(self, root):
        self.root = Path(root)
        self.verdicts = self.root / "verdicts"
        self.quarantine = self.root / "quarantine"
        self.verdicts.mkdir(parents=True, exist_ok=True)
        self.quarantine.mkdir(parents=True, exist_ok=True)

    def write(self, verdict, meta=None):
        day = verdict["verified_at"][:10]
        with open(self.verdicts / f"{day}.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(verdict, ensure_ascii=False, sort_keys=True) + "\n")

        if verdict["verdict"] == VERDICT_QUARANTINE:
            qdir = self.quarantine / str(verdict["source_id"])
            qdir.mkdir(parents=True, exist_ok=True)
            record = {"verdict": verdict, "source_meta": meta or {}}
            (qdir / f"{verdict['record_id']}.json").write_text(
                json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        return verdict
