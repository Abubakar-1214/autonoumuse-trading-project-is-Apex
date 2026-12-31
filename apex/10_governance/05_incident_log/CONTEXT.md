---
title: 10.05 — Incident aur Postmortem Log
component: incident_log
layer: 10
status: implemented
updated: 2026-12-31
---

# 10.05 — Incident aur Postmortem Log

## Kaam

Har operational aur safety incident ka **record aur postmortem**: kya hua, kab detect
hua, kitna asar, kill switch / mode / reconciliation par kya action liya, kaise recover
hua, root cause, action items (owner + status), recurrence. Severity tiers + escalation;
sev1/sev2 par postmortem lazmi. MTTD / MTTR / recurrence measure (number tab hi jab
incident data ho — warna `null`).

Jawab jo yeh deta hai: "kya kuch toota, kab pata chala, kitni der mein theek hua, aur
dobara na ho is ke liye kya badla?" Aaj ka seedha jawab: **`no_incidents`** — 0
incidents, 0 postmortems, 0 runbooks.

## Research basis

| Baat | Kahan se |
|---|---|
| Operational Monitoring and Incident Intelligence: latency, uptime, errors, data outage, API failures, queue backlogs, execution anomalies monitor karo; inputs service metrics, logs, traces, broker status, feed health; outputs alerts, incident state, recovery workflow; failure: alert fatigue ya critical fault miss; control: severity thresholds, runbooks, escalation paths; measure: MTTD, MTTR, incident recurrence | `../../../notion_research/layer10.md` §4 |
| "Khud banana hoga: … incident runbook" | `../../../docs/agno-layer-research.md` §Layer 10 |
| Kill switch — manual aur automatic trip, sirf insaan disarm karta hai | `../../08_risk_execution/08_kill_switch/CONTEXT.md` |
| Mode gate — paper / micro-live / live, human arm, checks | `../../08_risk_execution/09_mode_gate/CONTEXT.md` |
| Reconciliation — broker vs internal, mismatch alert | `../../08_risk_execution/07_position_reconciliation/CONTEXT.md` |
| Audit ledger — har event ka append-only record | `../../08_risk_execution/10_audit/CONTEXT.md` |
| Drift alerts (advisory — incident nahi, manually escalate ho sakta hai) | `../../09_learning_eval/04_drift_detection/CONTEXT.md` |
| Trace / health (10.06) | `../06_observability_tracing/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-30)

| Cheez | Halat | Incident log mein |
|---|---|---|
| Kill switch (08.08) | **Maujood** — `clear`, `armed: false`, `sequence: 0`, kabhi trip nahi | 0 kill-switch incidents |
| Reconciliation (08.07) | **Maujood** — `08_risk_execution/07_position_reconciliation/recon/2026-12-29.json` `no_book`; account snapshot available; pehle ka `unavailable` bhi expected state | koi mismatch nahi; `no_book` incident nahi |
| Mode gate (08.09) | **Maujood** — `from: null → paper` baseline; `live_allowed: false` | mode change baseline incident nahi |
| Audit ledger (08.10) | **Maujood** — 5 events (2 `intent_seen`, 1 `mode_change`, 2 `reconciliation`) | koi error/anomaly event nahi |
| Drift alerts (09.04) | **Maujood** — EURUSD `watch`, XAUUSD `alert` (advisory) | 0 incidents — advisory alert incident nahi; manual escalate `--incident` se |
| Incident records | **Nahi** — 0 incident records (sirf `incidents/index.json` report) | 0 incidents |
| Postmortems | **Nahi** | 0 postmortems |
| Runbooks | **Nahi** — koi runbook file nahi | 0 runbooks |
| Broker / feed status | account snapshot available (`5,826,362.00 USD`), recon `no_book` | koi outage record nahi |

Aaj ka expected jawab: `status: no_incidents`, `incidents: []`, `counts: {open: 0,
resolved: 0}`, `mttd: null`, `mttr: null`, `recurrence: null`, `runbooks: []` — koi
number invent nahi.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Kill switch state (08.08) | `../../08_risk_execution/08_kill_switch/state/kill_switch.json` | trip evidence |
| Mode state (08.09) | `../../08_risk_execution/09_mode_gate/state/mode.json` | mode change evidence |
| Reconciliation (08.07) | `../../08_risk_execution/07_position_reconciliation/recon/<date>.json` | mismatch evidence |
| Audit ledger (08.10) | `../../08_risk_execution/10_audit/audit/2026-12.jsonl` | event timeline |
| Observability health (10.06) | `../06_observability_tracing/observability/health/<date>.json` | service health |
| Drift alerts (09.04) | `../../09_learning_eval/04_drift_detection/alerts/<date>.jsonl` | advisory ref |
| Incident feed | `--incident <json>` | haan — manual incident |
| Postmortem feed | `--postmortem <json>` | haan — postmortem record |
| Existing incidents | `incidents/<incident_id>.json` | idempotent resume |

## Does

- **Incident record** (`apex.incident.record/v1`): `incident_id` (deterministic digest —
  detected_at + kind + source_ref), `detected_at`, `opened_at`, `severity` (`sev1` /
  `sev2` / `sev3` / `sev4`), `kind` (`kill_switch` / `recon_mismatch` /
  `broker_unavailable` / `feed_outage` / `execution_anomaly` / `error_spike` /
  `security` / `manual`), `status` (`open` / `contained` / `resolved` / `closed`),
  `source`, `source_ref`, `affected` (`{instruments[], layers[], actors[]}`),
  `summary`, `timeline[]` (`{ts, event, actor}`), `containment` (`{action, actor, at}`),
  `resolution` (`{action, actor, at}`), `postmortem_required` (severity se: sev1/sev2 →
  true), `recurrence_of` (nullable), `schema`.
- **Postmortem record** (`apex.incident.postmortem/v1`): `incident_id`, `root_cause`,
  `contributing[]`, `what_worked[]`, `action_items[]` (`{item, owner, due, status}`),
  `reviewed_by` (human), `reviewed_at`, `schema` — alag immutable file, incident record
  ko mutate nahi karta.
- **Incident index** (`apex.incident.index/v1`): `as_of`, `status` (`no_incidents` /
  `available`), `counts` (`by_severity`, `by_status`), `incidents[]`, `mttd` (`null`
  jab incident detection data na ho), `mttr` (`null`), `recurrence`, `postmortem_due[]`,
  `runbooks[]`, `spec`, `limits`.
- **Detection** — automatic source scan: kill switch tripped (`armed: true` ya trigger),
  recon `mismatch` status, mode change (baseline `null → paper` incident nahi), audit
  `reconciliation` `unavailable` vs `no_book` (expected state — incident nahi). Aaj
  kuch nahi milta → `no_incidents`.
- **Severity rules** — sev1: live orders/positions affected ya kill-switch trip; sev2:
  reconciliation mismatch ya broker unavailable; sev3: feed degraded / advisory escalated;
  sev4: minor. `postmortem_required` sev1/sev2.
- **Blameless:** postmortem facts + actions, koi person blame nahi.
- **Dedupe / immutability:** same `incident_id` same content → skip; different → exit 1.

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.incident.record/v1` | `incident_id`, `detected_at`, `opened_at`, `severity`, `kind`, `status`, `source`, `source_ref`, `affected`, `summary`, `timeline`, `containment`, `resolution`, `postmortem_required`, `recurrence_of`, `schema` | `incidents/<incident_id>.json` |
| `apex.incident.postmortem/v1` | `incident_id`, `root_cause`, `contributing`, `what_worked`, `action_items`, `reviewed_by`, `reviewed_at`, `schema` | `incidents/<incident_id>.postmortem.json` |
| `apex.incident.index/v1` | `as_of`, `status`, `counts`, `incidents`, `mttd`, `mttr`, `recurrence`, `postmortem_due`, `runbooks`, `spec`, `limits`, `schema` | `incidents/index.json` |

Nullable (`NULLABLE_BY_SCHEMA`): `apex.incident.record/v1` → `source_ref`,
`recurrence_of`, `containment`, `resolution`; `apex.incident.index/v1` → `mttd`,
`mttr`, `recurrence`. Optional fields: `first_signal_at` on an incident record
(when a signal timestamp is known), `sources_checked` on the index.

**Writes:** `incidents/<incident_id>.json`, `incidents/<incident_id>.postmortem.json`,
`incidents/index.json`.

## Logic design (step-by-step)

1. **Load state as-of** — kill switch, mode, recon, audit ledger, health report, drift
   alerts; existing incidents. Unreadable → exit 1.
2. **Detect** — automatic rules above; `--incident` feed items validate (severity/kind
   whitelist, timestamps, human reviewer for postmortem). Expected states (paper
   baseline, `no_book` recon) incident nahi.
3. **Build incident** — deterministic id, timeline audit events se, severity rules,
   `postmortem_required`.
4. **Postmortem** — `--postmortem` ya existing file; `reviewed_by` human actor;
   incident ke saath link.
5. **Metrics** — MTTD = detected − first signal (data ho tabhi), MTTR = resolved −
   opened; koi data na ho to `null`. Recurrence = same kind within window.
6. **Write + exit codes** — incidents (create-only), postmortems, index; 0 ok; 1
   conflict/unreadable; 2 unusable feed.

**Look-ahead kyun nahi:** sab timestamps `<= as_of`; index as-of slice; koi wall clock
metrics mein nahi.

## Check

```
python _tools/run_incident_log.py --date 2026-12-30    # no_incidents
python -m unittest tests.test_incident_log             # 50 tests OK
python -I _tools/links.py
python -I _tools/paths.py
```

- 2026-12-30: `no_incidents`, 0 incidents, mttd/mttr `null`
- Kill switch trip → sev1 incident + postmortem_required
- Recon mismatch → sev2; paper baseline mode change incident nahi
- Postmortem bina human reviewer → reject
- links aur paths checks clean
- `python -m unittest tests.test_incident_log` → 50 tests OK

## Code

| File | Kaam |
|---|---|
| `incident_log.py` | constants, `incident_id_for`, `is_human_actor`, `load_sources`, `detect_kill_switch`, `detect_recon_mismatch`, `detect_mode_change`, `detect_audit_errors`, `normalise_incident_feed_item`, `normalise_postmortem_feed_item`, `attach_recurrence`, `build_index`, `write_immutable`, `run_incident_log` |
| `../../_tools/run_incident_log.py` | CLI: `--date`, `--incident`, `--postmortem`, `--out-dir`, `--dry-run` |
| `../../tests/test_incident_log.py` | 50 tests (schemas, detection rules, feed validation, postmortem human review, immutability, metrics, CLI exit codes, real captures) |
| `incidents/index.json` | real day report: `no_incidents` (0 incidents, 0 postmortems, 0 runbooks) |

## Evidence — 2026-12-30 run

```
$ python _tools/run_incident_log.py --date 2026-12-30
incident log | as_of 2026-12-30 | engine 10.05 | advisory-only
index: status no_incidents | incidents 0 | severity {'sev1': 0, 'sev2': 0, 'sev3': 0, 'sev4': 0} | status {'open': 0, 'contained': 0, 'resolved': 0, 'closed': 0} | mttd null | mttr null | recurrence null | postmortem_due 0 | runbooks 0
sources: kill_switch clear | mode_gate paper | reconciliation available | audit_ledger available | observability_health partial | drift_alerts advisory | existing_incidents empty | existing_postmortems empty | runbooks unavailable | incident_feed unavailable | postmortem_feed unavailable
written incidents 0 (duplicates 0) | written postmortems 0 (duplicates 0) | index .../incidents/index.json

$ python _tools/run_incident_log.py --date 2026-12-30      # second run
written incidents 0 (duplicates 0) | written postmortems 0 (duplicates 0)

$ python -m unittest tests.test_incident_log
Ran 50 tests — OK
```

Sources read on 2026-12-30: kill switch `clear` (sequence 0), mode gate `paper`
(`live_allowed: false`, baseline `null -> paper`), reconciliation `no_book` (2026-12-29),
audit ledger 5 events (2 `intent_seen`, 1 `mode_change`, 2 `reconciliation`; 0 error/armed),
observability health `partial` (2026-12-30), drift alerts 2 (advisory only — never
auto-incidents). Result: 0 incidents, 0 postmortems, 0 runbooks, `mttd`/`mttr`/`recurrence`
null — no number invented.

## Failure modes

| Kya | Rok |
|---|---|
| Critical fault miss ho | Automatic source scan + severity thresholds + escalation |
| Alert fatigue se sab kuch incident ban jaye | Expected states (paper baseline, `no_book`) incident nahi; severity tiers |
| Sev1/sev2 ka postmortem na ho | `postmortem_required` + index `postmortem_due[]` |
| Postmortem mein action items na hon | `action_items[]` owner + due + status lazmi |
| Duplicate ya reopen incident | Deterministic id; dedupe; `recurrence_of` link |
| Ehtiyat se incident "closed" bina resolution | Status transition + resolution/actor; bina resolution close nahi |
| MTTD/MTTR invent hua | Data na ho to `null` |
| Incident log khud kill switch ya mode badle | Sirf record + advisory; action Layer 08 ka |

## Status

`implemented` — 3 schemas registered (`apex.incident.record/v1`,
`apex.incident.postmortem/v1`, `apex.incident.index/v1`), code (`incident_log.py`),
run tool (`_tools/run_incident_log.py`), 50 tests OK (`tests/test_incident_log.py`),
and real report `incidents/index.json` with `status: no_incidents` (0 incidents,
0 postmortems, 0 runbooks, mttd/mttr/recurrence null). Order: 6/10.
