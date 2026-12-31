---
title: 10.06 — Observability aur Tracing
component: observability_tracing
layer: 10
status: implemented
updated: 2026-12-30
---

# 10.06 — Observability aur Tracing

## Kaam

Har run/decision ka **trace**: kaunsa step, kaunsa actor, kaunsa tool call (args ka
digest — value kabhi nahi), latency, cost, status aur error. Service health ka day
report: kaunse sources check hue, last event kab aaya, broker/feed available tha ya
nahi. Jawab: "kya chala, kitna time aur cost laga, kahan fail hua, aur audit trail se
match karta hai?"

Yeh component **sirf observe karta hai** — koi gate nahi, koi action nahi. Aaj ka
seedha jawab: audit ledger ke 5 events se 3 derived runs + 2 agent brief runs = 5
traces; latency aur cost telemetry `unavailable` (koi timing record nahi).

## Research basis

| Baat | Kahan se |
|---|---|
| AgentOS + db + tracing + scheduler: "har run ka trace, session replay, tool call args, latency, cost, approvals queue, roles/scopes" | `../../../docs/agno-layer-research.md` §Layer 10 |
| Operational Monitoring: latency, uptime, errors, data outage, API failures, queue backlogs, execution anomalies; inputs service metrics, logs, traces, broker status, feed health | `../../../notion_research/layer10.md` §4 |
| Audit ledger — append-only hash-chained event record (trace ka truth source) | `../../08_risk_execution/10_audit/CONTEXT.md` |
| Agent layer — dry-run default, decision briefs, workflow steps | `../../agents/CONTEXT.md`, `../../agents/DESIGN.md` |
| Eval performance metrics — latency / cost per decision (aaj `unavailable`) | `../../09_learning_eval/02_evaluation_harness/CONTEXT.md` |
| Account snapshot / broker availability | `../../08_risk_execution/07_position_reconciliation/CONTEXT.md` |
| Secrets log mein nahi — sirf hash aur metadata | `../../_shared/policies/security.md` §Logging |
| Record envelope — har record apna schema batata hai | `../../_shared/contracts/record-envelope.md` |

## Research — jo data sach mein maujood hai (2026-12-30)

| Cheez | Halat | Tracing mein |
|---|---|---|
| Audit ledger (08.10) | **Maujood** — `../../08_risk_execution/10_audit/audit/2026-12.jsonl`: 5 events, hash chain verify pass (seq 1..5, head `b5b400e53c63`): 2 `intent_seen` (2026-12-24T23:59:59Z, `service:decision_gate`), 1 `mode_change` (2026-12-29T10:11:51Z, `service:mode_gate`), 2 `reconciliation` (2026-12-29T23:59:59Z, `service:position_reconciliation`) | 3 derived run traces (decision_gate ok, mode_gate ok, reconciliation unknown) |
| Agent decision briefs | **Maujood** — 2 briefs: `../../agents/records/decision_brief/EURUSD/2026-12-20.json`, `../../agents/records/decision_brief/XAUUSD/2026-12-20.json` (dry-run) | 2 agent_brief traces (`observe -> review -> gate` steps, gate `stopped`) |
| Latency / duration telemetry | **Nahi** — koi timing record nahi | `duration_ms: null`, `latency_ms: null`, latency `unavailable` |
| Cost telemetry | **Nahi** — cost ledger 0 records | `cost: null`, cost `unavailable` |
| Tool-call logs (AgentOS) | **Nahi** — koi trace DB ya tool call record nahi | 0 tool calls |
| Eval performance (09.02) | **Unavailable** — eval run present (`../../09_learning_eval/02_evaluation_harness/evals/2026-12-30.json`) magar usmein latency/cost fields nahi | perf source checked, `no latency/cost fields` |
| Broker availability | **Maujood** — `../../08_risk_execution/07_position_reconciliation/recon/2026-12-29.json` `no_book`, account snapshot `../../08_risk_execution/07_position_reconciliation/recon/account/2026-12-29.json` connected `mt5.live`, equity `5,826,362.00 USD` | health `broker_available: pass` |
| Mode / kill switch state | **Maujood** — mode `paper` (`live_allowed: false`, `manual_approval_required: true`); kill switch `clear`, `armed: false`, `sequence: 0` | health `mode: pass`, `kill_switch: pass` |
| Scheduler runs | **Nahi** — koi schedule-kind run nahi | health `scheduler: unavailable` |
| Audit chain integrity | **Maujood** — 5 events hash-chained, verify pass | health `audit_chain: pass`, `trace_coverage: pass` (5/5) |

Aaj ka expected jawab: `status: partial` (audit-derived traces only), 5 run traces
(3 audit-derived + 2 agent brief), health report: `audit_chain: pass`,
`trace_coverage: pass`, `broker_available: pass`, `mode: pass`, `kill_switch: pass`,
`latency_available: unavailable`, `cost_available: unavailable`,
`scheduler: unavailable`.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Audit ledger (08.10) | `../../08_risk_execution/10_audit/audit/2026-12.jsonl` | primary trace source |
| Agent decision briefs | `../../agents/records/decision_brief/EURUSD/2026-12-20.json`, `../../agents/records/decision_brief/XAUUSD/2026-12-20.json` | agent run refs |
| Reconciliation + account snapshot (08.07) | `../../08_risk_execution/07_position_reconciliation/recon/2026-12-29.json`, `../../08_risk_execution/07_position_reconciliation/recon/account/2026-12-29.json` | broker availability |
| Mode / kill switch state | `../../08_risk_execution/09_mode_gate/state/mode.json`, `../../08_risk_execution/08_kill_switch/state/kill_switch.json` | health snapshot |
| Eval runs (09.02) | `../../09_learning_eval/02_evaluation_harness/evals/2026-12-30.json` | performance eval status |
| Cost ledger (09.08) | `../../09_learning_eval/08_cost_mistake_ledger/ledger/` | cost telemetry (aaj 0 records) |
| Run feed | `--runs <jsonl>` | haan — naye run/trace events (AgentOS / scheduler) |
| Existing traces | `tracing/index.json` | idempotent resume |

## Does

- **Run trace** (`apex.trace.run/v1`): `run_id` (`run-` + sha256(source |
  source_ref | started_at | actor)[:16]), `kind`, `actor`, `source`, `source_ref`,
  `started_at`, `ended_at`, `duration_ms` (nullable), `cost` (nullable), `status`
  (`ok` / `error` / `unknown`), `steps[]` (`{step, actor, status, tool_calls[],
  latency_ms, cost, evidence_ref}`, plus `event_id`/`seq`/`outcome` on audit-derived
  steps), `tool_calls[]` (`{name, args_digest, status}`, `redacted_fields` jab
  scrubber ne kuch mask kiya), `errors[]`, `telemetry` (`{latency, cost, tool_calls}`),
  `caveats[]`, `schema`.
- **Trace index** (`apex.trace.index/v1`): `as_of`, `status` (`empty` / `partial` /
  `available`), `runs[]` summary (`run_id`, `kind`, `actor`, `started_at`, `status`,
  `duration_ms`, `steps`, `tool_calls`), `counts` (`total`, `by_kind`, `by_status`),
  `telemetry` (`latency`, `cost`, `tool_calls`, `runs_with_latency`,
  `runs_with_cost`), `spec`, `limits`, `schema`.
- **Health report** (`apex.obs.health/v1`): `as_of`, `status` (`partial` /
  `available` / `unavailable`), `sources_checked[]` (`{name, available,
  last_event_at, status, detail}`), `checks[]` (`audit_chain`, `trace_coverage`,
  `broker_available`, `mode`, `kill_switch`, `latency_available`, `cost_available`,
  `scheduler` — `pass` / `fail` / `warn` / `unavailable`), `last_event_at`, `reason`,
  `spec`, `limits`, `schema`.
- **Derive from audit** — audit event type → run kind map (`intent_seen` →
  `decision_gate`, `mode_change` → `mode_gate`, `reconciliation` →
  `reconciliation`, …); same actor + same ts events grouped into ek run; steps =
  events; `duration_ms` null unless explicit `--runs` data. Step status: event
  type `error` → `error`; payload outcome `unavailable`/`failed`/`error`/`timeout`
  → `unknown`; warna `ok`. Run status: any error → `error`; any unknown → `unknown`;
  warna `ok`.
- **Derive from briefs** — one `agent_brief` run per decision brief; steps from
  `workflow.steps` (`stopped: true` → step `status: stopped`); actor
  `agent:<workflow name>`; `duration_ms` null.
- **Run feed (`--runs`)** — jsonl of `{kind, started_at, ended_at?, duration_ms?,
  cost?, actor?, status?, steps[], tool_calls[]}`; validate whitelist + timestamps
  + non-negative numbers; unusable line → exit 2 (kuch likha nahi jata). Latency/cost
  tabhi available hote hain jab feed ya record value de.
- **No invented metrics:** latency/cost `null` jab source na ho; `unavailable` clearly
  likha.
- **Scrubber:** tool call args ka sha256 digest (scrubbed args par); secret-named keys
  aur secret-shaped values (`sk-…`, `ghp_…`, `Bearer …`, JWT) `<redacted>`; raw value
  ya key kabhi record mein nahi; record par `assert_no_secrets` guard.
- **Dedupe / immutability:** same `run_id` same content → skip; existing file
  different → `TraceConflict`, exit 1; existing run file kabhi overwrite nahi hota.
- **Coverage check:** har audit event (ts ≤ as_of) ka ek trace step hona chahiye;
  missing → health `trace_coverage: fail`.
- **Look-ahead:** events/briefs/recon/mode/kill/eval/feed sab date ≤ as_of; future
  records ignore hote hain.

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.trace.run/v1` | `run_id`, `kind`, `actor`, `source`, `source_ref`, `started_at`, `ended_at`, `duration_ms`, `cost`, `status`, `steps`, `tool_calls`, `errors`, `telemetry`, `caveats`, `schema` | `tracing/runs/<run_id>.json` |
| `apex.trace.index/v1` | `as_of`, `status`, `runs`, `counts`, `telemetry`, `spec`, `limits`, `schema` | `tracing/index.json` |
| `apex.obs.health/v1` | `as_of`, `status`, `sources_checked`, `checks`, `last_event_at`, `reason`, `spec`, `limits`, `schema` | `observability/health/<date>.json` |

Nullable (`NULLABLE_BY_SCHEMA`): `apex.trace.run/v1` → `ended_at`, `duration_ms`,
`cost`; `apex.obs.health/v1` → `last_event_at`, `reason`.

**Writes:** `tracing/runs/<run_id>.json`, `tracing/index.json`,
`observability/health/2026-12-30.json` (day file).

## Logic design (step-by-step)

1. **Load inputs as-of** — audit ledger verify + read (read-only), agent briefs, recon
   + account snapshot, mode, kill switch, eval runs, cost ledger, run feed. Unreadable
   file / bad feed → exit 1 / exit 2.
2. **Derive audit runs** — filter events `ts <= as_of`; group by `(actor, ts)`; one
   step per event with `evidence_ref` (`audit file#event_id`); status mapping; kind
   from the type→kind map; `run_id` digest from source + ledger ref + ts + actor.
3. **Derive brief runs** — one `agent_brief` run per brief (`as_of <= date`); steps
   from `workflow.steps`; stopped step → `stopped`.
4. **Feed runs** — validate every line first (kind/status whitelist, timestamps,
   `ended_at >= started_at`, non-negative duration/cost, tool call shape); compute args
   digest from scrubbed args; drop future items; skip nothing silently on error.
5. **Dedupe** — same `run_id` same canonical content → one run; different → conflict.
   Sort by `(started_at, kind, run_id)`.
6. **Telemetry** — latency available iff any run/step has `duration_ms`/`latency_ms`;
   cost likewise; `tool_calls` count. Otherwise `unavailable` + `null`.
7. **Index** — counts, summaries, telemetry, status `empty` / `partial` / `available`.
8. **Health** — fixed checks order: audit chain verify, trace coverage, broker (latest
   recon/account ≤ as_of), mode (`paper` pass, live warn, missing unavailable),
   kill switch (clear pass, armed fail), latency, cost, scheduler (schedule-kind run).
   `sources_checked` for audit, briefs, recon, account, mode, kill, eval, cost ledger,
   scheduler, feed. Status: no runs → `unavailable`; all checks pass → `available`;
   warna `partial` with `reason` listing non-pass checks.
9. **Write** — trace files (create-only), index, health day file; then exit code.

**Look-ahead kyun nahi:** sab inputs date ≤ as_of; derived traces sirf event ts
rakhte hain, koi wall-clock duration ya server time invent nahi hota.

## Code

| File | Kaam |
|---|---|
| `observability_tracing.py` | `TraceSpec` constants, `run_identity`, `scrub_value`, `args_digest`, `normalise_tool_call`, `normalise_step`, `derive_status`, `build_run`, `load_audit`, `audit_runs`, `load_briefs`, `brief_runs`, `feed_runs`, `derive_runs`, `build_index`, `build_health`, `write_run`, `write_index`, `write_health`, `default_as_of`, `run_tracing` |
| `../../_tools/run_observability_tracing.py` | CLI: `--date`, `--runs` feed, `--out`, `--dry-run` |
| `../../tests/test_observability_tracing.py` | 46 tests (schemas, scrubber, identity, audit-derived runs, briefs, feed, index, health fail-closed, write/dedupe/conflict, run tool, real captures) |
| `tracing/index.json` | real trace index: 5 runs (partial) |
| `tracing/runs/` | 5 real trace records (3 audit-derived + 2 agent brief) |
| `observability/health/2026-12-30.json` | real health day report (`partial`) |

## Evidence — 2026-12-30 run

```
$ python _tools/run_observability_tracing.py --date 2026-12-30
observability tracing | as_of 2026-12-30 | engine 10.06 | observe-only
  agent_brief | agent:decision_cycle | 2026-12-20 | status ok | steps 3 | duration_ms None | tool_calls 0 | run-90ef349f11cd38bd | agent_brief
  agent_brief | agent:decision_cycle | 2026-12-20 | status ok | steps 3 | duration_ms None | tool_calls 0 | run-b01c378551346507 | agent_brief
  decision_gate | service:decision_gate | 2026-12-24T23:59:59Z | status ok | steps 2 | duration_ms None | tool_calls 0 | run-0abd4f0b5938063d | audit_ledger
  mode_gate | service:mode_gate | 2026-12-29T10:11:51Z | status ok | steps 1 | duration_ms None | tool_calls 0 | run-7bea2535f32df4a8 | audit_ledger
  reconciliation | service:position_reconciliation | 2026-12-29T23:59:59Z | status unknown | steps 2 | duration_ms None | tool_calls 0 | run-3d15af044ce381f8 | audit_ledger
index: status partial | runs 5 | kind agent_brief=2 decision_gate=1 mode_gate=1 reconciliation=1 | status ok=4 unknown=1 | latency unavailable | cost unavailable | tool_calls 0
health: status partial | audit_chain pass | trace_coverage pass | broker_available pass | mode pass | kill_switch pass | latency_available unavailable | cost_available unavailable | scheduler unavailable
  reason: latency_available: unavailable; cost_available: unavailable; scheduler: unavailable
written 5 | duplicates 0 | index .../tracing/index.json | health .../observability/health/2026-12-30.json

$ python _tools/run_observability_tracing.py --date 2026-12-30      # second run
written 0 | duplicates 5

$ python -m unittest tests.test_observability_tracing
Ran 46 tests — OK
```

Do baatein is output se seedha nikalti hain.

**Pehli: 5 traces hain, magar unmein se 3 audit-derived hain — timing/cost nahi.** Audit
ledger ke 5 events se 3 runs bane, 2 agent briefs se 2 runs. Sab `duration_ms: null` aur
`cost: null`; index ka telemetry `latency: unavailable`, `cost: unavailable`; health
`partial` hai — sirf tab `available` hoga jab ek `--runs` feed `duration_ms`/`latency_ms`
aur cost de (test yeh path pin karta hai). Koi number invent nahi hua.

**Doosri: reconciliation run `unknown` hai.** Uske do steps hain — pehla `unavailable`
(broker nahi mila), doosra `no_book` (broker `mt5.live` connected). Run-level status ne
unknown darj kiya, errors khali hain. Health alag se broker available (`pass`) aur
audit chain (`pass`, 5/5 events covered) batati hai.

## Failure modes

| Kya | Rok |
|---|---|
| Trace mein secret / API key aa jaye | Args digest only + scrubber (secret-named key aur pattern dono) + `assert_no_secrets` |
| Latency ya cost invent ho | Data na ho to `null` + `unavailable`; health kabhi green nahi |
| Action bina trace ke ho jaye | Har audit event se derived run; `trace_coverage` check missing → fail |
| Trace audit se match na kare | `evidence_ref` (ledger file + event_id) har step par; chain verify health mein |
| Health "green" dikhe jab telemetry hi na ho | Status `partial`; latency/cost checks `unavailable` |
| Trace khud gate ya action le | Observe-only; koi allow/deny nahi; ledger read-only |
| Same run double count / overwrite | Deterministic `run_id`; dedupe; existing file different → conflict exit 1 |
| Feed mein galat line silently chale | Poora feed pehle validate; ek line galat → exit 2, kuch nahi likha |

## Check

```
python _tools/run_observability_tracing.py --date 2026-12-30   # partial; 5 runs (3 audit-derived + 2 briefs)
python -m unittest tests.test_observability_tracing            # 46 tests
python -I _tools/links.py
python -I _tools/paths.py
```

## Status

`implemented` — `apex.trace.run/v1`, `apex.trace.index/v1`, `apex.obs.health/v1`
registered in `_shared/records.py`; code + run tool + 46 tests + real records:
`tracing/index.json` (`partial`, 5 runs: 3 audit-derived + 2 agent brief; latency/cost
`unavailable`), 5 trace files under `tracing/runs/`, health
`observability/health/2026-12-30.json` (`partial`; audit_chain pass, trace_coverage
pass, broker_available pass, mode pass, kill_switch pass, latency/cost/scheduler
unavailable). Order: 2/10.
