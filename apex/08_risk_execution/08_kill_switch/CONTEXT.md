---
title: 08.08 — Kill Switch
component: kill_switch
layer: 08
status: implemented
updated: 2026-12-29
---

# 08.08 — Kill Switch

## Kaam

Ek **independent** switch jo har haalat mein naye orders rok deta hai aur (armed hone par)
open orders cancel karne ka signal deta hai. Do tarah se trip hota hai: **manual** (insaan)
aur **automatic** (risk/margin/reconciliation breach se). Dis-arm **sirf insaan** karta hai —
LLM, strategy ya koi downstream component kill switch ko utha nahi sakta.

## Research basis

| Baat | Kahan se |
|---|---|
| Kill switch har haal mein independent — staged autonomy ke baad bhi | `../../../docs/agno-layer-research.md` Layer 08 ("kill switch har haal mein independent") |
| Kill switch incident runbook, governance ka hissa | `../../../docs/agno-layer-research.md` §Khud banana hoga; `../../../docs/notion-research-map.md` §3.3 (Layer 10 governance) |
| Stress/margin breach par contingency action | `notion_research/layer08` §3 ("stress losses, expected shortfall and contingency actions") |
| Drawdown / daily-loss stop, kill switch trigger | `../../07_strategy/09_risk_limits/CONTEXT.md` (`max_drawdown_pct` 8.0, `daily_loss_limit_pct` 2.0) |
| Reconciliation mismatch → alert | `notion_research/layer08` §8 ("reconciliation alerts") |
| Har trip/dis-arm audit record | `../10_audit/CONTEXT.md` |

## Research — jo data sach mein maujood hai

| Cheez | Halat | Switch mein |
|---|---|---|
| Account equity / day P&L / drawdown | **Nahi** (MT5 live only) | auto-trip triggers `unavailable` — trip nahi, magar `state` mein `unverified_triggers[]` |
| Reconciliation record (08.07) | **Nahi** — pehla order/position hi nahi | mismatch trigger `unavailable` |
| Margin record (08.02) | **Nahi** | margin-level trigger `unavailable` |
| Manual trip | File-based | insaan state file likhta/touch karta hai |
| Mode record (08.09) | Default `paper` | paper mode mein bhi kill switch armed ho sakta hai |
| Pretrade rejections (08.01) | **Nahi** — folder abhi nahi | broker-rejects trigger `unavailable` |
| Risk limits policy (07.09) | **Maujood** `../../07_strategy/09_risk_limits/limits/2026-12-24.json` | daily-loss 2.0 / drawdown 8.0 thresholds + digest |

Aaj: koi order/position nahi, koi trigger breach nahi — expected state `armed: false`,
`trigger: null`, `unverified_triggers`: all six triggers.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Manual arm/disarm record | `state/<manual>.json` (insaan likhta hai; default kill_switch_manual.json) | haan |
| Prior state | `state/kill_switch.json` | haan — missing = fresh baseline; corrupt = refuse overwrite |
| Pretrade rejections (08.01) | `../01_pre_trade_risk/pretrade/<date>/<order_id>.json` | trigger signal — broker reject count |
| Reconciliation (08.07) | `../07_position_reconciliation/recon/<date>.json` | haan — mismatch trigger |
| Margin / stress (08.02) | `../02_stress_margin/margin/<date>.json` | haan — margin trigger |
| Risk limits (07.09) | `../../07_strategy/09_risk_limits/limits/<date>.json` | policy thresholds |
| Account snapshot | `state/<account>.json` (default account_snapshot.json) | haan — daily loss / drawdown / margin level / broker stale trigger |

Manual record shape (insaan likhta hai):

```json
{
  "action": "arm",
  "actor": "human:<id>",
  "reason": "operator emergency stop",
  "at": "2026-12-29T10:00:00Z",
  "id": "manual-2026-12-29-01"
}
```

`action` = `arm` ya `disarm`; `actor` `human:<id>` ke bagair request reject hoti hai.
Account snapshot shape (jab MT5 capture ho): `as_of` (ISO timestamp), `available`,
`equity`, `balance`, `day_pnl_pct`, `drawdown_pct`, `margin_level_pct`, `connected`.
Recon record: `as_of`, `available`, `status` (`clean` / `mismatch`), ya `matched` /
`mismatch_count` / `mismatches`. Margin record: `as_of`, `available`, `margin_level_pct`.

## Does

- **State file** `state/kill_switch.json`:
  - `as_of`, `available`, `status` (`clear` / `armed`), `armed` (bool), `trigger`
    (`manual` / `daily_loss` / `drawdown` / `margin_level` / `reconciliation_mismatch` /
    `broker_unavailable` / `broker_rejects`), `actor` (insaan id ya component), `reason`,
    `armed_at`, `disarmed_at`, `unverified_triggers`, `sequence`, `digest`,
    `cancel_open_orders`, `cancel_signal`, `last_manual`, `triggers[]`, `inputs`, `spec`, `limits`
- **Automatic trip** (keval trip, kabhi dis-arm nahi) — priority order:
  `daily_loss` → `drawdown` → `margin_level` → `reconciliation_mismatch` →
  `broker_unavailable` → `broker_rejects`. Pahla breach trigger banta hai; armed switch
  apna pahla trigger/armed_at rakhta hai, sequence nahi barhta.
- **Dis-arm** sirf manual record se: `actor` `human:<id>`, `reason`, `at`; automatic/LLM
  component dis-arm ki koshish kare to record `rejected` + audit (`kill_switch_disarm_rejected`).
- **Read contract**: `read_state(path)` → `{available, armed, status, blocked, ...}`;
  missing / unreadable / digest mismatch → `available: false`, `status: unavailable`,
  `blocked: true`. `trading_allowed(path)` → `(False, kill_switch_unavailable | kill_switch_armed)`
  ya `(True, None)`. `01_pre_trade_risk` armed check karta hai; armed → reject
  `kill_switch_armed`; state missing → fail-closed `kill_switch_unavailable`.
- Cancel-open-orders signal: `cancel_open_orders: true` jab armed ho — `04_order_routing`
  ko cancel request (paper mein simulated).
- Har change (arm, trip, disarm, rejected disarm attempt) `audit/<yyyy-mm>.jsonl` mein
  append — 08.10 audit-event line shape (`event_id`, `ts`, `seq`, `type`, `actor`, `mode`,
  `payload`, `prev_hash`, `hash`) ke saath hash chain; 08.10 banne par wahi ingest karega.

## Spec — record schema `apex.killswitch.state/v1`

Required keys: `as_of`, `available`, `status`, `armed`, `trigger`, `actor`, `reason`,
`armed_at`, `disarmed_at`, `unverified_triggers`, `sequence`, `digest`, `spec`, `limits`.
(`trigger`, `armed_at`, `disarmed_at` nullable via `_shared/records.py` `NULLABLE`.)

**Writes:** `state/kill_switch.json`, `audit/<yyyy-mm>.jsonl`

**Status values:** `clear` (armed false) · `armed` · `unavailable` (state file missing/corrupt
— reader only returns this when the file cannot be trusted).

| Key | Kya |
|---|---|
| `as_of`, `available`, `status`, `armed` | header + current halt state |
| `trigger`, `actor`, `reason`, `armed_at`, `disarmed_at` | who tripped it, why, when; `trigger` null jab clear |
| `unverified_triggers[]` | auto triggers jinka input nahi / stale / future — kabhi breach nahi bante |
| `sequence`, `digest` | state change counter + sha256 digest (schema keys chhod kar) tamper check ke liye |
| `cancel_open_orders`, `cancel_signal` | armed hone par routing ke liye cancel signal |
| `last_manual` | aakhri manual record key — same record do baar apply nahi hota |
| `triggers[]` | har trigger ka row: `name`, `status` (`breach` / `ok` / `unavailable`), `value`, `threshold`, `detail` |
| `inputs` | account / reconciliation / margin / pretrade / policy availability summary |
| `spec` | trigger priority, thresholds (policy-won), manual actor prefix, paths |
| `limits` | caveats — unverified triggers trip nahi karte, manual-only disarm, fail-closed reader |

## Logic design (step-by-step)

1. **Prior state**: `state/kill_switch.json` load karo; digest verify karo. Missing → fresh
   baseline (armed false, sequence 0). Corrupt/digest mismatch → run tool refuse (exit 2),
   state overwrite nahi — fail-closed.
2. **Thresholds**: `effective_limits(policy, spec)` — 07.09 `policy.daily_loss_limit_pct` /
   `max_drawdown_pct` valid ho to wahi, warna spec defaults (2.0 / 8.0). `margin_level_min_pct`
   150 (broker margin-call/stop-out schedule nahi, is liye apna conservative threshold),
   `max_account_age_minutes` 60, `max_record_age_days` 7, `max_broker_rejects` 3.
3. **Manual record** (agar maujood aur pehle apply nahi hua):
   - `actor` `human:<id>` nahi → reject event (`kill_switch_disarm_rejected` for disarm,
     `kill_switch_request_rejected` for arm/unknown); state untouched.
   - `arm`: clear ho to armed true, `trigger: manual`, `armed_at: at`, sequence +1, event
     `kill_switch_armed`. Already armed → no-op (pahla trigger rehta hai).
   - `disarm`: armed ho to clear (`trigger` null, `armed_at` null, `disarmed_at: at`),
     sequence +1, event `kill_switch_disarmed`. Clear par no-op.
   - Same record ka key `last_manual` mein — dobara run par idempotent.
4. **Contexts** (deterministic, time pinned at `now`):
   - `account_context`: snapshot `as_of` fresh (≤ 60 min) aur future-dated nahi; `day_pnl_pct`,
     `drawdown_pct`, `margin_level_pct`, `connected` numbers/bool. Stale → fresh false.
   - `recon_context`: record `as_of` ≤ 7 din; `mismatch_count` / `mismatches` / `matched` /
     `status` se mismatch bool; koi recognizable field nahi → unavailable.
   - `margin_context`: 08.02 margin record (fresh, `margin_level_pct`) warna fresh account
     snapshot ka `margin_level_pct`; warna unavailable.
   - `pretrade_context`: is date ke pretrade records; `verdict/status == rejected` aur
     `reason_codes` mein `broker_reject` / `broker_unavailable` / `broker_error` /
     `broker_status_rejected` gino; folder khali → unavailable.
5. **Trigger rows** (sab evaluate hote hain, priority order mein):
   - `daily_loss`: fresh account + `day_pnl_pct <= -limit` → breach.
   - `drawdown`: fresh account + `drawdown_pct >= limit` → breach.
   - `margin_level`: `margin_level_pct <= threshold` → breach.
   - `reconciliation_mismatch`: recon mismatch → breach.
   - `broker_unavailable`: snapshot fresh AND `connected != false` → ok; stale ya
     `connected == false` → breach; snapshot hi na ho / future → unavailable.
   - `broker_rejects`: count `>= max_broker_rejects` → breach.
   Koi bhi missing/stale/future input = `unavailable` — number invent nahi hota.
6. **Auto trip**: agar state clear hai aur koi breach hai → pehla breach (priority) trigger,
   arming: `armed true`, `actor: service:kill_switch`, `armed_at: now`, sequence +1, event
   `kill_switch_armed` (`payload.mode: auto`). Armed hai to kuch nahi badalta.
7. **Digest + write**: payload validate via `_shared/records.py`, `state/kill_switch.json`
   likho, events ko `audit/<yyyy-mm>.jsonl` mein hash chain ke saath append karo.

**Look-ahead kyun nahi:** koi price history scan/fit nahi — sirf current inputs jo `now`/`as_of`
par pinned hain; future-dated snapshot stale ki tarah unavailable hai; thresholds policy record
se deterministic. Reader digest verify karta hai — tampered record unavailable.

## Writes

| Output | Path |
|---|---|
| Kill switch state | `state/kill_switch.json` |
| Kill switch audit | `audit/<yyyy-mm>.jsonl` |

## Check

```
python _tools/run_kill_switch.py --date 2026-12-29 --now 2026-12-29T10:30:00Z
python -m unittest tests.test_kill_switch
```

- Automatic trip sirf `armed: true` set kare — dis-arm nahi
- LLM/component disarm attempt → rejected + audit line
- State missing → pretrade reject (`kill_switch_unavailable`), default allow nahi
- Aaj: `armed: false`, `unverified_triggers` mein all six triggers

## Failure modes

| Kya | Rok |
|---|---|
| Kill switch ko bypass karna | Har send path armed check karta hai; state missing = fail-closed |
| LLM/strategy switch utha de | Dis-arm sirf insaan ke record se; auto disarm attempt audit hota hai |
| Trip ke baad bhi purane open orders live | Armed par cancel signal |
| State file corrupt | `unavailable` → pretrade reject; run tool corrupt file overwrite nahi karta |
| Ek hi breach par baar baar trip | Idempotent sequence + trigger pehla record |
| State tamper ho jaye | sha256 digest verify; mismatch → unavailable |

## Code

| File | Kaam |
|---|---|
| `kill_switch.py` | `KillSwitchSpec`, contexts, `evaluate_triggers`, `kill_switch_state`, `read_state`, `trading_allowed`, `append_audit`, `verify_audit` |
| `../../_tools/run_kill_switch.py` | captures se state + audit likhta hai |
| `../../tests/test_kill_switch.py` | 39 tests (auto trip, precedence, manual arm/disarm, reject, read contract, audit chain, real captures) |

## Evidence — 2026-12-29

`python _tools/run_kill_switch.py --date 2026-12-29 --now 2026-12-29T10:30:00Z`:

```
2026-12-29: status clear | armed False | trigger None | actor service:kill_switch | sequence 0 | cancel_open_orders False
  reason: clear: no manual arm and no automatic trigger breached; unverified triggers: daily_loss, drawdown, margin_level, reconciliation_mismatch, broker_unavailable, broker_rejects
  unverified_triggers: ['daily_loss', 'drawdown', 'margin_level', 'reconciliation_mismatch', 'broker_unavailable', 'broker_rejects']
    daily_loss: unavailable | value None | threshold -2.0 | no account snapshot on disk
    drawdown: unavailable | value None | threshold 8.0 | no account snapshot on disk
    margin_level: unavailable | value None | threshold 150.0 | no margin level on disk (08.02 margin record or account snapshot)
    reconciliation_mismatch: unavailable | value None | threshold 0 | no reconciliation record
    broker_unavailable: unavailable | value None | threshold None | no account snapshot on disk
    broker_rejects: unavailable | value None | threshold 3 | no pretrade records for this date
  thresholds source: 07_strategy/09_risk_limits | digest 0503a1ba72e2dece
  audit: no change
  written 08_risk_execution/08_kill_switch/state/kill_switch.json
```

`python -m unittest tests.test_kill_switch`: 39 tests OK.

## Status

`implemented` — `apex.killswitch.state/v1` registered, code + run tool + 39 tests + real state
record (clear, 6 unverified triggers). Order: 2/10.
