---
title: Agno Agent Layer — orchestration aur judgment
component: agents
layer: agents
status: pilot
updated: 2026-12-24
---

# Agno Agent Layer

## Kaam

10 deterministic layers ke **upar** Agno ka orchestration layer: ek fixed **Workflow**
(decision cycle) jiske steps deterministic layer outputs padhte hain, aur jahan
judgment chahiye wahan ek chhota **typed Agent**. Arithmetic, validation, risk aur
execution yahan nahi — woh apni layers mein pure Python rehte hain.

Design spec: [DESIGN.md](DESIGN.md). Har layer ka apna Agent — architecture, roster, orchestration,
runtime aur build order: [ARCHITECTURE.md](ARCHITECTURE.md). Research: `../../docs/agno-layer-research.md`.

## Reads

| Input | Path |
|---|---|
| Forecast + calibration (06.09) | `../06_forecasting/09_calibration/calibration.py` — `forecast_state` |
| Uncertainty + abstention policy (06.10) | `../06_forecasting/10_abstention/abstention.py` — `abstention_state` |
| Trade intent (07.10, agar maujood ho) | `../07_strategy/10_decision_gate/decision/<instrument>/<date>.json` |
| Daily bars (default) | `../tests/fixtures/mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json` |
| Record envelope | `../_shared/records.py` |

## Does

- **Workflow `decision_cycle`** (`decision_cycle.py`): `observe` → `review` → `gate` →
  `decide` → audit brief. Gate `stop=True` par `decide` nahi chalta.
- **Agent A-07 Abstention Reviewer** (`reviewer.py`): evidence packet par typed
  `AbstentionReview` deta hai. Advisory — gate override guardrail se block hota hai.
- **Guardrails** (`guardrails.py`): deterministic gate pin, `narrative_only` claims
  scored nahi.
- **Runtime** (`runtime.py`): Agno availability, model env (`APEX_AGENT_MODEL`), dry-run.
- **Dry-run:** koi model / key na ho to wahi schema deterministic reviewer bharta hai,
  koi network call nahi.
- **Per-layer agents** (`layer_specs.py`, `layer_agent.py`, `run_layer_agent.py`): ek agent
  per layer (00–10) — layer CONTEXT se instructions, layer Reads se inputs, layer ke
  `_tools/run_*.py` deterministic tools, output `apex.layer.agent_report/v1`. Pilot: 06 aur
  09. Design: [LAYER_AGENTS.md](LAYER_AGENTS.md).

## Writes

| Output | Path |
|---|---|
| Decision brief (`apex.agents.decision_brief/v1`) | `agents/records/decision_brief/<pair>/<date>.json` |
| Layer agent report (`apex.layer.agent_report/v1`) | `<layer_slug>/agent/report/<date>.json` (pilot: `06_forecasting/agent/report/2026-12-24.json`, `09_learning_eval/agent/report/2026-12-30.json`) |

## Check

```
python _tools/run_decision_cycle.py --date 2026-12-20 --pair EURUSD
python -m unittest tests.test_agents
```

## Failure modes

| Kya | Rok |
|---|---|
| Agent gate ka `no_trade` badal de | `enforce_deterministic_gate` |
| Schema se bahar output | Pydantic validation → dry-run fallback |
| 07.10 record missing | fail-closed `no_trade` |
| Provider down | dry-run, naya position nahi |
| Layer 08 mein LLM | woh layer is folder ko import nahi karti |

## Status

`pilot` — decision cycle workflow + A-07 Abstention Reviewer dry-run mein chalte hain;
model live chalane ke liye `APEX_AGENT_MODEL` aur provider key chahiye.
