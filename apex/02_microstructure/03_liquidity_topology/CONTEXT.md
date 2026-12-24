---
title: 02.03 — Liquidity Topology Intelligence
component: liquidity_topology
layer: 02
status: implemented
updated: 2026-12-18
---

# 02.03 — Liquidity Topology Intelligence

## Kaam

Venues, dealers, RFQ systems, central limit order books, single-dealer platforms aur internal liquidity pools ka network model banana.

## Reads

| Input | Path |
|---|---|
| Venue metadata | `venues/<venue-id>.yaml` |
| Execution reports | `../../01_integrity/03_time_alignment/timeline/<date>.jsonl` |
| Provider coverage | `../../00_acquisition/01_source_registry/sources/` |

## Does

- Liquidity network map: kaun kahan se liquidity deta hai
- Access/coverage profile: hum kis tak pohnch sakte hain, kis tak nahi
- Har edge par `observed` ya `assumed` label

## Writes

| Output | Path |
|---|---|
| Liquidity map | `map/<date>.json` |

## Check

- Venue coverage percentage
- Routing outcomes vs expectation
- Topology freshness — map kitna purana hai

## Failure modes

| Kya | Rok |
|---|---|
| Hidden/internalised liquidity ko visible samajhna | Coverage limitation explicitly record |
| Ek venue ke quotes ko poora market samajhna | Multiple venues, ya `single_venue` label |

## Code

| File | Kaam |
|---|---|
| `topology.py` | `parse_front_matter`, `load_sources`, `load_venues`, `coverage`, `freshness`, `hidden_liquidity`, `build` |
| `venues/<venue-id>.json` | Venue metadata — `exness` (tradable), `ecb` (reference only) |
| `../../_tools/run_topology.py` | Map likhta hai (`map/<date>.json`) |

```
python _tools/run_topology.py --instruments XAUUSD,EURUSD --date 2026-12-18
```

## Status

`implemented` — **asli source registry, broker spec aur landed objects par** (2026-12-18):

```
XAUUSD: 1 tradable venue (exness) | 0 independent | single_dealer_only
EURUSD: 1 tradable venue (exness) | reference only: ecb | single_dealer_only
coverage:  0 of 2 instruments ke paas ek se zyada tradable venue
hidden:    exness ka internalisation unknown (0.5 share)
freshness: exness 0 din | ecb 5 din
```

### Yeh map jo batata hai, woh aaram-deh nahi hai

**Hum ek market nahi, ek counter-party ke saath trade karte hain.** Gold aur euro dono
par hamara `exness` hi liquidity deta hai aur wohi doosri side hota hai
(`dealer_role: principal_counterparty`). Yani humara "market data" usi ka apna book hai
jiske against hum trade karte hain. Jo flow uske andar internalise hota hai, woh kabhi
asar-market tak pohnchta hi nahi — magar hamare models us price par fit hote hain.

`EURUSD` par ek doosra price hai — ECB ka 14:15 CET fixing — **magar woh tradable nahi
hai** (`tradable: false`). Us se hum compare kar sakte hain (Layer 01 ka cross-feed recon
wahi karta hai), us par trade nahi kar sakte. Coverage isi wajah se **0.0** hai, aur
yeh number imandari se 0 hai, kisi kami se nahi.

### Do rules jo code mein enforce hain

1. **Har edge par `observed` ya `assumed`.** `observed` ka matlab hai ke us venue se us
   instrument ka data **land ho chuka hai** (`objects/<source>/<yyyy>/<mm>/<dd>/`). Sirf
   document ke bharose par koi edge observed nahi banta. Aaj `exness` ke dono instruments
   `observed` hain (2026-12-18 ka landing); `ecb` `assumed` hai — us se live fetch hua tha
   magar object land nahi hua, is liye woh audit-able nahi.
2. **Chhupi liquidity ko `unknown` likha jata hai, zero nahi.** `internalisation: unknown`
   ka matlab hai ke hum nahi jaante, aur coverage ek **floor** hai — estimate nahi.

### Yeh map kya nahi hai

- Interbank liquidity ka view
- Un venues ki ginti jin tak hum pohnch nahi sakte
- Chhupi depth ka andaza

### Iska seedha nateeja agle component par

`07_price_discovery` ko **do live intraday venues** chahiye. Aaj ek hi hai. Isliye woh
component apni machinery ke saath likha jayega magar `insufficient_venues` verdict ke
saath — doosra intraday feed milne tak woh sach mein kuch nahi keh sakta.
