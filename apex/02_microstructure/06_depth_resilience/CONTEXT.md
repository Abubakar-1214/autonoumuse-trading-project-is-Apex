---
title: 02.06 — Depth and Resilience Intelligence
component: depth_resilience
layer: 02
status: implemented
updated: 2026-12-18
---

# 02.06 — Depth and Resilience Intelligence

## Kaam

Available depth, liquidity replenishment aur price impact ke baad market ki recovery estimate karna — **jab depth data available ho**.

## Reads

| Input | Path |
|---|---|
| Order-book snapshots | `../../00_acquisition/04_raw_landing/objects/<source-id>/...` |
| Quote updates | `../../01_integrity/03_time_alignment/timeline/<date>.jsonl` |
| Venue coverage | `../03_liquidity_topology/map/<date>.json` |

## Does

- Depth profile per venue
- Recovery time: bara move ke baad spread kab normal hua
- Missingness indicator — kitne snapshots aaye, kitne nahi

## Writes

| Output | Path |
|---|---|
| Depth profile | `depth/<venue>/<date>.json` |

## Check

- Depth estimate error
- Recovery-time accuracy

## Failure modes

| Kya | Rok |
|---|---|
| Incomplete book ko full-market depth samajhna | Venue-specific depth + missingness indicator |
| Depth na hone par bhi depth ka number dena | `unavailable` ek valid jawab hai |

## Code

| File | Kaam |
|---|---|
| `resilience.py` | `ResilienceSpec`, `series`, `widenings`, `quote_gaps`, `resilience`, `run` |
| `../../_tools/run_resilience.py` | Tick capture se records (`resilience/<date>.jsonl`) |

```
python _tools/run_resilience.py --fixture tests/fixtures/mt5_ticks_live.json
```

## Status

`implemented` — **asli live tick capture par** (2026-12-18, 15 minute, market khula):

```
depth_available:  false   <- market_book_add ne gold aur EURUSD dono par False diya
measured:         0 symbols (koi widening nahi hui)
untested:         2 symbols

XAUUSDm  2,514 ticks | median spread 200 pts | tick gap p50 112ms, p95 1,229ms, max 3,965ms
EURUSDm    857 ticks | median spread   6 pts | tick gap p50 454ms, p95 4,052ms, max 17,023ms
                            23 stale episodes (2.7% of gaps) — 17 second ki khamoshi
```

### Pehli cheez jo probe ne sabit ki: depth maujood hi nahi hai

Market khula tha (gold ka live tick 3646.31/3646.51, terminal build 6230,
`trade_allowed: true`), aur usi waqt `mt5.market_book_add("XAUUSDm")` ne **False** diya —
EURUSD par bhi. Yani is broker ki feed order-book depth publish hi nahi karti. Yeh "market
band tha" nahi, "data maujood nahi" hai, aur wohi report ke `depth_evidence` mein likha hai.

Tick history bhi gehri nahi: 45 minute ki range par `copy_ticks_range` ne
`(-2, 'Invalid arguments')` diya, 15 minute par 2,514 ticks aa gaye. Yeh bhi limit ke tor par
documented hai.

### Doosri cheez: window bina stress ka tha, is liye verdict `untested` hai

Gold par 15 minute mein spread kabhi 600 points (median ka 3x) se upar nahi gaya. Matlab
**recovery naapi hi nahi gayi**. Score 1.0 aata, magar woh jhoot hota — is liye verdict
`untested` hai aur caveat saaf kehta hai: *"recovery is unmeasured — not perfect. A window
without a stress is not a passing grade"*.

Jo cheez asal mein nazar aayi woh spread nahi, **khamoshi** thi: EURUSD mein 17 second ka gap
aur 2.7% gaps 5 second se lambay. Gold par wahi p95 1.2 second hai. London/NY overlap mein
EURUSD ka 17 second chup rehna us market ki thickness ke baare mein spread se zyada batata hai.

### Score ka tareeqa khula hai, taake us par bahas ho sake

```
score = 0.5 x recovered_share + 0.3 x recovery_speed + 0.2 x freshness
```

Har part alag se report hota hai (`recovered_share`, `median_recovery_ms`, `gaps`), is liye koi
bhi number apne hisson tak trace kar sakta hai. Aur jab episodes zero hon, score verdict nahi
banta.

### Jo yeh component daawa nahi karta

- Depth, queue position, ya hidden liquidity ka andaza — inka koi data nahi
- "Market deep hai" — sirf "is window mein stress nahi aaya"
- Bar data se yeh sab — M1 bars tick-level recovery dekh hi nahi sakte, isi liye ticks par chalta hai
