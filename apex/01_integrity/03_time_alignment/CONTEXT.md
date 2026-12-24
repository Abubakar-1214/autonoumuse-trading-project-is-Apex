---
title: 01.03 — Timestamp and Clock Alignment
component: time_alignment
layer: 01
status: implemented
updated: 2026-12-12
---

# 01.03 — Timestamp and Clock Alignment

## Kaam

Different sources ke timestamps ko ek common time basis par lana — magar **teen cheezein alag rakhna**: event time, receive time, aur clock quality.

Yeh teeno ko ek hi field mein mila dena is layer ka sab se aam aur sab se mehnga bug hai.

## Reads

| Input | Path |
|---|---|
| Raw object | `../../00_acquisition/04_raw_landing/objects/...` |
| Quality verdict | `../02_quality_validation/verdicts/<date>.jsonl` |
| Source timezone | `../../00_acquisition/01_source_registry/sources/<id>.md` → `timezone` |
| As-of contract | `../../_shared/contracts/asof-record.md` |

## Does

- Sab kuch **UTC mein store** karna; local time sirf display par
- `provider_event_time`, `received_at` aur `known_at` ko alag fields rakhna
- Latency estimate: `received_at − provider_event_time` (jab dono comparable hon)
- Clock drift monitor: source ke timestamp aur humare receive time ka systematic offset
- Out-of-order event detect karna: sequence ulti aaye to flag
- DST transitions handle karna — America/Chicago, Europe/London, Asia/Tokyo sab ke apne rules

## Writes

| Output | Path |
|---|---|
| Aligned timeline | `timeline/<yyyy-mm-dd>.jsonl` |
| Clock quality flags | `clock/<source-id>.json` |
| Latency summary | `latency/<yyyy-mm-dd>.jsonl` |

## Check

- Out-of-order event rate naapo
- Clock offset per source track ho
- Timestamp uncertainty likha ho (kuch sources second precision dete hain, kuch sirf date)
- DST boundaries par tests pass hon

## Failure modes

| Kya | Rok |
|---|---|
| Future information pehle available dikhna | As-of joins, `known_at` alag field |
| DST error — session ek ghanta shift | UTC storage; `zoneinfo` use karo, manual offsets nahi |
| Ordering error — late event ko baad ka samajhna | Sequence number + receive order dono record karo |
| Date-only source ko second-precision samajhna | `provider_time_precision` lazmi (Layer 00 envelope mein already set hai) |

## Code

| File | Kaam |
|---|---|
| `alignment.py` | `TimeAligner`, `parse_lag`, `parse_time`, `resolve_tz`, `clock_summary` |
| `../../_tools/sources.py` | Source record ka front-matter loader (timezone, publication_lag) |
| `../../_tools/run_align.py` | Ek din ka timeline + clock summary banata hai |

```
python _tools/run_align.py --date 2026-12-12
```

Needs IANA tz data. Windows par `pip install tzdata` venv mein lazmi hai — package na ho to `ZoneInfo` raise karta hai, chup chaap fixed offset use nahi karta.

## Status

`implemented` — asli object par chal chuka hai:

```
provider_event_time 2026-12-11        (date precision, America/Chicago)
provider_event_time_utc 2026-12-11T06:00:00Z
publication_lag 1d  (assumed_unverified)
known_at_utc 2026-12-12T06:00:00Z
received_at_utc 2026-12-12T18:14:39Z
latency_seconds 130479
timestamp_uncertainty_seconds 86400   ← poora din, kyunki source sirf date deta hai
```

Isi component ne pakra ke ECB ka source record `Europe/Frankfurt` likhta tha — woh valid IANA zone nahi hai, sahi `Europe/Berlin` hai. Ab unknown zone flag hota hai, guess nahi.
