---
title: 01.02 — Data Quality Validation
component: quality_validation
layer: 01
status: implemented
updated: 2026-12-12
---

# 01.02 — Data Quality Validation

## Kaam

Har incoming record ki completeness, range, consistency aur plausibility check karna. **Ghalat data ko chupke se theek samajh kar model ko dena mana hai** — yehi is component ka poora point hai.

Is layer ka pehla implemented component, kyunki baaki nau iske verdict par faisla karte hain.

## Reads

| Input | Path |
|---|---|
| Raw object | `../../00_acquisition/04_raw_landing/objects/<source-id>/<yyyy>/<mm>/<dd>/<event-id>.json` |
| Object index | `../../00_acquisition/04_raw_landing/index/<yyyy-mm-dd>.jsonl` |
| Source record | `../../00_acquisition/01_source_registry/sources/<source-id>.md` |
| Ruleset | `rulesets/<ruleset>.yaml` |
| Thresholds | `../07_instrument_intel/instruments/<symbol>.yaml` |
| Verdict contract | `../../_shared/contracts/quality-verdict.md` |

## Does

Chaar check families, har record par:

| Check | Kya dekhta hai |
|---|---|
| `completeness` | Kitne observations aaye vs expected; null ratio; expected field maujood hain ya nahi |
| `value_range` | Value trailing band ke andar hai? Band instrument-specific hai, global nahi |
| `consistency` | Do related series aapas mein match karti hain? (e.g. yield vs price inverse) |
| `staleness` | `provider_event_time` se `received_at` tak ka lag publication lag ke andar hai? |

Har check ka result alag likha jata hai. Verdict sirf tab `pass` hota hai jab koi check `fail` na ho.

## Writes

| Output | Path |
|---|---|
| Verdict line | `verdicts/<yyyy-mm-dd>.jsonl` |
| Quarantine record | `quarantine/<source-id>/<event-id>.json` |
| Run report | `logs/<yyyy-mm-dd>.jsonl` |

Quarantine record mein `reason`, `checks`, aur `raw_path` hota hai — raw object delete **nahi** hota.

## Check

- Har landed object ka verdict maujood ho (coverage = 100%)
- False rejection rate naap lo — kitne valid records quarantine hue
- Missed bad data — kitne ghalat records `pass` ho gaye (yeh zyada khatarnaak hai)
- Validation latency — downstream block na ho

## Failure modes

| Kya | Rok |
|---|---|
| Bad tick ko genuine volatility samajhna | Plausibility check + quarantine |
| Valid market shock ko outlier keh kar phenk dena | Threshold instrument-specific; quarantine reversible; ambiguous cases human review |
| Thresholds hardcoded | Ruleset YAML, versioned |
| Verdict ke andar data correct karna | Correction naya record hai, verdict nahi |

## Status

`implemented` — do payload shapes support karta hai, aur ruleset **domain ke hisaab se** chunta hai:

| Ruleset | Domain | Shape |
|---|---|---|
| `macro_daily_v1.json` | `macro` | `observations` (date-keyed) |
| `market_bars_v1.json` | `market` | `bars` (timestamp-keyed) |

Bars par ek extra check hai jo macro series par mumkin nahi: **`ohlc_bounds`** — open aur close dono high/low ke andar hone chahiye. Asli gold data par chal chuka hai:

```
mt5 XAUUSD -> pass (1.0), market.bars.v1
  200 bars, 0 null | values in band | 200 bar times ordered + OHLC ok | lag 0.0d
```

Naya ruleset add karna = ek JSON file. Code chhedne ki zaroorat nahi.
