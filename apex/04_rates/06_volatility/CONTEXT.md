---
title: 04.06 — Volatility and Jump-Risk Intelligence
component: volatility
layer: 04
status: implemented
updated: 2026-12-19
---

# 04.06 — Volatility and Jump-Risk Intelligence

## Kaam

Realized volatility, jump detection aur vol regime — humare apne price data se.

## Reads

| Input | Path |
|---|---|
| EURUSD daily bars (MT5 `EURUSDm`) | `../../tests/fixtures/mt5_eurusd_d1_long.json` |
| Gold daily bars (MT5 `XAUUSDm`) | `../../tests/fixtures/mt5_xauusd_d1.json` |
| VIX — sirf reference ke tor par | `../../tests/fixtures/fred_vix.json` |

## Does

- Realized vol: 21-din aur 63-din, annualised (√252), apni rolling history ke percentile ke saath
- Regime: `calm` / `normal` / `elevated` / `stressed` — isi capture ke quantiles par
- Expansion: short vol / long vol ratio (`expanding` / `steady` / `contracting`)
- Jump detection: **local** sigma par z > 4, saath mein jumps ka variance share

## Writes

| Output | Path |
|---|---|
| Vol state | `vol/<instrument>/<date>.json` |

## Check

- Vol forecast error
- Jump classification

## Failure modes

| Kya | Rok |
|---|---|
| Realized ko forecast samajhna | `limits.forecast`: "yeh realized vol hai, forecast nahi" |
| VIX ko FX implied vol samajhna | `implied.available = false` + `reference_note` |
| Poore sample ki sigma se jump test | Local window (21) sigma, is liye ek bara move agla jump chhupa nahi sakta |
| Sirf vol dekhna, jump risk na dekhna | `share_of_variance` — do market same vol, different tail |
| Absolute thresholds | Regime isi capture ke quantiles par hai |

## Code

| File | Kaam |
|---|---|
| `volatility.py` | `VolSpec`, `closes`, `log_returns`, `annualised`, `rolling_vol`, `quantile`, `regime`, `expansion`, `detect_jumps`, `vol_state` |
| `../../_tools/run_vol.py` | MT5 daily bars se vol state (`vol/<instrument>/<date>.json`) |

## Evidence — 2026-12-19

```
EURUSD: vol 6.508% (21d) vs 5.462% (63d) | normal p0.55 | steady x1.192
        jumps 9 (1.51/yr, z>4.0) carrying 8.0% of variance
        biggest 2024-11-06 -1.85% (z -6.35)
XAUUSD: vol 26.177% (21d) vs 24.535% (63d) | elevated p0.89 | steady x1.067
        jumps 13 (2.19/yr, z>4.0) carrying 16.3% of variance
        biggest 2025-12-29 -4.01% (z -6.62)
```

Do cheezein isme ahem hain.

Pehli: **jump risk aur vol ek cheez nahi hain.** EURUSD ka vol 6.5% hai aur gold ka
26.2% — yeh to pata tha. Asli farq `share_of_variance` mein hai: EURUSD ke saare
movement ka **8%** 9 din se aata hai, gold ka **16.3%** 13 din se. Yani gold mein
"normal din" ka koi matlab kam hai — risk ka aadha hissa chand dinon mein rehta hai.
Position sizing jo sirf vol dekhti hai, gold par is hisse ko miss karti hai.

Doosri: EURUSD ka sab se bara jump **2024-11-06 (−1.85%, z −6.35)** hai — US election ke
agli subah. Yeh woh cheez hai jo calendar se pehle pata thi, magar magnitude se nahi.
Isi liye `_tools/run_calendar` ka event calendar is ke saath padha jata hai, akela nahi.

Aur `implied.available = false` — FX options ka source nahi hai, is liye variance risk
premium (implied minus realized) **compute nahi hota**, na hi VIX se borrow kiya jata
hai. VIX sirf reference field mein jata hai, `reference_note` ke saath ke woh equity vol
hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| FX implied vol / risk reversal / butterfly | Koi approved options source nahi — `04_options_surface` bhi isi wajah se blocked hai |
| Variance risk premium | Implied ke bagair mumkin nahi |
| Intraday path / overnight gap analysis | Daily bars; M1 capture sirf 200-300 bars ka hai |
| Vol forecast model (GARCH / HAR) | Realized vol aur regime tak mehdood; forecast jaan bujh kar nahi |

## Status

`implemented` — 21 tests, jin mein 6 asli MT5 captures par (`TestRealCapture`). Ek test
pin karta hai ke jump test **local** ho: do outliers ke darmiyan 30 normal din, dono
pakde jayen — warna poore sample ki sigma par pehla jump doosre ko chhupa deta.
