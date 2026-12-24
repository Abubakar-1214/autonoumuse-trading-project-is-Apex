---
title: 01.05 — Point-in-Time Data Reconstruction
component: point_in_time
layer: 01
status: implemented
updated: 2026-12-12
---

# 01.05 — Point-in-Time Data Reconstruction

## Kaam

Historical kisi bhi lamhe par **jo information waqai available thi** usi ko reconstruct karna — release revisions aur publication delays ke saath.

Yeh component poori backtesting ki bunyaad hai. Jab yeh ghalat ho to backtest sundar dikhta hai aur live mein bilkul fail karta hai.

## Reads

| Input | Path |
|---|---|
| Raw objects | `../../00_acquisition/04_raw_landing/objects/<source-id>/...` |
| Object index | `../../00_acquisition/04_raw_landing/index/<yyyy-mm-dd>.jsonl` |
| As-of contract | `../../_shared/contracts/asof-record.md` |
| Release calendar | `../08_trading_calendar/` |
| Lineage | `../04_provenance_lineage/graph/<source-id>.json` |

## Does

- Vintage store: har revision alag record, purana kabhi overwrite nahi
- As-of join: `known_at <= as_of` wale records hi lena
- Release delay model: source ka `publication_lag` lagana (`provider_event_time + lag = known_at`)
- Leakage tests: as-of query par future record aaya to fail
- Replay: kisi bhi tareekh ke liye "us din ka dataset" banana

## Writes

| Output | Path |
|---|---|
| As-of dataset | `asof/<dataset>/<yyyy-mm-dd>.json` |
| Vintage store | `vintages/<source-id>/<series>/<vintage>.json` |
| Leakage test report | `leakage/<dataset>-<date>.json` |

## Check

- Leakage test pass rate
- Historical reconstruction accuracy — aaj ka as-of kal ke as-of se match kare jab revision na aayi ho
- Har as-of dataset ka `known_at` runtime par calculate hua ho, hardcoded na ho
- Revision history mein koi gap na ho

## Failure modes

| Kya | Rok |
|---|---|
| Look-ahead bias | `known_at <= as_of` filter, lazmi |
| Revised macro value purane waqt par use karna | Immutable vintages |
| Publication delay ignore karna | Source record ka `publication_lag` lazmi field |
| Sirf latest value rakhna | Vintage store har revision rakhta hai |

## Woh asli misaal

CFTC COT Tuesday ki position report karta hai, **Friday** ko release hota hai. Agar `provider_event_time` ko hi "known at" maan liya jaye to har hafte 3 din ka look-ahead ban jata hai. Isi liye envelope mein `provider_event_time` aur `received_at` dono hain, aur as-of contract mein teesra field `known_at` hai.

## Code

| File | Kaam |
|---|---|
| `asof.py` | `Point`, `expand_entry`, `AsOfBook` (snapshot / series_at), `leakage_test`, `revision_test`, `VintageWriter` |
| `../../_tools/run_asof.py` | Timeline ko per-observation points mein kholta hai, vintages likhta hai, as-of query chalata hai |

```
python _tools/run_asof.py --date 2026-12-12 --as-of 2026-12-12T23:59:59Z --dataset fred.DGS10
```

**Yeh component timeline se alag kyun hai:** timeline per-fetch hai (ek entry = ek provider call). As-of ko per-observation chahiye, kyunki 12 tareekh ki fetch mein 5 se 11 tareekh tak ke rows legitimately aate hain. Har observation ka apna `known_at` hota hai — apni date + source ka publication lag.

## Status

`implemented` — asli object par chal chuka hai:

```
points: 5 (fred.DGS10)
as_of 2026-12-12T23:59:59Z → snapshot: 2026-12-11 = 4.07, vintage 2026-12-12
leakage: 3 checkpoints, 0 violations
```

Market bars bhi support hain: MT5 ke 200 M1 bars se **200 points** bane (pratyek bar ka apna `known_at`, bar ke waqt se). Macro `observations` aur market `bars` dono ek hi `Point` shape mein aate hain, isliye as-of query dono par ek jaisi chalti hai.

Revision test bhi pass hai: ek revised value apni revision se pehle wale as-of par nahi dikhti.
