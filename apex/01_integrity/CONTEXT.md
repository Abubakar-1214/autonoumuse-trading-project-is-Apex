---
title: 01 — Data, Sensing & Evidence Integrity
layer: 01
status: scaffolded
updated: 2026-12-12
---

# 01 — Data, Sensing & Evidence Integrity

## Kaam

Layer 00 ka kaam data **lana** tha. Is layer ka kaam us data par **bharosa karna ya na karna** — completeness, range, waqt, asal (provenance), aur point-in-time sach.

Notion research ("01 — Data, Sensing aur Evidence Integrity") isko system ki aankhein aur kaan kehta hai: *"Agar input ghalat, late ya incomplete ho to advanced model bhi ghalat faisla karega."* Is layer ka output: **trusted, time-aligned, traceable market context**.

## Reads

| Input | Path |
|---|---|
| Raw objects | `../00_acquisition/04_raw_landing/objects/<source-id>/...` |
| Object index | `../00_acquisition/04_raw_landing/index/<date>.jsonl` |
| Watermarks | `../00_acquisition/03_api_polling/state/<source-id>.json` |
| Source records | `../00_acquisition/01_source_registry/sources/<source-id>.md` |
| Event envelope | `../_shared/contracts/event-envelope.md` |
| Quality verdict | `../_shared/contracts/quality-verdict.md` |
| As-of record | `../_shared/contracts/asof-record.md` |

## Is layer ke 10 components

| # | Component | Kaam | Status |
|---|---|---|---|
| 01 | `01_market_ingest/` | Market-specific feeds (ticks, OHLC, order book) Layer 00 ke upar | `implemented` |
| 02 | `02_quality_validation/` | Har record ki completeness, range, consistency, plausibility | `implemented` |
| 03 | `03_time_alignment/` | Timezones, clock drift, event vs receive time, ordering | `implemented` |
| 04 | `04_provenance_lineage/` | Kaun sa record kahan se, kis licence se, kis transformation se | `implemented` |
| 05 | `05_point_in_time/` | Us waqt jo waqai maloom tha wohi reconstruct karna | `implemented` |
| 06 | `06_cross_feed_recon/` | Parallel feeds ka comparison, divergence alerts | `implemented` |
| 07 | `07_instrument_intel/` | Pair convention, pip value, contract size, swaps, NDFs | `implemented` |
| 08 | `08_trading_calendar/` | Sessions, holidays, fixing windows, DST, value dates | `implemented` |
| 09 | `09_event_news/` | Scheduled releases aur unscheduled news, source ranking ke saath | `implemented` |
| 10 | `10_entitlement_cost/` | Consumption par licence enforcement, spend limits, expiry | `implemented` |

Implementation order: **02 → 03 → 04 → 05 → 06 → 07 → 08 → 09 → 01 → 10**.
Quality verdict sab se pehle, kyunki baaki nau usi par faisla karte hain. `01_market_ingest` aakhir mein, kyunki woh Layer 00 ka connector framework reuse karta hai aur bina uske duplicate banega.

## Writes

| Output | Path |
|---|---|
| Quality verdict | `02_quality_validation/verdicts/<yyyy-mm-dd>.jsonl` |
| Quarantine | `02_quality_validation/quarantine/<source-id>/<event-id>.json` |
| Aligned timeline | `03_time_alignment/timeline/<yyyy-mm-dd>.jsonl` |
| Lineage graph | `04_provenance_lineage/graph/<source-id>.json` |
| As-of datasets | `05_point_in_time/asof/<dataset>/<yyyy-mm-dd>.json` |
| Divergence report | `06_cross_feed_recon/divergence/<yyyy-mm-dd>.jsonl` |
| Instrument registry | `07_instrument_intel/instruments/<symbol>.yaml` |
| Session calendar | `08_trading_calendar/sessions/<year>.yaml` |
| Event objects | `09_event_news/events/<yyyy-mm-dd>.jsonl` |
| Spend + access log | `10_entitlement_cost/ledger/<yyyy-mm>.jsonl` |
| Trusted context (layer output) | `context/<instrument-id>/<yyyy-mm-dd>.json` |

## Check

- Har raw object ka quality verdict maujood ho — bina verdict ke koi record downstream na jaye
- Verdict mein `checks` ka poora list ho, sirf overall pass/fail nahi
- `provider_event_time` aur `received_at` dono preserved hon, kabhi merge na hon
- As-of query par future ka koi record na aaye (leakage test)
- Instrument calculator ke tests pass hon — reverse pair aur multiplier dono
- Calendar mismatch ginti zero ho published calendars ke against

## Failure modes

| Kya | Rok |
|---|---|
| Bad tick ko genuine volatility samajhna | Plausibility check + quarantine, magar threshold instrument-specific |
| Valid market shock ko outlier keh kar phenk dena | Quarantine reversible ho; human review ambiguous cases ke liye |
| Look-ahead bias — revised macro purane waqt par | Sirf as-of joins; vintage ke bagair field downstream na jaye |
| DST ki ghalti se session ek ghanta shift | UTC storage; timezone sirf display/presentation par |
| Ek feed ko poora market samajhna | Cross-feed reconciliation; source coverage label lazmi |
| Licence violation (data aage bech dena) | Entitlement check consumption par, ingestion par nahi |

## Boundaries — Layer 00 se farq

Do jagah research Layer 01 ka kaam Layer 00 se milta hai. Farq yeh hai:

- **`01_market_ingest` vs Layer 00 acquisition** — Layer 00 generic hai: koi bhi protocol, koi bhi source, sirf bytes. `01_market_ingest` market-specific hai: ticks, OHLC, order book snapshots, broker/venue feeds. Woh Layer 00 ka connector framework **reuse** karta hai, apna nahi banata.
- **`10_entitlement_cost` vs Layer 00 `10_ops_control_plane`** — Layer 00 licence metadata **acquisition gate** hai (bina licence, connector nahi banta). Layer 01 #10 **consumption gate** hai (kis service ne kya padha, kitna kharcha hua, koi subscription expire to nahi).

## Status

`implemented` — **10 ke 10 components implemented hain**. Har component ka apna code aur tests hain; open items har component ke CONTEXT.md mein "Not verified" ke neeche likhe hain.

Jo abhi bhi asli data par verify nahi hua: MT5 ka live pull (terminal IPC), FRED live HTTP (key nahi), aur cross-feed ka asli divergence report (MT5 fixture synthetic hai).
