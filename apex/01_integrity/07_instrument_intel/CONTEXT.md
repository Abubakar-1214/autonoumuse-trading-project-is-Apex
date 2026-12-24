---
title: 01.07 — Instrument and Contract Intelligence
component: instrument_intel
layer: 01
status: implemented
updated: 2026-12-12
---

# 01.07 — Instrument and Contract Intelligence

## Kaam

Currency pairs, quote convention, pip value, lot/contract size, margin, swaps, forwards, NDFs aur options ki **exact mechanics** — deterministic calculators ki shakl mein.

Yeh woh jagah hai jahan ek reversed base/quote poore portfolio ka P&L ulta kar deta hai.

## Reads

| Input | Path |
|---|---|
| Broker contract sheets | `specs/<broker-id>/<symbol>.yaml` |
| Currency conventions | `conventions/<currency>.yaml` |
| Account currency | `account.yaml` |

## Does

- Canonical instrument definition: base, quote, pip size, tick size, contract size
- Pip value calculator — account currency mein, live rate ke saath
- Position sizing: risk amount se lot size
- Swap / rollover rate apply karna (long aur short alag)
- Forward points, NDF fixing, option greeks ke liye conversion
- Symbol aliasing: `EURUSD`, `EUR/USD`, `6E`, `EURUSD.FXCM` — sab ek canonical id

## Writes

| Output | Path |
|---|---|
| Instrument registry | `instruments/<symbol>.yaml` |
| Calculator test vectors | `tests/vectors/<symbol>.json` |
| Conversion audit | `audit/<yyyy-mm-dd>.jsonl` |

## Check

- Calculation test coverage — har calculator ka known-answer test
- Reconciliation errors against broker statement
- Reverse pair test: `EURUSD` ka inverse `USDEUR` se consistent ho
- Account currency conversion round-trip

## Failure modes

| Kya | Rok |
|---|---|
| Base/quote reverse | Known-answer tests + explicit `base`/`quote` fields, guessing nahi |
| Pip value ya contract multiplier ghalat | Broker-specific config, hardcoded default nahi |
| Exotic pair ka pip size galat (JPY = 0.01, baaki 0.0001) | Convention table, per-currency |
| Account currency conversion bhoole | Har calculator ka output account currency mein, ya explicit `in_quote` flag |

## Code

| File | Kaam |
|---|---|
| `instruments.py` | `Instrument`, `RateBook`, `pip_value`, `position_size`, `convert`, `inverted_price`, `known_answer_checks` |
| `instruments/registry.json` | Conventions-only definitions (standard lot, pip size derived from quote currency) |
| `instruments/brokers/exness.json` | Broker ke asli numbers — `XAUUSDm`, 3 digits, 100 oz lot, 5-digit EURUSD |
| `../../_tools/run_intel.py` | Registry + rate book se pip values aur position sizes |

```
python _tools/run_intel.py
python _tools/run_intel.py --account-currency EUR --risk 250 --stop-pips 20
```

**Sab kuch `Decimal` hai, float nahi.** Money arithmetic floats mein drift karti hai, aur drifted pip value hazaaron trades par zarba ho kar ghalat position size bana deta hai.

## Status

`implemented` — asli numbers:

| Pair | Pip size | Pip value (1 lot, USD) | Lots for $100 risk / 20 pip stop |
|---|---|---|---|
| EURUSD | 0.0001 | 10.0000 | 0.5000 |
| USDJPY | 0.01 | 6.6578 | 0.7510 |
| EURJPY | 0.01 | 6.6578 | 0.7510 |
| USDCHF | 0.0001 | 11.3766 | 0.4395 |

Yeh numbers definitions se aate hain, kisi constant se nahi: EURUSD ka pip 10 USD hai kyunki `0.0001 × 100,000`; USDJPY ka 6.66 USD hai kyunki `1000 JPY ÷ 150.20`.

Missing rate par calculator **approximate nahi karta** — `CurrencyRouteMissing` raise karta hai. Jo rate pata nahi, uska jawab guess karna hi woh bug hai jisse bachna hai.
