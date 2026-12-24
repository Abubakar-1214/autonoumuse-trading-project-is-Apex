---
title: 01.06 — Cross-Feed Reconciliation
component: cross_feed_recon
layer: 01
status: implemented
updated: 2026-12-12
---

# 01.06 — Cross-Feed Reconciliation

## Kaam

Different providers ke quotes, spreads aur event records ka aapas mein comparison — **bina yeh maane ke ek feed poore global FX market ko represent karti hai.**

FX mein koi single consolidated tape nahi hai. Yeh component usi haqeeqat ko handle karta hai.

## Reads

| Input | Path |
|---|---|
| Raw market objects | `../../00_acquisition/04_raw_landing/objects/<source-id>/...` |
| Aligned timeline | `../03_time_alignment/timeline/<date>.jsonl` |
| Quality verdicts | `../02_quality_validation/verdicts/<date>.jsonl` |
| Instrument mapping | `../07_instrument_intel/instruments/<symbol>.yaml` |

## Does

- Parallel feeds ko aligned timeline par overlap karna
- Divergence measure karna: same instrument, same waqt, kitna farq
- Tolerance bands **venue ke hisaab se** — interbank aur retail broker ka farq normal hai
- Source reliability profile banana: kaun kis session mein kitna reliable hai
- Alert jab divergence tolerance se bahar jaye

## Writes

| Output | Path |
|---|---|
| Divergence report | `divergence/<yyyy-mm-dd>.jsonl` |
| Source reliability profile | `profiles/<source-id>.json` |
| Alert log | `alerts/<yyyy-mm-dd>.jsonl` |

## Check

- Unexplained divergence rate
- Reconciliation latency
- Source disagreement rate — baseline pata ho taake change detect ho
- Har alert ke saath dono feeds ka raw reference ho

## Failure modes

| Kya | Rok |
|---|---|
| Fragmented venues ka genuine price difference ko data error samajhna | Venue-specific tolerance bands |
| Ek feed ko benchmark maan lena | Koi feed benchmark nahi; sab candidates |
| Timezone mismatch se false divergence | Layer 03 ka aligned timeline lazmi input |
| Alert fatigue | Baseline profile ke against hi alert, raw difference par nahi |

## Code

| File | Kaam |
|---|---|
| `reconcile.py` | `Band`, `reconcile`, `sustained_divergence`, `source_profile`, `provenanced_note` |
| `../../_tools/run_recon.py` | Do saved feeds ko compare karta hai aur divergence report likhta hai |

```
python _tools/run_recon.py --instrument EURUSD \
    --left ecb:tests/fixtures/ecb_eurusd.csv \
    --right mt5:tests/fixtures/mt5_eurusd_synthetic.json
```

## Status

`implemented` — **asli do feeds par chal chuka hai** (2026-12-18):

```
EURUSD    ecb reference rate  vs  mt5 broker daily close
compared: 50    mean divergence: 19.46 bps    max: 86.32 bps
13 of 50 outside the 25 bps band
agreement rate: 0.74
sustained runs: ['2026-11-09' … '2026-11-13']  ← 5 lagataar din, signal: true
```

Worst day: **2026-12-10** — ECB fix 1.0855, broker close 1.07613, farq **86.3 bps** (~9 pips).

## Ek limitation jo saaf likhni zaroori hai

Yeh comparison **do alag waqton** ka hai: ECB rate 14:15 CET par strike hota hai, MT5 D1 bar ka close raat 23:59 (server time) par. Yani jo farq dikh raha hai usme **intraday movement shamil hai**, sirf feed ka farq nahi.

Isliye:
- "13 of 50 dates outside the band" ka matlab yeh nahi ke broker ka feed kharab hai — matlab yeh hai ke us din 14:15 se raat tak EURUSD 25 bps se zyada chala.
- `sustained: true` (Nov 9-13 ka run) bhi isi wajah se ho sakta hai: woh hafta trending raha hoga.

**Feed integrity naapne ke liye do live quotes ek hi second par chahiye** — ECB daily fix us sawaal ka jawab nahi de sakta. Yeh tool woh kar sakta hai jab doosra broker feed aaye. Abhi jo hai woh "fix versus close" ka jawab hai, aur woh apni jagah kaam ka hai — bas uska naam galat na rakha jaye.

## Asli divergence ke liye kya chahiye

ECB daily fixing (14:15 CET) aur broker ka continuous quote dono alag cheezein hain — unka farq **by design** hai, aur band usi ko cover karta hai. Jo cheez asal mein dekhni hai woh **badalti hui divergence** hai: agar farq achanak badh jaye ya teen din tak band se bahar rahe, to broker ka feed market se hat raha hai.
