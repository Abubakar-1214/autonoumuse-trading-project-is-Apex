"""Record envelope: every layer's output says what it is before it says anything.

Contract: apex/_shared/contracts/record-envelope.md

Layers do not read each other's prose. Layer 06 reads numbers, and it can only do
that if a record announces its own schema and that schema is enforced at write
time. Without this, each layer invents its own shape, and the decision layer ends
up string-matching whatever the last author happened to name a key.

    record = stamp(payload, "apex.flow.window/v1")
    validate(record)                  # raises on a missing or blank field
    publish(records, out_path)        # stamp, validate, write jsonl
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

UTC = timezone.utc

FLOW_WINDOW = "apex.flow.window/v1"
SPREAD_REPORT = "apex.spread.report/v1"
ANOMALY_ALERT = "apex.anomaly.alert/v1"
ANOMALY_EVIDENCE = "apex.anomaly.evidence/v1"
ADVERSE_SCORE = "apex.adverse.score/v1"
IMPACT_CURVE = "apex.impact.curve/v1"
INVENTORY_PRESSURE = "apex.inventory.pressure/v1"
TOPOLOGY_MAP = "apex.topology.map/v1"
LEADLAG_MAP = "apex.discovery.leadlag/v1"
PARTICIPANT_HYPOTHESIS = "apex.participant.hypothesis/v1"
RESILIENCE_REPORT = "apex.resilience.report/v1"
MACRO_STATE = "apex.macro.state/v1"
EXTERNAL_BALANCE = "apex.external.balance/v1"
VALUATION_RANGE = "apex.valuation.range/v1"
SOVEREIGN_PROFILE = "apex.sovereign.profile/v1"
TOT_EXPOSURE = "apex.tot.exposure/v1"
REACTION_ESTIMATE = "apex.reaction.estimate/v1"
COMMS_STATE = "apex.comms.state/v1"
CURVE_STATE = "apex.curve.state/v1"
RISK_STATE = "apex.risk.state/v1"
CROSSASSET_STATE = "apex.crossasset.state/v1"
VOL_STATE = "apex.vol.state/v1"
FUNDING_STATE = "apex.funding.state/v1"
CARRY_STATE = "apex.carry.state/v1"
POSITIONING_STATE = "apex.positioning.state/v1"
SEASONAL_STATE = "apex.seasonal.state/v1"
SPILLOVER_STATE = "apex.spillover.state/v1"
CROWDING_STATE = "apex.crowding.state/v1"
REBALANCE_STATE = "apex.rebalance.state/v1"
NARRATIVE_STATE = "apex.narrative.state/v1"
FLOW_STATE = "apex.flow.state/v1"
FIXING_STATE = "apex.fixing.state/v1"
HEDGING_STATE = "apex.hedging.state/v1"
TIMEFRAME_STATE = "apex.timeframe.state/v1"
REGIME_STATE = "apex.regime.state/v1"
TREND_STATE = "apex.trend.state/v1"
FORECAST_STATE = "apex.forecast.state/v1"
CARRY_PREMIUM_STATE = "apex.carry_premium.state/v1"
CHANGEPOINT_REPORT = "apex.changepoint.report/v1"
STRENGTH_STATE = "apex.strength.state/v1"
MECHANISM_STATE = "apex.mechanism.state/v1"
SCENARIO_STATE = "apex.scenarios.state/v1"
ABSTENTION_STATE = "apex.abstention.state/v1"
COST_MODEL = "apex.cost.model/v1"
HYPOTHESIS_RECORD = "apex.hypothesis.record/v1"
HYPOTHESIS_INDEX = "apex.hypothesis.index/v1"

SCHEMAS = {
    FLOW_WINDOW: (
        "instrument",
        "scope",
        "window_start",
        "window_end",
        "imbalance",
        "proxies",
        "uncertainty",
        "disagreement",
        "volume_basis",
    ),
    SPREAD_REPORT: (
        "symbol",
        "bars",
        "spread_bps_median",
        "cost_per_lot_round_trip",
        "baselines",
        "widenings",
        "rows",
    ),
    ANOMALY_ALERT: (
        "alert_id",
        "detector",
        "label",
        "severity",
        "time",
        "session",
        "detail",
        "numbers",
        "review",
    ),
    ANOMALY_EVIDENCE: ("alert", "thresholds", "context_bars", "what_this_is_not"),
    ADVERSE_SCORE: (
        "instrument",
        "horizon_bars",
        "n",
        "mean_markout_bps",
        "adverse_share",
        "verdict",
        "resolution",
        "fill_source",
    ),
    IMPACT_CURVE: (
        "instrument",
        "calibration_source",
        "volume_basis",
        "curve",
        "limits",
    ),
    INVENTORY_PRESSURE: (
        "window_start",
        "window_end",
        "session",
        "imbalance",
        "spread_points",
        "absorbed_ticks",
        "pressure_score",
        "label",
        "alternative_explanations",
        "confidence",
    ),
    TOPOLOGY_MAP: (
        "as_of",
        "instruments",
        "single_dealer_instruments",
        "coverage_pct",
        "freshness",
        "hidden_liquidity",
        "headline",
    ),
    LEADLAG_MAP: ("spec", "pairs", "answered", "blocked", "headline", "what_this_needs"),
    PARTICIPANT_HYPOTHESIS: (
        "hypothesis_id",
        "market",
        "category",
        "confidence",
        "observed",
        "inferred",
        "alternatives",
        "closes_if",
        "state",
    ),
    RESILIENCE_REPORT: (
        "symbol",
        "ticks",
        "verdict",
        "median_spread_points",
        "episodes",
        "recovered_share",
        "resilience_score",
        "caveat",
        "depth_available",
    ),
    MACRO_STATE: (
        "currency",
        "as_of",
        "dimensions",
        "usable_dimensions",
        "stale_dimensions",
        "thin_dimensions",
        "confidence",
        "note",
    ),
    EXTERNAL_BALANCE: (
        "country",
        "as_of",
        "balance",
        "structure",
        "financing",
        "vulnerability",
        "limits",
        "note",
    ),
    VALUATION_RANGE: (
        "pair",
        "as_of",
        "months",
        "models",
        "verdict",
        "horizon_years",
        "not_an_entry_signal",
        "limits",
        "note",
    ),
    SOVEREIGN_PROFILE: (
        "country",
        "as_of",
        "debt",
        "deficit",
        "interest",
        "pressure_flags",
        "verdict",
        "not_a_currency_forecast",
        "limits",
        "note",
    ),
    TOT_EXPOSURE: (
        "pair",
        "commodity",
        "as_of",
        "available",
        "months",
        "full_sample_beta",
        "latest_window_beta",
        "regime",
        "exposure",
        "limits",
        "note",
    ),
    REACTION_ESTIMATE: (
        "currency",
        "as_of",
        "policy_rate",
        "inflation",
        "unemployment",
        "stance",
        "limits",
        "note",
    ),
    COMMS_STATE: (
        "as_of",
        "decision",
        "previous_decision",
        "diff",
        "themes",
        "tone",
        "cross_check",
        "documents",
        "limits",
        "note",
    ),
    CURVE_STATE: (
        "currency",
        "as_of",
        "available",
        "long_yield",
        "short_yield",
        "slope",
        "shape",
        "decomposition",
        "driver",
        "limits",
    ),
    RISK_STATE: (
        "as_of",
        "available",
        "appetite",
        "components",
        "haven",
        "limits",
    ),
    CROSSASSET_STATE: (
        "pair",
        "as_of",
        "available",
        "observations",
        "drivers",
        "usable_drivers",
        "limits",
    ),
    VOL_STATE: (
        "instrument",
        "as_of",
        "available",
        "realized",
        "regime",
        "expansion",
        "jumps",
        "implied",
        "limits",
    ),
    FUNDING_STATE: (
        "as_of",
        "available",
        "policy_rate",
        "market_rate",
        "spread",
        "episodes",
        "dollar",
        "cycle",
        "limits",
    ),
    CARRY_STATE: (
        "pair",
        "as_of",
        "available",
        "kind",
        "swap",
        "rates",
        "verdict",
        "forward_points",
        "limits",
    ),
    POSITIONING_STATE: (
        "contract",
        "as_of",
        "available",
        "report_date",
        "open_interest",
        "categories",
        "crowded_categories",
        "lag_days",
        "limits",
    ),
    SEASONAL_STATE: (
        "instrument",
        "as_of",
        "available",
        "patterns",
        "edges_found",
        "tests",
        "cost_bp",
        "limits",
    ),
    SPILLOVER_STATE: (
        "as_of",
        "available",
        "observations",
        "nodes",
        "links",
        "strong_links",
        "transmitters",
        "limits",
    ),
    CROWDING_STATE: (
        "pair",
        "as_of",
        "available",
        "score",
        "label",
        "positioning",
        "price",
        "volatility",
        "vulnerability",
        "timing",
        "limits",
    ),
    REBALANCE_STATE: (
        "pair",
        "as_of",
        "available",
        "months",
        "beta",
        "halves_beta",
        "effect_bp",
        "label",
        "why",
        "limits",
    ),
    NARRATIVE_STATE: (
        "as_of",
        "available",
        "events",
        "topics",
        "event_count",
        "duplicates",
        "headlines",
        "narrative_shift",
        "needs_human",
        "limits",
    ),
    FLOW_STATE: (
        "contract",
        "as_of",
        "available",
        "proxy",
        "weeks",
        "contract_spec",
        "categories",
        "institutional_net_notional_usd",
        "alternatives",
        "limits",
    ),
    FIXING_STATE: (
        "pair",
        "as_of",
        "available",
        "observations",
        "days",
        "windows",
        "hourly",
        "direction",
        "limits",
    ),
    HEDGING_STATE: (
        "as_of",
        "available",
        "source_period",
        "observations",
        "staleness_days",
        "verdict",
        "profile",
        "windows",
        "direction",
        "limits",
    ),
    TIMEFRAME_STATE: (
        "pair",
        "as_of",
        "available",
        "observations",
        "horizons",
        "conflicts",
        "intraday",
        "limits",
    ),
    REGIME_STATE: (
        "pair",
        "as_of",
        "available",
        "regime",
        "trend",
        "vol_regime",
        "features",
        "transitions",
        "bands",
        "limits",
    ),
    TREND_STATE: (
        "pair",
        "as_of",
        "available",
        "hypotheses",
        "limits",
    ),
    MECHANISM_STATE: (
        "pair",
        "as_of",
        "available",
        "channels",
        "summary",
        "limits",
    ),
    SCENARIO_STATE: (
        "pair",
        "as_of",
        "available",
        "horizons",
        "spec",
        "limits",
    ),
    ABSTENTION_STATE: (
        "pair",
        "as_of",
        "available",
        "decision",
        "uncertainty",
        "horizons",
        "policy",
        "selective_risk",
        "evidence",
        "spec",
        "limits",
    ),
    FORECAST_STATE: (
        "pair",
        "as_of",
        "available",
        "horizons",
        "spec",
        "limits",
    ),
    CARRY_PREMIUM_STATE: (
        "pair",
        "as_of",
        "available",
        "carry",
        "net_carry",
        "cost",
        "performance",
        "crash_risk",
        "vol_context",
        "verdict",
        "limits",
    ),
    CHANGEPOINT_REPORT: (
        "instrument",
        "as_of",
        "available",
        "observations",
        "period",
        "tests",
        "persistence",
        "breaks",
        "break_state",
        "affected_models",
        "detections",
        "calibration",
        "context",
        "spec",
        "limits",
    ),
    STRENGTH_STATE: (
        "as_of",
        "available",
        "currencies",
        "horizons",
        "coverage",
        "guard",
        "limits",
    ),
    COST_MODEL: (
        "instrument",
        "as_of",
        "available",
        "data_through",
        "estimated",
        "thin_evidence",
        "components",
        "base",
        "horizons",
        "capacity",
        "spec",
        "limits",
    ),
    HYPOTHESIS_RECORD: (
        "id",
        "version",
        "instrument",
        "horizon",
        "horizon_days",
        "direction",
        "family",
        "mechanism",
        "claim",
        "prediction",
        "falsification",
        "inputs",
        "data_required",
        "data_ready",
        "created_from",
        "created_as_of",
        "status",
        "status_reason",
        "status_history",
        "duplicate_of",
        "claim_digest",
        "limits",
    ),
    HYPOTHESIS_INDEX: (
        "as_of",
        "total",
        "counts",
        "hypotheses",
        "families",
        "duplicates",
        "source_status",
        "context",
        "spec",
        "limits",
    ),
}

# Keys that may legitimately be null but must still be present.
NULLABLE = {"spread_bps_median", "cost_per_lot_round_trip", "duplicate_of"}


def stamp(payload, schema):
    """Attach the schema identity. A record without one cannot be consumed."""
    if schema not in SCHEMAS:
        raise ValueError(f"unknown schema {schema!r}; register it in _shared/records.py")
    if not isinstance(payload, dict):
        raise TypeError("payload must be a dict")
    record = dict(payload)
    record["schema"] = schema
    record["schema_version"] = int(schema.rsplit("v", 1)[1])
    return record


def validate(record):
    """Enforce the schema the record claims. Returns the record unchanged."""
    schema = record.get("schema")
    if schema is None:
        raise ValueError("record has no schema; stamp it before publishing")
    if schema not in SCHEMAS:
        raise ValueError(f"unknown schema {schema!r}")

    missing = [key for key in SCHEMAS[schema] if key not in record]
    if missing:
        raise ValueError(f"{schema} missing required keys: {missing}")

    blank = [
        key
        for key in SCHEMAS[schema]
        if record[key] is None and key not in NULLABLE
    ]
    if blank:
        raise ValueError(f"{schema} has null values for: {blank}")

    return record


def publish(records, path):
    """Stamp-free write: records must already be stamped, every one is validated."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        for record in records:
            validate(record)
            handle.write(json.dumps(record) + "\n")
    return target


def publish_one(payload, schema, path):
    """Stamp, validate and write a single JSON document."""
    record = validate(stamp(payload, schema))
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return target


def manifest(records):
    """One line a consumer can log: what came in, in what schema, how many."""
    counts = {}
    for record in records:
        counts[record.get("schema", "unstamped")] = counts.get(record.get("schema", "unstamped"), 0) + 1
    return {
        "records": len(records),
        "by_schema": counts,
        "generated_at": datetime.now(UTC).astimezone().isoformat(timespec="seconds"),
    }
