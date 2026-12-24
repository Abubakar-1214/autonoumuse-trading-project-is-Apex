---
title: 04.01 — Yield-Curve and Term-Premium Intelligence
component: yield_curve
layer: 04
status: implemented
updated: 2026-12-19
---

# 04.01 — Yield-Curve and Term-Premium Intelligence

## Kaam

Short aur long government yields, curve slope, real yields aur inflation expectations ko alag alag rakh kar curve ki halat batana — nominal yield ko seedha currency-positive na samajhna.

## Reads

| Input | Path |
|---|---|
| Nominal yields (FRED, monthly end-of-period) | `../../tests/fixtures/fred_dgs10_monthly.json`, `fred_dgs2_monthly.json` |
| Real yield aur breakeven (FRED) | `../../tests/fixtures/fred_dfii10_monthly.json`, `fred_t10yie_monthly.json` |
| Euro-area AAA spot rates (ECB `YC`) | `../../tests/fixtures/ecb_10y.csv`, `ecb_2y.csv` |
| Macro state | `../../03_macro/01_macro_state/` |

## Does

- Curve slope (10y - 2y), shape (inverted / flat / normal / steep) aur level
- Nominal yield ko **real** aur **breakeven** mein torna — dono ka currency matlab mukhtalif hai
- 3-period change, level aur slope dono ka
- Driver attribution: long end kyun hila — real yields se ya inflation expectations se
- Do currency ke curve ka differential (10y spread, slope farq)

## Writes

| Output | Path |
|---|---|
| Curve state | `curve/<currency>/<date>.json` |

## Check

- Curve data quality
- Conditional FX explanatory value

## Failure modes

| Kya | Rok |
|---|---|
| Nominal move ko seedha currency-positive samajhna | Real yield / breakeven decomposition |
| Correlation ko permanent samajhna | Rolling windows aur regime segmentation |
| Implied/forward numbers ko forecast samajhna | Context aur risk evidence ke tor par label karna |
| Government yield ko risk-free samajhna | `limits.curve_source` har record mein likha hai |

## Code

| File | Kaam |
|---|---|
| `yield_curve.py` | `CurveSpec`, `parse_levels`, `latest`, `change`, `shape`, `decompose`, `driver`, `curve_state`, `relative` |
| `../../_tools/run_curve.py` | FRED + ECB captures se USD/EUR curve (`curve/<currency>/<date>.json`) |

## Evidence — 2026-12-19

```
USD: 10y 4.93 | 2y 4.74 | slope +0.190 (flat) | driver real_yield
     real 2.78 + breakeven 2.15 = 4.93 (residual 0.0)
EUR: 10y 3.214 | 2y 2.969 | slope +0.245 (flat) | driver unchanged
differential: 10y +1.716 pts (USD - EUR), slope difference -0.055
```

Yeh output woh cheez dikhata hai jo sirf nominal yield nahi dikha sakta. Pichhle 3
mahine mein US 10y **+18bp** chala, magar uske andar real yield **+34bp** aur
breakeven **−16bp** — yani long end real rates se upar gaya jabke inflation
expectations **gir rahi** thin. Nominal +18bp dekh kar "inflation ke liye long USD"
kehta to bilkul ghalat hota. Driver attribution (`driver`) isi liye maujood hai:
`nominal_change_bps`, `real_change_bps`, `breakeven_change_bps` teeno record mein
hain, taake claim dobara check ho sake.

Slope par: dono curves **flat** hain (USD +0.19, EUR +0.245) — yani koi bhi curve
recession ka signal nahi de raha, aur curve trade ke liye koi steepness nahi hai.
10y differential **+1.716 pts USD ke haq mein** hai, magar slope farq sirf −0.055
hai — yani farq **level** mein hai, shape mein nahi.

Aur yeh caveat record ke andar likha hai: US Treasuries aur AAA euro-area yields
credit aur liquidity mein mukhtalif hain, is liye `relative()` ka differential
"clean rate spread" nahi hai — `caveat` field usi baat ko rokti hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Term premium (ACM / Kim-Wright) | Model maujood nahi; split **accounting identity** hai (`real + breakeven = nominal`, residual 0.0) |
| OIS curve | OIS source nahi; `limits.curve_source` kehta hai yeh government yields hain |
| EUR ka real/breakeven split | Euro-area real yield aur inflation swap capture nahi hui — `decomposition.available = false` |
| Daily resolution | FRED captures monthly end-of-period hain (71 obs, 2021-01 se) |

## Status

`implemented` — 21 tests, jin mein 6 asli FRED/ECB captures par chalte hain
(`TestRealCapture`). `test_yields_are_rounded_for_comparison` ek asli bug pakadta
hai: ECB CSV 10 decimals deta hai (`3.2139250102`), jo do currencies ke slope
farq ko noise mein badal deta — levels ab 3 decimals par round hote hain.
