---
title: 01.09 — Event and News Data Acquisition
component: event_news
layer: 01
status: implemented
updated: 2026-12-12
---

# 01.09 — Event and News Data Acquisition

## Kaam

Scheduled economic releases aur unscheduled news ko collect karna — **reliable source, publication time aur event type** ke saath.

Yeh component Layer 00 ka connector framework reuse karta hai, magar data ka shape event ka hai: kya hua, kab hua, kis source ne bataya, kitna bharosa.

## Reads

| Input | Path |
|---|---|
| Connector framework | `../../00_acquisition/02_connector_framework/base.py` |
| Official releases (ECB, BLS, ONS, etc.) | `../../00_acquisition/01_source_registry/sources/<id>.md` |
| Event calendar | `calendar/<yyyy-mm>.yaml` |
| Source ranking | `sources/ranking.yaml` |

## Does

- Scheduled releases: consensus, actual, previous — teen numbers
- Publication timestamp **exactly** record karna (release ka waqt, fetch ka waqt nahi)
- Source ranking: official > major newswire > aggregator > social
- Deduplication: ek hi story teen jagah se aaye to ek event
- Event type classify karna: CB decision, CPI, NFP, geopolitical, unscheduled

## Writes

| Output | Path |
|---|---|
| Event objects | `events/<yyyy-mm-dd>.jsonl` |
| Source accuracy log | `accuracy/<source-id>.json` |
| Dedup log | `dedup/<yyyy-mm-dd>.jsonl` |

## Check

- Event detection latency — release se humare record tak
- Source accuracy — kis source ne galat number pehle diya
- Duplicate rate
- Har event ka `provider_event_time` release time ho, fetch time nahi

## Failure modes

| Kya | Rok |
|---|---|
| Stale headline | `provider_event_time` + freshness check |
| Duplicate story | Content hash + entity match |
| Wrong release timestamp | Official source se confirm; aggregator ka waqt andaza hai |
| Unverified rumour ko fact samajhna | Source ranking; `confidence` field lazmi |

## Code

| File | Kaam |
|---|---|
| `events.py` | `Ranking`, `Candidate`, `deduplicate`, `accuracy_by_source`, `is_early`, `publication_lag` |
| `sources/ranking.yaml` | Source tiers: official > major_newswire > aggregator > social |
| `../../_tools/run_events.py` | Candidates → ranked, deduplicated events + conflict report |

```
python _tools/run_events.py --candidates tests/fixtures/events_sample.json
```

## Status

`implemented` — ek asli misaal par chal chuka hai: **5 candidates → 2 events, 3 collapse**.

```
US CPI 2026-11  primary: bls (official)   actual 3.4   confidence 0.99
                corroborating: reuters, tradingeconomics
                conflict: tradingeconomics ne 3.2 report kiya  ← record hua, ghayab nahi hua
                early: twitter ne 13:29:40 par (release se 20s pehle)  ← corroboration se bahar
                requires_review: false (official ne resolve kar diya)
```

Do cheezein jo design mein daali gayi hain:

- **Official source jeetta hai chahe aggregator pehle aaye.** `tradingeconomics` ka number 9 second pehle aaya tha, magar BLS jeeta. Jo pehle aaya woh sach nahi hota.
- **Jo source release se pehle number de, woh corroborate nahi kar sakta.** `twitter` ne release se 20 second pehle "3.4" likh diya. Woh `early_sources` mein gaya aur corroborating list se nikal diya gaya — warna ek rumour official number ko "confirm" kar deta.

Conflict jab official resolve na kar sake (primary non-official ho) to `requires_review: true` ho jata hai.
