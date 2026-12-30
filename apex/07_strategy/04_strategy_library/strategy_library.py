"""Versioned strategy specifications — sirf validated hypotheses ke liye.

Contract: apex/07_strategy/04_strategy_library/CONTEXT.md

Yeh layer ka record hai jo aage 05 routing, 07 sizing, 08 portfolio aur 10 gate
padhte hain. Is liye uski shart sakht hai:

    strategy spec  <=>  validation.verdict == "validated"  (07.02)
                        + cost assumption available         (07.06)
                        + instrument universe mein           (EURUSD, XAUUSD)

Aaj 07.01 registry mein 33 hypotheses hain aur 07.02 ke 33 validation records
mein **ek bhi `validated` nahi** (rejected 8, thin 10, unavailable 15). Is liye
library khali hai — aur khali hona hi sach hai. Index mein `reason` aur
`how_to_add` likha jata hai taake pata rahe kya missing hai aur validated
hypothesis aane par spec kaise banti hai.

Versioning:

    spec_digest = sha256(immutable rule/parameter fields)[:16]
    wahi digest       -> same version (evidence pointer refresh ho sakta hai)
    digest badla      -> naya version, purana `versions/<id>/v<old>.json` mein
                         immutable archive, top-level `library/<id>.json` naya version
    state badla       -> version nahi badalta; `state_history` append hota hai

State:

    active     validation validated + cost assumption maujood + universe mein
    suspended  validated magar cost/ universe missing (library mein rehti hai)
    retired    manually retire (delete nahi hoti)
"""

from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

_SHARED = Path(__file__).resolve().parent.parent.parent / "_shared"
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))

from records import STRATEGY_LIBRARY_INDEX, STRATEGY_SPEC, publish_one  # noqa: E402

VALIDATED = "validated"
ACTIVE = "active"
SUSPENDED = "suspended"
RETIRED = "retired"
STATES = (ACTIVE, SUSPENDED, RETIRED)
STATE_TRANSITIONS = {
    ACTIVE: (SUSPENDED, RETIRED),
    SUSPENDED: (ACTIVE, RETIRED),
    RETIRED: (),
}

VERDICTS = ("validated", "rejected", "thin", "unavailable")
REGISTRY_STATUSES = ("proposed", "testing", "validated", "rejected", "retired", "blocked")

UNIVERSE = ("EURUSD", "XAUUSD")
HORIZON_DAYS = {"1w": 5, "1m": 21, "3m": 63}

DIRECTION_RULE = {
    "up": "long_only",
    "long": "long_only",
    "long_only": "long_only",
    "down": "short_only",
    "short": "short_only",
    "short_only": "short_only",
    "two_sided": "two_sided",
    "both": "two_sided",
    "long_short": "two_sided",
}
SIDES_BY_RULE = {
    "long_only": ("long",),
    "short_only": ("short",),
    "two_sided": ("long", "short"),
}

# Rule/parameters jo spec ki identity banate hain. In mein badlav = naya version.
IMMUTABLE_FIELDS = (
    "hypothesis_ids",
    "instrument",
    "horizon",
    "horizon_days",
    "direction_rule",
    "entry_rule",
    "exit_rule",
    "max_holding_days",
    "invalidation",
    "cost_assumption",
    "sizing_model",
    "universe",
    "blackout",
)

HYPOTHESIS_PATH = "07_strategy/01_hypothesis_registry/registry/{hypothesis_id}.json"
VALIDATION_PATH = "07_strategy/02_research_protocol/validation/{hypothesis_id}/{day}.json"
COST_PATH = "07_strategy/06_cost_model/cost/{instrument}/{day}.json"

LIMITS = {
    "not_a_performance_claim": "spec validation verdict ka pointer hai — live performance ka promise nahi",
    "no_price_stop": "validation protocol ne price stop-loss test nahi kiya; price invalidation defined: false",
    "cost_flags": "cost assumption 07.06 se aata hai — estimated/thin_evidence flags saath chalte hain",
    "sizing_pending": "07.07 implement hone tak sizing_model binding nahi (size 0 / no_trade)",
    "universe_narrow": "sirf EURUSD aur XAUUSD daily bars; multi-pair cross-section nahi",
    "blackout_data": "holiday/event calendar files maujood nahi — rule defined, data binding pending",
    "no_live_state": "live fills / account equity / track record Layer 08 ka kaam",
    "registry_vs_validation": "library gate validation.verdict par hai; 07.01 registry ki status history verdict se alag reh sakti hai",
}

INDEX_LIMITS = {
    "gate": "spec sirf validation.verdict == validated se banti hai; proposed/rejected/thin/unavailable kabhi nahi",
    "empty_is_honest": "khali library matlab koi validated hypothesis nahi — number invent nahi hota",
    "point_in_time": "hypothesis created_as_of <= as_of aur validation/cost ki file date <= as_of",
    "no_backfill": "purani validation records se library backfill nahi hoti; har record apni date ke saath pin hota hai",
}


@dataclass(frozen=True)
class LibrarySpec:
    horizons: dict = field(default_factory=lambda: dict(HORIZON_DAYS))
    universe: tuple = UNIVERSE
    entry_type: str = "bar_close"

    def to_dict(self):
        return {
            "horizons": dict(self.horizons),
            "universe": list(self.universe),
            "entry_type": self.entry_type,
            "gate": "validation.verdict == validated + cost assumption available + instrument in universe",
            "state_gate": "active = validated + cost + universe; warna suspended; retired manual",
            "versioning": "immutable fields badle -> version bump; purana version versions/<id>/vN.json",
            "direction_rule": "up -> long_only, down -> short_only, two_sided -> both sides",
            "blackout_rule": "non-trading window / currency holiday / event blackout mein naya entry nahi",
        }


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest_of(value, length=16):
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()[:length]


def immutable_core(record):
    missing = [key for key in IMMUTABLE_FIELDS if key not in record]
    if missing:
        raise ValueError(f"strategy record missing immutable fields: {missing}")
    return {key: record[key] for key in IMMUTABLE_FIELDS}


def spec_digest(record):
    """Hash of rule/parameter fields. Evidence aur state is mein nahi aate."""
    return digest_of(immutable_core(record))


def verify_immutable(record):
    stored = record.get("spec_digest")
    computed = spec_digest(record)
    if stored != computed:
        raise ValueError(
            f"strategy {record.get('id')!r} ka immutable spec badal gaya: "
            f"digest {stored!r} != {computed!r}; naya version banayein"
        )
    return True


def strategy_id(hypothesis_ids):
    ids = sorted({str(hyp).strip() for hyp in hypothesis_ids if str(hyp).strip()})
    if not ids:
        raise ValueError("strategy ko kam az kam ek hypothesis id chahiye")
    if len(ids) == 1:
        return f"strat_{ids[0]}"
    return "strat_composite_" + digest_of(ids, 10)


def currency_legs(instrument):
    code = str(instrument or "").upper()
    if len(code) == 6 and code.isalpha():
        return [code[:3], code[-3:]]
    return [code] if code else []


def load_hypotheses(registry_dir, as_of):
    root = Path(registry_dir)
    records = {}
    if not root.exists():
        return records
    for path in sorted(root.glob("*.json")):
        if path.name == "index.json":
            continue
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        created = record.get("created_as_of")
        if created and str(created) > str(as_of):
            continue
        hyp_id = record.get("id") or path.stem
        records[hyp_id] = record
    return records


def latest_dated_record(folder, as_of):
    root = Path(folder)
    if not root.exists():
        return None, None
    dated = [(path.stem, path) for path in sorted(root.glob("*.json")) if path.stem <= str(as_of)]
    if not dated:
        return None, None
    day, path = dated[-1]
    try:
        return day, json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, None


def load_validations(validation_dir, as_of):
    root = Path(validation_dir)
    out = {}
    if not root.exists():
        return out
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        dated = [(path.stem, path) for path in sorted(folder.glob("*.json")) if path.stem <= str(as_of)]
        if not dated:
            continue
        day, path = dated[-1]
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if record.get("as_of") and str(record["as_of"]) > str(as_of):
            continue
        out[folder.name] = {"day": day, "path": path, "record": record}
    return out


def eligibility(validation_record):
    """Kya yeh validation record strategy spec banane ka haq deta hai?"""
    if not validation_record:
        return False, "koi validation record nahi"
    if not validation_record.get("available"):
        reason = validation_record.get("reason") or "validation unavailable"
        return False, f"validation unavailable: {reason}"
    verdict = validation_record.get("verdict")
    if verdict != VALIDATED:
        return False, f"validation verdict '{verdict}' hai — strategy sirf validated hypothesis se banti hai"
    return True, "validation verdict validated"


def entry_rule_block(rule_name):
    return {
        "type": "bar_close",
        "signal_time": "bar_close",
        "fill": "same_bar_close",
        "price_basis": "close",
        "signal_rule": rule_name,
        "alignment": "07.02 validation ne close[i] -> close[i+h] measure kiya; entry usi signal bar ke close par",
    }


def exit_rule_block(horizon, horizon_days):
    return {
        "type": "time_exit",
        "exit_after_bars": horizon_days,
        "exit_basis": "close",
        "horizon": horizon,
        "max_holding_days": horizon_days,
        "stop_loss": {
            "defined": False,
            "tested_in_validation": False,
            "reason": "validation protocol mein price stop test nahi hua; stop add karna = naya version",
        },
    }


def invalidation_block(horizon, horizon_days):
    return {
        "time": {
            "max_holding_days": horizon_days,
            "horizon": horizon,
            "rule": f"{horizon_days} bars ke close par exit",
        },
        "price": {
            "defined": False,
            "tested_in_validation": False,
            "reason": "price invalidation validation protocol mein test nahi hui",
        },
        "event": {
            "rule": "non-trading window, currency holiday ya event blackout mein naya entry nahi",
            "source": "blackout",
        },
    }


def sizing_model_block():
    return {
        "model": "fractional_kelly_vol_target",
        "source": "07_strategy/07_position_sizing",
        "implemented": False,
        "binding": "07.07 implement hone tak size 0 / no_trade",
        "rule": "size forecast distribution se, confidence se nahi; net skill <= 0 -> size 0",
    }


def universe_block(instrument, spec):
    in_universe = instrument in spec.universe
    return {
        "instruments": list(spec.universe),
        "strategy_instrument": instrument,
        "in_universe": in_universe,
        "cross_section": False,
        "basis": "daily bars sirf EURUSD aur XAUUSD (1500 bars); multi-pair cross-section 06.06 coverage 1/45",
        "max_instruments": 1,
    }


def blackout_block(instrument, spec):
    return {
        "rule": "naya entry blackout window mein nahi; maujood position time exit / invalidation par band hoti hai",
        "non_trading_windows": [
            "weekend",
            "Friday 17:00 New York close ke baad",
            "Sunday 17:00 New York open se pehle",
        ],
        "calendar": {
            "source": "01_integrity/08_trading_calendar",
            "function": "fx_market_open",
            "available": True,
        },
        "currency_holidays": {
            "currencies": currency_legs(instrument),
            "available": False,
            "function": "is_currency_holiday",
            "reason": "holidays/<currency>/<year>.yaml repo mein nahi; calendar bina holiday file clear calendar nahi maanta",
        },
        "event_blackouts": {
            "available": False,
            "reason": "01.09 event calendar (calendar/<yyyy-mm>.yaml) maujood nahi; sirf 2026-12-10 capture hai",
        },
    }


def cost_assumption_block(cost_record, cost_day, instrument, horizon, direction_rule, spec):
    if not cost_record:
        return {
            "available": False,
            "source": "07_strategy/06_cost_model",
            "reason": f"{instrument} ka cost record as_of tak maujood nahi",
        }
    if not cost_record.get("available"):
        return {
            "available": False,
            "source": "07_strategy/06_cost_model",
            "record": COST_PATH.format(instrument=instrument, day=cost_day),
            "reason": cost_record.get("reason") or "cost model unavailable",
        }
    cell = (cost_record.get("horizons") or {}).get(horizon)
    if not cell:
        return {
            "available": False,
            "source": "07_strategy/06_cost_model",
            "record": COST_PATH.format(instrument=instrument, day=cost_day),
            "reason": f"cost model mein horizon '{horizon}' nahi",
        }
    sides = SIDES_BY_RULE.get(direction_rule, ("long", "short"))
    picked = {}
    for side in sides:
        side_cell = (cell.get("sides") or {}).get(side)
        if not side_cell:
            return {
                "available": False,
                "source": "07_strategy/06_cost_model",
                "record": COST_PATH.format(instrument=instrument, day=cost_day),
                "reason": f"cost model mein {horizon}/{side} cell nahi",
            }
        picked[side] = {
            "round_trip_bps": side_cell.get("round_trip_bps"),
            "safety_margin_bps": side_cell.get("safety_margin_bps"),
            "min_edge_bps": side_cell.get("min_edge_bps"),
        }
    return {
        "available": True,
        "source": "07_strategy/06_cost_model",
        "record": COST_PATH.format(instrument=instrument, day=cost_day),
        "as_of": cost_day,
        "horizon": horizon,
        "nights": cell.get("nights"),
        "sides": picked,
        "estimated": bool(cost_record.get("estimated")),
        "thin_evidence": bool(cost_record.get("thin_evidence")),
        "rule": "net edge verdict ke liye min_edge_bps se upar hona chahiye",
    }


def evidence_block(hypothesis_id, validation_day, validation_record, hypothesis_record):
    metrics = validation_record.get("metrics") or {}
    multiple = validation_record.get("multiple_testing") or {}
    data = validation_record.get("data") or {}
    mechanism = hypothesis_record.get("mechanism") or {}
    return {
        "verdict": validation_record.get("verdict"),
        "hypothesis_record": HYPOTHESIS_PATH.format(hypothesis_id=hypothesis_id),
        "validation_record": VALIDATION_PATH.format(hypothesis_id=hypothesis_id, day=validation_day),
        "validation_as_of": validation_record.get("as_of") or validation_day,
        "hypothesis_version": hypothesis_record.get("version"),
        "claim": hypothesis_record.get("claim"),
        "mechanism": mechanism.get("key"),
        "tests_family": multiple.get("tests_family"),
        "corrected_p": multiple.get("corrected_p"),
        "alpha": multiple.get("alpha"),
        "metrics": {
            "n": metrics.get("n"),
            "effective_n": metrics.get("effective_n"),
            "hit_rate_net": metrics.get("hit_rate_net"),
            "mean_net_pct": metrics.get("mean_net_pct"),
            "net_sharpe_annualised": metrics.get("net_sharpe_annualised"),
            "max_drawdown_pct": metrics.get("max_drawdown_pct"),
            "cost_bps_round_trip_median": metrics.get("cost_bps_round_trip_median"),
        },
        "checks": validation_record.get("checks"),
        "data_period": data.get("period"),
        "data_through": data.get("data_through"),
    }


def _active_gate_ok(record):
    evidence = record.get("evidence") or {}
    cost = record.get("cost_assumption") or {}
    universe = record.get("universe") or {}
    return (
        evidence.get("verdict") == VALIDATED
        and bool(cost.get("available"))
        and bool(universe.get("in_universe"))
    )


def build_spec(
    hypothesis_record,
    validation_record,
    validation_day,
    cost_record=None,
    cost_day=None,
    as_of=None,
    spec=None,
):
    """Validated hypothesis + cost assumption -> immutable strategy spec record."""
    spec = spec or LibrarySpec()
    ok, why = eligibility(validation_record)
    if not ok:
        raise ValueError(f"strategy sirf validated hypothesis se banti hai: {why}")

    as_of = str(as_of or validation_record.get("as_of") or validation_day)
    hyp_id = validation_record.get("hypothesis_id") or hypothesis_record.get("id")
    instrument = hypothesis_record.get("instrument") or validation_record.get("instrument")
    horizon = hypothesis_record.get("horizon") or validation_record.get("horizon")
    horizon_days = hypothesis_record.get("horizon_days")
    if horizon_days is None:
        horizon_days = spec.horizons.get(horizon)
    if horizon_days is None:
        horizon_days = (validation_record.get("data") or {}).get("horizon_days")
    if horizon_days is None or horizon is None:
        raise ValueError(f"{hyp_id}: horizon ya horizon_days maujood nahi")
    horizon_days = int(horizon_days)

    hypothesis_meta = validation_record.get("hypothesis") or {}
    raw_direction = hypothesis_record.get("direction") or hypothesis_meta.get("direction")
    direction_rule = DIRECTION_RULE.get(str(raw_direction), "two_sided")
    rule_name = (
        (hypothesis_record.get("mechanism") or {}).get("key")
        or hypothesis_meta.get("rule")
        or "unspecified"
    )

    cost = cost_assumption_block(cost_record, cost_day, instrument, horizon, direction_rule, spec)
    universe = universe_block(instrument, spec)
    gate_ok = bool(cost.get("available")) and bool(universe.get("in_universe"))
    if gate_ok:
        state = ACTIVE
        state_reason = "validated hypothesis + cost assumption maujood + instrument universe mein"
    else:
        state = SUSPENDED
        reasons = []
        if not cost.get("available"):
            reasons.append("cost assumption unavailable")
        if not universe.get("in_universe"):
            reasons.append(f"instrument {instrument} universe {list(spec.universe)} mein nahi")
        state_reason = "; ".join(reasons) or "active gate fail"

    record = {
        "id": strategy_id([hyp_id]),
        "version": 1,
        "hypothesis_ids": [hyp_id],
        "instrument": instrument,
        "horizon": horizon,
        "horizon_days": horizon_days,
        "direction_rule": direction_rule,
        "entry_rule": entry_rule_block(rule_name),
        "exit_rule": exit_rule_block(horizon, horizon_days),
        "max_holding_days": horizon_days,
        "invalidation": invalidation_block(horizon, horizon_days),
        "cost_assumption": cost,
        "sizing_model": sizing_model_block(),
        "universe": universe,
        "blackout": blackout_block(instrument, spec),
        "state": state,
        "state_reason": state_reason,
        "state_history": [
            {"as_of": as_of, "state": state, "reason": state_reason, "version": 1}
        ],
        "evidence": evidence_block(hyp_id, validation_day, validation_record, hypothesis_record),
        "created_as_of": as_of,
        "spec_digest": "",
        "version_history": [{"version": 1, "spec_digest": "", "created_as_of": as_of}],
        "limits": dict(LIMITS),
    }
    record["spec_digest"] = spec_digest(record)
    record["version_history"][0]["spec_digest"] = record["spec_digest"]
    return record


def _existing_record(library_dir, record_id):
    path = Path(library_dir) / f"{record_id}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def next_version(record, existing, as_of):
    """Same strategy ka changed spec -> naya immutable version record."""
    bumped = dict(record)
    bumped["version"] = int(existing["version"]) + 1
    bumped["created_as_of"] = str(as_of)
    bumped["version_history"] = list(existing.get("version_history") or []) + [
        {
            "version": bumped["version"],
            "spec_digest": record["spec_digest"],
            "created_as_of": str(as_of),
        }
    ]
    state_history = list(existing.get("state_history") or [])
    state_history.append(
        {
            "as_of": str(as_of),
            "state": bumped["state"],
            "reason": f"version {existing['version']} -> {bumped['version']}",
            "version": bumped["version"],
        }
    )
    bumped["state_history"] = state_history
    return bumped


def publish_strategy(record, library_dir, as_of=None):
    """Write an immutable versioned spec; older versions are archived, never overwritten."""
    library = Path(library_dir)
    if record.get("spec_digest") != spec_digest(record):
        raise ValueError("record ka spec_digest immutable fields se match nahi karta")
    existing = _existing_record(library, record["id"])
    target = library / f"{record['id']}.json"

    if existing is None:
        if int(record.get("version", 1)) != 1:
            raise ValueError("pehla version 1 hona chahiye")
        publish_one(record, STRATEGY_SPEC, target)
        return record

    verify_immutable(existing)
    new_digest = spec_digest(record)

    if new_digest == existing["spec_digest"]:
        if int(record["version"]) != int(existing["version"]):
            raise ValueError("spec badla nahi — same spec par version bump nahi hota")
        merged = dict(record)
        merged["version"] = existing["version"]
        merged["created_as_of"] = existing.get("created_as_of", record.get("created_as_of"))
        merged["version_history"] = existing.get("version_history") or record.get("version_history")
        state_history = list(existing.get("state_history") or [])
        if existing["state"] == RETIRED:
            merged["state"] = RETIRED
            merged["state_reason"] = existing.get("state_reason", "retired")
        elif record["state"] != existing["state"]:
            state_history.append(
                {
                    "as_of": str(as_of or record.get("created_as_of")),
                    "state": record["state"],
                    "reason": record.get("state_reason") or "state refresh",
                    "version": merged["version"],
                }
            )
        merged["state_history"] = state_history
        publish_one(merged, STRATEGY_SPEC, target)
        return merged

    expected = int(existing["version"]) + 1
    if int(record.get("version", 0)) != expected:
        raise ValueError(
            f"strategy {record['id']!r} ka rule/parameter badla hai — version {expected} chahiye "
            f"(mila {record.get('version')})"
        )
    archive_dir = library / "versions" / record["id"]
    archive_path = archive_dir / f"v{existing['version']}.json"
    if archive_path.exists():
        old = json.loads(archive_path.read_text(encoding="utf-8"))
        verify_immutable(old)
        if old.get("spec_digest") != existing["spec_digest"]:
            raise ValueError(f"archived version {archive_path} ka digest match nahi karta")
    else:
        publish_one(existing, STRATEGY_SPEC, archive_path)
    publish_one(record, STRATEGY_SPEC, target)
    return record


def set_state(library_dir, strategy_id_value, new_state, reason, as_of):
    """active / suspended / retired — version nahi badalta, history append hoti hai."""
    if new_state not in STATES:
        raise ValueError(f"unknown state {new_state!r}; allowed {STATES}")
    if not str(reason or "").strip():
        raise ValueError("state change ke liye reason lazmi hai")
    path = Path(library_dir) / f"{strategy_id_value}.json"
    if not path.exists():
        raise FileNotFoundError(f"strategy {strategy_id_value!r} library mein nahi")
    record = json.loads(path.read_text(encoding="utf-8"))
    verify_immutable(record)
    current = record["state"]
    if new_state == current:
        return record
    if new_state not in STATE_TRANSITIONS.get(current, ()):
        raise ValueError(f"state transition {current} -> {new_state} allowed nahi")
    if new_state == ACTIVE and not _active_gate_ok(record):
        raise ValueError("active sirf validated + cost assumption + universe ke saath ho sakta hai")
    record = dict(record)
    record["state"] = new_state
    record["state_reason"] = str(reason)
    record["state_history"] = list(record.get("state_history") or []) + [
        {"as_of": str(as_of), "state": new_state, "reason": str(reason), "version": record["version"]}
    ]
    publish_one(record, STRATEGY_SPEC, path)
    return record


def how_to_add_block():
    return {
        "gate": "07.02 validation.verdict == 'validated' AND 07.06 cost assumption available AND instrument universe mein",
        "steps": [
            "01. 07.01 registry mein hypothesis ko testing -> validated karein (apply_status + reason; claim immutable)",
            "02. python _tools/run_validation.py --date <date> — walk-forward verdict validated aana chahiye",
            "03. python _tools/run_cost.py --date <date> — cost assumption (min_edge_bps) record ho",
            "04. python _tools/run_strategy_library.py --date <date> — spec library/<strategy_id>.json banti hai",
        ],
        "library_path": "07_strategy/04_strategy_library/library/<strategy_id>.json",
        "index_path": "07_strategy/04_strategy_library/library/index.json",
        "no_manual_edit": "library records sirf build/publish se badalte hain; purana version versions/<id>/vN.json mein immutable rehta hai",
    }


def _empty_reason(as_of, registered, verdicts, validation_count):
    if validation_count == 0:
        return (
            f"0 validation records as of {as_of}; pehle 07.02 research_protocol chalao — "
            "bina validated verdict ke koi strategy spec nahi banti."
        )
    parts = ", ".join(f"{key}={verdicts.get(key, 0)}" for key in VERDICTS)
    return (
        f"0 validated hypotheses as of {as_of}: {validation_count} validation records ({parts}) "
        f"aur {registered} registered hypotheses; strategy spec sirf validated hypothesis se banti hai "
        "(07.01 registry + 07.02 validation gate)."
    )


def build_library(registry_dir, validation_dir, cost_dir, library_dir, as_of, spec=None, write=True):
    """Registry + validation + cost -> library records + index. Returns (index, records)."""
    spec = spec or LibrarySpec()
    as_of = str(as_of)
    hypotheses = load_hypotheses(registry_dir, as_of)
    validations = load_validations(validation_dir, as_of)

    status_counts = {key: 0 for key in REGISTRY_STATUSES}
    for record in hypotheses.values():
        status = record.get("status", "proposed")
        status_counts[status] = status_counts.get(status, 0) + 1

    verdict_counts = {key: 0 for key in VERDICTS}
    validated_ids = []
    for hyp_id, item in validations.items():
        verdict = item["record"].get("verdict", "unavailable")
        verdict_counts[verdict] = verdict_counts.get(verdict, 0) + 1
        if verdict == VALIDATED:
            validated_ids.append(hyp_id)
    validated_ids.sort()

    built = []
    skipped_no_hypothesis = []
    for hyp_id in sorted(hypotheses):
        item = validations.get(hyp_id)
        if not item:
            continue
        validation_record = item["record"]
        ok, _ = eligibility(validation_record)
        if not ok:
            continue
        hypothesis_record = hypotheses[hyp_id]
        instrument = hypothesis_record.get("instrument") or validation_record.get("instrument")
        cost_day, cost_record = latest_dated_record(Path(cost_dir) / str(instrument), as_of)
        record = build_spec(
            hypothesis_record,
            validation_record,
            item["day"],
            cost_record=cost_record,
            cost_day=cost_day,
            as_of=as_of,
            spec=spec,
        )
        if write:
            existing = _existing_record(library_dir, record["id"])
            if existing is not None:
                verify_immutable(existing)
                if spec_digest(existing) != spec_digest(record):
                    record = next_version(record, existing, as_of)
            record = publish_strategy(record, library_dir, as_of=as_of)
        built.append(record)

    for hyp_id in validated_ids:
        if hyp_id not in hypotheses:
            skipped_no_hypothesis.append(hyp_id)

    state_counts = {state: 0 for state in STATES}
    for record in built:
        state_counts[record["state"]] = state_counts.get(record["state"], 0) + 1

    if built:
        reason = (
            f"{len(built)} strategy spec(s) from validated hypotheses as of {as_of} "
            f"(active={state_counts['active']}, suspended={state_counts['suspended']}, retired={state_counts['retired']})."
        )
        library_state = "populated"
    else:
        reason = _empty_reason(as_of, len(hypotheses), verdict_counts, len(validations))
        library_state = "empty"

    index = {
        "as_of": as_of,
        "total": len(built),
        "counts": state_counts,
        "strategies": [
            {
                "id": record["id"],
                "version": record["version"],
                "state": record["state"],
                "instrument": record["instrument"],
                "horizon": record["horizon"],
                "hypothesis_ids": list(record["hypothesis_ids"]),
                "validation_as_of": record["evidence"]["validation_as_of"],
                "spec_digest": record["spec_digest"],
            }
            for record in built
        ],
        "registered": {
            "total": len(hypotheses),
            "by_status": status_counts,
        },
        "validation": {
            "records": len(validations),
            "by_verdict": verdict_counts,
            "validated_ids": validated_ids,
            "validated_without_registry": skipped_no_hypothesis,
        },
        "library_state": library_state,
        "reason": reason,
        "how_to_add": how_to_add_block(),
        "inputs": {
            "registry": "07_strategy/01_hypothesis_registry/registry",
            "validation": "07_strategy/02_research_protocol/validation",
            "cost_model": "07_strategy/06_cost_model/cost",
            "as_of": as_of,
            "point_in_time": "hypothesis created_as_of <= as_of; validation aur cost file date <= as_of",
        },
        "spec": spec.to_dict(),
        "limits": dict(INDEX_LIMITS),
    }

    if write:
        publish_one(index, STRATEGY_LIBRARY_INDEX, Path(library_dir) / "index.json")
    return index, built
