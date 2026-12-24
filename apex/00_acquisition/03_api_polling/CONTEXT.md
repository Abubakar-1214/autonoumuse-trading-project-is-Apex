---
title: 03 — API & Polling Engine
component: api_polling
status: scaffolded
updated: 2026-12-12
---

# 03 — API & Polling Engine

## Kaam

REST / SDMX / request-response APIs se scheduled ya on-demand data fetch karna. **Pehla working connector yahi hoga** — sab se aasan aur sab se zyada sources isi se aate hain.

## Reads

| Input | Path |
|---|---|
| Source record | `../01_source_registry/sources/<source-id>.md` |
| Schedule | Connector manifest ka `schedule` |
| Watermark | `state/<source-id>.json` |

## Does

- Periodic polling (source ki publication frequency ke mutabiq, har source ka apna)
- Incremental fetch: cursor, watermark, `updatedAfter`, ETag
- Pagination
- Rate-limit aware throttling
- Retry with bounded backoff
- Conditional requests (304 par kuch na karo)
- On-demand fetch (authorized internal services ke liye)

**Polling interval source ki publication frequency se aata hai.** Daily macro series ko har second poll karna sirf quota jalana hai.

## Writes

| Output | Path |
|---|---|
| Raw responses | `../04_raw_landing/objects/<source-id>/<date>/` |
| Watermark state | `state/<source-id>.json` |
| Fetch log | `logs/<source-id>-<date>.jsonl` |

## Check

- Har fetch ka watermark update hua ho
- Rate limit kabhi na toota ho (log se verify)
- 4xx permanent errors retry na hon (sirf 429/5xx retry)
- Backfill aur live polling ka watermark alag ho

## Failure modes

| Kya | Rok |
|---|---|
| Watermark aage badh gaya magar data nahi aaya | Watermark sirf successful write ke baad update |
| Rate limit blow | Token bucket connector ke andar |
| 404 par infinite retry | 4xx = dead-letter, retry nahi |
| Timezone galat — data ek din shift | Source record ka `timezone` lazmi |

## Code

| File | Kaam |
|---|---|
| `poller.py` | `run_poll` loop — classified backoff, non-retryable par turant rukta hai, failure par checkpoint aage nahi badhta |
| `connectors/fred.py` | FRED REST connector — HTTP injectable, fixture se chal sakta hai |
| `connectors/ecb.py` | ECB SDMX connector — CSV output, CC BY, koi key nahi chahiye |

```
python _tools/run_fred.py --series DGS10 --fixture tests/fixtures/fred_dgs10.json
python _tools/run_fred.py --series DGS10 --cycles 3 --interval 60      # needs FRED_API_KEY
```

## Status

`implemented` — FRED polling fixture par chal chuka hai; asli network call bina `FRED_API_KEY` ke verify nahi hui.
