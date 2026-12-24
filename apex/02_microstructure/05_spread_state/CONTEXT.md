---
title: 02.05 — Bid-Ask and Spread State Intelligence
component: spread_state
layer: 02
status: implemented
updated: 2026-12-18
---

# 02.05 — Bid-Ask and Spread State Intelligence

## Kaam

Quoted aur effective spread ko session, volatility, venue aur instrument ke mutabiq monitor karna.

## Reads

| Input | Path |
|---|---|
| Bars with spread | `../../00_acquisition/04_raw_landing/objects/mt5/...` |
| Instrument spec (digits, point) | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` |
| Session calendar | `../../01_integrity/08_trading_calendar/` |

## Does

- Quoted spread ko **price units** mein badalna (points × point size), sirf points mein na chhodna
- Session ke hisaab se distribution: Asia / London / New York / overlap
- Widening detection: current spread vs us session ka baseline
- Expected spread cost per round trip, aur usse position sizing par asar

## Writes

| Output | Path |
|---|---|
| Spread state | `spread/<instrument>/<date>.jsonl` |

## Check

- Spread forecast error
- Realized spread paid vs expected
- Har session ka baseline maujood ho — global average kaafi nahi

## Failure modes

| Kya | Rok |
|---|---|
| Mid-price par backtest karna aur spread cost ignore karna | Executable bid/ask lazmi; spread distribution realistic |
| Points ko pips samajhna | Point size instrument spec se; EURUSDm par 1 pip = 10 points |
| Global average spread use karna | Session-specific baseline |

## Code

| File | Kaam |
|---|---|
| `spread.py` | `SpreadSpec`, `spread_price`, `spread_bps`, `round_trip_cost`, `analyse`, `cost_table` |
| `../../_tools/run_spread.py` | Broker spec + bars se spread report |

```
python _tools/run_spread.py --instrument XAUUSD --fixture tests/fixtures/mt5_xauusd_m1.json
```

## Status

`implemented` — **asli 200 gold bars par chala hua** (2026-12-18, London session):

```
XAUUSDm   200 bars
spread:   200 points = 0.200 USD = 0.549 bps   (constant, 0 widenings)
cost:     $20.00 per lot round trip
          $0.20 @ 0.01 lot | $2.00 @ 0.1 lot | $20.00 @ 1 lot
```

Yeh woh number hai jo mid-price backtest chhupa deta hai. Ek strategy jo mid par
0.5 bps ka edge dikhati hai, gold par 1 lot ki trade mein **spread usi edge ko
kha jata hai** — 0.549 bps cost, 0.549 bps edge, net zero.

Session baselines global average se alag hain, aur session label market hours se
gate hota hai: Saturday dopahar 13:00 UTC London ke wall-clock window mein aata
hai magar market band hai, isliye woh `off_session` hai. Yeh gate na ho to
weekend bars chup chaap London ki baseline mein ghus jate hain — aur woh bug
tests ne pakra, code mein nahi tha.
