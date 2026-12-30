---
title: 08.10 — Audit Ledger
component: audit
layer: 08
status: implemented
updated: 2026-12-29
---

# 08.10 — Audit Ledger

## Kaam

Is layer ke har decision aur event ka **append-only, hash-chained** record: intent aaya,
pre-trade pass/fail, order plan, confirmation, send attempt, broker response, fill,
lifecycle transition, reconciliation, kill switch arm/trip, mode change. Ek bhi order
bagair audit line ke nahi bhejta. Yeh ledger Layer 10 (governance) ka audit evidence bhi
banega.

Ledger **koi** decision khud nahi karta — sirf record karta hai. Jo jawab yeh deta hai:
"kya hua, kis ne kiya, kab, kis order par, aur kya us ke baad kisi ne record badla?"
Tamper ya gap ka jawab: `verify_ledger` fail, aur order path fail-closed.

## Research basis

| Baat | Kahan se |
|---|---|
| Immutable decision audit record, kill switch, incident runbook khud banana hoga | `../../../docs/agno-layer-research.md` §Khud banana hoga |
| Audit / governance Layer 10 ka hissa; append-only table + Decision Log | `../../../docs/agno-layer-research.md` §Layer 10; `../../../docs/notion-research-map.md` §3.3 |
| Har order attempt ka record | `notion_research/layer08` §8 (order lifecycle), §7 (execution quality) |
| Raw payload immutable; correction naya record | `_shared/policies/security.md`; `_shared/contracts/record-envelope.md` |
| Secrets log mein nahi — sirf hash aur metadata | `_shared/policies/security.md` §Logging |
| Layered record envelope | `_shared/records.py`; `../../07_strategy/CONTEXT.md` Writes |
| 08.08 / 08.09 ne pehle se audit-event line shape mein likha hai | `../08_kill_switch/CONTEXT.md`, `../09_mode_gate/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-29 run)

| Cheez | Halat | Ledger mein |
|---|---|---|
| Koi order / fill / position / recon | **Nahi** — Layer 08 ka pehla order hi nahi bana (07.10 `no_trade`, `intents: []`) | koi `order_planned` / `fill_recorded` / `reconciliation` event nahi |
| 07.10 decisions | **Maujood** — `../../07_strategy/10_decision_gate/decision/EURUSD/2026-12-24.json` aur `../../07_strategy/10_decision_gate/decision/XAUUSD/2026-12-24.json`; dono `no_trade`, `intents: []` | 2 × `intent_seen` (decision + `intents: 0`) |
| 08.09 mode state | **Maujood** — `../09_mode_gate/state/mode.json`, `mode: paper`, `live_allowed: false`, `as_of 2026-12-29T10:11:51+00:00` | pehla ingest baseline `mode_change` (`from: null → paper`) |
| 08.08 kill switch state | **Maujood** — `../08_kill_switch/state/kill_switch.json`, `armed: false`, `status: clear`, `sequence: 0`, `disarmed_at: null` | koi arm/disarm event nahi (clear, kabhi trip nahi) |
| 08.08 local audit log | **Nahi** — `../08_kill_switch/audit/` folder hi nahi (koi change nahi hua tha) | 0 events ingested; file ho to chain verify kar ke ingest hoti hai |
| 08.01 pretrade records | **Nahi** — `../01_pre_trade_risk/pretrade/` khali (0 orders) | 0 `pretrade_verdict` |
| 08.03–08.07 records | **Nahi** — components scaffolded | koi event nahi; inka data `--events` feed se aata hai |
| Pehla ledger run | **Naya** | 3 events: 2 × `intent_seen` + 1 × `mode_change`; head `b418bae3…` |

Aaj ka expected jawab: ledger khali nahi — 3 honest events (do `no_trade` decisions aur ek
`paper` mode baseline); koi order/fill event nahi kyunki koi order/fill hua hi nahi. Numbers
invent nahi hote.

## Reads

| Input | Path | Optional? |
|---|---|---|
| 07.10 decision | `../../07_strategy/10_decision_gate/decision/<instrument>/<date>.json` | event source — latest ≤ date |
| 08.01 pre-trade verdict | `../01_pre_trade_risk/pretrade/<date>/*.json` | event source — `status: evaluated` only |
| 08.03 order plan | `../03_order_construction/orders/<date>/<order_id>.json` | event source (feed — 08.03 abhi scaffolded) |
| 08.04 confirmation + routing | `../04_order_routing/confirmations/<order_id>.json`, `../04_order_routing/routing/<date>/<order_id>.json` | event source (feed) |
| 08.05 fills | `../05_fill_tracking/fills/<date>.jsonl` | event source (feed) |
| 08.06 lifecycle | `../06_trade_lifecycle/state/<order_id>.json` | event source (feed) |
| 08.07 reconciliation | `../07_position_reconciliation/recon/<date>.json` | event source (feed) |
| 08.08 kill switch | `../08_kill_switch/state/kill_switch.json` + `../08_kill_switch/audit/<yyyy-mm>.jsonl` | event source |
| 08.09 mode gate | `../09_mode_gate/state/mode.json` | event source — baseline / mode change |
| explicit feed | `--events <jsonl>` (har line `{type, ts, actor, payload, ...}`) | haan — 08.03–08.07 ke events ka raasta |
| existing ledger tail | `audit/<yyyy-mm>.jsonl` | hash chain continuity + verify-before-append |

## Does

- **Event line** (ek JSON line, schema `apex.audit.event/v1`):
  `{event_id, ts, seq, type, order_id|null, trade_id|null, actor, mode, payload, prev_hash, hash, schema, schema_version}`
- `type` values: `intent_seen`, `pretrade_verdict`, `order_planned`, `confirmation_recorded`,
  `confirmation_rejected`, `send_attempt`, `broker_response`, `fill_recorded`,
  `lifecycle_transition`, `reconciliation`, `kill_switch_armed`, `kill_switch_disarmed`,
  `kill_switch_disarm_rejected`, `kill_switch_request_rejected`, `mode_change`,
  `order_cancelled`, `error`.
- `hash = sha256(prev_hash + canonical_json(line without hash))`; `prev_hash` = ledger ki
  aakhri line ka `hash` (naya file → `genesis`). `canonical_json` = `sort_keys=True`,
  separators `(",", ":")`, `ensure_ascii=False`.
- **Append-only**: existing line kabhi update/delete nahi hoti; correction naya event.
- **Sequence numbers** 1, 2, 3 … poore ledger mein (month files ke aar-paar bhi); gap,
  duplicate seq ya reorder → verification failure.
- **Month files** `audit/<yyyy-mm>.jsonl` — event ka month us ke `ts[:7]` se; naye file ki
  pehli line ka `prev_hash` pichhle file ke last hash se, `seq` continue.
- **Verify** (`verify_ledger(audit_dir, expected_head=None)`): JSON parse, required keys,
  schema validate, `prev_hash` chain (file boundary samet), hash recompute, seq continuity,
  type whitelist, actor kind, mode — report `{ok, files, events, first_seq, last_seq,
  head_hash, types, actor_kinds, last_mode, problems[]}`. Optional `expected_head =
  {seq, hash}` newest file ki tail truncation pakadta hai.
- **Fail-closed append**: `append_events` / `append_event` pehle poora ledger verify karta
  hai; broken chain, invalid event, older month ya I/O error → `AuditError` aur kuch nahi
  likha jata. Order path ledger write fail hone par send **nahi** karta.
- `ledger_health(audit_dir)` → `(ok, reason, report)`; reason `audit_ledger_<code>`.
- **Dedupe**: `event_id` deterministic — caller-supplied ya `evt-<sha256(order_id|type|seq)[:16]>`;
  jo `event_id` ledger mein pehle se ho woh skip ho jata hai. Ingest adapters source digest
  se deterministic id banate hain (`intent-<digest>`, `pretrade-<digest>`, `mode-<digest>`,
  `ks-state-<digest>`, `ksfile-<08.08 id>`, `feed-<digest>`), is liye dobara run duplicate
  nahi banata.
- **Ingest adapters**: `ingest_decision` (07.10 → `intent_seen`), `ingest_pretrade` (08.01
  evaluated → `pretrade_verdict`), `ingest_mode_state` (mode badle ya baseline → `mode_change`),
  `ingest_kill_switch_state` (armed/disarmed state → event), `ingest_kill_switch_audit`
  (08.08 ki chain-verified lines → events), `ingest_feed` (`--events` JSONL).
- Actor tag: `human:<id>`, `service:<component>`, `broker:<venue>` — LLM/model/strategy actor
  reject. `mode` ∈ `paper` / `micro_live` / `live`.
- Payload mein secrets nahi — ids, statuses, digests, reasons.

## Spec — record schema `apex.audit.event/v1` (registered in `_shared/records.py`)

Required keys: `event_id`, `ts`, `seq`, `type`, `order_id`, `trade_id`, `actor`, `mode`,
`payload`, `prev_hash`, `hash`, `schema_version`. `order_id`, `trade_id` `NULLABLE_BY_SCHEMA`
mein hain (system-level event jese `mode_change` ka koi order nahi hota). `schema` aur
`schema_version` `_shared/records.py` ka `stamp()` add karta hai; hash stamp ke baad, `hash`
key ke bagair baaki poori line par banta hai.

**Writes:** `audit/<yyyy-mm>.jsonl`

| Key | Kya |
|---|---|
| `event_id`, `ts`, `seq` | deterministic id, event time (source se, wall clock nahi), global sequence 1..N |
| `type` | event type whitelist se |
| `order_id`, `trade_id` | link (nullable) |
| `actor` | `human:<id>` / `service:<component>` / `broker:<venue>` |
| `mode` | us waqt ka mode (`paper` / `micro_live` / `live`) |
| `payload` | event-specific data (ids, statuses, digests — secrets nahi) |
| `prev_hash`, `hash` | chain link + sha256 digest |
| `schema`, `schema_version` | `apex.audit.event/v1`, `1` |

## Logic design (step-by-step)

1. **Clock.** Koi wall clock nahi — event `ts` source record se (`as_of` / `armed_at` /
   `disarmed_at` / `evaluated_at`); bare date = us UTC din ka `23:59:59Z`. Month = `ts[:7]`.
2. **Normalise** (append se pehle, sab events): type whitelist, actor `human:/service:/broker:`,
   ts ISO parse, payload object, mode whitelist, `order_id`/`trade_id` string ya null.
   Ek bhi invalid → poora batch reject.
3. **Verify-before-append.** `verify_ledger(audit_dir)` — poora chain. Fail → `AuditError`.
   Empty folder → ok (seq 0, head `genesis`).
4. **Tail.** `last_seq`, `head_hash`, last month file. Naya event ka month `< last_month` →
   refuse (history mein insert nahi hota).
5. **Dedupe.** `event_id` ledger ke kisi bhi line mein pehle se ho → skip. Warna seq = tail+1;
   `event_id` na diya ho to `evt-<sha256(order_id|type|seq)[:16]>`.
6. **Build line.** Body → `stamp(body, AUDIT_EVENT)` → `hash = sha256(prev_hash + canonical_json(record))`
   → `validate(record)`.
7. **Write.** `audit/<yyyy-mm>.jsonl` mein append (`a` mode), flush + fsync; har line ke baad
   `prev_hash`/`seq` update. OSError → `AuditError` (fail-closed).
8. **Verify ledger.** Har file, har non-empty line: JSON object? required keys? `prev_hash == prev`?
   `hash == recompute`? `seq == expected_seq + 1`? type whitelist? actor kind? mode? schema
   validate? Problems collect hoti hain (`json_error`, `missing_keys`, `prev_hash_mismatch`,
   `hash_mismatch`, `seq_gap`, `unknown_type`, `bad_actor`, `bad_mode`, `schema_invalid`,
   `not_object`, `head_mismatch`); chain boundary file ke aar-paar check hota hai.
9. **Ingest** (run tool): decisions (latest ≤ date per instrument), pretrade evaluated records,
   08.08 state event agar arm/disarm dikhaye, 08.08 local audit lines (pehle `verify_audit` —
   broken ho to run refuse), 08.09 mode change (ledger ke `last_mode` se compare), `--events`
   feed. Sab candidates `event_id` se dedupe, `(ts, type, event_id)` se sort, phir append.
10. **Report/exit codes**: 0 ok; 1 verification failed; 2 ledger/source unusable — kuch
    likha nahi (fail-closed).

**Look-ahead kyun nahi:** koi forecast, fit ya wall clock nahi. Har event apne source ke
timestamp par pinned hai; `--date` se future-dated sources ignore hote hain. Hash chain
deterministic hai — same input, same lines.

## Writes

| Output | Path |
|---|---|
| Audit ledger | `audit/<yyyy-mm>.jsonl` (aaj: `audit/2026-12.jsonl`, 3 events) |

## Check

```
python _tools/run_audit.py --date 2026-12-29
python _tools/run_audit.py --verify
python -m unittest tests.test_audit
```

- Hash chain verify: har line ka `prev_hash` pichhli line ke `hash` se match
- Tamper (payload/hash/line delete/reorder/JSON break) → `verify_ledger` fail, codes report
- Ledger write fail / broken ledger → `AuditError`; run tool exit 2, kuch likha nahi
- LLM actor → reject; unknown type → reject; older month → refuse
- Month rotation: naye file ka `prev_hash` purane file ke last hash se, seq continue
- Aaj: 3 events (2 × `intent_seen` + 1 × `mode_change` baseline), koi order/fill event nahi

## Failure modes

| Kya | Rok |
|---|---|
| Audit mein gap ya tamper | hash chain + seq continuity + verify_ledger tests |
| "Baad mein audit likh lenge" | append pehle poora ledger verify karta hai; write fail → `AuditError`; send block |
| Audit record mein secret | credentials kabhi nahi — sirf ids / digests (`_shared/policies/security.md`) |
| LLM actor ledger mein | actor kinds restricted (`human` / `service` / `broker`), LLM reject |
| Ek hi event do baar | deterministic `event_id`; duplicate skip |
| Ledger file rotate par chain toot jaye | naye file ka `prev_hash` purane file ke last hash se; seq continue |
| Purani month file mein history insert ho | older month par append refuse |
| Newest file ki tail truncate ho jaye | `expected_head` anchor (`seq:hash`) ke saath verify → `head_mismatch` |
| Ledger khud koi decision le le | ledger sirf record karta hai; approvals/rejects 08.01/08.08/08.09 ke paas |

## Code

| File | Kaam |
|---|---|
| `audit_ledger.py` | `AuditSpec`, `append_event`, `append_events`, `verify_ledger`, `ledger_health`, `read_events`, `ledger_tail`, `event_hash`, `canonical_json`, `actor_kind`, ingest adapters, `sort_events` |
| `../../_tools/run_audit.py` | source ingest + `--verify` + `--events` feed + `--expect-head` |
| `../../tests/test_audit.py` | 44 tests (chain, tamper codes, fail-closed, actors, cross-month, ingest, run tool, real captures) |
| `audit/2026-12.jsonl` | pehla real ledger (3 events) |

## Evidence — 2026-12-29 run

```
$ python _tools/run_audit.py --date 2026-12-29
audit ledger: +3 event(s) written | 0 duplicate(s) skipped | 3 event(s) total
  [1] 2026-12-24T23:59:59Z intent_seen order - actor service:decision_gate mode paper
  [2] 2026-12-24T23:59:59Z intent_seen order - actor service:decision_gate mode paper
  [3] 2026-12-29T10:11:51Z mode_change order - actor service:mode_gate mode paper
  head: seq 3 | hash b418bae3f595b4ddc83a2b266cf6067c548405c61b99a4aef1b333d118b5246e
verify: OK | files 2026-12.jsonl | events 3 | seq 1..3 | head b418bae3f5...
  types: intent_seen=2 mode_change=1
  actors: service=3

$ python _tools/run_audit.py --date 2026-12-29   # second run
audit ledger: +0 event(s) written | 2 duplicate(s) skipped | 3 event(s) total

$ python -m unittest tests.test_audit
Ran 44 tests — OK
```

## Status

`implemented` — `apex.audit.event/v1` registered, code + run tool + 44 tests + real ledger
(`audit/2026-12.jsonl`, 3 events: 2 `intent_seen` + 1 `mode_change`, head
`b418bae3f595b4dd…`). Order: 6/10.
