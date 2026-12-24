---
title: 02.02 — Order-Flow Intelligence
component: order_flow
layer: 02
status: implemented
updated: 2026-12-18
---

# 02.02 — Order-Flow Intelligence

## Kaam

Available transaction aur quote data se aggressive buying/selling pressure aur order imbalance estimate karna.

## Reads

| Input | Path |
|---|---|
| Bars (spread + tick volume) | `../../00_acquisition/04_raw_landing/objects/<source-id>/...` |
| Aggressor flags (agar mile) | `../05_spread_state/spread/<instrument>/<date>.jsonl` |
| Aligned timeline | `../../01_integrity/03_time_alignment/timeline/<yyyy-mm-dd>.jsonl` |

## Does

- Signed-flow estimate: bar ke andar price direction se buy/sell pressure ka andaza
- Tick-rule ya quote-rule proxy — jo bhi available ho, aur **kaun sa use hua woh likho**
- Uncertainty ka interval — ek number nahi, ek range
- `scope` label: `broker_only` / `venue_level` / `aggregated`

## Writes

| Output | Path |
|---|---|
| Flow estimates | `flow/<instrument>/<date>.jsonl` |

## Check

- Flow estimate ki stability — rolling windows mein kitna badalta hai
- Predictive value **after costs** — spread ke baad bhi kuch bachta hai?
- Proxy ka naam aur uski hadd har record mein likhi ho

## Failure modes

| Kya | Rok |
|---|---|
| Broker tick volume ko global volume samajhna | `scope: broker_only` lazmi; multiple proxies |
| Ghalat trade signing | Do teen proxies chalao, disagreement flag karo |
| Point estimate dena jise koi uncertainty na ho | Confidence interval lazmi |

## Code

| File | Kaam |
|---|---|
| `order_flow.py` | `FlowSpec`, `signed_series`, `estimate`, `stability`, `after_costs`, `run` |
| `../../_tools/run_flow.py` | Bars se flow records (`flow/<instrument>/<date>.jsonl`) |

```
python _tools/run_flow.py --instrument XAUUSD --fixture tests/fixtures/mt5_xauusd_m1.json
```

Teen proxies, kyunke ek proxy jhoot bol sakta hai aur usko pata nahi chalega:

| Proxy | Kya dekhta hai |
|---|---|
| `tick_rule` | close pichhle close se upar ya neeche (tie par pichhla sign carry) |
| `clv` | close bar ki apni range mein kahan hai |
| `bvc` | body range ke muqable kitni badi hai |

## Status

`implemented` — **asli 200 gold bars par chala hua** (2026-12-18, 15-minute windows):

```
windows:            14
disagreement_rate:  0.143   (2 of 14 windows: proxies ne opposite direction kahi)
median imbalance:   +0.079
sign_flips:         8 / 13  -> flip_rate 0.615
after costs:        hit_rate 0.308 | gross -1.981 bps | cost 0.549 bps | net -2.53 bps
worth_trading:      false
```

### Yeh number kya kehta hai, aur kya nahi

Yeh **component fail nahi hua** — yeh component ne apna pehla imtihaan pass kiya: woh
apne aap ko trade karne ke qabil nahi kehta. Naive M1 imbalance, jaisa retail
platforms par bechte hain, cost ke baad paisa nahi banata; yeh data us par 30.8%
hit rate deta hai, yani ulta.

Do cheezein isse **nahi** nikalni chahiye:

- 13 windows par koi bhi conclusion statistic nahi hai. 30.8% hit rate noise hai,
  aur isko fade karna bhi galat hoga — same noise ulta bhi chal sakta hai.
- `worth_trading: false` ka matlab "flow useless hai" nahi. Iska matlab hai
  "yeh estimate, is window par, is cost ke against, kuch nahi kama raha".

Jo cheez asli signal de sakti hai woh bars mein nahi hai: MT5 ticks ke saath bid/ask
flags (`COPY_TICKS_ALL`) — usse aggressor side asli mein pata chalti hai, andaaze se
nahi. Woh upgrade `01_integrity/01_market_ingest` ke tick path par hoti hai, yahan
nahi.

### Haddein jo har record mein likhi hui hain

- `scope: broker_only` — broker ka tick count market ka volume nahi hai
- `volume_basis: broker tick count, not market volume`
- `uncertainty.basis: range across three proxies, not a sampling interval` — yeh
  confidence interval nahi hai, yeh teen tareeqon ka phelaav hai
