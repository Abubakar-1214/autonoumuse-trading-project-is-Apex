---
title: 04.03 — FX Forward and Swap Intelligence
component: fx_forward
layer: 04
status: implemented
updated: 2026-12-19
---

# 04.03 — FX Forward and Swap Intelligence

## Kaam

Forward points, swap implied yield aur roll cost ka analysis — carry ka asli hisaab.

## Reads

| Input | Path |
|---|---|
| Broker swap terms (MT5 `symbol_info`) | `../../tests/fixtures/mt5_swaps.json` |
| Euro short-term rate (ECB `EST`) | `../../tests/fixtures/ecb_estr_daily.csv` |
| USD money-market rate (FRED SOFR) | `../../tests/fixtures/fred_sofr.json` |
| Forward points | abhi koi source nahi |

## Does

- Broker swap points → per-night aur annualised percent (point aur pip alag rakhe jate hain)
- Rate differential se **expected** carry aur us se **deviation** (basis points mein)
- Verdict: `carry_matches` / `broker_markup` / `carry_asymmetric` / `no_rate_benchmark`
- UIP warning har record mein — forward premium ko expected depreciation na samajhna

## Writes

| Output | Path |
|---|---|
| Forward/carry state | `forward/<pair>/<date>.json` |

## Check

- Forward-implied rate reconstruction

## Failure modes

| Kya | Rok |
|---|---|
| Broker swap ko interbank forward points samajhna | `limits.broker_not_interbank` + `forward_points.available = false` |
| Forward premium ko expected depreciation samajhna | `uip.warning` aur `uip.measured = false` |
| Point ko pip samajhna | `point_is_not_a_pip` flag, aur `limits.point_size` |
| Swap markup ko CIP basis samajhna | `limits.markup`: dono alag nahi kiye ja sakte |
| Triple swap din bhoolna | `rollover_3days` record mein |

## Code

| File | Kaam |
|---|---|
| `forward_carry.py` | `CarrySpec`, `parse_estr`, `swap_terms`, `expected_long_carry`, `deviation`, `verdict`, `carry_state` |
| `../../_tools/run_carry.py` | MT5 swaps + €STR + SOFR se carry state (`forward/<pair>/<date>.json`) |
| `../../_tools/capture_swaps.py` | Broker swap terms ko fixture mein dump karna |

## Evidence — 2026-12-19

```
EURUSD: swap long -5.7pt (-1.95%/yr) | short +0.0pt (+0.00%/yr)
        expected long -1.59%/yr (€STR @ 2026-12-17 vs SOFR @ 2026-11) -> deviation -36.4bp
        verdict carry_asymmetric: swap do taraf barabar nahi — ek side par carry poora nahi milta
XAUUSD: swap long -468.3pt (-4.67%/yr) | short +0.0pt (+0.00%/yr)
        verdict no_rate_benchmark: metal carry storage aur lease ka function hai — sirf rate differential nahi
```

Yeh record us cheez ko naapta hai jo **hamare account par rozana lagti hai**, aur nateeja
aasan nahi hai:

EUR long karne par swap **−1.95%/yr** lagta hai, jabke rates (€STR 2.443% vs SOFR 4.03%)
sirf **−1.59%/yr** ka differential dete hain. Yani broker **36bp/yr** zyada leta hai.
Aur short side par swap **0.00** hai — jabke rates ke hisaab se short EURUSD par
**+1.59%/yr** milna chahiye tha. Yani short side par poora carry **gayab** hai (deviation
−159bp). Isi liye verdict `carry_asymmetric` hai, `broker_markup` nahi: markup 36bp ka
hota to `broker_markup` hota, magar yahan ek taraf ka carry bilkul zero hai.

Iska trading matlab seedha hai: koi bhi "positive carry" strategy jo EUR long rakh kar
expected carry par bharosa kare, woh 36bp underestimates karti hai; aur jo EUR short rakh
kar carry kamane ki soch rahi ho, usay is broker par **kuch nahi milta**.

Gold ka swap **−4.67%/yr** hai, magar uske liye rate benchmark **nahi** hai — metal carry
storage aur lease ka function hai, sirf rate differential nahi. Is liye verdict
`no_rate_benchmark` hai, koi jhoota deviation nahi.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Interbank forward points (1W/1M/3M/1Y) | Koi approved source nahi — `forward_points.available = false` |
| Forward-implied rate differential | Rates se ata hai, forward points se nahi; farq record mein likha hai |
| CIP deviation vs broker markup ka alag alag naap | Dono ek hi number mein mile hue hain |
| UIP ka test (carry vs realised depreciation) | Long panel aur realised returns chahiye — `uip.measured = false` |

## Status

`implemented` — 22 tests, jin mein 6 asli captures par (`TestRealCapture`). Component ka
**swap leg** pura hai; **forward leg** source ke bagair `unavailable` hai aur yeh farq
record ke andar likha hai, chhupaya nahi.
