---
title: 05.05 — Month-End and Rebalancing Intelligence
component: month_end_rebalance
layer: 05
status: implemented
updated: 2026-12-19
---

# 05.05 — Month-End and Rebalancing Intelligence

## Kaam

Month/quarter end par global portfolio weights badalne se possible currency flow effects estimate karna.

## Reads

| Input | Path |
|---|---|
| S&P 500 monthly (FRED) | `../../tests/fixtures/fred_sp500.json` |
| EURUSD daily bars (MT5) | `../../tests/fixtures/mt5_eurusd_d1_long.json` |
| Calendar | `../../01_integrity/08_trading_calendar/` |

## Does

- Equity-conditioned sawal: month ke dauran equity up gayi, to month-end window mein EURUSD kya kiya
- Beta, dono halves ka beta, mean tail return aur effect (bp)
- Verdict: `equities_up_sell_usd` / `equities_up_buy_usd` / `no_evidence`
- Recent 4 months ka number inspection ke liye

## Writes

| Output | Path |
|---|---|
| Rebalancing pressure | `rebalance/<date>.json` |

## Check

- Event-conditioned forecast calibration

## Failure modes

| Kya | Rok |
|---|---|
| Mechanical rebalancing formula ko guaranteed spot flow samajhna | Verdict `no_evidence` jab sign halves mein na rahe; `limits.hedge_ratio` |
| Flow ko observation samajhna | `limits.unobservable_flow`: flow nazar nahi aata, sirf price ka jawab |
| Seasonality ka duplicate banana | Yahan sirf **equity-conditioned** sawal hai; weekday/month patterns `06_seasonality` mein |
| Ek episode se rule banana | Half-sample sign check |

## Code

| File | Kaam |
|---|---|
| `rebalance.py` | `RebalanceSpec`, `grouped_by_month`, `tail_return`, `month_returns`, `pair_up`, `beta`, `halves_beta`, `rebalance_state` |
| `../../_tools/run_rebalance.py` | S&P + EURUSD bars se rebalance state (`rebalance/<date>.json`) |

## Evidence — 2026-12-19

```
EURUSD as of 2026-12-19 | 57 months ['2022-03', '2026-11'] | tail 3 days
beta -0.018 | halves [-0.031, 0.015] | mean equity +1.01% -> tail FX -0.062% | effect 1.79bp
verdict no_evidence: sign halves mein barqarar nahi
  2026-08 equity +2.62% -> tail EURUSD -0.304%
  2026-09 equity -0.45% -> tail EURUSD -0.451%
  2026-10 equity -0.93% -> tail EURUSD +0.296%
  2026-11 equity -3.10% -> tail EURUSD -0.793%
```

Nateeja: **`no_evidence`** — aur wajah number mein hai. Beta −0.018 hai, yani practically
zero, aur dono halves ka sign mukhtalif (−0.031 aur +0.015). Effect 1.79bp hai jo 1bp cost
se bara hai — magar sign hi barqarar nahi, is liye usay edge kehna galat hoga.

Recent months dikhate hain ke kahani kaisi bikhri hui hai: August mein equity +2.62% aur
tail EURUSD −0.30% (equity up → dollar buying), September mein equity −0.45% aur tail
−0.45% (equity down → dollar strength), October mein equity −0.93% magar tail **+0.30%**.
Yani rebalancing ka mechanical rukh har mahine wohi nahi hota — jo cheez theory mein
"month-end par yeh hoga" kehti hai, woh data mein nahi dikhti.

Isi liye verdict `no_evidence` hai, `equities_up_buy_usd` nahi: agar beta −0.018 ko
"buy USD" keh dete to humne noise ko theory bana diya hota.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Actual rebalancing flows | Nazar nahi aate — sirf price ka jawab |
| Benchmark weights aur hedge ratios | Public nahi; mechanical formula guaranteed flow nahi |
| Quarter-end ka alag window | Abhi sirf month-end; quarter-end ka sample chhota hoga |
| Bond portfolio rebalancing | Sirf S&P 500 use hua; bond index capture nahi hui |

## Status

`implemented` — 17 tests, jin mein 5 asli captures par (`TestRealCapture`). Ek asli bug
bhi pakda: `tail_return` un mahino par crash karta tha jahan bars `tail_days` se kam hon
(bounds off-by-one) — ab window `tail_days + 1` bars se banti hai.
