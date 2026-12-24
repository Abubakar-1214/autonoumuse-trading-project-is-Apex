---
title: 02.10 — Market Integrity and Anomaly Intelligence
component: integrity_anomaly
layer: 02
status: implemented
updated: 2026-12-18
---

# 02.10 — Market Integrity and Anomaly Intelligence

## Kaam

Abnormal price/quote patterns, disorderly conditions aur suspicious activity indicators flag karna. **Yeh legal accusation engine nahi hoga** — yeh sirf kehta hai ke kuch ajeeb hua, aur evidence deta hai.

## Reads

| Input | Path |
|---|---|
| Aligned timeline | `../../01_integrity/03_time_alignment/timeline/<date>.jsonl` |
| Quality verdicts | `../../01_integrity/02_quality_validation/verdicts/<date>.jsonl` |
| Cross-feed divergence | `../../01_integrity/06_cross_feed_recon/divergence/<date>.json` |
| Calendar | `../../01_integrity/08_trading_calendar/` |

## Does

- Gaps, spread spikes, zero-volume bars, impossible wicks detect karna
- Har alert ke saath evidence packet: kaun se bars, kya values, kis session mein
- Neutral labels — `unusual`, `disorderly`, `unexplained`. Kabhi `manipulation` nahi
- Conservative trade-pause trigger, sirf extreme cases par

## Writes

| Output | Path |
|---|---|
| Anomaly alerts | `alerts/<date>.jsonl` |
| Evidence packets | `evidence/<date>/<alert-id>.json` |

## Check

- Detection precision/recall
- Alert resolution time
- False accusation rate — yeh zero hona chahiye

## Failure modes

| Kya | Rok |
|---|---|
| False accusation | Neutral labels + human review |
| Real disorder ko miss karna | Rolling thresholds, session-aware baselines |
| Alert bina evidence ke bhejna | Evidence packet lazmi |

## Code

| File | Kaam |
|---|---|
| `anomaly.py` | `Thresholds`, `detect`, `evidence_packet`, `trade_pause`, `assert_no_accusation`, `evaluate`, `run` |
| `../../_tools/run_anomaly.py` | Bars se alerts + evidence files |

```
python _tools/run_anomaly.py --instrument XAUUSD --fixture tests/fixtures/mt5_xauusd_m1.json
```

## Status

`implemented` — **asli 200 gold bars par chala hua** (2026-12-18):

```
detectors:  time_gap  stale_price  spread_spike  impossible_wick
            zero_tick_volume  duplicate_timestamp  out_of_order  gap_cluster
alerts:     1 of 200 bars  ->  impossible_wick, disorderly, warn
            13:20 UTC, London session
            range 7.867 USD = 3.55x the median bar, body sirf 36% of the range
pause:      false  (sirf fully-retraced wick pause karta hai; yeh retraced nahi hua)
accusation: 0.0, agents_named: 0
```

### Do cheezein jo sirf asli data ne sikhayin

**`real_volume` har bar par zero hai.** Broker ke FX aur metal bars par koi central
tape nahi hota, is liye real volume structurally zero hai — 200 mein se 200 bars.
"Zero volume" ko `real_volume` par detect karna 200 mein se 200 bars par alert
lagata, yani 100% false accusation rate, aur woh bhi sab se zyada confident tone
mein. Detector `tick_volume` par chalta hai, aur test is trap ko pin karta hai.

**Weekend ka gap, gap nahi hai.** Jis gap ke andar market kabhi khula hi na ho,
woh calendar hai. Yeh check na ho to har itwaar raat ko ek alert aata hai, aur jo
system har hafte rota hai usko koi nahi sunta. Isi ka ulta bhi test hai: agar
Sunday 22:00 UTC par market khula aur bars Monday 08:00 se aaye, to woh **asli**
gap hai aur alert hona chahiye.

### Jo yeh module jaan bujh kar nahi karta

- Cause nahi batata (news, stop hunt, fat finger, broken feed — M1 OHLCV se pata nahi chalta)
- Kisi participant ka naam nahi leta
- Legal language use nahi karta; `assert_no_accusation` har label aur har detail ko
  forbidden terms ke against scan karta hai aur violation par exception deta hai
