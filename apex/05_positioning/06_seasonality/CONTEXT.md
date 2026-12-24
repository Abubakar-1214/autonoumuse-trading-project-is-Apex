---
title: 05.06 — Seasonality Intelligence
component: seasonality
layer: 05
status: implemented
updated: 2026-12-19
---

# 05.06 — Seasonality Intelligence

## Kaam

Session, weekday, month, quarter aur holiday patterns ko statistically test karna.

## Reads

| Input | Path |
|---|---|
| EURUSD daily bars (MT5) | `../../tests/fixtures/mt5_eurusd_d1_long.json` |
| Gold daily bars (MT5) | `../../tests/fixtures/mt5_xauusd_d1.json` |
| Trading calendar | `../../01_integrity/08_trading_calendar/` |

## Does

- Chaar pattern families: weekday, month, quarter, month-end window
- Har bucket ka mean (bp), z, p aur per-bucket n
- **Bonferroni correction**: threshold = alpha / tests (24 tests par p < 0.00208)
- **Walk-forward**: sample do hisson mein, dono mein same sign lazmi
- **Cost filter**: effect ek round-trip spread se bara hona chahiye
- Verdict: `persistent_edge` / `in_sample_only` / `below_cost` / `insignificant`

## Writes

| Output | Path |
|---|---|
| Seasonality report | `seasonal/<instrument>/<date>.json` |

## Check

- Out-of-sample stability after costs

## Failure modes

| Kya | Rok |
|---|---|
| Data-mined calendar pattern ko persistent edge samajhna | Bonferroni + walk-forward + cost, teeno lazmi |
| Costs ko ignore karna | `cost_bp` har instrument ka, effect us se compare hota hai |
| Chhote sample par bharosa | `min_observations = 30` per bucket, warna `insignificant` |
| Naya edge "dhoondhna" | Component sirf test karta hai; jo mila woh record mein, jo nahi mila woh bhi |

## Code

| File | Kaam |
|---|---|
| `seasonality.py` | `SeasonalitySpec`, `daily_returns`, `bucket_of`, `z_score`, `two_sided_p`, `bucket_stats`, `walk_forward`, `seasonality_state` |
| `../../_tools/run_seasonality.py` | MT5 daily bars se seasonal report (`seasonal/<instrument>/<date>.json`) |

## Evidence — 2026-12-19

```
EURUSD: 1499 days ['2022-03-03', '2026-12-18'] | 24 tests | threshold p < 0.00208 | cost 1.0bp
    edges: none
XAUUSD: 1499 days ['2022-02-23', '2026-12-18'] | 24 tests | threshold p < 0.00208 | cost 1.5bp
    edges: none
```

**Koi edge nahi mila** — aur yeh nateeja jaan bujh kar aisa hai. 24 comparisons par
Bonferroni threshold p < 0.00208 hai, yani koi bhi pattern jise "significant" kehne ke
liye bohat mazboot hona parta hai. Filter ke bagair jo cheezein "mil jatin" woh yeh hain:

| Pattern | Mean | n | p | Dono halves | Kyun rad hua |
|---|---|---|---|---|---|
| Gold January | +22.0bp | 106 | 0.116 | +8.3 / +35.7 | Bonferroni se nahi guzra |
| Gold Wednesday | +12.1bp | 252 | 0.105 | +11.1 / +13.0 | Bonferroni se nahi guzra |
| Gold Q1 | +12.9bp | 340 | 0.077 | +9.8 / +16.7 | Bonferroni se nahi guzra |
| EURUSD September | −4.8bp | 129 | 0.207 | −9.6 / −1.7 | Bonferroni se nahi guzra |

Gold ka **January effect** isi table ki sab se ahem line hai: +22bp ka mean, 106 hafte,
dono halves mein positive (+8.3 aur +35.7). Agar sirf p-value dekh kar 0.20 ko "almost
significant" keh dete, to yeh "January effect" trade ban jata — magar 24 tests mein se ek
pattern ka p = 0.116 hone ka matlab hai ke **aisa pattern accident se aana normal hai**.
Isi liye correction pehle hai, kahani baad mein.

Aur yeh bhi likha hua hai: agar koi effect cost se chhota ho to woh `below_cost` hai, chahe
statistically significant ho — 1bp ka edge EURUSD par 1bp spread ke saamne edge nahi hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Session / intraday seasonality | M1 capture sirf 200-300 bars ka hai — us par koi test nahi |
| Holiday calendar effects | Trading calendar connector se series nahi aayi |
| Vol/spread seasonality | Sirf price returns test hue; spread series capture nahi hui |
| Machine-learned patterns | Sirf fixed, testable buckets — overfitting ka darwaza band |

## Status

`implemented` — 21 tests. Do tests asli behaviour pin karte hain: ek planted Wednesday
effect ko **find** hona chahiye (warna filter sab kuch maar dega), aur pure noise par
**kuch nahi** milna chahiye. Ek off-by-one test bug bhi pakda gaya: synthetic series
ka pehla return agle din ka hota hai, is liye planted effect ek din shift ho raha tha.
