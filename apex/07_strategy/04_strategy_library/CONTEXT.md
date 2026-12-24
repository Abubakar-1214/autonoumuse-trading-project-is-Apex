---
title: 07.04 — Strategy Library aur Specification
component: strategy_library
layer: 07
status: scaffolded
updated: 2026-12-24
---

# 07.04 — Strategy Library aur Specification

## Kaam

Har validated composite ko ek **versioned strategy specification** mein badalna: entry
condition, direction, horizon / holding period, exit aur invalidation, cost assumption,
sizing model, universe aur blackout rules. Bina validated hypothesis ke koi strategy
library mein nahi aati.

## Reads

| Input | Path |
|---|---|
| Fused view | `../03_signal_fusion/fusion/<instrument>/<date>.json` |
| Validation result | `../02_research_protocol/validation/<hypothesis_id>/<date>.json` |
| Trading calendar | `../../01_integrity/08_trading_calendar/CONTEXT.md` |
| Cost model | `../06_cost_model/cost/<instrument>/<date>.json` |
| Instrument intel | `../../01_integrity/07_instrument_intel/CONTEXT.md` |

## Does

- Strategy record: `id`, `version`, `hypothesis_ids`, `instrument`, `horizon`, `direction_rule`, `entry_rule` (bar close / next open), `exit_rule` + `max_holding_days`, `invalidation` (price / time / event), `cost_assumption` (from `06_cost_model`), `sizing_model`, `universe`, `blackout` (calendar events), `state` (`active` / `suspended` / `retired`)
- Versioning: rule ya parameter badle to naya `version` — purana record immutable
- `state: active` sirf tab jab `validation.verdict == validated` aur cost assumption maujood ho
- Strategy sirf wahi instruments cover karti hai jo universe mein hain (aaj: EURUSD, XAUUSD — cross-section nahi)
- Retired/suspended strategy library mein rehti hai, delete nahi

## Writes

| Output | Path |
|---|---|
| Strategy spec | `library/<strategy_id>.json` |

## Check

- Har active strategy ka validated hypothesis se link
- Har strategy mein exit aur invalidation maujood
- Cost assumption record mein

## Failure modes

| Kya | Rok |
|---|---|
| Bina validation ke strategy "active" | `validation.verdict == validated` lazmi |
| Exit rule bhoole hue strategy | `exit_rule` + `max_holding_days` lazmi field |
| Parameter badal kar wahi version | version bump; purana immutable |
| Multi-pair strategy ka dawa | universe field; cross-section na hone par flag |
| Blackout (calendar events) ignore | calendar se blackout list |

## Status

`scaffolded` — implementation order: 5.
