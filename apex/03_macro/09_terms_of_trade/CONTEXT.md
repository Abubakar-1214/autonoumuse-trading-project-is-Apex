---
title: 03.09 — Trade, Commodity and Terms-of-Trade Intelligence
component: terms_of_trade
layer: 03
status: implemented
updated: 2026-12-18
---

# 03.09 — Trade, Commodity and Terms-of-Trade Intelligence

## Kaam

Commodity/export/import dependence aur terms-of-trade shocks ka har currency par alag asar — universal correlation nahi.

## Reads

| Input | Path |
|---|---|
| Commodity prices | `../../00_acquisition/04_raw_landing/objects/` |
| Trade weights | `../../00_acquisition/01_source_registry/sources/` |

## Does

- Country-specific exposure: net energy importer ya exporter, aur uska size GDP ke hisaab se
- Terms-of-trade shock ka conditional scenario
- Correlation ka regime ke hisaab se badalna dikhana

## Writes

| Output | Path |
|---|---|
| Exposure map | `tot/<country>/<date>.json` |

## Check

- Exposure estimate accuracy
- Out-of-sample response

## Failure modes

| Kya | Rok |
|---|---|
| Ek indicator se poora conclusion | Multi-indicator assessment, confidence lazmi |
| Revised data ko real-time samajhna | Point-in-time vintage; `provider_event_time` aur `received_at` alag |

## Code

| File | Kaam |
|---|---|
| `tot.py` | `TotSpec`, `parse_levels`, `monthly_returns`, `ols`, `rolling_beta`, `stability`, `run` |
| `../../_tools/run_tot.py` | EURUSD + Brent captures se beta history (`tot/<pair>/<commodity>/<date>.json`) |

```
python _tools/run_tot.py --pair EURUSD --commodity brent --date 2026-12-19
```

## Status

`implemented` — **asli data par** (119 overlapping months, 2017-01 … 2026-11):

```
full sample beta   -0.0046   R^2 0.0007
latest 24m beta    -0.0354   R^2 0.059   strength: weak
regime shape:      mixed — beta range [-0.178, +0.058], 5 sign flips / 96 windows
```

### Yeh result uss kahani ko support nahi karta jo sab batate hain

"Euro oil ke saath chalta hai" — 119 maheenon ke monthly data par EURUSD aur Brent ka
beta **−0.005** hai aur R² **0.0007**, yani Brent EURUSD ke monthly movement ka 0.07%
explain karta hai. Aakhri 24 maheenon mein bhi R² 0.059 hai.

Aur sab se zyada ahem: 96 rolling windows mein beta **−0.178 se +0.058** tak jata hai,
5 baar sign badalta hai. Yeh woh cheez hai jo research ne kaha tha — *"commodity-price
correlation ko universal relationship samajhna"* — aur data wahi assumption tor deta hai.

### Yeh component phir bhi kyun zaroori hai

Kyunke ab next time koi "oil barh raha hai, euro girna chahiye" kehta hai, humare
paas us assumption ka naap maujood hai, aur woh kehta hai: is data par aisa koi stable
rishta nahi hai. Jo cheez naapi gayi hai, uska inkaar aasan hai; jo assume ki gayi hai,
woh hamesha sach lagti hai.

### Exposure jaan bujh kar adhoora hai

`exposure.status = association_only` — wajah:

> trade weights and net import shares are not captured, so this is how the pair has
> moved with the commodity, not how exposed the economy is

Euro area net energy importer hai — magar yeh module **yeh claim nahi karta**, kyunke
iske paas import shares nahi hain. Jo cheez capture mein nahi, woh `what_would_change_it`
mein: energy/commodity net import shares by value, export concentration, futures curves.

### Rolling windows kyun

Aik hi beta poori history par fit karna "relationship" nahi, average hai. 24-month
rolling window us relationship ki **apni tareekh** dikhata hai — aur usi se pata chalta
hai ke woh bharosay ke qabil hai ya nahi.
