---
title: 08.09 — Paper / Live Mode Gate
component: mode_gate
layer: 08
status: implemented
updated: 2026-12-29
---

# 08.09 — Paper / Live Mode Gate

## Kaam

Tay karna ke is waqt order **paper** (simulated), **micro-live** (chhoti size) ya **live**
jaayega — aur live karne ki ijazat dene ki shartein check karna: mode record, insaan ka
arm, staged promotion, aur HITL confirmation ki zaroorat. Default `paper`; live kabhi
default nahi.

## Research basis

| Baat | Kahan se |
|---|---|
| Pehli 100 trades manual approval; phir staged autonomy (paper → micro-live → live) | `../../../docs/agno-layer-research.md` Layer 08 |
| Order placement HITL ka asli use case — insaan approve karega tabhi send | `../../../docs/agno-layer-research.md` Layer 08 (`@tool(requires_confirmation=True)`) |
| Kisi layer ko live trading permission tab tak nahi jab tak contract, failure handling, evaluation, governance approval define na ho | `notion_research/layer08` integration note |
| Live ko track record, fills, equity chahiye — jo aaj maujood nahi | `../../07_strategy/CONTEXT.md`; `../../07_strategy/09_risk_limits/CONTEXT.md` (`account.available: false`) |
| Staged promotion evidence | `../../07_strategy/02_research_protocol/CONTEXT.md` (validated strategy); `../../07_strategy/04_strategy_library/CONTEXT.md` (`library_state: empty`) |

## Research — jo data sach mein maujood hai

| Cheez | Halat | Gate mein |
|---|---|---|
| Mode record | **Nahi** — pehli baar banega, default `paper` | `state/mode.json` missing → `paper`, live request reject |
| Validated strategy / live edge | **Nahi** — library empty, 0 validated | live promotion ka precondition fail |
| Live track record / fills | **Nahi** — 0 fills, 0 closed trades | promotion evidence `unavailable` → live reject |
| Trade count (live fills) | **Nahi** | manual-approval counter 0 |
| HITL confirmation (08.04) | Mechanism **nahi** — confirmation record file plan | live send ke liye confirmed record zaroori |
| MT5 terminal `trade_allowed` | **false** (2026-12-13 probe) | live send broker hi block karta hai — gate is se pehle band |
| Account equity | **Nahi** | micro-live size cap verify nahi ho sakti → live reject |

Aaj ka expected mode: `paper` — koi live order nahi.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Mode state | `state/mode.json` | primary — missing → default paper |
| Kill switch (08.08) | `../08_kill_switch/state/kill_switch.json` (08.08) | live ke liye zaroori |
| Fill tracking (08.05) | `../05_fill_tracking/fills/<date>.jsonl` | promotion counters |
| Lifecycle (08.06) | `../06_trade_lifecycle/trades/<trade_id>.json` | closed trades count |
| Strategy library (07.04) | `../../07_strategy/04_strategy_library/library/index.json` | live promotion precondition |
| Broker config | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` | leverage / size caps |

## Does

- **Mode record** `state/mode.json`: `mode` (`paper` / `micro_live` / `live`), `armed_by`
  (insaan id), `armed_at`, `reason`, `max_lots_micro_live`, `manual_approval_required`
  (true; pehle 100 live trades), `live_trades_completed`, `digest`.
- **Default `paper`**: mode file na ho to paper; paper mein `04_order_routing` broker ko
  order nahi bhejta — simulated fill (quote / observed spread se) likhta hai.
- **Live gate checks** (sab pass hone chahiye, warna live send reject):
  1. mode record `live` ya `micro_live` + `armed_by` insaan + fresh (< policy window)
  2. kill switch `clear`
  3. `04_order_routing` ka HITL confirmation record maujood aur order digest se match
  4. validated strategy (07.04 `library_state != empty`) aur intent `propose`
  5. `trade_allowed` broker/terminal se true (probe: aaj false)
  6. equity / margin data fresh (08.02)
  7. `micro_live` mein lots cap (`max_lots_micro_live`)
- **Promotion policy** (documented, deterministic thresholds; aaj evidence `unavailable`):
  paper → micro_live: ≥ N paper trades + reconciliation clean + kill switch 0 trips in
  window; micro_live → live: ≥ 100 live trades manual approval ke baad + reconciliation
  clean + account/margin verified. Evidence na ho → `promotion_unavailable`, live reject.
- Output: `mode` + `live_allowed` + `checks[]` + `reason_codes[]`.

## Spec — record schema `apex.mode.gate/v1` (registered in `_shared/records.py`)

Required keys: `as_of`, `available`, `mode`, `live_allowed`, `manual_approval_required`,
`checks[]`, `reason_codes[]`, `counters`, `policy`, `spec`, `limits` — plus `arm`,
`mode_record_present`, `request`, `promotion`, `evidence`.

- `mode` ∈ `paper` · `micro_live` · `live`; mode record missing/corrupt → `paper`
  (`mode_record_present: false`, reason `mode_missing_default_paper`).
- `available: true` = gate verdict usable; `live_allowed` is the fail-closed answer.
- `checks[]` fixed order: `arm_human_fresh`, `kill_switch_clear`, `order_request`,
  `hitl_confirmation`, `validated_strategy`, `intent_propose`, `broker_trade_allowed`,
  `account_fresh`, `margin_fresh`, `lot_cap` — each `{name, passed, reason, detail}`.
- `arm`: `{armed, mode, armed_by, armed_at, reason, max_lots_micro_live, digest}`; digest =
  sha256[:16] over canonical `{mode, armed_by, armed_at, reason, max_lots_micro_live}`.
- `counters`: `{evidence_available, paper_trades, live_trades_completed,
  kill_switch_trips, reconciliation_clean, manual_approval_required,
  manual_approval_remaining}` — missing evidence stays `null`, never 0.
- `promotion`: `{stage, next, eligible, complete, evidence_available, blockers[],
  required, observed}`.
- `policy`: thresholds (`arm_ttl_hours 24`, `confirmation_ttl_minutes 15`,
  `max_terminal_age_hours 24`, `max_account_age_days 1`, `manual_approval_trades 100`,
  `max_lots_micro_live 0.01`, `min_paper_trades 20`, `min_live_trades 100`,
  `max_kill_switch_trips 0`).

**Writes:** `state/mode.json` (mode state); gate verdict `04_order_routing` ke routing
record mein embed hota hai ya 08.04 in-process `gate_state(...)` call karta hai.

**Reason codes:** `mode_missing_default_paper`, `mode_paper`, `mode_not_armed`,
`mode_arm_stale`, `arm_digest_mismatch`, `arm_actor_not_human`, `kill_switch_armed`,
`kill_switch_unavailable`, `order_request_missing`, `confirmation_missing`,
`confirmation_not_approved`, `confirmation_digest_mismatch`, `confirmation_expired`,
`confirmation_actor_not_human`, `no_validated_strategy`, `intent_not_propose`,
`broker_trade_not_allowed`, `broker_status_unavailable`, `account_unavailable`,
`margin_unavailable`, `lot_cap_exceeded`, `promotion_unavailable`,
`insufficient_paper_trades`, `insufficient_live_trades`, `reconciliation_not_clean`,
`kill_switch_trips_in_window`, `already_live`.

## Logic design

`gate_state(as_of, mode_record, arm, request, confirmation, kill_switch, library,
broker_status, account, margin, evidence, spec)` — pure function, no I/O, stdlib only.

1. **Clock.** `as_of` ISO timestamp (bare date = us UTC din ka 23:59:59Z); `now` = wohi.
   Har freshness/expiry check `now - ts` hai; future timestamp fail-closed.
2. **Mode resolution.** `mode_record` missing/corrupt → `mode=paper` + reason
   `mode_missing_default_paper`. Mode ∈ {paper, micro_live, live}; koi aur value → `paper`.
3. **Arm check** (`arm = explicit arg ya mode_record.arm`; paper mein hamesha fail):
   actor insaan ho (`llm`/`agent`/`auto`/`system`/`bot`/`strategy`/`capy`/`particle`/`model`
   reject), digest recompute match kare, `arm.mode == mode`, `armed_at <= now`,
   `now - armed_at <= arm_ttl_hours` (24h). Fail: `arm_actor_not_human`,
   `arm_digest_mismatch`, `mode_not_armed`, `mode_arm_stale`.
4. **Kill switch** (08.08 state): missing / `available false` / `status unavailable` →
   `kill_switch_unavailable`; `armed true` ya `status armed` → `kill_switch_armed`;
   `armed false` ya `status clear` → pass.
5. **Order request** (live send ke liye): `order_digest` + `lots` laazmi →
   warna `order_request_missing`.
6. **HITL confirmation** (08.04): `decision == approve`, `confirmed_by` insaan,
   `order_digest` order ke digest ke barabar, expiry = `expires_at` warna
   `confirmed_at + 15 min`; expired/future → `confirmation_expired`; digest mismatch →
   `confirmation_digest_mismatch`; absent → `confirmation_missing`; decision reject →
   `confirmation_not_approved`.
7. **Strategy evidence.** 07.04 index: `library_state != empty` aur validated count > 0
   (`validation.validated_ids` warna `registered.by_status.validated` warna
   `counts.active`) → warna `no_validated_strategy`. Intent `propose` → warna
   `intent_not_propose`.
8. **Broker flag.** `trade_allowed is True` aur `observed_at` 24h ke andar, future nahi;
   False → `broker_trade_not_allowed`; missing/stale → `broker_status_unavailable`.
9. **Account & margin.** Account snapshot `available true`, `equity > 0`, `as_of` ≤ 1 din
   purana → warna `account_unavailable`. Margin snapshot `available true` + fresh → warna
   `margin_unavailable`.
10. **Lot cap.** Micro-live: `0 < lots <= max_lots_micro_live` (arm override warna 0.01)
    → warna `lot_cap_exceeded`; live: sirf `lots > 0` (micro cap lagu nahi).
11. **Verdict.** `live_allowed = mode in {micro_live, live} AND har check pass`. Koi bhi
    missing/unavailable input ek failed check hai → false.
12. **Promotion evidence.** paper → micro_live: `paper_trades >= 20`,
    `reconciliation_clean`, `kill_switch_trips <= 0`, validated strategy. micro_live →
    live: `live_trades >= 100`, wahi + fresh account + margin. Evidence missing →
    blocker `promotion_unavailable` → top-level reason code `promotion_unavailable`.
    Promotion sirf evidence batati hai — mode sirf insaan ke `--arm` se badalta hai.
13. **Counters / manual approval.** `manual_approval_required = true` jab tak live trade
    count unknown ho ya < 100.
14. **Emit** record; run tool `publish_one(..., MODE_GATE, state/mode.json)` likhta hai.

Edge cases: paper mein hamesha `live_allowed false`; paper record mein mila valid arm
ignore hota hai; tampered arm/digest fail; doosre order ke digest ki confirmation fail;
gate `as_of` ke baad ka data nahi parhta (no look-ahead) aur future `armed_at` /
`observed_at` / account snapshot reject karta hai.

## Check

Real run (`python _tools/run_mode_gate.py --date 2026-12-24`, as_of 2026-12-29T10:11:40Z):

- `mode: paper`, `live_allowed: false`, `mode_record_present: false`,
  `manual_approval_required: true`; kill switch `clear` (08.08 state present);
  library `library_state: empty`, `validated: 0`; account `available: false` →
  `account_unavailable`; margin missing → `margin_unavailable`; broker flag missing →
  `broker_status_unavailable`; promotion blockers `['promotion_unavailable',
  'no_validated_strategy']`; counters sab `null`, `evidence_available: false`.
- `--probe-mt5`: terminal ne `trade_allowed: true` diya (observed 2026-12-29T10:11:43Z) —
  broker check pass, phir bhi `mode: paper`, `live_allowed: false`.
- `--arm micro_live --armed-by abubakar` → arm accepted, `arm_human_fresh` PASS, par
  order request / confirmation / strategy / account / margin missing → `live_allowed:
  false`; `--disarm` se wapas `paper` (final state paper).
- `python -m unittest tests.test_mode_gate` → **67 tests OK**
- `python -m unittest discover -s tests` → **1765 tests**, sirf 3 pre-existing
  `test_pipeline.TestPipelineComposes` failures — koi naya nahi
- links check → 388 links / 120 files, all resolve
- paths check → no missing paths in implemented files

## Failure modes

| Kya | Rok |
|---|---|
| Default live assume karna | default `paper`; missing mode = paper |
| LLM live arm kar de | arm record `armed_by` insaan; LLM ka tool nahi |
| Bina confirmation live send | live gate confirmation digest match maangta hai |
| Paper aur live fills mil jayen | har record `mode` tag; fills mode ke saath |
| Promotion bina evidence | `promotion_unavailable` → live reject |
| Broker `trade_allowed: false` ke bawajood send | gate terminal flag check karta hai |

## Status

`implemented` — `mode_gate.py` + `_tools/run_mode_gate.py` + `tests/test_mode_gate.py`
(67 tests) + `state/mode.json` (aaj: `mode: paper`, `live_allowed: false`).
Order: 3/10.
