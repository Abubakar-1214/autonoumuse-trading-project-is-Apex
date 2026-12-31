"""Per-layer Agno agent specs — one agent per APEX layer (00–10).

Contract: apex/agents/LAYER_AGENTS.md
Layer truth: every `context` path below is that layer's CONTEXT.md; the instructions
are derived from it (what the layer answers, its non-negotiables, failure modes).

A spec is data: instructions, reads, deterministic component tools, write path, and
the deterministic verdict rule. `layer_agent.py` is the engine that runs any spec.
Only layers 06 and 09 ship a verdict builder (pilot); the rest are registered specs.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

LAYER_REPORT_SCHEMA = "apex.layer.agent_report/v1"
PAIRS = ("EURUSD", "XAUUSD")


@dataclass(frozen=True)
class ReadSpec:
    name: str
    patterns: tuple[str, ...]


@dataclass(frozen=True)
class ComponentTool:
    name: str
    component: str
    runner: str
    description: str
    writes: tuple[str, ...]
    summarize: Callable[[dict], dict]
    outputs: Callable[[Path, str, tuple[str, ...]], list[Path]]
    extra_args: tuple[str, ...] = ()
    timeout_s: int = 180


@dataclass(frozen=True)
class LayerSpec:
    layer: str
    slug: str
    title: str
    context: str
    instructions: tuple[str, ...]
    reads: tuple[ReadSpec, ...]
    tools: tuple[ComponentTool, ...]
    verdict_rule: Callable | None
    verdict_rule_name: str
    report_dir: tuple[str, ...] = ("agent", "report")
    tool_call_limit: int = 16
    pilot: bool = False
    limits: tuple[str, ...] = field(default_factory=tuple)

    def report_path(self, apex_root: Path, as_of: str) -> Path:
        return Path(apex_root) / self.slug / Path(*self.report_dir) / f"{as_of}.json"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _pick(mapping, *keys, default=None):
    cur = mapping
    for key in keys:
        if not isinstance(cur, dict) or key not in cur:
            return default
        cur = cur[key]
    return cur


def _pair_outputs(*templates: str):
    """Output paths with `{pair}` and `{date}` (or only `{date}` for layer-wide records)."""

    def outputs(root: Path, date: str, pairs: tuple[str, ...]) -> list[Path]:
        paths: list[Path] = []
        for template in templates:
            if "{pair}" in template:
                for pair in pairs:
                    paths.append(Path(root) / template.format(pair=pair, date=date))
            else:
                paths.append(Path(root) / template.format(date=date))
        return paths

    return outputs


def _fixed_outputs(*paths: str):
    def outputs(root: Path, date: str, pairs: tuple[str, ...]) -> list[Path]:
        return [Path(root) / path for path in paths]

    return outputs


def _replay_outputs(root: Path, date: str, pairs: tuple[str, ...]) -> list[Path]:
    """Replay records listed in the replay index (the index itself has no record schema)."""
    replays_dir = Path(root) / "09_learning_eval" / "03_backtest_replay" / "replays"
    index_path = replays_dir / "index.json"
    paths: list[Path] = []
    if index_path.exists():
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
            for item in index.get("replays") or []:
                replay_id = item.get("replay_id") if isinstance(item, dict) else None
                if replay_id:
                    paths.append(replays_dir / f"{replay_id}.json")
        except (OSError, ValueError):
            paths = []
    if not paths:
        paths = sorted(p for p in replays_dir.glob("*.json") if p.name != "index.json")
    return paths


def _has_field(record, field_name: str) -> bool:
    current = record
    for part in field_name.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False
    return True


def _finding(claim: str, source: str, field_name: str | None = None, value=None, tier: str = "directly_observed"):
    item = {
        "claim": claim,
        "evidence_tier": tier,
        "source": source,
        "field": field_name,
        "value": value,
    }
    return item


# ---------------------------------------------------------------------------
# component summaries — deterministic extraction from written records
# ---------------------------------------------------------------------------


def _sum_timeframe(record: dict) -> dict:
    return {
        "available": record.get("available"),
        "horizons": {
            name: {"label": item.get("label"), "return_pct": item.get("return_pct")}
            for name, item in (record.get("horizons") or {}).items()
            if isinstance(item, dict)
        },
        "conflicts": len(record.get("conflicts") or []),
    }


def _sum_regime(record: dict) -> dict:
    return {
        "available": record.get("available"),
        "regime": record.get("regime"),
        "trend": record.get("trend"),
        "vol_regime": record.get("vol_regime"),
    }


def _sum_changepoint(record: dict) -> dict:
    return {
        "available": record.get("available"),
        "break_state": record.get("break_state"),
        "active_breaks": len(record.get("active_breaks") or []),
    }


def _sum_trend(record: dict) -> dict:
    return {
        "available": record.get("available"),
        "regime": record.get("regime"),
        "hypotheses": {
            name: {"state": item.get("state"), "direction": item.get("direction")}
            for name, item in (record.get("hypotheses") or {}).items()
            if isinstance(item, dict)
        },
    }


def _sum_carry_premium(record: dict) -> dict:
    return {
        "available": record.get("available"),
        "verdict": record.get("verdict"),
        "net_carry": record.get("net_carry"),
    }


def _sum_strength(record: dict) -> dict:
    coverage = record.get("coverage") or {}
    return {
        "available": record.get("available"),
        "currencies": record.get("currencies"),
        "pairs_available": len(coverage.get("pairs_available") or []),
        "pairs_missing": len(coverage.get("pairs_missing") or []),
    }


def _sum_mechanism(record: dict) -> dict:
    return {"available": record.get("available"), "summary": record.get("summary")}


def _sum_scenarios(record: dict) -> dict:
    return {
        "available": record.get("available"),
        "reference": record.get("reference"),
        "horizons": {
            name: {"available": item.get("available")}
            for name, item in (record.get("horizons") or {}).items()
            if isinstance(item, dict)
        },
    }


def _sum_calibration(record: dict) -> dict:
    return {
        "available": record.get("available"),
        "regime": record.get("regime"),
        "horizons": {
            name: {
                "p_up": _pick(item, "forecast", "p_up"),
                "quantiles_pct": _pick(item, "forecast", "quantiles_pct"),
                "skill_vs_random_walk": _pick(item, "calibration", "brier", "skill_vs_random_walk"),
                "effective_n": _pick(item, "calibration", "effective_n"),
                "coverage_80": _pick(item, "calibration", "coverage", "80", "realized"),
                "random_walk_coverage_80": _pick(item, "calibration", "random_walk_coverage", "80"),
            }
            for name, item in (record.get("horizons") or {}).items()
            if isinstance(item, dict)
        },
    }


def _sum_abstention(record: dict) -> dict:
    return {
        "available": record.get("available"),
        "decision": record.get("decision"),
        "decision_reasons": [
            f"{item.get('scope')}.{item.get('rule')}"
            for item in (record.get("decision_reasons") or [])
            if isinstance(item, dict)
        ],
        "uncertainty": {
            name: _pick(value, "score")
            for name, value in (record.get("uncertainty") or {}).items()
            if isinstance(value, dict)
        },
        "horizons": {
            name: {
                "decision": item.get("decision"),
                "model_uncertainty": _pick(item, "model_uncertainty", "score"),
                "reasons": [r.get("rule") for r in (item.get("reasons") or []) if isinstance(r, dict)],
            }
            for name, item in (record.get("horizons") or {}).items()
            if isinstance(item, dict)
        },
    }


def _sum_experiment_registry(record: dict) -> dict:
    counts = record.get("counts") or {}
    return {
        "status": record.get("status"),
        "as_of": record.get("as_of"),
        "total_experiments": record.get("total_experiments"),
        "total_episodes": record.get("total_episodes"),
        "by_kind": counts.get("by_kind"),
        "by_status": counts.get("by_status"),
    }


def _sum_eval(record: dict) -> dict:
    return {
        "suite_id": record.get("suite_id"),
        "overall": record.get("overall"),
        "counts": record.get("counts"),
        "judge_mode": record.get("judge_mode"),
        "as_of": record.get("as_of"),
    }


def _sum_replay(record: dict) -> dict:
    return {
        "replay_id": record.get("replay_id"),
        "strategy_id": record.get("strategy_id"),
        "instrument": record.get("instrument"),
        "horizon": record.get("horizon"),
        "status": record.get("status"),
        "as_of": record.get("as_of"),
        "simulated": record.get("simulated"),
        "n_trades": _pick(record, "metrics", "n_trades"),
        "net_edge_bps": _pick(record, "metrics", "net_edge_bps"),
        "checks_ok": _pick(record, "checks", "ok"),
    }


def _sum_drift(record: dict) -> dict:
    return {
        "available": record.get("available"),
        "status": record.get("status"),
        "reason": record.get("reason"),
        "affected_components": record.get("affected_components"),
    }


def _sum_decay(record: dict) -> dict:
    return {
        "available": record.get("available"),
        "status": record.get("status"),
        "reason": record.get("reason"),
        "counts": record.get("counts"),
    }


def _sum_retrain(record: dict) -> dict:
    return {
        "status": record.get("status"),
        "reason": record.get("reason"),
        "counts": record.get("counts"),
        "candidates": [
            {
                "candidate_id": item.get("candidate_id"),
                "status": item.get("status"),
                "reason": item.get("reason"),
                "approval": item.get("approval"),
            }
            for item in (record.get("candidates") or [])
            if isinstance(item, dict)
        ],
    }


def _sum_track_record(record: dict) -> dict:
    return {
        "available": record.get("available"),
        "status": record.get("status"),
        "reason": record.get("reason"),
        "counts": record.get("counts"),
    }


def _sum_cost_ledger(record: dict) -> dict:
    return {
        "available": record.get("available"),
        "status": record.get("status"),
        "reason": record.get("reason"),
        "counts": record.get("counts"),
    }


def _sum_knowledge(record: dict) -> dict:
    return {
        "status": record.get("status"),
        "as_of": record.get("as_of"),
        "counts": record.get("counts"),
    }


def _sum_research_queue(record: dict) -> dict:
    return {
        "status": record.get("status"),
        "as_of": record.get("as_of"),
        "total": record.get("total"),
        "open_count": record.get("open_count"),
        "by_source": record.get("by_source"),
        "by_status": record.get("by_status"),
    }


# ---------------------------------------------------------------------------
# deterministic verdict rules (pilots 06 and 09)
# ---------------------------------------------------------------------------


def verdict_06(components: dict[str, dict], records: dict[str, list[dict]]) -> dict:
    """Layer 06 conclusion from deterministic component records only."""
    findings: list[dict] = []
    blockers: list[str] = []
    calibrations = records.get("06.09_calibration", [])
    abstentions = records.get("06.10_abstention", [])

    for entry in calibrations:
        record = entry["record"]
        pair = record.get("pair")
        if not record.get("available"):
            continue
        for horizon, item in (record.get("horizons") or {}).items():
            skill = _pick(item, "calibration", "brier", "skill_vs_random_walk")
            eff_n = _pick(item, "calibration", "effective_n")
            if skill is None:
                continue
            findings.append(
                _finding(
                    f"{pair} {horizon}: 06.09 calibration skill vs random walk {skill:+.4f} "
                    f"(effective_n {eff_n})",
                    entry["path"],
                    f"horizons.{horizon}.calibration.brier.skill_vs_random_walk",
                    skill,
                )
            )

    decisions: dict[str, str] = {}
    for entry in abstentions:
        record = entry["record"]
        pair = record.get("pair")
        if not record.get("available"):
            continue
        decision = record.get("decision")
        decisions[pair] = decision
        reasons = [
            f"{item.get('scope')}.{item.get('rule')}"
            for item in (record.get("decision_reasons") or [])
            if isinstance(item, dict)
        ]
        findings.append(
            _finding(
                f"{pair}: 06.10 abstention policy decision {decision} "
                f"({len(reasons)} breach(es))",
                entry["path"],
                "decision",
                decision,
            )
        )
        for name in reasons:
            blockers.append(f"{pair} {name}")
        for horizon, item in (record.get("horizons") or {}).items():
            if not isinstance(item, dict):
                continue
            h_decision = item.get("decision")
            findings.append(
                _finding(
                    f"{pair} {horizon} horizon: {h_decision} "
                    f"(model uncertainty {_pick(item, 'model_uncertainty', 'score')})",
                    entry["path"],
                    f"horizons.{horizon}.decision",
                    h_decision,
                )
            )

    for entry in records.get("06.02_market_regime", []):
        record = entry["record"]
        pair = record.get("pair")
        if not record.get("available"):
            continue
        regime = record.get("regime")
        findings.append(
            _finding(
                f"{pair}: regime {regime} ({record.get('trend')}, {record.get('vol_regime')})",
                entry["path"],
                "regime",
                regime,
            )
        )

    if not decisions:
        status = "unavailable"
        verdict = "unavailable"
        headline = "06 forecasting: calibration/abstention records unavailable — no forecast claim"
    else:
        all_tools_ok = all(item.get("status") == "ok" for item in components.values())
        status = "complete" if all_tools_ok else "partial"
        if all(value == "trade_allowed" for value in decisions.values()):
            verdict = "trade_allowed"
        else:
            verdict = "abstain_no_trade"
        parts = [
            f"{pair}: {decision} ({sum(1 for b in blockers if b.startswith(pair + ' '))} breach(es))"
            for pair, decision in sorted(decisions.items())
        ]
        negative = sum(
            1
            for entry in calibrations
            for item in (entry["record"].get("horizons") or {}).values()
            if isinstance(item, dict)
            and (_pick(item, "calibration", "brier", "skill_vs_random_walk") or 0) <= 0
        )
        total_horizons = sum(
            1
            for entry in calibrations
            for item in (entry["record"].get("horizons") or {}).values()
            if isinstance(item, dict)
        )
        headline = (
            f"{'; '.join(parts)} — calibration skill vs random walk <= 0 on "
            f"{negative}/{total_horizons} horizons"
        )

    return {
        "status": status,
        "verdict": verdict,
        "headline": headline,
        "findings": findings,
        "blockers": blockers,
    }


def verdict_09(components: dict[str, dict], records: dict[str, list[dict]]) -> dict:
    """Layer 09 conclusion from deterministic learning/eval records only."""
    findings: list[dict] = []
    blockers: list[str] = []

    def first(tool: str):
        entries = records.get(tool) or []
        return entries[0] if entries else None

    drift = first("09.04_drift_detection")
    decay = first("09.05_decay_monitor")
    retrain = first("09.06_retraining_queue")
    track = first("09.07_track_record")
    cost = first("09.08_cost_mistake_ledger")
    evals = first("09.02_evaluation_harness")
    registry = first("09.01_experiment_registry")
    knowledge = first("09.09_knowledge_base")
    questions = first("09.10_research_question_queue")
    replays = records.get("09.03_backtest_replay") or []
    replay = replays[0] if replays else None

    def add(entry, claim: str, field_name: str, value, tier: str = "directly_observed"):
        if entry is None:
            return
        if not _has_field(entry["record"], field_name):
            return
        findings.append(_finding(claim, entry["path"], field_name, value, tier))

    drift_status = None
    if drift:
        record = drift["record"]
        drift_status = record.get("status")
        add(
            drift,
            f"09.04 drift: status {drift_status} — {record.get('reason')}",
            "status",
            drift_status,
        )
        if drift_status in {"drift", "alert"}:
            blockers.append(f"drift: {record.get('reason')}")

    decay_status = None
    if decay:
        record = decay["record"]
        decay_status = record.get("status")
        add(
            decay,
            f"09.05 decay: {decay_status} — {record.get('reason')}",
            "status",
            decay_status,
        )

    retrain_status = None
    retrain_counts: dict = {}
    if retrain:
        record = retrain["record"]
        retrain_status = record.get("status")
        retrain_counts = record.get("counts") or {}
        blocked = _pick(retrain_counts, "by_status", "blocked", default=0) or 0
        triggers = retrain_counts.get("triggers", 0)
        candidates = retrain_counts.get("candidates", 0)
        add(
            retrain,
            f"09.06 retraining queue: {retrain_status} — {triggers} trigger(s), "
            f"{candidates} candidate(s), {blocked} blocked; 0 auto-promotions",
            "status",
            retrain_status,
        )
        if triggers or blocked:
            blockers.append(
                f"retraining: {triggers} trigger(s), {blocked} candidate(s) blocked — human approval gate"
            )

    if track:
        record = track["record"]
        status = record.get("status")
        add(
            track,
            f"09.07 track record: {status} — {record.get('reason')}",
            "status",
            status,
        )
        if status != "ok":
            blockers.append(f"track_record: {status}")

    if cost:
        record = cost["record"]
        status = record.get("status")
        add(
            cost,
            f"09.08 cost/mistake ledger: {status} — {record.get('reason')}",
            "status",
            status,
        )

    if evals:
        record = evals["record"]
        overall = record.get("overall")
        counts = record.get("counts") or {}
        add(
            evals,
            f"09.02 eval suite: overall {overall} — {counts.get('pass', 0)} pass, "
            f"{counts.get('fail', 0)} fail, {counts.get('unavailable', 0)} unavailable "
            f"(judge advisory only)",
            "overall",
            overall,
        )

    if registry:
        record = registry["record"]
        add(
            registry,
            f"09.01 experiment registry: {record.get('total_experiments')} experiments, "
            f"{record.get('total_episodes')} episodes recorded",
            "total_experiments",
            record.get("total_experiments"),
        )

    if knowledge:
        record = knowledge["record"]
        counts = record.get("counts") or {}
        add(
            knowledge,
            f"09.09 knowledge base: {counts.get('claims', 0)} claims, "
            f"{_pick(counts, 'contradictions', 'open', default=0)} open contradictions",
            "counts.claims",
            counts.get("claims"),
        )

    if questions:
        record = questions["record"]
        add(
            questions,
            f"09.10 research queue: {record.get('open_count')} open question(s) of {record.get('total')}",
            "open_count",
            record.get("open_count"),
        )

    if replay:
        record = replay["record"]
        statuses = sorted({item["record"].get("status") for item in replays})
        add(
            replay,
            f"09.03 backtest replay: {len(replays)} replay record(s) "
            f"({', '.join(str(s) for s in statuses)}), e.g. {record.get('strategy_id')}",
            "status",
            record.get("status"),
        )

    if any(entry is None for entry in (drift, decay, retrain, track, cost, evals, registry, knowledge, questions, replay)):
        missing = [
            name
            for name, entry in (
                ("09.04_drift_detection", drift),
                ("09.05_decay_monitor", decay),
                ("09.06_retraining_queue", retrain),
                ("09.07_track_record", track),
                ("09.08_cost_mistake_ledger", cost),
                ("09.02_evaluation_harness", evals),
                ("09.01_experiment_registry", registry),
                ("09.09_knowledge_base", knowledge),
                ("09.10_research_question_queue", questions),
                ("09.03_backtest_replay", replay),
            )
            if entry is None
        ]
        status = "partial" if findings else "unavailable"
    else:
        status = "complete" if all(item.get("status") == "ok" for item in components.values()) else "partial"

    if status == "unavailable":
        verdict = "unavailable"
        headline = "09 learning/eval: component records unavailable — no learning claim"
    elif drift_status in {"drift", "alert"} or (retrain_counts.get("triggers") or 0) > 0:
        verdict = "review_required"
        triggers = retrain_counts.get("triggers", 0)
        blocked = _pick(retrain_counts, "by_status", "blocked", default=0) or 0
        track_status = _pick(track or {}, "record", "status")
        headline = (
            f"09 learning: {verdict} — drift status {drift_status}; retrain {retrain_status} "
            f"({triggers} trigger(s), {blocked} candidate(s) blocked); "
            f"track record {track_status}; no auto-promotion"
        )
    elif evals and _pick(evals, "record", "overall") == "fail":
        verdict = "eval_attention"
        headline = f"09 learning: eval overall fail, drift {drift_status}, retrain {retrain_status}"
    else:
        verdict = "steady"
        headline = f"09 learning: drift {drift_status}, retrain {retrain_status} — no drift alert"

    return {
        "status": status,
        "verdict": verdict,
        "headline": headline,
        "findings": findings,
        "blockers": blockers,
    }


# ---------------------------------------------------------------------------
# layer 06 and 09 tool sets (pilots)
# ---------------------------------------------------------------------------

TOOLS_06: tuple[ComponentTool, ...] = (
    ComponentTool(
        name="06.01_multi_timeframe",
        component="06.01",
        runner="_tools/run_timeframe.py",
        description="Horizon-separated timeframe states (1w/1m/3m + intraday conflict check).",
        writes=("06_forecasting/01_multi_timeframe/state/{pair}/{date}.json",),
        summarize=_sum_timeframe,
        outputs=_pair_outputs("06_forecasting/01_multi_timeframe/state/{pair}/{date}.json"),
    ),
    ComponentTool(
        name="06.02_market_regime",
        component="06.02",
        runner="_tools/run_regime.py",
        description="Point-in-time market regime (trend/range x vol regime).",
        writes=("06_forecasting/02_market_regime/regime/{pair}/{date}.json",),
        summarize=_sum_regime,
        outputs=_pair_outputs("06_forecasting/02_market_regime/regime/{pair}/{date}.json"),
    ),
    ComponentTool(
        name="06.03_change_point",
        component="06.03",
        runner="_tools/run_changepoint.py",
        description="Structural break detection on daily bars.",
        writes=("06_forecasting/03_change_point/changepoint/{pair}/{date}.json",),
        summarize=_sum_changepoint,
        outputs=_pair_outputs("06_forecasting/03_change_point/changepoint/{pair}/{date}.json"),
    ),
    ComponentTool(
        name="06.04_trend_momentum",
        component="06.04",
        runner="_tools/run_trend.py",
        description="Trend, momentum and reversal hypotheses (separate states).",
        writes=("06_forecasting/04_trend_momentum/trend/{pair}/{date}.json",),
        summarize=_sum_trend,
        outputs=_pair_outputs("06_forecasting/04_trend_momentum/trend/{pair}/{date}.json"),
    ),
    ComponentTool(
        name="06.05_carry_premium",
        component="06.05",
        runner="_tools/run_carry_premium.py",
        description="Carry, net carry after broker swap, and crash risk.",
        writes=("06_forecasting/05_carry_premium/carry/{pair}/{date}.json",),
        summarize=_sum_carry_premium,
        outputs=_pair_outputs("06_forecasting/05_carry_premium/carry/{pair}/{date}.json"),
    ),
    ComponentTool(
        name="06.06_currency_strength",
        component="06.06",
        runner="_tools/run_strength.py",
        description="Currency strength vector with coverage guard.",
        writes=("06_forecasting/06_currency_strength/strength/{date}.json",),
        summarize=_sum_strength,
        outputs=_pair_outputs("06_forecasting/06_currency_strength/strength/{date}.json"),
    ),
    ComponentTool(
        name="06.07_mechanism",
        component="06.07",
        runner="_tools/run_mechanism.py",
        description="Causal channel checklist and falsification status.",
        writes=("06_forecasting/07_mechanism/mechanism/{pair}/{date}.json",),
        summarize=_sum_mechanism,
        outputs=_pair_outputs("06_forecasting/07_mechanism/mechanism/{pair}/{date}.json"),
    ),
    ComponentTool(
        name="06.08_scenarios",
        component="06.08",
        runner="_tools/run_scenarios.py",
        description="Scenario tree with triggers and reference close.",
        writes=("06_forecasting/08_scenarios/scenarios/{pair}/{date}.json",),
        summarize=_sum_scenarios,
        outputs=_pair_outputs("06_forecasting/08_scenarios/scenarios/{pair}/{date}.json"),
    ),
    ComponentTool(
        name="06.09_calibration",
        component="06.09",
        runner="_tools/run_calibration.py",
        description="Probabilistic forecast (quantiles, p_up) and walk-forward calibration vs random walk.",
        writes=("06_forecasting/09_calibration/forecast/{pair}/{date}.json",),
        summarize=_sum_calibration,
        outputs=_pair_outputs("06_forecasting/09_calibration/forecast/{pair}/{date}.json"),
    ),
    ComponentTool(
        name="06.10_abstention",
        component="06.10",
        runner="_tools/run_abstention.py",
        description="Uncertainty decomposition and deterministic abstention policy (any breach -> no_trade).",
        writes=("06_forecasting/10_abstention/uncertainty/{pair}/{date}.json",),
        summarize=_sum_abstention,
        outputs=_pair_outputs("06_forecasting/10_abstention/uncertainty/{pair}/{date}.json"),
    ),
)

TOOLS_09: tuple[ComponentTool, ...] = (
    ComponentTool(
        name="09.01_experiment_registry",
        component="09.01",
        runner="_tools/run_experiment_registry.py",
        description="Immutable experiment and episode registry.",
        writes=("09_learning_eval/01_experiment_registry/experiments/index.json",),
        summarize=_sum_experiment_registry,
        outputs=_fixed_outputs("09_learning_eval/01_experiment_registry/experiments/index.json"),
    ),
    ComponentTool(
        name="09.02_evaluation_harness",
        component="09.02",
        runner="_tools/run_eval.py",
        description="Deterministic EvalSuite over real records (judge advisory only).",
        writes=("09_learning_eval/02_evaluation_harness/evals/{date}.json",),
        summarize=_sum_eval,
        outputs=_pair_outputs("09_learning_eval/02_evaluation_harness/evals/{date}.json"),
    ),
    ComponentTool(
        name="09.03_backtest_replay",
        component="09.03",
        runner="_tools/run_backtest_replay.py",
        description="Point-in-time backtest replay (library replay; 0 specs -> no_strategies).",
        writes=("09_learning_eval/03_backtest_replay/replays/<replay_id>.json",),
        summarize=_sum_replay,
        outputs=_replay_outputs,
    ),
    ComponentTool(
        name="09.04_drift_detection",
        component="09.04",
        runner="_tools/run_drift_detection.py",
        description="Concept drift detection across six detectors; as-of sliced.",
        writes=("09_learning_eval/04_drift_detection/drift/{date}.json",),
        summarize=_sum_drift,
        outputs=_pair_outputs("09_learning_eval/04_drift_detection/drift/{date}.json"),
    ),
    ComponentTool(
        name="09.05_decay_monitor",
        component="09.05",
        runner="_tools/run_decay_monitor.py",
        description="Rolling skill/calibration decay monitor (0 strategies -> no_strategies).",
        writes=("09_learning_eval/05_decay_monitor/decay/{date}.json",),
        summarize=_sum_decay,
        outputs=_pair_outputs("09_learning_eval/05_decay_monitor/decay/{date}.json"),
    ),
    ComponentTool(
        name="09.06_retraining_queue",
        component="09.06",
        runner="_tools/run_retraining_queue.py",
        description="Retraining queue and continual-learning gate (candidate, shadow, human approval).",
        writes=("09_learning_eval/06_retraining_queue/queue/{date}.json",),
        summarize=_sum_retrain,
        outputs=_pair_outputs("09_learning_eval/06_retraining_queue/queue/{date}.json"),
    ),
    ComponentTool(
        name="09.07_track_record",
        component="09.07",
        runner="_tools/run_track_record.py",
        description="Paper/live track record (0 fills / 0 trades -> no_track_record).",
        writes=("09_learning_eval/07_track_record/track_record/{date}.json",),
        summarize=_sum_track_record,
        outputs=_pair_outputs("09_learning_eval/07_track_record/track_record/{date}.json"),
    ),
    ComponentTool(
        name="09.08_cost_mistake_ledger",
        component="09.08",
        runner="_tools/run_cost_mistake_ledger.py",
        description="Realized cost vs model and mistake ledger (0 fills -> no_fills).",
        writes=("09_learning_eval/08_cost_mistake_ledger/attribution/{date}.json",),
        summarize=_sum_cost_ledger,
        outputs=_pair_outputs("09_learning_eval/08_cost_mistake_ledger/attribution/{date}.json"),
    ),
    ComponentTool(
        name="09.09_knowledge_base",
        component="09.09",
        runner="_tools/run_knowledge_base.py",
        description="Evidence-graded knowledge claims, entities and contradictions.",
        writes=("09_learning_eval/09_knowledge_base/index.json",),
        summarize=_sum_knowledge,
        outputs=_fixed_outputs("09_learning_eval/09_knowledge_base/index.json"),
    ),
    ComponentTool(
        name="09.10_research_question_queue",
        component="09.10",
        runner="_tools/run_research_queue.py",
        description="Research question queue ranked by value of information.",
        writes=("09_learning_eval/10_research_question_queue/queue/{date}.json",),
        summarize=_sum_research_queue,
        outputs=_pair_outputs("09_learning_eval/10_research_question_queue/queue/{date}.json"),
    ),
)


# ---------------------------------------------------------------------------
# spec-only tool declarations for the remaining layers (specs, no verdict builder)
# ---------------------------------------------------------------------------


def _declared(component: str, runner: str, writes: str, description: str) -> ComponentTool:
    """A declared deterministic tool for a layer that is not yet piloted."""

    def summarize(record: dict) -> dict:
        return {
            "schema": record.get("schema"),
            "available": record.get("available"),
            "status": record.get("status"),
        }

    def outputs(root: Path, date: str, pairs: tuple[str, ...]) -> list[Path]:
        template = Path(root) / writes
        if "{pair}" in writes:
            return [Path(str(template).replace("{pair}", pair).replace("{date}", date)) for pair in pairs]
        return [Path(str(template).replace("{date}", date))]

    return ComponentTool(
        name=runner.replace("run_", "").replace(".py", ""),
        component=component,
        runner=runner,
        description=description,
        writes=(writes,),
        summarize=summarize,
        outputs=outputs,
    )


def _declared_tools(layer_prefix: str, entries: tuple[tuple[str, str], ...]) -> tuple[ComponentTool, ...]:
    return tuple(
        _declared(
            component=f"{layer_prefix}.{index:02d}",
            runner=f"_tools/run_{name}.py",
            writes=f"{layer_prefix}_*",
            description=description,
        )
        for index, (name, description) in enumerate(entries, start=1)
    )


SPECS: dict[str, LayerSpec] = {
    "00": LayerSpec(
        layer="00",
        slug="00_acquisition",
        title="Data Acquisition & Connectivity",
        context="00_acquisition/CONTEXT.md",
        instructions=(
            "Tum layer 00 (Data Acquisition & Connectivity) ke agent ho.",
            "Approved sources se data lana, raw form mein land karna, event bus par publish karna.",
            "Kya nahi karti: data ka matlab nahi batati, quality judgement nahi karti, kisi layer ko direct internet/credentials nahi deti.",
            "Unapproved source se data kabhi land nahi hota; raw landing immutable hai, overwrite nahi.",
            "Missing/unavailable source ko unavailable hi rakho — number ya fact invent nahi.",
        ),
        reads=(
            ReadSpec("source approvals", ("00_acquisition/01_source_registry/sources/*.md",)),
            ReadSpec("raw objects", ("00_acquisition/04_raw_landing/objects/**/*.json",)),
            ReadSpec("object index", ("00_acquisition/04_raw_landing/index/*.jsonl",)),
            ReadSpec("watermarks", ("00_acquisition/03_api_polling/state/*.json",)),
        ),
        tools=(
            _declared("00.03", "_tools/run_fred.py", "00_acquisition/04_raw_landing/objects/{date}.json", "FRED capture into raw landing."),
            _declared("00.04", "_tools/run_pipeline.py", "00_acquisition/04_raw_landing/index/{date}.jsonl", "End-to-end pipeline entry (layer 00 -> 01)."),
        ),
        verdict_rule=None,
        verdict_rule_name="pending",
        pilot=False,
    ),
    "01": LayerSpec(
        layer="01",
        slug="01_integrity",
        title="Data, Sensing & Evidence Integrity",
        context="01_integrity/CONTEXT.md",
        instructions=(
            "Tum layer 01 (Data, Sensing & Evidence Integrity) ke agent ho.",
            "Layer 00 ke raw data par bharosa karna ya na karna: completeness, range, waqt, provenance, point-in-time.",
            "Ghalat, late ya incomplete input par bharosa nahi — verdict / quarantine fail-closed hai.",
            "Jahan evidence nahi wahan unavailable; number invent nahi.",
            "Point-in-time: as_of se baad ki koi record nahi padhi jati.",
        ),
        reads=(
            ReadSpec("raw objects", ("00_acquisition/04_raw_landing/objects/**/*.json",)),
            ReadSpec("object index", ("00_acquisition/04_raw_landing/index/*.jsonl",)),
            ReadSpec("watermarks", ("00_acquisition/03_api_polling/state/*.json",)),
        ),
        tools=_declared_tools(
            "01",
            (
                ("quality", "Quality validation verdicts and quarantine."),
                ("align", "Time alignment and clock checks."),
                ("lineage", "Provenance lineage graph."),
                ("asof", "Point-in-time vintages."),
                ("recon", "Cross-feed reconciliation."),
                ("intel", "Instrument intelligence registry."),
                ("calendar", "Trading calendar sessions/windows."),
                ("events", "Event/news objects."),
                ("entitlement", "Entitlement and cost ledger."),
            ),
        ),
        verdict_rule=None,
        verdict_rule_name="pending",
        pilot=False,
    ),
    "02": LayerSpec(
        layer="02",
        slug="02_microstructure",
        title="Market Structure & Participant Behaviour",
        context="02_microstructure/CONTEXT.md",
        instructions=(
            "Tum layer 02 (Market Structure & Participant Behaviour) ke agent ho.",
            "Retail feed se poora global order flow dekhna mumkin nahi — har output ek andaaza hai, dawa nahi.",
            "Har record mein confidence, evidence aur scope lazmi hain.",
            "Inference ko observation na samjho; jahan evidence nahi wahan unavailable.",
        ),
        reads=(
            ReadSpec("trusted context", ("01_integrity/context/**/*.json",)),
            ReadSpec("aligned timeline", ("01_integrity/03_time_alignment/timeline/*.jsonl",)),
            ReadSpec("instrument specs", ("01_integrity/07_instrument_intel/instruments/*.json",)),
        ),
        tools=_declared_tools(
            "02",
            (
                ("spread", "Spread state and cost per lot."),
                ("flow", "Order-flow imbalance windows."),
                ("topology", "Liquidity topology map."),
                ("inventory", "Dealer inventory pressure."),
                ("resilience", "Depth resilience episodes."),
                ("impact", "Market impact curves."),
                ("adverse", "Adverse selection scores."),
                ("anomaly", "Integrity anomaly alerts."),
                ("discovery", "Lead-lag discovery map."),
            ),
        ),
        verdict_rule=None,
        verdict_rule_name="pending",
        pilot=False,
    ),
    "03": LayerSpec(
        layer="03",
        slug="03_macro",
        title="Macro, Policy aur Fundamental Economics",
        context="03_macro/CONTEXT.md",
        instructions=(
            "Tum layer 03 (Macro, Policy aur Fundamental Economics) ke agent ho.",
            "Currency ka outlook hamesha doosri currency ke muqable, ek horizon par, aur ek wajah ke saath.",
            "Macro state, reaction function, communication, fiscal/sovereign, external balance aur valuation alag records hain.",
            "Expectation missing ho to unknown — invent nahi; as_of se aage ka data nahi.",
        ),
        reads=(
            ReadSpec("raw macro objects", ("00_acquisition/04_raw_landing/objects/fred/**/*.json",)),
            ReadSpec("point-in-time vintages", ("01_integrity/05_point_in_time/vintages/*.json",)),
        ),
        tools=_declared_tools(
            "03",
            (
                ("macro", "Macro state per currency."),
                ("reaction", "Reaction function estimate."),
                ("comms", "Central-bank communication stance."),
                ("fiscal", "Fiscal/sovereign profile."),
                ("external", "External balance."),
                ("valuation", "Valuation range."),
                ("tot", "Terms-of-trade exposure."),
            ),
        ),
        verdict_rule=None,
        verdict_rule_name="pending",
        pilot=False,
    ),
    "04": LayerSpec(
        layer="04",
        slug="04_rates",
        title="Rates, Curve aur Market Pricing",
        context="04_rates/CONTEXT.md",
        instructions=(
            "Tum layer 04 (Rates, Curve aur Market Pricing) ke agent ho.",
            "Market pricing ek price hai, forecast nahi — risk premium, liquidity premium aur positioning alag likho.",
            "Curve, FX forward, vol, cross-asset, dollar funding aur risk appetite alag components hain.",
            "Missing data ko unavailable rakho; blocked options surface / implied distribution ko guess nahi karte.",
        ),
        reads=(
            ReadSpec("bars and fixtures", ("tests/fixtures/mt5_*.json",)),
            ReadSpec("macro state", ("03_macro/01_macro_state/state/**/*.json",)),
        ),
        tools=_declared_tools(
            "04",
            (
                ("curve", "Yield curve state."),
                ("carry", "FX forward carry and CIP deviation."),
                ("vol", "Realized vol and vol regime."),
                ("cross_asset", "Cross-asset dependency state."),
                ("funding", "Dollar funding state."),
                ("risk", "Risk appetite state."),
            ),
        ),
        verdict_rule=None,
        verdict_rule_name="pending",
        pilot=False,
    ),
    "05": LayerSpec(
        layer="05",
        slug="05_positioning",
        title="Positioning, Flows, Calendar aur Narrative",
        context="05_positioning/CONTEXT.md",
        instructions=(
            "Tum layer 05 (Positioning, Flows, Calendar aur Narrative) ke agent ho.",
            "Inference ko observation na samjho: COT lag, licensed flows, hedging proxies — har output uncertainty, lag aur coverage ke saath.",
            "Jahan evidence nahi wahan unavailable.",
            "Calendar, seasonality, crowding, spillover aur narrative alag records hain.",
        ),
        reads=(
            ReadSpec("calendar and events", ("01_integrity/08_trading_calendar/**/*.json", "01_integrity/09_event_news/events/*.jsonl")),
            ReadSpec("rates context", ("04_rates/*/risk/*.json",)),
        ),
        tools=_declared_tools(
            "05",
            (
                ("positioning_state", "Public positioning state."),
                ("flow_proxy", "Institutional flow proxy."),
                ("hedging", "Corporate hedging profile."),
                ("fixing", "Fixing window behaviour."),
                ("rebalance", "Month-end rebalance effect."),
                ("seasonality", "Seasonality tests."),
                ("narrative", "Narrative topics state."),
                ("spillover", "Contagion spillover links."),
                ("crowding", "Crowding state."),
            ),
        ),
        verdict_rule=None,
        verdict_rule_name="pending",
        pilot=False,
    ),
    "06": LayerSpec(
        layer="06",
        slug="06_forecasting",
        title="Market State, Regime aur Forecasting",
        context="06_forecasting/CONTEXT.md",
        instructions=(
            "Tum layer 06 (Market State, Regime aur Forecasting) ke agent ho.",
            "Har forecast ka horizon tag lazmi hai (1w, 1m, 3m); horizons ko merge mat karo.",
            "Calibration khud naapo: 70% confidence ka matlab tab hai jab historically 70% hit hua ho; skill_vs_random_walk ko honestly report karo.",
            "Uncertainty chaar alag sources mein rakho (data, model, disagreement, missing) — koi merged confidence score nahi.",
            "06.10 deterministic abstention policy authoritative hai: koi bhi breach -> no_trade; tum verdict badal nahi sakte.",
            "Har number deterministic tool records se cite karo (source path + field); record se bahar koi number ya fact mat banao.",
            "Stale/missing data par forecast nahi — unavailable ko unavailable rakho.",
        ),
        reads=(
            ReadSpec("daily bars", ("tests/fixtures/mt5_eurusd_d1_long.json", "tests/fixtures/mt5_xauusd_d1.json")),
            ReadSpec("realized vol", ("04_rates/06_volatility/vol/**/*.json",)),
            ReadSpec("fx forward carry", ("04_rates/03_fx_forward/**/*.json",)),
            ReadSpec("crowding", ("05_positioning/10_crowding/crowding/**/*.json",)),
            ReadSpec("risk appetite", ("04_rates/09_risk_appetite/risk/**/*.json",)),
            ReadSpec("dollar funding", ("04_rates/08_dollar_funding/funding/**/*.json",)),
        ),
        tools=TOOLS_06,
        verdict_rule=verdict_06,
        verdict_rule_name="06.10_abstention_policy_pinned",
        pilot=True,
        limits=(
            "layer 06 forecast is probabilistic, not a trade intent",
            "no horizon merge; each horizon is evaluated and reported separately",
            "06.10 deterministic abstention policy is authoritative — agent output is advisory",
        ),
    ),
    "07": LayerSpec(
        layer="07",
        slug="07_strategy",
        title="Strategy Research aur Portfolio Construction",
        context="07_strategy/CONTEXT.md",
        instructions=(
            "Tum layer 07 (Strategy Research aur Portfolio Construction) ke agent ho.",
            "Evidence pehle, trade baad mein: koi strategy validated nahi jab tak walk-forward test random-walk baseline ko maat de aur cost ke baad net edge bache.",
            "Cost aur risk limit constraint hain, suggestion nahi; limit toota to trade block.",
            "Routing fusion se alag record hai.",
            "Final output trade intent (proposal) hai, order nahi; unvalidated strategy propose nahi karta.",
        ),
        reads=(
            ReadSpec("validation", ("07_strategy/02_research_protocol/validation/**/*.json",)),
            ReadSpec("hypothesis registry", ("07_strategy/01_hypothesis_registry/registry/index.json",)),
            ReadSpec("forecast calibration", ("06_forecasting/09_calibration/forecast/**/*.json",)),
            ReadSpec("spread and cost", ("02_microstructure/05_spread_state/spread/**/*.json", "07_strategy/06_cost_model/cost/**/*.json")),
        ),
        tools=_declared_tools(
            "07",
            (
                ("hypothesis_registry", "Hypothesis registry."),
                ("validation", "Walk-forward validation reports."),
                ("fusion", "Signal fusion view."),
                ("strategy_library", "Strategy library index."),
                ("routing", "Regime/horizon routing record."),
                ("cost", "Cost model per instrument."),
                ("sizing", "Position sizing state."),
                ("portfolio", "Portfolio construction target."),
                ("risk_limits", "Risk limits record."),
                ("decision_gate", "Trade intent decision gate."),
            ),
        ),
        verdict_rule=None,
        verdict_rule_name="pending",
        pilot=False,
    ),
    "08": LayerSpec(
        layer="08",
        slug="08_risk_execution",
        title="Risk, Execution aur Trade Lifecycle",
        context="08_risk_execution/CONTEXT.md",
        instructions=(
            "Tum layer 08 (Risk, Execution aur Trade Lifecycle) ke agent ho — advisory orchestrator only.",
            "Risk governor pure Python hai: koi limit, check ya gate code mein hai, prompt mein nahi.",
            "Tum order nahi bana sakte, limit nahi barha sakte, kill switch nahi utha sakte — deterministic verdict pin hai.",
            "Fail-closed: account state stale/missing, broker config missing, intent stale, ya koi check unavailable -> order reject.",
            "Paper pehle, live sirf explicit mode-gate + insaan ki HITL confirmation + kill switch clear par.",
            "Har step append-only audit ledger mein record hota hai.",
        ),
        reads=(
            ReadSpec("trade intent", ("07_strategy/10_decision_gate/decision/**/*.json",)),
            ReadSpec("risk limits", ("07_strategy/09_risk_limits/limits/**/*.json",)),
            ReadSpec("broker config", ("01_integrity/07_instrument_intel/instruments/brokers/*.json",)),
            ReadSpec("mode state", ("08_risk_execution/09_mode_gate/state/mode.json",)),
        ),
        tools=_declared_tools(
            "08",
            (
                ("pre_trade_risk", "Pre-trade risk check."),
                ("stress_margin", "Stress/margin risk."),
                ("order_construction", "Order construction."),
                ("order_routing", "Order routing / confirmation."),
                ("fill_tracking", "Fill tracking."),
                ("trade_lifecycle", "Trade lifecycle."),
                ("position_reconciliation", "Position reconciliation."),
                ("kill_switch", "Kill switch state."),
                ("mode_gate", "Mode gate state."),
                ("audit", "Audit ledger."),
            ),
        ),
        verdict_rule=None,
        verdict_rule_name="pending",
        pilot=False,
        limits=("agent is advisory orchestrator only; risk governor is pure Python and never overridden",),
    ),
    "09": LayerSpec(
        layer="09",
        slug="09_learning_eval",
        title="Learning, Research, Simulation aur Evaluation",
        context="09_learning_eval/CONTEXT.md",
        instructions=(
            "Tum layer 09 (Learning, Research, Simulation aur Evaluation) ke agent ho.",
            "Live behaviour kabhi silently nahi badalta: learning sirf proposal + evidence deti hai; promotion shadow evidence + insaan ke approve par hoti hai — tum promotion nahi kar sakte.",
            "Jo hua woh wahi yaad rehta hai: pre-trade snapshot immutable hai, post-trade review alag record hai.",
            "Honest measurement: jahan data nahi wahan unavailable / insufficient_history / no_track_record — number invent nahi.",
            "Point-in-time aur no look-ahead; sealed holdout par tuning nahi.",
            "Layer 09 ka koi authority nahi: order nahi bhejti, risk limit nahi badalti, strategy library/validation verdict khud nahi likhti, kill switch ya mode gate touch nahi karti.",
            "Har claim deterministic tool record se cite karo (source path + field + value); record se bahar number mat banao.",
        ),
        reads=(
            ReadSpec("hypothesis registry", ("07_strategy/01_hypothesis_registry/registry/index.json",)),
            ReadSpec("validation", ("07_strategy/02_research_protocol/validation/**/*.json",)),
            ReadSpec("strategy library", ("07_strategy/04_strategy_library/library/index.json",)),
            ReadSpec("cost model", ("07_strategy/06_cost_model/cost/**/*.json",)),
            ReadSpec("decision gate", ("07_strategy/10_decision_gate/decision/**/*.json",)),
            ReadSpec("forecast calibration", ("06_forecasting/09_calibration/forecast/**/*.json",)),
            ReadSpec("market regime", ("06_forecasting/02_market_regime/regime/**/*.json",)),
            ReadSpec("fills", ("08_risk_execution/05_fill_tracking/fills/*.jsonl",)),
            ReadSpec("recon/account snapshot", ("08_risk_execution/07_position_reconciliation/recon/**/*.json",)),
            ReadSpec("mode state", ("08_risk_execution/09_mode_gate/state/mode.json",)),
            ReadSpec("audit ledger", ("08_risk_execution/10_audit/audit/*.jsonl",)),
            ReadSpec("daily bars", ("tests/fixtures/mt5_eurusd_d1_long.json", "tests/fixtures/mt5_xauusd_d1.json")),
        ),
        tools=TOOLS_09,
        verdict_rule=verdict_09,
        verdict_rule_name="human_approval_gate_pinned",
        pilot=True,
        limits=(
            "layer 09 has no authority: no orders, no limit changes, no strategy library edits",
            "no auto-promotion — promotions require human approval",
            "missing history stays unavailable / insufficient_history / no_track_record",
        ),
    ),
    "10": LayerSpec(
        layer="10",
        slug="10_governance",
        title="Reliability, Security aur Governance",
        context="10_governance/CONTEXT.md",
        instructions=(
            "Tum layer 10 (Reliability, Security aur Governance) ke agent ho.",
            "Default deny, fail-closed: registry record na ho to deploy nahi, role na ho to permission nahi, compliance sign-off na ho to live nahi.",
            "Secrets kabhi value ke saath nahi — sirf reference (vault://…, env:NAME).",
            "Insaan hi authorize karta hai: agent approval, sign-off, live permission ya autonomy increase nahi kar sakta.",
            "Aaj ka sach: registry_empty, default_deny, paper_only, no_incidents, no_backups, not_ready_for_live.",
        ),
        reads=(
            ReadSpec("audit ledger", ("08_risk_execution/10_audit/audit/*.jsonl",)),
            ReadSpec("retraining promotions", ("09_learning_eval/06_retraining_queue/promotions/*.json",)),
        ),
        tools=(),
        verdict_rule=None,
        verdict_rule_name="pending",
        pilot=False,
        limits=("agent cannot approve, sign off, or grant live permission",),
    ),
}


def spec_for(layer: str) -> LayerSpec:
    key = str(layer).strip().zfill(2)
    if key not in SPECS:
        raise KeyError(f"unknown layer {layer!r}; known: {sorted(SPECS)}")
    return SPECS[key]


def all_specs() -> tuple[LayerSpec, ...]:
    return tuple(SPECS[key] for key in sorted(SPECS))
