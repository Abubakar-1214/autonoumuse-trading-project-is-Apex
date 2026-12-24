---
title: 08 — Batch & Backfill
component: batch_backfill
status: scaffolded
updated: 2026-12-12
---

# 08 — Batch & Backfill

## Kaam

Historical datasets aur bade files: bulk CSV/JSON/XML/Parquet, SFTP deliveries, historical tick/bar imports, official statistical releases, selected date ranges ka reprocessing.

## Reads

| Input | Path |
|---|---|
| Source record | `../01_source_registry/sources/<source-id>.md` |
| Job spec | `jobs/<job-id>.yaml` |

## Does

Backfill job chalata hai aur uska poora record rakhta hai: source, requested period, completion state, checksum, row count, failure details.

**Backfill aur live polling ke watermarks alag hote hain.** Backfill kabhi live watermark aage nahi badhata.

## Writes

| Output | Path |
|---|---|
| Raw files | `../04_raw_landing/objects/<source-id>/` |
| Job record | `jobs/<job-id>/status.md` |
| Job log | `jobs/<job-id>/log.jsonl` |

## Job record ka shape

```yaml
job_id: fred-macro-2015-2020
source_id: fred
requested_period: { start: 2015-01-01, end: 2020-12-31 }
state: running          # pending | running | complete | failed | partial
rows_expected: null
rows_landed: 0
checksum: null
failure_reason: null
```

## Check

- Job `complete` tabhi jab row count aur checksum verify ho
- Partial job `partial` likhe, `complete` nahi
- Re-run idempotent ho (duplicate rows na banen)
- Vendor revisions naye version ke taur par aayen

## Failure modes

| Kya | Rok |
|---|---|
| Backfill live watermark kharab kar de | Alag watermark namespace |
| Aadha data aake "complete" | Row count + checksum gate |
| Vendor ne historical data revise kiya | Naya version, overwrite nahi |
| Rate limit backfill se blow | Backfill throttle alag aur slower |

## Status

`scaffolded`.
