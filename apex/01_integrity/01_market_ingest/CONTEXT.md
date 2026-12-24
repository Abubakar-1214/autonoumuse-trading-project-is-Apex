---
title: 01.01 — Market Data Ingestion
component: market_ingest
layer: 01
status: implemented
updated: 2026-12-12
---

# 01.01 — Market Data Ingestion

## Kaam

Brokers, venues, futures, options aur reference providers se **market-specific** data lana: bid/ask, ticks, OHLC, order-book snapshots.

Layer 00 se farq: Layer 00 koi bhi source, koi bhi protocol, sirf bytes. Yahan data ka **shape** market ka hai — spread, depth, tick direction, contract month.

## Reads

| Input | Path |
|---|---|
| Connector framework | `../../00_acquisition/02_connector_framework/base.py` |
| Raw objects | `../../00_acquisition/04_raw_landing/objects/<source-id>/...` |
| Broker/instrument specs | `../07_instrument_intel/instruments/<symbol>.yaml` |
| Session calendar | `../08_trading_calendar/sessions/<year>.yaml` |

## Does

- Layer 00 ke `Connector` base ko subclass karna — naya framework nahi
- Tick/trade streams ke liye `07_streaming_ingestion`, OHLC ke liye `03_api_polling`
- Venue coverage label lagana: yeh feed kis venue ka hai, kis ka nahi
- Fallback feed: primary down ho to secondary se, magar record par `feed_role: fallback` mark ho
- Symbol ko canonical instrument id par map karna (`EURUSD` / `EUR/USD` / `6E` sab ek hi underlying ho sakte hain)

## Writes

| Output | Path |
|---|---|
| Raw market objects | `../../00_acquisition/04_raw_landing/objects/<source-id>/...` |
| Coverage label | envelope ka `extension.coverage` |
| Feed health | `health/<source-id>.json` |

## Check

- Uptime, latency, missing-event rate, duplicate rate — chaar numbers har source ke liye
- Har object par `coverage` label ho (kaun sa venue, kaun se hours)
- Fallback feed aaya ho to `feed_role: fallback` set ho
- Duplicate rate zero — warna Layer 00 ka `event_id` design fail hua hai

## Failure modes

| Kya | Rok |
|---|---|
| Feed outage | Health monitor + fallback feed |
| Duplicate events | Deterministic `event_id` (Layer 00) |
| Hidden venue coverage — ek feed ko poora market samajhna | `coverage` label lazmi; `06_cross_feed_recon` isko verify karta hai |
| Provider-specific bias | Source record mein likho; reconciliation se pakro |

## Code

| File | Kaam |
|---|---|
| `mt5_connector.py` | `Mt5Connector` — terminal se bars, canonical serialisation, OHLC validation |
| `../../_tools/mt5_probe.py` | Terminal ka read-only diagnostic (symbols, clock, depth) |
| `../../_tools/mt5_dump_fixture.py` | Asli bars se test fixture banata hai |

```
python _tools/mt5_probe.py
python _tools/mt5_dump_fixture.py --symbol XAUUSDm --bars 120 --days 6
```

## Raw bytes ka sawaal

MT5 numpy structs deta hai, bytes nahi. Isliye "as received" bytes hamare apne hain — terminal ne jo diya uska canonical serialisation (time se sorted, fixed keys). Write-once, hash aur replay guarantees wahi rehte hain; sirf yeh farq hai ke bytes provider ne nahi, hum ne banti hain. Yeh `mt5_connector.py` ke docstring mein likha hai taake koi ise HTTP feed samajh kar galat assumption na kare.

## Status

`implemented` — magar sach yeh hai:

**Verified (fixture par, 242 tests):** serialisation deterministic hai (input order badal do, hash same), OHLC validation impossible bars ko refuse karta hai, `provider_event_time` newest bar ka hota hai (UTC, second precision), write-once landing idempotent hai, object path bar ke date par group hota hai.

**Verified (live, 2026-12-13 14:45 UTC):** terminal connect hua, `XAUUSDm` mila, bid/ask 3731.786/3731.986, M1 history 2 saal (704,531 bars), timestamps UTC.

**Not verified:** live pull connector ke through kabhi nahi chala. 15:00 UTC ke baad terminal ka IPC pipe jawab dena band kar gaya (`-10003 IPC initialize failed`) — terminal process chal raha hai magar answer nahi kar raha. Restart ke baad dobara chalana hoga.
