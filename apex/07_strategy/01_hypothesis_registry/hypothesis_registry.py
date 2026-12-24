"""Pre-registered strategy hypothesis registry aur mechanism-first discovery.

Contract: apex/07_strategy/01_hypothesis_registry/CONTEXT.md

Yeh component pehle claim likhta hai, phir test ka intezaar karta hai:

    hypothesis -> claim (falsifiable) -> mechanism (economic wajah) -> status

Har record ek key par unique hai — `(instrument, horizon, mechanism, direction)`.
Wahi key dobara aaye to naya id nahi banta; duplicate `duplicate_of` ke saath
index mein reh jata hai. Claim, mechanism, horizon, direction aur falsification
condition **immutable** hain: `claim_digest` unka hash hai aur har read/status
change par dobara check hota hai. Claim badalni ho to naya hypothesis banta hai —
yahi HARKing ke khilaf rok hai.

Status lifecycle:

    proposed -> testing -> validated / rejected -> retired
    proposed / testing -> rejected
    blocked  -> proposed (data aa jaye) | retired
    rejected -> retired        (rejected delete nahi hota — tests_family ka hissa)

Discovery sirf Layer 02–06 ke maujood records se hoti hai (as_of tak), aur har
candidate ke saath economic mechanism lazmi hai. Jahan zaroori data nahi, wahan
candidate `blocked` hota hai aur missing input list record mein aati hai.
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

from records import HYPOTHESIS_INDEX, HYPOTHESIS_RECORD, publish_one  # noqa: E402

HORIZON_DAYS = {"1w": 5, "1m": 21, "3m": 63}
DIRECTIONS = ("up", "down", "two_sided")
STATUSES = ("proposed", "testing", "validated", "rejected", "retired", "blocked")

TRANSITIONS = {
    "proposed": ("testing", "rejected", "blocked", "retired"),
    "testing": ("validated", "rejected", "retired"),
    "validated": ("retired",),
    "rejected": ("retired",),
    "blocked": ("proposed", "retired"),
    "retired": (),
}

PAIRS = {"EURUSD": "mt5_eurusd_d1_long", "XAUUSD": "mt5_xauusd_d1"}
HORIZONS = ("1w", "1m", "3m")
MECHANISM_FOLDER = "06_forecasting/07_mechanism/mechanism"
TREND_FOLDER = "06_forecasting/04_trend_momentum/trend"
CARRY_FOLDER = "06_forecasting/05_carry_premium/carry"
TIMEFRAME_FOLDER = "06_forecasting/01_multi_timeframe/state"
SEASONAL_FOLDER = "05_positioning/06_seasonality/seasonal"
FORWARD_FOLDER = "04_rates/03_fx_forward/forward"
VOL_FOLDER = "04_rates/06_volatility/vol"
STRENGTH_FOLDER = "06_forecasting/06_currency_strength/strength"
REGISTRY_FOLDER = "07_strategy/01_hypothesis_registry/registry"

TREND_MECHANISMS = {
    "trend_continuation": {
        "rationale": (
            "Time-series trend continuation: a close beyond the prior 55-day channel signals "
            "persistent positioning flow in the breakout direction (Moskowitz, Ooi & Pedersen 2012; "
            "Hurst, Ooi & Pedersen 2017)."
        ),
        "claim": (
            "{pair}: a close beyond the prior 55-day high (long) or low (short) continues in the "
            "breakout direction over the next {days} trading bars; net-of-spread hit rate exceeds "
            "the baseline up-rate."
        ),
        "prediction": (
            "After a high breakout the signed return over the next {days} trading bars is positive "
            "more often than baseline; after a low breakout it is negative more often than baseline."
        ),
        "falsification": (
            "Walk-forward net-of-cost edge <= 0 over at least 30 breakout events "
            "(hit_rate_net <= baseline_up_rate)."
        ),
    },
    "momentum_persistence": {
        "rationale": (
            "Time-series momentum persists over 1-12 months: the skip-week 63-day ROC z-score "
            "carries directional information about the next month (Moskowitz, Ooi & Pedersen 2012)."
        ),
        "claim": (
            "{pair}: a skip-week 63-day ROC with |z| >= 0.5 persists over the next {days} trading "
            "bars in its sign direction; net-of-spread hit rate exceeds the baseline up-rate."
        ),
        "prediction": (
            "When the momentum z-score is positive the signed return over the next {days} bars is "
            "positive more often than baseline; negative z flips the side."
        ),
        "falsification": (
            "Walk-forward net-of-cost edge <= 0 over at least 30 momentum events "
            "(hit_rate_net <= baseline_up_rate)."
        ),
    },
    "reversal": {
        "rationale": (
            "Short-horizon reversal: a stretch of >= 2.5 ATR from SMA21 reflects temporary liquidity "
            "pressure that mean-reverts (short-term reversal evidence in currencies and metals)."
        ),
        "claim": (
            "{pair}: a close stretched >= 2.5 ATR above (below) SMA21 reverts over the next {days} "
            "trading bars; net-of-spread hit rate exceeds the baseline up-rate."
        ),
        "prediction": (
            "After a stretched-up close the next {days}-bar return is negative more often than "
            "baseline; stretched-down flips the side."
        ),
        "falsification": (
            "Walk-forward net-of-cost edge <= 0 over at least 30 stretch events "
            "(hit_rate_net <= baseline_up_rate)."
        ),
    },
}

CARRY_RATIONALE = (
    "Carry premium: the positive rate-differential side earns accrued interest; UIP empirically "
    "fails so carry is paid on average, with crash risk in risk-off states."
)
UIP_RATIONALE = (
    "Uncovered interest parity: the higher-yielding currency depreciates so the forward premium "
    "equals realised spot depreciation."
)
IMPLIED_VOL_RATIONALE = (
    "Options-implied distribution (ATM vol, risk reversals, butterflies) carries positioning and "
    "variance-risk-premium information beyond trailing realised volatility."
)
CROSS_SECTION_RATIONALE = (
    "Cross-sectional momentum: currencies with stronger recent relative strength outperform weaker "
    "ones over the next month (relative-strength / currency carry channels)."
)
SEASONAL_RATIONALE = (
    "Calendar seasonality: recurring month-end, quarter-end or fix-window flows produce a "
    "repeatable directional drift that survives cost."
)


@dataclass(frozen=True)
class HypothesisSpec:
    horizons: tuple = HORIZONS
    mechanism_horizon: str = "1m"
    uip_horizon: str = "3m"
    min_claim_chars: int = 20
    min_rationale_chars: int = 20
    min_pairs_for_cross_section: int = 8

    def to_dict(self):
        return {
            "horizons": list(self.horizons),
            "horizon_days": dict(HORIZON_DAYS),
            "mechanism_horizon": self.mechanism_horizon,
            "uip_horizon": self.uip_horizon,
            "min_claim_chars": self.min_claim_chars,
            "min_rationale_chars": self.min_rationale_chars,
            "min_pairs_for_cross_section": self.min_pairs_for_cross_section,
            "statuses": list(STATUSES),
            "transitions": {key: list(value) for key, value in TRANSITIONS.items()},
        }


def canonical_key(instrument, horizon, mechanism_key, direction):
    """Duplicate-check key: wahi instrument + horizon + mechanism + direction = ek hi bet."""
    return (instrument, horizon, mechanism_key, direction)


def hypothesis_id(instrument, horizon, mechanism_key, direction):
    raw = f"{instrument}_{horizon}_{mechanism_key}_{direction}".lower()
    cleaned = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in raw)
    return cleaned


def claim_digest(record):
    """Immutable claim ka hash — claim, mechanism, horizon, direction, prediction, falsification."""
    mechanism = record.get("mechanism") or {}
    falsification = record.get("falsification") or {}
    payload = {
        "instrument": record.get("instrument"),
        "horizon": record.get("horizon"),
        "direction": record.get("direction"),
        "mechanism": mechanism.get("key"),
        "claim": record.get("claim"),
        "prediction": record.get("prediction"),
        "falsification": falsification.get("condition"),
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def verify_claim_immutable(record):
    expected = claim_digest(record)
    if record.get("claim_digest") != expected:
        raise ValueError(
            f"hypothesis {record.get('id')!r}: claim/mechanism changed after registration "
            "(register a new hypothesis instead)"
        )
    return record


def data_ready_from(data_required):
    missing = [item["name"] for item in data_required if not item.get("available")]
    return not missing, missing


def make_hypothesis(
    *,
    instrument,
    horizon,
    direction,
    family,
    mechanism_key,
    rationale,
    mechanism_source,
    claim,
    prediction,
    falsification_condition,
    falsification_status,
    inputs,
    data_required,
    created_from,
    created_as_of,
    spec=None,
    initial_status=None,
    status_reason=None,
):
    spec = spec or HypothesisSpec()
    if horizon not in HORIZON_DAYS:
        raise ValueError(f"unknown horizon {horizon!r}")
    if direction not in DIRECTIONS:
        raise ValueError(f"unknown direction {direction!r}")
    if not mechanism_key or not (rationale or "").strip():
        raise ValueError("hypothesis without a mechanism is refused (mechanism-first)")
    if len(rationale.strip()) < spec.min_rationale_chars:
        raise ValueError(f"mechanism rationale too thin ({len(rationale.strip())} chars)")
    if not (claim or "").strip() or len(claim.strip()) < spec.min_claim_chars:
        raise ValueError("hypothesis claim is blank or not falsifiable")
    if not (prediction or "").strip():
        raise ValueError("hypothesis without a testable prediction")
    if not (falsification_condition or "").strip():
        raise ValueError("hypothesis without a falsification condition")

    ready, missing = data_ready_from(data_required)
    status = initial_status if initial_status in STATUSES else None
    if status is None or not ready:
        status = "proposed" if ready else "blocked"
    if status_reason is None:
        status_reason = "data ready for validation" if ready else "missing: " + ", ".join(missing)

    record = {
        "id": hypothesis_id(instrument, horizon, mechanism_key, direction),
        "version": 1,
        "instrument": instrument,
        "horizon": horizon,
        "horizon_days": HORIZON_DAYS[horizon],
        "direction": direction,
        "family": family,
        "mechanism": {
            "key": mechanism_key,
            "rationale": rationale.strip(),
            "source": mechanism_source,
        },
        "claim": claim.strip(),
        "prediction": prediction.strip(),
        "falsification": {
            "condition": falsification_condition.strip(),
            "status": falsification_status,
        },
        "inputs": list(inputs),
        "data_required": list(data_required),
        "data_ready": ready,
        "created_from": list(created_from),
        "created_as_of": created_as_of,
        "status": status,
        "status_reason": status_reason,
        "status_history": [
            {"as_of": created_as_of, "status": status, "reason": status_reason, "version": 1}
        ],
        "duplicate_of": None,
        "limits": {
            "not_a_validation": "registration is not evidence; validation belongs to 07.02 research_protocol",
            "claim_immutable": "claim/mechanism/horizon/direction/falsification cannot change; a new claim needs a new id",
            "harking": "status may change after testing; the pre-registered claim may not",
        },
    }
    record["claim_digest"] = claim_digest(record)
    return record


def apply_status(record, new_status, reason, as_of, evidence_ref=None):
    verify_claim_immutable(record)
    if new_status not in STATUSES:
        raise ValueError(f"unknown status {new_status!r}")
    current = record.get("status")
    if new_status not in TRANSITIONS.get(current, ()):
        raise ValueError(f"illegal status transition {current!r} -> {new_status!r}")
    if not (reason or "").strip():
        raise ValueError("status change needs a reason")
    updated = json.loads(json.dumps(record))
    updated["version"] = int(record.get("version", 1)) + 1
    updated["status"] = new_status
    updated["status_reason"] = reason.strip()
    entry = {
        "as_of": as_of,
        "status": new_status,
        "reason": reason.strip(),
        "version": updated["version"],
    }
    if evidence_ref is not None:
        entry["evidence_ref"] = evidence_ref
    updated["status_history"].append(entry)
    if new_status == "proposed" and any(
        not item.get("available") for item in updated.get("data_required", [])
    ):
        raise ValueError("cannot mark proposed while required data is missing")
    return updated


def latest_record(root, rel_folder, as_of, instrument=None):
    """as_of se pehle/usi din ka aakhri record; uske baad ka record kabhi nahi padha jata."""
    root = Path(root)
    folder = root / rel_folder
    if instrument:
        folder = folder / instrument
    if not folder.exists():
        return None, None
    candidates = sorted(
        path
        for path in folder.glob("*.json")
        if path.stem <= as_of and path.stem[:4].isdigit()
    )
    if not candidates:
        return None, None
    path = candidates[-1]
    return json.loads(path.read_text(encoding="utf-8")), path.relative_to(root).as_posix()


def _source_entry(source, record_path, record, candidates, note):
    return {
        "source": source,
        "record": record_path,
        "as_of": record.get("as_of") if record else None,
        "available": record is not None,
        "candidates": candidates,
        "note": note,
    }


def discover(root, as_of, spec=None):
    """Layer 02-06 records se candidates nikalna — sirf mechanism-first, sirf as_of tak."""
    spec = spec or HypothesisSpec()
    root = Path(root)
    candidates = []
    sources = []
    context = {"timeframe": {}, "bars": {}}

    for pair, fixture in PAIRS.items():
        bars_path = root / "tests" / "fixtures" / f"{fixture}.json"
        bars_count = 0
        latest_bar = None
        if bars_path.exists():
            payload = json.loads(bars_path.read_text(encoding="utf-8"))
            bars = payload.get("bars", [])
            bars_count = len(bars)
            if bars:
                latest_bar = str(bars[-1].get("time", ""))[:10]
        context["bars"][pair] = {
            "path": bars_path.relative_to(root).as_posix() if bars_path.exists() else None,
            "available": bars_path.exists(),
            "bars": bars_count,
            "latest_bar": latest_bar,
            "bars_before_as_of": bool(latest_bar and latest_bar <= as_of),
        }

    # 1. Mechanism checklist (06.07) — har applicable channel ek hypothesis
    for pair in PAIRS:
        record, rel = latest_record(root, MECHANISM_FOLDER, as_of, pair)
        if not record or not record.get("available"):
            sources.append(
                _source_entry("06_forecasting/07_mechanism:" + pair, rel, record if record else None, 0,
                              "record unavailable as of " + as_of)
            )
            continue
        count = 0
        for name in sorted(record.get("channels", {})):
            channel = record["channels"][name]
            if not channel.get("applicable"):
                continue
            sign = channel.get("expected_sign", 0)
            direction = "up" if sign > 0 else "down" if sign < 0 else "two_sided"
            falsification = channel.get("falsification") or {}
            claim = falsification.get("claim")
            condition = falsification.get("falsified_if")
            if not claim or not condition:
                continue
            horizon = spec.mechanism_horizon
            days = HORIZON_DAYS[horizon]
            pred_word = "negative" if sign < 0 else "positive"
            prediction = (
                f"When {channel.get('proxy')} rises over the month, {pair} return over the next "
                f"{days} trading bars is {pred_word}."
            )
            fals_status = falsification.get("status", "pending")
            initial = "rejected" if fals_status == "falsified_in_capture" else None
            reason = None
            if initial == "rejected":
                reason = f"falsified_in_capture in {rel}: {channel.get('evidence_reason')}"
            candidate = make_hypothesis(
                instrument=pair,
                horizon=horizon,
                direction=direction,
                family="mechanism",
                mechanism_key=name,
                rationale=channel.get("theory", ""),
                mechanism_source="06_forecasting/07_mechanism",
                claim=claim,
                prediction=prediction,
                falsification_condition=condition,
                falsification_status=fals_status,
                inputs=[rel],
                data_required=[
                    {
                        "name": f"channel_proxy:{name}",
                        "available": channel.get("evidence_level") != "theoretical",
                        "detail": channel.get("proxy"),
                    }
                ],
                created_from=[
                    {
                        "record": rel,
                        "as_of": record.get("as_of"),
                        "field": f"channels.{name}",
                        "evidence_level": channel.get("evidence_level"),
                        "falsification_status": fals_status,
                    }
                ],
                created_as_of=as_of,
                spec=spec,
                initial_status=initial,
                status_reason=reason,
            )
            candidates.append(candidate)
            count += 1
        sources.append(
            _source_entry("06_forecasting/07_mechanism:" + pair, rel, record, count,
                          "applicable channels registered")
        )

    # 2. Trend / momentum / reversal hypotheses (06.04) × horizons
    for pair in PAIRS:
        record, rel = latest_record(root, TREND_FOLDER, as_of, pair)
        if not record or not record.get("available"):
            sources.append(
                _source_entry("06_forecasting/04_trend_momentum:" + pair, rel,
                              record if record else None, 0, "record unavailable as of " + as_of)
            )
            continue
        count = 0
        for name in sorted(record.get("hypotheses", {})):
            template = TREND_MECHANISMS.get(name)
            if not template:
                continue
            hypothesis = record["hypotheses"][name]
            for horizon in spec.horizons:
                if horizon not in hypothesis.get("horizons", {}):
                    continue
                days = HORIZON_DAYS[horizon]
                candidate = make_hypothesis(
                    instrument=pair,
                    horizon=horizon,
                    direction="two_sided",
                    family="trend_momentum",
                    mechanism_key=name,
                    rationale=template["rationale"],
                    mechanism_source="06_forecasting/04_trend_momentum",
                    claim=template["claim"].format(pair=pair, days=days),
                    prediction=template["prediction"].format(days=days),
                    falsification_condition=template["falsification"],
                    falsification_status="pending",
                    inputs=[rel, context["bars"][pair]["path"] or ""],
                    data_required=[
                        {"name": "daily_bars", "available": context["bars"][pair]["available"],
                         "detail": context["bars"][pair]["path"]},
                        {"name": "round_trip_spread", "available": context["bars"][pair]["available"],
                         "detail": "spread points per bar"},
                    ],
                    created_from=[
                        {
                            "record": rel,
                            "as_of": record.get("as_of"),
                            "field": f"hypotheses.{name}.horizons.{horizon}",
                            "state": hypothesis.get("state"),
                            "direction": hypothesis.get("direction"),
                        }
                    ],
                    created_as_of=as_of,
                    spec=spec,
                )
                candidates.append(candidate)
                count += 1
        sources.append(
            _source_entry("06_forecasting/04_trend_momentum:" + pair, rel, record, count,
                          "rule hypotheses registered across horizons")
        )

    # 3. Carry premium (06.05) — rate-benchmark na ho to blocked
    for pair in PAIRS:
        record, rel = latest_record(root, CARRY_FOLDER, as_of, pair)
        if not record or not record.get("available"):
            sources.append(
                _source_entry("06_forecasting/05_carry_premium:" + pair, rel,
                              record if record else None, 0, "record unavailable as of " + as_of)
            )
            continue
        carry = record.get("carry") or {}
        side = carry.get("side")
        direction = {"long": "up", "short": "down"}.get(side, "two_sided")
        rate_available = bool(carry.get("rate_available"))
        verdict = record.get("verdict") or {}
        horizon = spec.mechanism_horizon
        days = HORIZON_DAYS[horizon]
        candidate = make_hypothesis(
            instrument=pair,
            horizon=horizon,
            direction=direction,
            family="carry",
            mechanism_key="carry_premium",
            rationale=CARRY_RATIONALE,
            mechanism_source="06_forecasting/05_carry_premium",
            claim=(
                f"{pair}: the {side or 'positive-carry'} side earns positive net carry over the next "
                f"{days} trading bars without requiring spot appreciation."
            ),
            prediction=(
                f"Holding the {side or 'positive-carry'} side over the next {days} bars returns "
                "positive net carry after round-trip spread and broker swap."
            ),
            falsification_condition=(
                f"Realised net return of the carry side over {days} bars <= 0 after round-trip "
                "spread and broker swap."
            ),
            falsification_status="pending",
            inputs=[rel],
            data_required=[
                {"name": "carry_side", "available": side in ("long", "short"),
                 "detail": f"side={side}"},
                {"name": "rate_benchmark", "available": rate_available,
                 "detail": verdict.get("why")},
            ],
            created_from=[
                {
                    "record": rel,
                    "as_of": record.get("as_of"),
                    "field": "carry",
                    "verdict": verdict.get("label"),
                }
            ],
            created_as_of=as_of,
            spec=spec,
        )
        candidates.append(candidate)
        sources.append(
            _source_entry("06_forecasting/05_carry_premium:" + pair, rel, record, 1,
                          "carry hypothesis registered" if rate_available else "blocked: no rate benchmark")
        )

    # 4. UIP from forward record (04.03) — EURUSD only
    record, rel = latest_record(root, FORWARD_FOLDER, as_of, "EURUSD")
    if not record or not record.get("available"):
        sources.append(
            _source_entry("04_rates/03_fx_forward:EURUSD", rel, record if record else None, 0,
                          "record unavailable as of " + as_of)
        )
    else:
        forward_points = record.get("forward_points") or {}
        uip = record.get("uip") or {}
        available = bool(forward_points.get("available")) and bool(uip.get("measured"))
        rates = record.get("rates") or {}
        horizon = spec.uip_horizon
        days = HORIZON_DAYS[horizon]
        candidate = make_hypothesis(
            instrument="EURUSD",
            horizon=horizon,
            direction="up",
            family="carry",
            mechanism_key="uncovered_interest_parity",
            rationale=UIP_RATIONALE,
            mechanism_source="04_rates/03_fx_forward",
            claim=(
                f"EURUSD: the higher-yielding currency (USD {rates.get('quote')}% vs EUR "
                f"{rates.get('base')}%) depreciates so EURUSD is expected to appreciate over the "
                f"next {days} trading bars by the rate differential."
            ),
            prediction=(
                f"EURUSD spot return over the next {days} bars is positive on average and matches "
                "the forward-implied rate differential."
            ),
            falsification_condition=(
                f"Realised EURUSD return over {days} bars has the opposite sign to the rate "
                "differential, or does not match forward-implied depreciation."
            ),
            falsification_status="pending",
            inputs=[rel],
            data_required=[
                {"name": "interbank_forward_points", "available": bool(forward_points.get("available")),
                 "detail": forward_points.get("reason")},
                {"name": "realised_depreciation_panel", "available": bool(uip.get("measured")),
                 "detail": uip.get("why_not")},
            ],
            created_from=[
                {"record": rel, "as_of": record.get("as_of"), "field": "uip",
                 "measured": uip.get("measured")}
            ],
            created_as_of=as_of,
            spec=spec,
        )
        candidates.append(candidate)
        sources.append(
            _source_entry("04_rates/03_fx_forward:EURUSD", rel, record, 1,
                          "UIP registered" if available else "blocked: forward points / UIP panel missing")
        )

    # 5. Implied vol / options surface (04.06) — har pair par blocked jab tak source nahi
    for pair in PAIRS:
        record, rel = latest_record(root, VOL_FOLDER, as_of, pair)
        if not record or not record.get("available"):
            sources.append(
                _source_entry("04_rates/06_volatility:" + pair, rel, record if record else None, 0,
                              "record unavailable as of " + as_of)
            )
            continue
        implied = record.get("implied") or {}
        available = bool(implied.get("available"))
        horizon = spec.mechanism_horizon
        days = HORIZON_DAYS[horizon]
        candidate = make_hypothesis(
            instrument=pair,
            horizon=horizon,
            direction="two_sided",
            family="volatility",
            mechanism_key="implied_vol_surface",
            rationale=IMPLIED_VOL_RATIONALE,
            mechanism_source="04_rates/06_volatility",
            claim=(
                f"{pair}: options-implied vol/skew forecasts the next {days} bars' realised vol and "
                "spot direction better than trailing realised vol."
            ),
            prediction=(
                "Implied-vol and skew features carry incremental Brier/pinball skill over a "
                "trailing-realised-vol baseline for the next horizon."
            ),
            falsification_condition=(
                "Skill vs trailing realised vol <= 0 on walk-forward evaluation once an options "
                "surface is available."
            ),
            falsification_status="pending",
            inputs=[rel],
            data_required=[
                {"name": "fx_options_surface", "available": available, "detail": implied.get("reason")}
            ],
            created_from=[
                {"record": rel, "as_of": record.get("as_of"), "field": "implied",
                 "available": available}
            ],
            created_as_of=as_of,
            spec=spec,
        )
        candidates.append(candidate)
        sources.append(
            _source_entry("04_rates/06_volatility:" + pair, rel, record, 1,
                          "implied-vol registered" if available else "blocked: options surface missing")
        )

    # 6. Cross-sectional momentum (06.06) — multi-pair panel na ho to blocked
    record, rel = latest_record(root, STRENGTH_FOLDER, as_of)
    if not record or not record.get("available"):
        sources.append(
            _source_entry("06_forecasting/06_currency_strength", rel, record if record else None, 0,
                          "record unavailable as of " + as_of)
        )
    else:
        coverage = record.get("coverage") or {}
        have = len(coverage.get("pairs_available", []))
        missing = len(coverage.get("pairs_missing", []))
        available = have >= spec.min_pairs_for_cross_section
        horizon = spec.mechanism_horizon
        days = HORIZON_DAYS[horizon]
        candidate = make_hypothesis(
            instrument="EURUSD",
            horizon=horizon,
            direction="two_sided",
            family="cross_section",
            mechanism_key="cross_sectional_momentum",
            rationale=CROSS_SECTION_RATIONALE,
            mechanism_source="06_forecasting/06_currency_strength",
            claim=(
                f"EURUSD: currencies with stronger recent relative strength outperform weaker "
                f"currencies over the next {days} trading bars."
            ),
            prediction=(
                "A long-strong / short-weak currency basket earns positive net spread-adjusted "
                "return over the next horizon."
            ),
            falsification_condition=(
                "Long-strong / short-weak basket net return <= 0 on walk-forward evaluation with "
                f">= {spec.min_pairs_for_cross_section} pairs."
            ),
            falsification_status="pending",
            inputs=[rel],
            data_required=[
                {"name": "multi_pair_panel", "available": available,
                 "detail": f"{have}/{have + missing} pairs available"},
            ],
            created_from=[
                {"record": rel, "as_of": record.get("as_of"), "field": "coverage",
                 "pairs_available": have, "pairs_missing": missing}
            ],
            created_as_of=as_of,
            spec=spec,
        )
        candidates.append(candidate)
        sources.append(
            _source_entry("06_forecasting/06_currency_strength", rel, record, 1,
                          "cross-section registered" if available else
                          f"blocked: only {have}/{have + missing} pairs available")
        )

    # 7. Seasonality (05.06) — sirf edges jo 05.06 ke filters se guzre ho
    for pair in PAIRS:
        record, rel = latest_record(root, SEASONAL_FOLDER, as_of, pair)
        if not record or not record.get("available"):
            sources.append(
                _source_entry("05_positioning/06_seasonality:" + pair, rel,
                              record if record else None, 0, "record unavailable as of " + as_of)
            )
            continue
        edges = record.get("edges_found") or []
        count = 0
        for edge in edges:
            mean_bp = edge.get("mean_bp", 0.0)
            direction = "up" if mean_bp > 0 else "down" if mean_bp < 0 else "two_sided"
            horizon = "1w" if edge.get("family") == "weekday" else spec.mechanism_horizon
            days = HORIZON_DAYS[horizon]
            candidate = make_hypothesis(
                instrument=pair,
                horizon=horizon,
                direction=direction,
                family="seasonality",
                mechanism_key=f"seasonality_{edge.get('family')}_{edge.get('bucket')}",
                rationale=SEASONAL_RATIONALE,
                mechanism_source="05_positioning/06_seasonality",
                claim=(
                    f"{pair}: the {edge.get('family')} pattern {edge.get('bucket')} has a "
                    f"{direction} drift over the next {days} trading bars after cost."
                ),
                prediction=(
                    f"The {edge.get('family')}:{edge.get('bucket')} pattern repeats with the same "
                    f"sign in both halves of the sample and survives {record.get('cost_bp')}bp cost."
                ),
                falsification_condition=(
                    "Sign flips across chronological halves or mean return does not clear cost."
                ),
                falsification_status="pending",
                inputs=[rel],
                data_required=[
                    {"name": "seasonal_pattern_history", "available": True, "detail": rel}
                ],
                created_from=[
                    {"record": rel, "as_of": record.get("as_of"),
                     "field": f"edges_found[{edge.get('family')}:{edge.get('bucket')}]"}
                ],
                created_as_of=as_of,
                spec=spec,
            )
            candidates.append(candidate)
            count += 1
        sources.append(
            _source_entry("05_positioning/06_seasonality:" + pair, rel, record, count,
                          "promoted tested patterns" if count else
                          "no edges_found — no candidate registered (mining guard)")
        )

    # 8. Context only: horizon states (01) — trigger nahi
    for pair in PAIRS:
        record, rel = latest_record(root, TIMEFRAME_FOLDER, as_of, pair)
        if record and record.get("available"):
            context["timeframe"][pair] = {
                "record": rel,
                "as_of": record.get("as_of"),
                "states": {
                    name: item.get("label")
                    for name, item in (record.get("horizons") or {}).items()
                    if item.get("available")
                },
            }

    candidates.sort(key=lambda item: item["id"])
    return {"candidates": candidates, "sources": sources, "context": context, "as_of": as_of}


def load_registry(registry_dir):
    folder = Path(registry_dir)
    if not folder.exists():
        return []
    records = []
    for path in sorted(folder.glob("*.json")):
        if path.name == "index.json":
            continue
        record = json.loads(path.read_text(encoding="utf-8"))
        verify_claim_immutable(record)
        records.append(record)
    return records


def index_record(records, as_of, spec=None, source_status=None, duplicates=None, context=None):
    spec = spec or HypothesisSpec()
    counts = {status: 0 for status in STATUSES}
    families = {}
    for record in records:
        counts[record["status"]] = counts.get(record["status"], 0) + 1
        family = record.get("family", "unknown")
        cell = families.setdefault(family, {"total": 0, "by_status": {}})
        cell["total"] += 1
        cell["by_status"][record["status"]] = cell["by_status"].get(record["status"], 0) + 1
    return {
        "as_of": as_of,
        "total": len(records),
        "counts": counts,
        "hypotheses": [
            {
                "id": record["id"],
                "instrument": record["instrument"],
                "horizon": record["horizon"],
                "direction": record["direction"],
                "family": record["family"],
                "mechanism": record["mechanism"]["key"],
                "status": record["status"],
                "version": record["version"],
                "data_ready": record["data_ready"],
            }
            for record in sorted(records, key=lambda item: item["id"])
        ],
        "families": families,
        "duplicates": list(duplicates or []),
        "source_status": list(source_status or []),
        "context": context or {},
        "spec": spec.to_dict(),
        "limits": {
            "rejected_kept": "rejected hypotheses stay in the registry and count in families (multiple-testing budget)",
            "not_evidence": "index counts registrations, not validated edges",
            "as_of": "discovery only read records dated on or before as_of",
        },
    }


def build_registry(root, as_of, spec=None, registry_dir=None):
    spec = spec or HypothesisSpec()
    root = Path(root)
    folder = Path(registry_dir) if registry_dir else root / REGISTRY_FOLDER
    discovery = discover(root, as_of, spec)
    existing = load_registry(folder)
    by_key = {}
    by_id = {}
    for record in existing:
        key = canonical_key(
            record["instrument"], record["horizon"], record["mechanism"]["key"], record["direction"]
        )
        by_key[key] = record
        by_id[record["id"]] = record

    duplicates = []
    created = []
    changed = []
    for candidate in discovery["candidates"]:
        key = canonical_key(
            candidate["instrument"],
            candidate["horizon"],
            candidate["mechanism"]["key"],
            candidate["direction"],
        )
        if key in by_key:
            current = by_key[key]
            if current["claim_digest"] == candidate["claim_digest"]:
                if current["status"] == "blocked" and candidate["data_ready"]:
                    updated = apply_status(
                        current, "proposed", "required data now available on re-discovery", as_of
                    )
                    by_id[updated["id"]] = updated
                    by_key[key] = updated
                    changed.append(updated)
                continue
            duplicates.append(
                {
                    "key": list(key),
                    "duplicate_of": current["id"],
                    "candidate_claim": candidate["claim"],
                    "candidate_prediction": candidate["prediction"],
                    "source": candidate["created_from"][0].get("record")
                    if candidate.get("created_from") else None,
                    "as_of": as_of,
                }
            )
            continue
        by_key[key] = candidate
        by_id[candidate["id"]] = candidate
        created.append(candidate)

    records = sorted(by_id.values(), key=lambda item: item["id"])
    for record in created + changed:
        publish_one(record, HYPOTHESIS_RECORD, folder / f"{record['id']}.json")

    index = index_record(
        records,
        as_of,
        spec=spec,
        source_status=discovery["sources"],
        duplicates=duplicates,
        context=discovery["context"],
    )
    publish_one(index, HYPOTHESIS_INDEX, folder / "index.json")
    return {
        "records": records,
        "index": index,
        "created": [record["id"] for record in created],
        "changed": [record["id"] for record in changed],
        "duplicates": duplicates,
    }


def update_status(root, hypothesis_id_value, new_status, reason, as_of, registry_dir=None,
                  evidence_ref=None, spec=None):
    root = Path(root)
    folder = Path(registry_dir) if registry_dir else root / REGISTRY_FOLDER
    path = folder / f"{hypothesis_id_value}.json"
    if not path.exists():
        raise FileNotFoundError(f"hypothesis {hypothesis_id_value!r} not found in registry")
    record = json.loads(path.read_text(encoding="utf-8"))
    updated = apply_status(record, new_status, reason, as_of, evidence_ref)
    publish_one(updated, HYPOTHESIS_RECORD, path)
    records = load_registry(folder)
    index = index_record(records, as_of, spec=spec or HypothesisSpec())
    publish_one(index, HYPOTHESIS_INDEX, folder / "index.json")
    return updated
