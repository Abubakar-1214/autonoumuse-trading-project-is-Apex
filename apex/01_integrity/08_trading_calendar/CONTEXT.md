---
title: 01.08 — Trading Calendar Intelligence
component: trading_calendar
layer: 01
status: implemented
updated: 2026-12-12
---

# 01.08 — Trading Calendar Intelligence

## Kaam

Trading sessions, holidays, settlement calendars, fixing windows, daylight-saving changes aur market closures track karna.

Ek din ki ghalti — holiday par market khula samajhna — illiquid market mein position khol deti hai.

## Reads

| Input | Path |
|---|---|
| Official calendars | `vendor/<provider>/<year>.yaml` |
| Venue schedules | `venues/<venue-id>.yaml` |
| Currency holidays | `holidays/<currency>/<year>.yaml` |
| Overrides | `overrides/<yyyy-mm-dd>.yaml` |

## Does

- Session state: kaun sa session khula hai ab, kaun agla hai
- Holiday detection per currency **aur** per venue (dono alag cheezein)
- Fixing windows: 10:00 AM WM/Reuters fix, 4:00 PM London fix, ECB reference rate
- DST transitions — Europe aur US alag hafton par badalte hain, isliye overlap ke hafte hote hain
- Value date aur settlement date calculation (T+2, currency-specific)
- Rollover / triple-swap Wednesday handle karna

## Writes

| Output | Path |
|---|---|
| Session calendar | `sessions/<year>.yaml` |
| Event windows | `windows/<yyyy-mm-dd>.json` |
| Value date calculator outputs | `valuedates/<yyyy-mm-dd>.jsonl` |

## Check

- Calendar mismatch count against published sources
- Missed closure / missed event incidents — zero target
- DST boundary tests dono hemispheres ke liye
- Value date: GBP, USD, EUR, JPY ke settlement conventions verify

## Failure modes

| Kya | Rok |
|---|---|
| Holiday par illiquid market ko normal samajhna | Multi-source calendar + explicit override file |
| Wrong value date | Currency-specific settlement convention, tested |
| DST shift miss | `zoneinfo` se calculate, manual offset nahi |
| Triple-swap Wednesday miss | Rollover calendar mein explicit |

## Code

| File | Kaam |
|---|---|
| `trading_calendar.py` | `Session`, `SESSIONS`, `open_sessions`, `session_overlap_hours`, `fx_market_open`, `settlement_date`, `dst_gap_days` |
| `../../_tools/run_calendar.py` | Din ki sessions, DST gaps, value dates |

```
python _tools/run_calendar.py --date 2026-03-10 --settle USD --trade-date 2026-12-10
```

Module ka naam `calendar.py` nahi rakha — woh stdlib module ko shadow kar deta hai aur kisi bhi third-party code ko tod sakta hai.

## Status

`implemented` — asli numbers:

```
2026-03-10  London open 08:00Z   (EU abhi GMT par hai)
            NewYork open 12:00Z (US EDT par hai)
            London/NY overlap 4.5h
2026-01-15  London/NY overlap 3.5h   ← normal
2026-04-01  London/NY overlap 3.5h   ← EU shift ke baad wapas normal

2026 DST gap days: 28
  03-08 se 03-28  (US DST, EU nahi)
  10-25 se 10-31  (EU still BST, US EST par)
```

Yeh 28 din woh hain jab session boundary ko fixed UTC offset se calculate karna ghalat jawab deta hai. Isliye session times **local wall-clock** mein rakhe hain, UTC mein compute hote waqt convert hote hain.

Value date: USD T+1, EUR T+2, weekend skip. `holidays_loaded: false` saaf likha jata hai — holiday calendar load nahi hui to hum yeh nahi kehte ke calendar clear hai.
