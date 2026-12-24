---
title: 02.07 — Price Discovery Intelligence
component: price_discovery
layer: 02
status: implemented
updated: 2026-12-18
---

# 02.07 — Price Discovery Intelligence

## Kaam

Identify karna ke kis venue ya instrument mein price information **pehle** reflect hoti nazar aati hai.

## Reads

| Input | Path |
|---|---|
| Synchronised multi-venue data | `../../01_integrity/03_time_alignment/timeline/<date>.jsonl` |
| Cross-feed divergence | `../../01_integrity/06_cross_feed_recon/divergence/<date>.json` |

## Does

- Lead-lag estimate venues ke beech
- Rolling windows — leadership permanent nahi hoti
- Regime segmentation: session ke hisaab se leadership badalti hai

## Writes

| Output | Path |
|---|---|
| Lead-lag map | `leadlag/<date>.json` |

## Check

- Out-of-sample lead-lag stability
- Kya estimate rolling window badalne par palat jata hai

## Failure modes

| Kya | Rok |
|---|---|
| Correlation ko causation samajhna | Causal caution lazmi; sirf temporal ordering |
| Leadership ko permanent samajhna | Rolling tests, regime segmentation |

## Code

| File | Kaam |
|---|---|
| `discovery.py` | `DiscoverySpec`, `lead_lag`, `hasbrouck_share`, `preconditions`, `analyse`, `run` |
| `../../_tools/run_discovery.py` | Broker D1 vs ECB fixing se pairs bana kar likhta hai (`leadlag/<date>.json`) |

```
python _tools/run_discovery.py --date 2026-12-18
```

## Status

`implemented` — **machinery poori, magar aaj jawab nahi**:

```
pair:       broker_vs_ecb_fixing::EURUSD
dates:      50 overlapping (broker D1 close vs ECB 14:15 CET fixing)
tradable:   1 venue
verdict:    insufficient_venues
blockers:   [insufficient_venues, insufficient_resolution, insufficient_observations]
answered:   0 of 1 pairs
```

### Yeh 'incomplete' nahi, sahi jawab hai

Lead-lag ka sawaal tabhi banta hai jab **do tradable venues** hon aur data **intraday**
ho. Aaj gold par ek hi venue hai (topology map dekho), aur EURUSD ka doosra price ek
**daily fixing** hai. Do daily series me se koi yeh nahi bata sakti ke pehle kaun hila —
dono usi din ka average hain. Daily data par lead-lag nikalna correlation ko causation
samajhne wali ghalti hai, jo contract ne khud mana kiya hua hai.

Isliye component apne preconditions khud check karta hai aur teeno blockers **saath**
report karta hai (pehla nahi, teeno), taake pata rahe kitni cheezein kam hain.

### Machinery proven hai — tests se, claim se nahi

Synthetic intraday data par jisme B, A ko ek step peeche follow karta hai:

```
best_lag = +1  ->  verdict a_leads   (corr > 0.5)
ulta plant karo ->  best_lag = -1  ->  verdict b_leads
```

Yani jis din doosra intraday feed aayega, jawab bina naye code ke aa jayega. Aaj koi
number invent nahi kiya gaya.

### Information share par imandari

`hasbrouck_share()` simplified Gonzalo-Granger split deta hai, magar:

- Constant series ka share **None** hai — "100% A se aaya" kehna fabrication hota
- Value 0 ya 1 par clamp ho to `clamped: true` — clamped number result nahi, warning hai
- `method` aur `note` har output me: *"unidentified without intraday data; treat as bounds, not a measurement"*

### Jo is component ko chahiye

1. Usi instrument ke liye do tradable venues
2. Dono se intraday observations (M1 behtar)
3. Kam az kam 100 overlapping returns
