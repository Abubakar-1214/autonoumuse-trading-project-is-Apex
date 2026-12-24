---
title: Connector Lifecycle
type: contract
version: 1
stability: stable
updated: 2026-12-12
---

# Connector Lifecycle

Har connector — chahe REST ho, WebSocket, FIX, SFTP — yeh 10 stages follow karta hai. Stage N/A ho sakta hai magar explicitly declared hona chahiye.

| # | Stage | Kya hota hai | N/A kab |
|---|---|---|---|
| 1 | `configure` | Manifest parhna, schedule/params set | Kabhi nahi |
| 2 | `authenticate` | Secret reference se credentials lena | Public sources (e.g. FRED without key) |
| 3 | `discover` / `subscribe` | Instruments/topics list karna ya subscribe karna | Pure pull-jobs mein |
| 4 | `fetch` / `receive` | Data lena | Kabhi nahi |
| 5 | `parse` / `decode` | Native format se structured data | Kabhi nahi |
| 6 | `wrap` | `event-envelope.md` mein daalna | Kabhi nahi |
| 7 | `publish` | Raw landing + bus | Kabhi nahi |
| 8 | `checkpoint` / `ack` | Offset/watermark save | N/A nahi — har connector ko state chahiye |
| 9 | `reconnect` / `recover` | Gap fill, backoff | Batch jobs mein N/A |
| 10 | `report_health` | Metrics push | Kabhi nahi |

## Har connector ko yeh 4 cheezein declare karni hongi

```python
class Connector(Protocol):
    connector_id: str
    source_id: str
    version: str

    def stages_na(self) -> list[str]: ...        # kaunse stages N/A
    def rate_limit(self) -> RateLimit: ...       # connector ke andar enforce
    def health(self) -> HealthSnapshot: ...
    async def run(self) -> AsyncIterator[Event]: ...
```

## Rules

1. **Rate limit connector ke andar.** Caller par chhorne ka matlab hai blow-up.
2. **Publish tabhi jab `04_raw_landing` mein write ho chuka ho.** Bus par woh event jaye jo store mein mojood hai.
3. **Checkpoint publish ke baad.** Ulta karo to data kho jayega.
4. **Retry bounded.** Permanent errors (4xx except 429) → dead-letter, retry nahi.
5. **Secrets sirf reference.** `vault://` ya env name, value kabhi nahi.
