"""Portfolio construction — exposure accounting aur portfolio target.

Contract: apex/07_strategy/08_portfolio_construction/CONTEXT.md

Per-instrument sized candidates (07.07) ko ek portfolio target mein jodta hai:

    look-through   FX pair = do currency legs (base +N, quote -N); metal bhi
                   quote currency ke against ek leg (XAU/USD)
    gates          strategy library active spec -> cost model net edge -> 09 limits
                  verdict (binding) -> portfolio caps (gross / net / instrument /
                  currency / cluster)
    clusters       stable spillover link (05.09) se; warna shared currency leg fallback
    output         targets[], exposures (gross, net, by_instrument, by_currency,
                   by_cluster, by_horizon), empty flag

Koi sized candidate na ho to portfolio **empty** hai — koi default position nahi.
Jis din strategy library khali hai (0 validated) ya sizing record maujood nahi,
record `empty: true` + `status: no_candidates` deta hai, number invent nahi karta.
Exposure unit wahi hai jo sizing candidate deta hai: quote-currency notional
(account USD) ya percent-of-equity; mixed units reject hote hain.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

DIRECTION_SIGN = {"long": 1, "short": -1}
HORIZONS = ("1w", "1m", "3m")
METALS = ("XAU", "XAG", "XPT", "XPD")

# Spillover/macro node names -> instrument. EURUSD is already its own node.
NODE_ALIASES = {
    "XAUUSD": ("XAUUSD", "GOLD", "XAU"),
    "EURUSD": ("EURUSD",),
}

LIMITS = {
    "no_invented_positions": "koi sized candidate na ho to targets khali aur empty: true — default position nahi",
    "exposure_is_notional": "exposures quote-currency notional (ya pct_equity) mein hain; account equity / fills Layer 08 ke paas",
    "look_through_legs": "EURUSD long = +EUR / -USD legs; XAUUSD = XAU leg (metal) / -USD; per-currency exposure isi se banti hai",
    "currency_strength_context_only": "06.06 aaj sirf EURUSD deta hai, cross_section false aur portfolio_usefulness false — strength se koi tilt nahi",
    "cluster_basis": "cluster stable spillover shock-beta (>= threshold, unstable_sample nahi) se; spillover na ho to shared currency leg",
    "correlation_not_permanent": "04.07 ke drivers regime-dependent ho sakte hain; cluster cap correlation ko permanent nahi maanta",
    "limits_verdict_binding": "09 risk-limit verdict har candidate par chahiye: capped -> trim, blocked -> drop, missing -> drop",
    "limits_source_absent": "09 limits record na ho to candidates excluded (limits_unavailable); risk verdict ke bagair target nahi",
    "library_gate": "candidate ka strategy_id 07.04 library mein active spec hona chahiye; library empty -> sab excluded",
    "cost_net_first": "har target ka net edge 06 cost model se verified: gross >= min_edge_bps ya sizing ka net_edge_bps > 0",
    "horizon_not_merged": "targets aur exposure horizon buckets mein alag; koi merged horizon target nahi",
    "turnover_unavailable": "current holdings / fills record nahi — turnover cost vs current portfolio compute nahi hota",
    "point_in_time": "sirf as_of ya usse pehle ke records; stale/future source refuse",
}


@dataclass(frozen=True)
class PortfolioSpec:
    horizons: tuple = HORIZONS
    max_source_age_days: int = 7
    correlation_threshold: float = 0.5
    required_library_state: str = "active"
    metals: tuple = METALS
    node_aliases: dict = field(default_factory=lambda: dict(NODE_ALIASES))

    def to_dict(self):
        return {
            "horizons": list(self.horizons),
            "max_source_age_days": self.max_source_age_days,
            "correlation_threshold": self.correlation_threshold,
            "required_library_state": self.required_library_state,
            "metals": list(self.metals),
            "node_aliases": {k: list(v) for k, v in self.node_aliases.items()},
            "direction_sign": dict(DIRECTION_SIGN),
            "exposure_units": ["quote_currency", "pct_equity"],
            "candidate_contract": (
                "instrument, horizon, direction (long|short), notional (or notional_pct), "
                "strategy_id, optional risk_pct/lots/stop_bps/sizing_basis, and either "
                "net_edge_bps (post-cost from 07.07) or gross_edge_bps (netted here)"
            ),
            "gate_order": ["normalise", "library", "cost", "limits_verdict", "portfolio_caps"],
            "cluster_rule": "stable spillover |shock_beta| >= threshold and label != unstable_sample; else shared currency leg",
            "cap_rule": "greedy deterministic sorted (instrument, horizon, strategy_id, direction); trim to remaining headroom",
            "policy_cap_keys": {
                "pct_equity": [
                    "max_gross_exposure",
                    "max_net_exposure",
                    "max_per_instrument_pct",
                    "max_per_currency_pct",
                    "max_cluster_pct",
                ],
                "quote_currency": [
                    "max_gross_notional",
                    "max_net_notional",
                    "max_instrument_notional",
                    "max_currency_notional",
                    "max_cluster_notional",
                ],
            },
        }


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _round(value, digits=6):
    if value is None:
        return None
    return round(float(value), digits)


def _day(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _fresh(source_date, day, spec):
    left, right = _day(source_date), _day(day)
    if left is None or right is None:
        return None
    age = (right - left).days
    if age < 0 or age > spec.max_source_age_days:
        return None
    return age


def _usable(record, day, spec, label):
    if not isinstance(record, dict):
        return None, f"no {label} record"
    if record.get("available") is False:
        return None, record.get("reason") or f"{label} unavailable"
    source_date = record.get("as_of") or record.get("date")
    if source_date and _fresh(source_date, day, spec) is None:
        return None, f"{label} record dated {source_date} is stale or future as of {day}"
    return record, None


def legs_from_registry(registry, instruments=None):
    """symbol -> {base, quote, source}; registry row pehle, warna symbol parse."""
    rows = {}
    if isinstance(registry, dict):
        for item in registry.get("instruments") or []:
            if isinstance(item, dict) and item.get("symbol"):
                rows[item["symbol"]] = {
                    "base": item.get("base"),
                    "quote": item.get("quote"),
                    "source": item.get("source", "registry"),
                }
    names = list(instruments) if instruments is not None else sorted(rows)
    legs = {}
    for symbol in names:
        if symbol in rows and rows[symbol].get("base") and rows[symbol].get("quote"):
            legs[symbol] = rows[symbol]
        elif isinstance(symbol, str) and len(symbol) == 6:
            legs[symbol] = {"base": symbol[:3], "quote": symbol[3:], "source": "symbol_parse"}
    return legs


def _currency_kind(ccy, spec):
    return "metal" if ccy in spec.metals else "currency"


def _candidate_notional(raw):
    for key, unit in (
        ("notional", "quote_currency"),
        ("notional_usd", "quote_currency"),
        ("notional_pct", "pct_equity"),
        ("weight_pct", "pct_equity"),
    ):
        value = _num(raw.get(key))
        if value is not None:
            return value, unit
    return None, None


def normalise_candidate(raw, instrument_hint, sizing_as_of, spec):
    """(candidate, None) ya (None, reason, detail)."""
    if not isinstance(raw, dict):
        return None, "candidate_invalid", "candidate is not an object"
    instrument = raw.get("instrument") or raw.get("pair") or instrument_hint
    if not instrument:
        return None, "instrument_missing", "candidate has no instrument"
    direction = str(raw.get("direction") or raw.get("side") or "").lower()
    if direction not in DIRECTION_SIGN:
        return None, "direction_invalid", f"direction {raw.get('direction')!r} is not long/short"
    horizon = raw.get("horizon")
    if horizon not in spec.horizons:
        return None, "horizon_unknown", f"horizon {horizon!r} not in {list(spec.horizons)}"
    notional, unit = _candidate_notional(raw)
    if notional is None:
        return None, "notional_missing", "candidate has no numeric notional"
    if notional <= 0:
        return None, "zero_size", f"notional {notional} is not positive"
    strategy_id = (
        raw.get("strategy_id")
        or raw.get("hypothesis_id")
        or raw.get("strategy")
        or raw.get("id")
    )
    gross_edge = None
    for key in ("gross_edge_bps", "expected_edge_bps", "edge_bps"):
        gross_edge = _num(raw.get(key))
        if gross_edge is not None:
            break
    candidate = {
        "candidate_id": raw.get("candidate_id")
        or f"{instrument}|{horizon}|{strategy_id or 'none'}|{direction}",
        "instrument": instrument,
        "horizon": horizon,
        "direction": direction,
        "sign": DIRECTION_SIGN[direction],
        "notional": notional,
        "notional_original": notional,
        "notional_unit": unit,
        "strategy_id": strategy_id,
        "risk_pct": _num(raw.get("risk_pct")),
        "lots": _num(raw.get("lots")),
        "stop_bps": _num(raw.get("stop_bps")),
        "gross_edge_bps": gross_edge,
        "net_edge_bps": _num(raw.get("net_edge_bps")),
        "sizing_as_of": sizing_as_of,
        "sizing_basis": raw.get("sizing_basis") or raw.get("basis"),
        "adjustments": [],
    }
    return candidate, None, None


def candidates_from_sizing(record, instrument, day, spec):
    """Sizing record -> (candidates, bad, info). Contract shape is optional in practice."""
    if not isinstance(record, dict):
        return [], [], {
            "available": False,
            "status": "unavailable",
            "as_of": None,
            "reason": "no sizing record on disk (07.07 not produced for this instrument)",
        }
    as_of = str(record.get("as_of"))[:10] if record.get("as_of") else None
    usable, why = _usable(record, day, spec, "sizing")
    if usable is None:
        return [], [], {
            "available": False,
            "status": "unavailable",
            "as_of": as_of,
            "reason": why,
        }
    status = str(
        record.get("result")
        or record.get("status")
        or record.get("size_status")
        or record.get("decision")
        or ""
    ).lower()
    if record.get("available") is False or status in (
        "no_position",
        "no_trade",
        "zero",
        "blocked",
        "flat",
        "unavailable",
    ):
        return [], [], {
            "available": status != "unavailable",
            "status": "unavailable" if status == "unavailable" else "no_position",
            "as_of": as_of,
            "reason": record.get("reason") or f"sizing status {status or 'no_position'}",
        }
    raw_list = []
    if isinstance(record.get("candidates"), list):
        raw_list = [item for item in record["candidates"] if isinstance(item, dict)]
    elif isinstance(record.get("horizons"), dict):
        for name, item in record["horizons"].items():
            if not isinstance(item, dict):
                continue
            decision = item.get("decision")
            if decision is not None and str(decision).lower() not in (
                "position",
                "sized",
                "trade",
                "open",
            ):
                continue
            raw = dict(item)
            raw.setdefault("horizon", name)
            raw.setdefault("instrument", instrument)
            if raw.get("direction") is None and raw.get("side") is not None:
                raw["direction"] = raw["side"]
            edge = item.get("edge")
            if isinstance(edge, dict):
                for key in ("gross_edge_bps", "net_edge_bps"):
                    if raw.get(key) is None and edge.get(key) is not None:
                        raw[key] = edge[key]
            lots = item.get("lots")
            if isinstance(lots, dict) and raw.get("lots_value") is None:
                raw["lots"] = lots.get("value")
            if raw.get("notional_pct") is None and raw.get("notional") is None:
                continue
            raw_list.append(raw)
    elif _candidate_notional(record)[0] is not None or record.get("direction") or record.get("side"):
        raw = dict(record)
        if raw.get("direction") is None and raw.get("side") is not None:
            raw["direction"] = raw["side"]
        raw_list = [raw]
    if not raw_list:
        return [], [], {
            "available": True,
            "status": "no_position",
            "as_of": as_of,
            "reason": "sizing record has no sized candidate",
        }
    candidates, bad = [], []
    for raw in raw_list:
        candidate, reason, detail = normalise_candidate(raw, instrument, as_of, spec)
        if candidate is not None:
            candidates.append(candidate)
        else:
            bad.append(
                {
                    "candidate_id": raw.get("candidate_id"),
                    "instrument": raw.get("instrument") or instrument,
                    "horizon": raw.get("horizon"),
                    "direction": raw.get("direction") or raw.get("side"),
                    "strategy_id": raw.get("strategy_id") or raw.get("hypothesis_id"),
                    "notional": _num(raw.get("notional")),
                    "notional_unit": _candidate_notional(raw)[1],
                    "stage": "normalise",
                    "reason": reason,
                    "detail": detail,
                }
            )
    info = {
        "available": True,
        "status": "candidate" if candidates else "no_position",
        "as_of": as_of,
        "candidate_count": len(candidates),
        "dropped_count": len(bad),
        "reason": None if candidates else "sizing record produced no valid candidate",
    }
    return candidates, bad, info


def _excluded(candidate, stage, reason, detail=None):
    return {
        "candidate_id": candidate.get("candidate_id"),
        "instrument": candidate.get("instrument"),
        "horizon": candidate.get("horizon"),
        "direction": candidate.get("direction"),
        "strategy_id": candidate.get("strategy_id"),
        "notional": _round(candidate.get("notional")),
        "notional_unit": candidate.get("notional_unit"),
        "stage": stage,
        "reason": reason,
        "detail": detail,
    }


# --------------------------------------------------------------------------- gates


def gate_library(candidate, library, day, spec):
    """Candidate ka strategy_id 07.04 library mein active spec hona chahiye."""
    if not isinstance(library, dict):
        return False, "strategy_library_unavailable", "no strategy library index"
    index = library.get("index") if "index" in library else library
    specs = library.get("specs") or {}
    record, why = _usable(index, day, spec, "strategy_library")
    if record is None:
        return False, "strategy_library_unavailable", why
    state = record.get("library_state")
    if state == "empty":
        validation = record.get("validation") or {}
        counts = validation.get("by_verdict") or {}
        registered = (record.get("registered") or {}).get("total")
        detail = (
            f"strategy library empty: {counts.get('validated', 0)} validated "
            f"of {registered if registered is not None else '?'} hypotheses"
        )
        return False, "library_empty", detail
    strategy_id = candidate.get("strategy_id")
    entries = []
    for item in record.get("strategies") or []:
        if isinstance(item, str):
            entries.append({"id": item, "state": "active"})
        elif isinstance(item, dict):
            entries.append(item)
    for sid, spec_record in specs.items():
        if isinstance(spec_record, dict) and not any(
            (entry.get("id") == sid or entry.get("strategy_id") == sid) for entry in entries
        ):
            entries.append(spec_record)
    active_entries = [
        entry
        for entry in entries
        if str(entry.get("state") or "active").lower() == spec.required_library_state
    ]
    if not strategy_id:
        if active_entries:
            return True, "ok", None
        return (
            False,
            "strategy_not_in_library",
            "sizing candidate has no strategy_id and the library has no active strategy",
        )
    entry = next(
        (
            item
            for item in entries
            if item.get("id") == strategy_id or item.get("strategy_id") == strategy_id
        ),
        None,
    )
    if entry is None:
        return False, "strategy_not_in_library", f"{strategy_id} is not registered in the library index"
    entry_state = str(entry.get("state") or "active").lower()
    if entry_state != spec.required_library_state:
        return False, f"strategy_not_active:{entry_state}", f"{strategy_id} state is {entry_state}"
    return True, "ok", None


def gate_cost(candidate, cost_record, day, spec):
    """(cost_row, reason, detail): net edge 06 cost model se verified."""
    record, why = _usable(cost_record, day, spec, "cost_model")
    if record is None:
        return None, "cost_unavailable", why
    horizon_row = (record.get("horizons") or {}).get(candidate["horizon"]) or {}
    side = (horizon_row.get("sides") or {}).get(candidate["direction"])
    if not isinstance(side, dict):
        return (
            None,
            "cost_unavailable",
            f"no cost row for {candidate['horizon']} {candidate['direction']}",
        )
    round_trip = _num(side.get("round_trip_bps"))
    min_edge = _num(side.get("min_edge_bps"))
    if round_trip is None or min_edge is None:
        return None, "cost_unavailable", "cost row missing round_trip_bps or min_edge_bps"
    gross = candidate.get("gross_edge_bps")
    net = candidate.get("net_edge_bps")
    if gross is not None:
        net = round(gross - round_trip, 4)
        if gross < min_edge:
            return (
                None,
                "below_min_edge",
                f"gross edge {gross} bps < min edge {min_edge} bps",
            )
        if net <= 0:
            return None, "cost_exceeds_edge", f"gross edge {gross} bps - cost {round_trip} bps <= 0"
        basis = "gross_minus_cost"
    elif net is not None:
        if net <= 0:
            return None, "net_edge_non_positive", f"sizing net edge {net} bps <= 0"
        basis = "sizing_net_edge"
    else:
        return (
            None,
            "edge_unverified",
            "sizing record has neither gross_edge_bps nor net_edge_bps",
        )
    return {
        "round_trip_bps": round_trip,
        "min_edge_bps": min_edge,
        "gross_edge_bps": gross,
        "net_edge_bps": net,
        "net_edge_basis": basis,
        "cost_as_of": str(record.get("as_of"))[:10] if record.get("as_of") else None,
    }, "ok", None


def _verdict_rows(limits):
    if not isinstance(limits, dict):
        return []
    for key in ("verdicts", "candidates", "proposals", "results"):
        rows = limits.get(key)
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
    return []


def _match_score(row, candidate):
    score = 0
    instrument = row.get("instrument") or row.get("pair")
    if instrument is not None:
        if instrument != candidate["instrument"]:
            return -1
        score += 1
    horizon = row.get("horizon")
    if horizon is not None:
        if horizon != candidate["horizon"]:
            return -1
        score += 2
    strategy_id = row.get("strategy_id") or row.get("hypothesis_id")
    if strategy_id is not None:
        if strategy_id != candidate["strategy_id"]:
            return -1
        score += 4
    candidate_id = row.get("candidate_id")
    if candidate_id is not None:
        if candidate_id != candidate["candidate_id"]:
            return -1
        score += 8
    return score if score > 0 else -1


def match_limit_verdict(candidate, limits):
    best, best_score = None, -1
    for row in _verdict_rows(limits):
        score = _match_score(row, candidate)
        if score > best_score:
            best, best_score = row, score
    return best


def _row_reasons(row):
    reasons = row.get("reasons")
    if reasons is None:
        reasons = row.get("reason")
    if reasons is None:
        return []
    if isinstance(reasons, str):
        return [reasons]
    if isinstance(reasons, list):
        return [str(item) for item in reasons]
    return [str(reasons)]


def apply_limit_verdict(candidate, limits_record, day, spec):
    """(candidate, None, None) ya (None, reason, detail). 09 verdict binding hai."""
    record, why = _usable(limits_record, day, spec, "risk_limits")
    if record is None:
        return None, "limits_unavailable", why
    row = match_limit_verdict(candidate, record)
    if row is None:
        return None, "no_limit_verdict", "no 09 risk-limit verdict matches this candidate"
    verdict = str(row.get("verdict") or row.get("decision") or "").lower()
    reasons = _row_reasons(row)
    if verdict == "allowed":
        return candidate, None, None
    if verdict == "blocked":
        detail = "; ".join(reasons) if reasons else "blocked by 09 risk limits"
        return None, "limit_blocked", detail
    if verdict == "capped":
        adjusted = None
        for key in ("adjusted_notional", "capped_notional", "notional"):
            value = _num(row.get(key))
            if value is not None:
                adjusted = value
                break
        if adjusted is None:
            for key in ("size_factor", "sizing_factor", "adjustment_factor"):
                factor = _num(row.get(key))
                if factor is not None:
                    adjusted = candidate["notional"] * factor
                    break
        if adjusted is None:
            return None, "capped_without_adjustment", "capped verdict has no adjusted notional/factor"
        if adjusted <= 0:
            return None, "capped_to_zero", "capped verdict adjusts notional to zero"
        adjusted = min(adjusted, candidate["notional"])
        updated = dict(candidate)
        updated["adjustments"] = list(candidate.get("adjustments") or []) + [
            {
                "stage": "limit_verdict",
                "from": _round(candidate["notional"]),
                "to": _round(adjusted),
                "reason": "; ".join(reasons) if reasons else "capped by 09 risk limits",
            }
        ]
        updated["notional"] = _round(adjusted)
        return updated, None, None
    return None, "no_limit_verdict", f"unknown limit verdict {verdict or None!r}"


def _first_num(mapping, keys):
    for key in keys:
        value = _num(mapping.get(key))
        if value is not None:
            return value
    return None


def policy_caps(policy, unit):
    if not isinstance(policy, dict):
        policy = {}
    if unit == "pct_equity":
        return {
            "gross": _first_num(policy, ("max_gross_exposure", "max_gross_notional")),
            "net": _first_num(policy, ("max_net_exposure", "max_net_notional")),
            "instrument": _first_num(policy, ("max_per_instrument_pct", "max_instrument_notional")),
            "currency": _first_num(policy, ("max_per_currency_pct", "max_currency_notional")),
            "cluster": _first_num(policy, ("max_cluster_pct", "max_cluster_notional")),
        }
    return {
        "gross": _first_num(policy, ("max_gross_notional", "max_gross_exposure")),
        "net": _first_num(policy, ("max_net_notional", "max_net_exposure")),
        "instrument": _first_num(policy, ("max_instrument_notional", "max_per_instrument_pct")),
        "currency": _first_num(policy, ("max_currency_notional", "max_per_currency_pct")),
        "cluster": _first_num(policy, ("max_cluster_notional", "max_cluster_pct")),
    }


def apply_portfolio_caps(candidates, legs_map, cluster_of, caps):
    """Greedy deterministic cap enforcement. Returns (kept, excluded, trims)."""
    kept, excluded, trims = [], [], []
    state = {"gross": 0.0, "net": 0.0, "instrument": {}, "currency": {}, "cluster": {}}
    ordered = sorted(
        candidates,
        key=lambda c: (
            c["instrument"],
            c["horizon"],
            c["strategy_id"] or "",
            c["direction"],
            c["candidate_id"],
        ),
    )
    for cand in ordered:
        notional = cand["notional"]
        sign = cand["sign"]
        legs = legs_map.get(cand["instrument"]) or {}
        currencies = [legs.get("base"), legs.get("quote")]
        cluster = cluster_of.get(cand["instrument"])
        heads = {}
        if caps.get("gross") is not None:
            heads["gross"] = caps["gross"] - state["gross"]
        if caps.get("net") is not None:
            heads["net"] = caps["net"] - sign * state["net"]
        if caps.get("instrument") is not None:
            heads["instrument"] = caps["instrument"] - state["instrument"].get(
                cand["instrument"], 0.0
            )
        for ccy in currencies:
            if caps.get("currency") is not None and ccy:
                heads[f"currency:{ccy}"] = caps["currency"] - state["currency"].get(ccy, 0.0)
        if caps.get("cluster") is not None and cluster:
            heads[f"cluster:{cluster}"] = caps["cluster"] - state["cluster"].get(cluster, 0.0)
        allowed = notional
        binding = None
        for key, head in heads.items():
            if head < allowed:
                allowed = max(0.0, head)
                binding = key
        if allowed <= 1e-9:
            entry = _excluded(cand, "portfolio_caps", "portfolio_cap", f"{binding} cap has no headroom")
            entry["cap"] = binding
            excluded.append(entry)
            continue
        updated = dict(cand)
        updated["adjustments"] = list(cand.get("adjustments") or [])
        if allowed < notional - 1e-9:
            trim = {
                "candidate_id": cand["candidate_id"],
                "instrument": cand["instrument"],
                "horizon": cand["horizon"],
                "direction": cand["direction"],
                "strategy_id": cand["strategy_id"],
                "from_notional": _round(notional),
                "to_notional": _round(allowed),
                "binding": binding,
                "stage": "portfolio_caps",
            }
            trims.append(trim)
            updated["notional"] = _round(allowed)
            updated["adjustments"].append(
                {
                    "stage": "portfolio_caps",
                    "from": _round(notional),
                    "to": _round(allowed),
                    "reason": f"trimmed to {binding} cap headroom",
                }
            )
        final_notional = updated["notional"]
        state["gross"] += final_notional
        state["net"] += sign * final_notional
        state["instrument"][cand["instrument"]] = (
            state["instrument"].get(cand["instrument"], 0.0) + final_notional
        )
        for ccy in currencies:
            if ccy:
                state["currency"][ccy] = state["currency"].get(ccy, 0.0) + final_notional
        if cluster:
            state["cluster"][cluster] = state["cluster"].get(cluster, 0.0) + final_notional
        kept.append(updated)
    return kept, excluded, trims


# ----------------------------------------------------------------------- clusters


def _node_map(instruments, spec):
    nodes = {}
    for symbol in instruments:
        names = {symbol}
        names.update(spec.node_aliases.get(symbol, ()))
        for name in names:
            nodes[name] = symbol
    return nodes


def _spillover_links(spillover, instruments, spec):
    """pair -> best stable/strongest link evidence (05.09 shock beta)."""
    if not isinstance(spillover, dict) or spillover.get("available") is False:
        return {}
    nodes = _node_map(instruments, spec)
    best = {}
    for link in spillover.get("links") or []:
        if not isinstance(link, dict) or link.get("available") is False:
            continue
        left = nodes.get(link.get("source"))
        right = nodes.get(link.get("target"))
        if not left or not right or left == right:
            continue
        beta = _num(link.get("shock_beta"))
        if beta is None:
            continue
        label = link.get("label")
        stable = label not in (None, "unstable_sample") and link.get("same_sign") is not False
        entry = {
            "strength": _round(abs(beta), 4),
            "stable": bool(stable),
            "shock_beta": beta,
            "label": label,
            "source": link.get("source"),
            "target": link.get("target"),
            "shock_months": link.get("shock_months"),
            "basis": f"spillover:{link.get('source')}->{link.get('target')}",
        }
        key = tuple(sorted((left, right)))
        previous = best.get(key)
        if previous is None or (entry["stable"], entry["strength"]) > (
            previous["stable"],
            previous["strength"],
        ):
            best[key] = entry
    return best


def _shared_currencies(left, right, legs_map):
    a = legs_map.get(left) or {}
    b = legs_map.get(right) or {}
    shared = {a.get("base"), a.get("quote")} & {b.get("base"), b.get("quote")}
    return sorted(item for item in shared if item)


def build_clusters(instruments, legs_map, spillover, day, spec):
    instruments = sorted(instruments)
    spillover_record, spillover_why = _usable(spillover, day, spec, "spillover")
    links = _spillover_links(spillover_record, instruments, spec)
    parent = {symbol: symbol for symbol in instruments}

    def find(item):
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left, right):
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    pairs = {}
    for index, left in enumerate(instruments):
        for right in instruments[index + 1 :]:
            key = (left, right)
            link = links.get(key)
            shared = _shared_currencies(left, right, legs_map)
            linked, basis, evidence = False, None, {}
            if link and link["stable"] and link["strength"] >= spec.correlation_threshold:
                linked = True
                basis = link["basis"]
                evidence = dict(link)
                if shared:
                    evidence["shared_currencies"] = shared
            elif shared:
                linked = True
                basis = "shared_currency_leg"
                evidence = {"shared_currencies": shared}
                if link:
                    evidence["spillover"] = link
            elif link:
                evidence = {"spillover": link, "rejected": "unstable_or_below_threshold"}
            if linked:
                union(left, right)
            pairs[f"{left}|{right}"] = {"linked": linked, "basis": basis, "evidence": evidence}
    groups = {}
    for symbol in instruments:
        groups.setdefault(find(symbol), []).append(symbol)
    ordered = sorted((sorted(members) for members in groups.values()), key=lambda m: m[0])
    cluster_of, clusters = {}, []
    for index, members in enumerate(ordered, start=1):
        cluster_id = f"cluster_{index}"
        for member in members:
            cluster_of[member] = cluster_id
        bases = []
        for i, left in enumerate(members):
            for right in members[i + 1 :]:
                pair = pairs.get(f"{left}|{right}") or {}
                if pair.get("linked") and pair.get("basis"):
                    bases.append(pair["basis"])
        clusters.append(
            {
                "cluster_id": cluster_id,
                "members": members,
                "linked": len(members) > 1,
                "basis": bases,
            }
        )
    return {
        "method": "union_find_stable_spillover_else_shared_currency_leg",
        "threshold": spec.correlation_threshold,
        "source_available": spillover_record is not None,
        "source_as_of": str(spillover_record.get("as_of"))[:10]
        if spillover_record and spillover_record.get("as_of")
        else None,
        "source_reason": spillover_why,
        "pairs": pairs,
        "clusters": clusters,
        "cluster_of": cluster_of,
    }


# ---------------------------------------------------------------------- exposures


def _bucket():
    return {"gross": 0.0, "net": 0.0, "long": 0.0, "short": 0.0, "count": 0}


def _add(bucket, signed, notional):
    bucket["gross"] += notional
    bucket["net"] += signed
    bucket["count"] += 1
    if signed >= 0:
        bucket["long"] += signed
    else:
        bucket["short"] += -signed


def _finish(bucket):
    return {
        "gross": _round(bucket["gross"]),
        "net": _round(bucket["net"]),
        "long": _round(bucket["long"]),
        "short": _round(bucket["short"]),
        "count": bucket["count"],
    }


def account_exposures(targets, legs_map, clusters, caps, unit, spec):
    """Per-instrument, per-currency (look-through legs), per-cluster, per-horizon."""
    instruments = sorted(legs_map)
    by_instrument = {symbol: _bucket() for symbol in instruments}
    by_horizon = {name: _bucket() for name in spec.horizons}
    currencies = []
    for symbol in instruments:
        legs = legs_map[symbol]
        for key in ("base", "quote"):
            ccy = legs.get(key)
            if ccy and ccy not in currencies:
                currencies.append(ccy)
    by_currency = {ccy: _bucket() for ccy in currencies}
    currency_instruments = {ccy: set() for ccy in currencies}
    cluster_members = {}
    for item in clusters or []:
        cluster_members[item["cluster_id"]] = item
    by_cluster = {cid: _bucket() for cid in cluster_members}
    total = _bucket()

    for target in targets:
        symbol = target["instrument"]
        notional = target["notional"]
        signed = target["sign"] * notional
        if symbol not in by_instrument:
            by_instrument[symbol] = _bucket()
        _add(by_instrument[symbol], signed, notional)
        if target["horizon"] in by_horizon:
            _add(by_horizon[target["horizon"]], signed, notional)
        legs = legs_map.get(symbol) or {}
        for key, leg_sign in (("base", 1), ("quote", -1)):
            ccy = legs.get(key)
            if not ccy:
                continue
            if ccy not in by_currency:
                by_currency[ccy] = _bucket()
                currency_instruments.setdefault(ccy, set())
            _add(by_currency[ccy], leg_sign * signed, notional)
            currency_instruments[ccy].add(symbol)
        cluster_id = None
        for cid, info in cluster_members.items():
            if symbol in info["members"]:
                cluster_id = cid
                break
        if cluster_id:
            _add(by_cluster[cluster_id], signed, notional)
        _add(total, signed, notional)

    def cap_use(gross, cap):
        if cap is None or cap == 0:
            return None
        return _round(gross / cap, 4)

    exposure = {
        "unit": unit,
        "gross": _round(total["gross"]),
        "net": _round(total["net"]),
        "long": _round(total["long"]),
        "short": _round(total["short"]),
        "count": total["count"],
        "caps": {
            "gross": caps.get("gross"),
            "net": caps.get("net"),
            "instrument": caps.get("instrument"),
            "currency": caps.get("currency"),
            "cluster": caps.get("cluster"),
        },
        "by_instrument": {},
        "by_currency": {},
        "by_cluster": {},
        "by_horizon": {},
    }
    for symbol in sorted(by_instrument):
        item = _finish(by_instrument[symbol])
        item["cap"] = caps.get("instrument")
        item["cap_utilization"] = cap_use(item["gross"], caps.get("instrument"))
        exposure["by_instrument"][symbol] = item
    for ccy in sorted(by_currency):
        item = _finish(by_currency[ccy])
        item["kind"] = _currency_kind(ccy, spec)
        item["instruments"] = sorted(currency_instruments.get(ccy, set()))
        item["cap"] = caps.get("currency")
        item["cap_utilization"] = cap_use(item["gross"], caps.get("currency"))
        exposure["by_currency"][ccy] = item
    for cid in sorted(by_cluster):
        item = _finish(by_cluster[cid])
        info = cluster_members[cid]
        item["members"] = list(info["members"])
        item["basis"] = list(info["basis"])
        item["cap"] = caps.get("cluster")
        item["cap_utilization"] = cap_use(item["gross"], caps.get("cluster"))
        exposure["by_cluster"][cid] = item
    for name in spec.horizons:
        exposure["by_horizon"][name] = _finish(by_horizon[name])
    return exposure


# ----------------------------------------------------------------------- context


def _strength_context(strength, day, spec):
    record, why = _usable(strength, day, spec, "currency_strength")
    if record is None:
        return {"available": False, "as_of": None, "tilt_applied": False, "reason": why}
    coverage = record.get("coverage") or {}
    usefulness = (record.get("limits") or {}).get("portfolio_usefulness") or {}
    return {
        "available": True,
        "as_of": str(record.get("as_of"))[:10] if record.get("as_of") else None,
        "cross_section": bool(coverage.get("cross_section")),
        "ranking_informative": bool(coverage.get("ranking_informative")),
        "pairs_available": list(coverage.get("pairs_available") or []),
        "currencies_present": list(coverage.get("currencies_present") or []),
        "portfolio_usefulness": {
            "available": bool(usefulness.get("available")),
            "reason": usefulness.get("reason"),
        },
        "tilt_applied": False,
        "reason": (
            "currency strength is relative and context only: cross_section false and "
            "portfolio_usefulness unavailable with fewer than 3 independent currencies"
            if not usefulness.get("available") or not coverage.get("cross_section")
            else "no strength tilt policy defined; context only"
        ),
    }


def _cross_asset_context(record, day, spec):
    usable, why = _usable(record, day, spec, "cross_asset")
    if usable is None:
        return {"available": False, "as_of": None, "reason": why}
    drivers = {}
    for item in usable.get("drivers") or []:
        if not isinstance(item, dict) or not item.get("driver"):
            continue
        drivers[item["driver"]] = {
            "correlation": item.get("correlation"),
            "label": item.get("label"),
        }
    return {
        "available": True,
        "as_of": str(usable.get("as_of"))[:10] if usable.get("as_of") else None,
        "observations": usable.get("observations"),
        "usable_drivers": list(usable.get("usable_drivers") or []),
        "drivers": drivers,
        "note": "driver correlation/beta context hai — instrument-pair correlation nahi",
    }


def _regime_context(record, day, spec):
    usable, why = _usable(record, day, spec, "regime")
    if usable is None:
        return {"available": False, "as_of": None, "reason": why}
    transitions = usable.get("transitions") or {}
    return {
        "available": True,
        "as_of": str(usable.get("as_of"))[:10] if usable.get("as_of") else None,
        "label": usable.get("regime"),
        "trend": usable.get("trend"),
        "vol_regime": usable.get("vol_regime"),
        "transition_alert": bool(transitions.get("transition_alert")),
        "last_change_bars_ago": transitions.get("last_change_bars_ago"),
    }


def _risk_appetite_context(record, day, spec):
    usable, why = _usable(record, day, spec, "risk_appetite")
    if usable is None:
        return {"available": False, "as_of": None, "reason": why}
    appetite = usable.get("appetite") or {}
    return {
        "available": True,
        "as_of": str(usable.get("as_of"))[:10] if usable.get("as_of") else None,
        "label": appetite.get("label") if isinstance(appetite, dict) else appetite,
        "agreement": appetite.get("agreement") if isinstance(appetite, dict) else None,
    }


def _library_context(library, day, spec):
    if not isinstance(library, dict):
        return {"available": False, "as_of": None, "reason": "no library index"}
    index = library.get("index") if "index" in library else library
    usable, why = _usable(index, day, spec, "strategy_library")
    if usable is None:
        return {"available": False, "as_of": None, "reason": why}
    validation = usable.get("validation") or {}
    registered = usable.get("registered") or {}
    return {
        "available": True,
        "as_of": str(usable.get("as_of"))[:10] if usable.get("as_of") else None,
        "library_state": usable.get("library_state"),
        "indexed_strategies": len(usable.get("strategies") or []),
        "registered_total": registered.get("total"),
        "validation_records": validation.get("records"),
        "by_verdict": dict(validation.get("by_verdict") or {}),
        "reason": usable.get("reason"),
    }


# ------------------------------------------------------------------------- state


def portfolio_state(
    day,
    *,
    sizing=None,
    limits=None,
    costs=None,
    library=None,
    legs=None,
    spillover=None,
    cross_asset=None,
    strength=None,
    regime=None,
    risk_appetite=None,
    spec=None,
):
    """Full portfolio target record for one as-of day. Pure and deterministic."""
    spec = spec or PortfolioSpec()
    legs_map = dict(legs or {})
    sizing = sizing or {}
    costs = costs or {}
    cross_asset = cross_asset or {}
    regime = regime or {}
    instruments = sorted(legs_map)

    excluded, candidates = [], []
    sizing_inputs, cost_inputs = {}, {}
    for instrument in instruments:
        record = sizing.get(instrument)
        cands, bad, info = candidates_from_sizing(record, instrument, day, spec)
        sizing_inputs[instrument] = info
        candidates.extend(cands)
        excluded.extend(bad)
        cost_record, cost_why = _usable(costs.get(instrument), day, spec, "cost_model")
        cost_inputs[instrument] = {
            "available": cost_record is not None,
            "as_of": str(cost_record.get("as_of"))[:10]
            if cost_record and cost_record.get("as_of")
            else None,
            "reason": cost_why,
        }

    limits_record, limits_why = _usable(limits, day, spec, "risk_limits")
    clusters = build_clusters(instruments, legs_map, spillover, day, spec)

    units = sorted({candidate["notional_unit"] for candidate in candidates if candidate.get("notional_unit")})
    unit = units[0] if units else "quote_currency"
    if len(units) > 1:
        uniform, rejected = [], []
        for candidate in candidates:
            if candidate["notional_unit"] == unit:
                uniform.append(candidate)
            else:
                rejected.append(
                    _excluded(
                        candidate,
                        "normalise",
                        "unit_mismatch",
                        f"mixed exposure units {units}; using {unit}",
                    )
                )
        candidates, excluded = uniform, excluded + rejected

    # 1) strategy library gate
    after_library = []
    for candidate in candidates:
        ok, reason, detail = gate_library(candidate, library, day, spec)
        if ok:
            after_library.append(candidate)
        else:
            excluded.append(_excluded(candidate, "library", reason, detail))

    # 2) cost gate (net edge)
    after_cost = []
    for candidate in after_library:
        row, reason, detail = gate_cost(candidate, costs.get(candidate["instrument"]), day, spec)
        if row is None:
            excluded.append(_excluded(candidate, "cost", reason, detail))
        else:
            updated = dict(candidate)
            updated["cost"] = row
            after_cost.append(updated)

    # 3) 09 risk-limit verdict (binding)
    after_limits = []
    limits_unavailable = False
    verdicts_matched = 0
    for candidate in after_cost:
        if limits_record is None:
            limits_unavailable = True
            excluded.append(_excluded(candidate, "risk_limits", "limits_unavailable", limits_why))
            continue
        updated, reason, detail = apply_limit_verdict(candidate, limits_record, day, spec)
        if updated is None:
            excluded.append(_excluded(candidate, "risk_limits", reason, detail))
        else:
            verdicts_matched += 1
            after_limits.append(updated)

    # 4) portfolio-level caps (from the 09 policy when present)
    policy = (limits_record or {}).get("policy") if isinstance(limits_record, dict) else {}
    policy = policy if isinstance(policy, dict) else {}
    caps = policy_caps(policy, unit)
    kept, cap_excluded, trims = apply_portfolio_caps(
        after_limits, legs_map, clusters["cluster_of"], caps
    )
    excluded.extend(cap_excluded)

    targets = []
    for candidate in kept:
        cost = candidate.get("cost") or {}
        original = candidate.get("notional_original", candidate["notional"])
        targets.append(
            {
                "target_id": candidate["candidate_id"],
                "instrument": candidate["instrument"],
                "horizon": candidate["horizon"],
                "direction": candidate["direction"],
                "sign": candidate["sign"],
                "notional": _round(candidate["notional"]),
                "notional_signed": _round(candidate["sign"] * candidate["notional"]),
                "notional_original": _round(original),
                "trimmed": bool(
                    candidate.get("adjustments")
                    and candidate["notional"] < original - 1e-9
                ),
                "adjustments": list(candidate.get("adjustments") or []),
                "risk_pct": candidate.get("risk_pct"),
                "lots": candidate.get("lots"),
                "stop_bps": candidate.get("stop_bps"),
                "strategy_id": candidate.get("strategy_id"),
                "sizing_as_of": candidate.get("sizing_as_of"),
                "sizing_basis": candidate.get("sizing_basis"),
                "cost": cost,
            }
        )

    exposures = account_exposures(targets, legs_map, clusters["clusters"], caps, unit, spec)

    horizons = {}
    for name in spec.horizons:
        rows = [target for target in targets if target["horizon"] == name]
        horizons[name] = {
            "count": len(rows),
            "gross": _round(sum(target["notional"] for target in rows)),
            "net": _round(sum(target["notional_signed"] for target in rows)),
            "target_ids": [target["target_id"] for target in rows],
            "status": "targets" if rows else "flat",
        }

    library_context = _library_context(library, day, spec)
    if not instruments:
        available, empty, status = False, True, "unavailable"
        reason = "no instrument leg definitions — exposure accounting cannot run"
    elif not candidates:
        available, empty, status = True, True, "no_candidates"
        missing = [inst for inst, info in sizing_inputs.items() if info["status"] == "unavailable"]
        flat = [inst for inst, info in sizing_inputs.items() if info["status"] == "no_position"]
        parts = []
        if missing:
            parts.append("sizing unavailable for " + ", ".join(missing))
        if flat:
            parts.append("no position for " + ", ".join(flat))
        if library_context.get("available") and library_context.get("library_state") == "empty":
            counts = library_context.get("by_verdict") or {}
            registered = library_context.get("registered_total")
            parts.append(
                f"strategy library empty ({counts.get('validated', 0)} validated of "
                f"{registered if registered is not None else '?'} hypotheses)"
            )
        parts.append("no position without a validated strategy")
        reason = "no sized candidates: " + "; ".join(parts)
    elif limits_unavailable:
        available, empty, status = True, True, "limits_unavailable"
        reason = "sized candidates present but 09 risk-limit verdict is unavailable — targets withheld"
    elif not targets:
        available, empty, status = True, True, "no_targets"
        reasons = sorted({entry["reason"] for entry in excluded})
        reason = "all candidates excluded: " + ", ".join(reasons)
    else:
        available, empty, status = True, False, "constructed"
        reason = (
            f"{len(targets)} target(s) constructed net of cost within library, cost and limit gates"
        )

    data_candidates = []
    for info in sizing_inputs.values():
        if info.get("as_of"):
            data_candidates.append(info["as_of"])
    for info in cost_inputs.values():
        if info.get("as_of"):
            data_candidates.append(info["as_of"])
    for record in (
        limits_record,
        spillover if clusters.get("source_available") else None,
        strength,
        risk_appetite,
    ):
        if isinstance(record, dict) and record.get("as_of"):
            data_candidates.append(str(record.get("as_of"))[:10])
    for record in list(cross_asset.values()) + list(regime.values()):
        if isinstance(record, dict) and record.get("as_of"):
            usable, _ = _usable(record, day, spec, "context")
            if usable is not None:
                data_candidates.append(str(record.get("as_of"))[:10])
    if library_context.get("available") and library_context.get("as_of"):
        data_candidates.append(library_context["as_of"])
    data_through = max(data_candidates) if data_candidates else str(day)

    spec_dict = spec.to_dict()
    spec_dict["policy_caps"] = dict(caps)
    spec_dict["exposure_unit"] = unit
    spec_dict["cluster_rule_applied"] = clusters["method"]

    return {
        "as_of": str(day),
        "available": available,
        "empty": empty,
        "status": status,
        "reason": reason,
        "data_through": data_through,
        "exposure_unit": unit,
        "inputs": {
            "instruments": instruments,
            "instrument_legs": {
                symbol: {"base": legs_map[symbol].get("base"), "quote": legs_map[symbol].get("quote")}
                for symbol in instruments
            },
            "sizing": sizing_inputs,
            "cost_model": cost_inputs,
            "risk_limits": {
                "available": limits_record is not None,
                "as_of": str(limits_record.get("as_of"))[:10]
                if limits_record and limits_record.get("as_of")
                else None,
                "verdicts": len(_verdict_rows(limits_record)) if limits_record else 0,
                "reason": limits_why,
            },
            "strategy_library": library_context,
        },
        "targets": targets,
        "excluded": excluded,
        "exposures": exposures,
        "horizons": horizons,
        "clusters": {
            "method": clusters["method"],
            "threshold": clusters["threshold"],
            "source_available": clusters["source_available"],
            "source_as_of": clusters["source_as_of"],
            "source_reason": clusters["source_reason"],
            "pairs": clusters["pairs"],
            "clusters": clusters["clusters"],
        },
        "cost": {
            "per_target": [
                {
                    "target_id": target["target_id"],
                    "round_trip_bps": (target.get("cost") or {}).get("round_trip_bps"),
                    "min_edge_bps": (target.get("cost") or {}).get("min_edge_bps"),
                    "gross_edge_bps": (target.get("cost") or {}).get("gross_edge_bps"),
                    "net_edge_bps": (target.get("cost") or {}).get("net_edge_bps"),
                    "basis": (target.get("cost") or {}).get("net_edge_basis"),
                }
                for target in targets
            ],
            "turnover": {
                "available": False,
                "reason": "no current holdings / fills record — turnover vs current portfolio cannot be computed",
            },
        },
        "context": {
            "currency_strength": _strength_context(strength, day, spec),
            "cross_asset": {
                instrument: _cross_asset_context(cross_asset.get(instrument), day, spec)
                for instrument in instruments
            },
            "regime": {
                instrument: _regime_context(regime.get(instrument), day, spec)
                for instrument in instruments
            },
            "risk_appetite": _risk_appetite_context(risk_appetite, day, spec),
            "strategy_library": library_context,
        },
        "limits_applied": {
            "source_available": limits_record is not None,
            "as_of": str(limits_record.get("as_of"))[:10]
            if limits_record and limits_record.get("as_of")
            else None,
            "binding": True,
            "reason": limits_why,
            "policy_caps": dict(caps),
            "policy_cap_unit": unit,
            "verdicts_matched": verdicts_matched,
            "trims": trims,
        },
        "spec": spec_dict,
        "limits": dict(LIMITS),
    }
