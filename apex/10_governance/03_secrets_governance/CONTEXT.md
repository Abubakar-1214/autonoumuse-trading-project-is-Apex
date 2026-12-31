---
title: 10.03 — Secrets aur Credential Governance
component: secrets_governance
layer: 10
status: implemented
updated: 2026-12-30
---

# 10.03 — Secrets aur Credential Governance

## Kaam

Credentials, API keys aur tokens ka **inventory aur governance** — sirf **references**
(`vault://…`, `env:NAME`), kabhi value nahi. Har secret ka owner, purpose, scope,
rotation status aur due date; record/log/trace par leak scan (pattern + high-entropy)
bina value print kiye; rotation overdue par alert. Fail-closed: secret value record ya
feed mein aaye to reject.

Jawab jo yeh deta hai: "kaunse secrets maujood hain (naam se), kis ne banaye, kab rotate
hue, aur kya koi leak hua?" Aaj ka seedha jawab: **`unavailable`** — store ya inventory
record disk par nahi; policy mein sirf reference patterns hain.

## Research basis

| Baat | Kahan se |
|---|---|
| Cybersecurity and Secret-Protection Intelligence: API keys, credentials, servers, data stores, model endpoints aur network access protect karo; inputs identity logs, secrets inventory, vulnerability scans, infrastructure config; outputs access policy, threat alerts, remediation tasks; failure: leaked broker API key ya compromised model tool; control: secret vault, rotation, network isolation, least privilege; measure: critical vulnerability age + unauthorized access incidents | `../../../notion_research/layer10.md` §5 |
| "Secrets: `.env` + platform secret manager. API key kabhi prompt mein na jaye — tools env se padhein, model ko value na dikhe." | `../../../docs/agno-layer-research.md` §Layer 10 |
| Secrets sirf secrets manager mein; config mein reference; rotation bina restart; dev/test/prod alag; scrubber; payload logs mein nahi | `../../_shared/policies/security.md` §Secrets, §Logging |
| Egress allowlist — connector sirf approved hosts se | `../../_shared/policies/security.md` §Network |
| Source approvals / licences | `../../00_acquisition/01_source_registry/CONTEXT.md` |
| Entitlement aur cost governance — kaunsi API consumption allowed hai | `../../01_integrity/10_entitlement_cost/CONTEXT.md` |
| Audit ledger — secret value kabhi nahi, sirf hash aur metadata | `../../08_risk_execution/10_audit/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-30)

| Cheez | Halat | Secrets governance mein |
|---|---|---|
| Secret store / vault | **Nahi** — koi vault ya secret manager disk par nahi; values kisi record par nahi | `inventory_status: unavailable`, `reason: secret_store_unavailable` |
| Policy references | **Maujood** — `../../_shared/policies/security.md` mein reference shape (`vault://apex/fred/api_key`, `env:FRED_API_KEY`) | policy ref pattern (inventory nahi) |
| Ops control plane refs | **Maujood** — `../../00_acquisition/10_ops_control_plane/secrets.yaml` mein 2 vault refs: `fred.api_key` → `vault://apex/providers/fred`, `tradingview.api_key` → `vault://apex/providers/tradingview` (`ecb` public, no credential) | 2 observed refs (`origin: config_observed`, `status: unverified`) |
| Source approval auth refs | **Maujood** — `../../00_acquisition/01_source_registry/sources/fred.md` → `env:FRED_API_KEY`, `../../00_acquisition/01_source_registry/sources/mt5.md` → `env:MT5_TERMINAL_PATH`; ecb aur cftc-cot → `none` | 2 observed env refs (mt5 wala config path hai, credential nahi — caveat report mein) |
| Credential list / owners | **Nahi** — koi governance inventory record nahi; refs config se observe hote hain, owner `unknown` | 4 observed refs, 0 feed-supplied refs, 0 owners |
| Rotation records | **Nahi** — 0 rotation events, `rotation_days` kisi ref par set nahi | `rotation_due: []`, `last_rotated: null`, `rotation_current: unavailable` |
| Broker credential holder | MT5 terminal (Windows, device Abubakar) — credential record disk par nahi | ref only (`env:MT5_TERMINAL_PATH`) |
| Egress allowlist config | **Nahi** — policy text only, koi config record nahi | `egress_allowlist: unavailable` (default block) |
| Leak scan target records | **Maujood** — audit ledger (`2026-12.jsonl`, 5 events), 08 state/recon, 09 records, 07 decisions, 10 outputs | best-effort scan: 0 findings expected (hash/digest values excluded from entropy rule) |
| Data-rights / licence policy | **Maujood** — `../../_shared/policies/data-rights.md` | policy ref |

Aaj ka asli jawab: `status: unavailable` (secret store nahi), **4 observed references**
(2 vault + 2 env, config se — koi value nahi), 0 feed-supplied inventory entries,
`rotation_current: unavailable`, leak scan N record files par `findings: 0`. Store khali
hone ka matlab "0 secrets" nahi — references config par observed hote hain aur unka
owner/rotation governance record ke bagair `unverified` rehta hai.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Security policy | `../../_shared/policies/security.md` | reference patterns, scrubber rules |
| Data-rights policy | `../../_shared/policies/data-rights.md` | licence refs |
| Source approvals | `../../00_acquisition/01_source_registry/sources/` | connector env ref names |
| Audit ledger (leak scan) | `../../08_risk_execution/10_audit/audit/2026-12.jsonl` | scan target |
| Layer 09 / 08 records (leak scan) | state folders listed in scan scope | scan target |
| Secrets feed | `--secrets <json>` | haan — refs only (`name`, `reference`, `owner`, `scope`, `rotation_days`) |
| Rotation events feed | `--rotation <json>` | haan — `{secret_id, rotated_at, actor}` |
| Existing inventory / report | `secrets/inventory.json`, `secrets/report/<date>.json` | idempotent resume |

## Does

- **Secret reference** (`apex.secret.ref/v1`): `secret_id` (deterministic — name +
  reference), `name`, `reference` (`vault://…` ya `env:NAME` only), `owner`, `purpose`,
  `scope[]`, `rotation_days`, `last_rotated`, `next_rotation_due`, `status` (`active` /
  `overdue` / `revoked`), `schema`. **Value key ya value-shaped field reject** — feed
  mein `value`, `secret`, `token`, `key` (value) aaye to exit 2, kuch likha nahi.
- **Rotation check** — `next_rotation_due = last_rotated + rotation_days`; `as_of >
  next_rotation_due` → status `overdue` + alert (10.09 security monitoring ko ref).
- **Leak scan** — scan target files mein secret-pattern (Bearer, api_key, token,
  password, `sk-…`, `key-…`) aur high-entropy strings dhoondta hai; finding record mein
  **masked** preview + path + line + hash only — value kabhi report mein nahi. Scan
  `scanned` count + `findings` list. Aaj scan target records par 0 findings expected.
- **Report** (`apex.secret.report/v1`): `as_of`, `status` (`available` / `unavailable`),
  `inventory_status`, `references[]`, `rotation_due[]`, `egress_allowlist` (status),
  `leak_scan` (`{scanned, findings, targets[]}`), `checks[]`, `reason`, `spec`, `limits`.
- **No value ever:** report/log/inventory mein sirf reference; env var name (not value).
- **Idempotency / immutability:** same ref → same `secret_id` → skip; conflicting content
  → exit 1.

## Spec — record schemas (`_shared/records.py` mein registered)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.secret.ref/v1` | `secret_id`, `name`, `reference`, `owner`, `purpose`, `scope`, `rotation_days`, `last_rotated`, `next_rotation_due`, `status`, `schema` | `secrets/refs/<secret_id>.json` (create-only), `secrets/inventory.json` (list snapshot) |
| `apex.secret.report/v1` | `as_of`, `status`, `inventory_status`, `references`, `rotation_due`, `egress_allowlist`, `leak_scan`, `checks`, `reason`, `spec`, `limits`, `schema` | `secrets/report/<date>.json` |

Nullable: `owner`, `rotation_days`, `last_rotated`, `next_rotation_due`, `reason`.

**Reference shape:** `vault://[A-Za-z0-9][A-Za-z0-9_./-]*` ya `env:[A-Z][A-Z0-9_]*` —
aur kuch nahi. **Value-shaped key** (`value`, `secret`, `token`, `password`, `api_key`,
`key`, `credential`, `client_secret`) kisi bhi feed item mein → exit 2, kuch likha nahi.

**Writes:** `secrets/refs/<secret_id>.json` (create-only immutable), `secrets/rotations/<rotation_id>.json`
(create-only immutable), `secrets/inventory.json` (refs se deterministic snapshot),
`secrets/report/<date>.json`.

## Logic design (step-by-step)

1. **Observe refs** — `../../00_acquisition/10_ops_control_plane/secrets.yaml` ke
   `vault://` refs (e.g. `fred.api_key`) aur `../../00_acquisition/01_source_registry/sources/*.md`
   ke front-matter `auth:` env refs (e.g. `fred.auth` → `env:FRED_API_KEY`; `none` skip).
   Har observed ref: `origin: config_observed`, `status: unverified`, owner `unknown`,
   rotation fields `null`, source_ref path.
2. **Load inventory** — existing `secrets/refs/*.json` + `--secrets` feed. Feed item:
   `name`, `reference` (ref shape), optional `owner`, `purpose`, `scope[]`,
   `rotation_days` (>0 int ya null), `last_rotated` (<= as_of), `revoked` bool.
   Value-shaped key kahin bhi → exit 2. `secret_id = "sec-" + sha256(canonical
   {name, reference})[:16]`. Same `secret_id` + same stable content → duplicate skip;
   different content → exit 1 (immutable). Feed origin `feed` → `status: active` /
   `overdue` / `revoked`.
3. **Rotation** — existing `secrets/rotations/*.json` + `--rotation` feed
   (`{secret_id, rotated_at, actor}`). `rotated_at <= as_of` warna exit 2 (no look-ahead);
   unknown `secret_id` → exit 2. `rotation_id = "rot-" + digest16({secret_id, rotated_at,
   actor})`; create-only. `last_rotated = max(ref.last_rotated, rotations <= as_of)`;
   `next_rotation_due = last_rotated + rotation_days` (jab dono ho);
   `as_of > next_rotation_due` → `status: overdue` + `rotation_due` entry (`alert:
   secret_rotation_overdue`).
4. **Leak scan** — scope globs: audit ledger (`08_risk_execution/10_audit/audit/*.jsonl`),
   08 state/recon/confirmations, 09 records, 07 decisions/library, 10 governance outputs,
   agents records. Record-level as-of filter (`ts`/`as_of` > as_of skip). Rules:
   pattern (`private_key`, `jwt`, `bearer`, `sk-` key, `AKIA` key, GitHub/Slack token,
   `api_key|secret|password|token = <8+ chars>` — ref values exempt) + high-entropy
   (len >= 24, mixed case + digits, non-hex, not a path/ref, Shannon >= 3.5). Finding
   mein sirf masked preview (`sk-1…ab`) + `value_sha256` + path + line + rule — value
   kabhi nahi. Report likhne se pehle self-scan: koi secret shape bacha to error.
5. **Checks** — `reference_only` (all refs valid shape), `value_key_absent` (no forbidden
   key in report/inputs), `rotation_current` (`pass` none overdue / `fail` overdue /
   `unavailable` koi rotation metadata nahi), `egress_allowlist` (`unavailable` config
   nahi; `pass` non-empty hosts; `fail` empty), `leak_scan_clean` (`pass` 0 findings /
   `fail`).
6. **Report + exit codes** — `status: available` sirf jab koi feed-supplied ref ho, warna
   `unavailable` + `reason: secret_store_unavailable`. Exit 0 ok; 1 conflict/unreadable;
   2 unusable / value-shaped input.

**Look-ahead kyun nahi:** `last_rotated <= as_of`; rotation events `rotated_at <= as_of`;
scan sirf as-of records; koi wall clock nahi.

## Check

```
python _tools/run_secrets_governance.py --date 2026-12-30    # unavailable
python -m unittest tests.test_secrets_governance             # 31 tests
python -I _tools/links.py
python -I _tools/paths.py
```

- 2026-12-30: `unavailable` — no store, 4 observed refs (2 vault + 2 env), 0 feed
  refs, 0 rotation records, leak scan 0 findings in 145 files / 2038 records
- Value-shaped key feed mein → exit 2, kuch likha nahi
- Overdue rotation → `fail` + alert ref (`secret_rotation_overdue`)
- Report mein kabhi secret value nahi (masked preview + sha256 only, self-scanned)
- links aur paths checks clean

## Failure modes

| Kya | Rok |
|---|---|
| Secret value record / log / report mein | Sirf reference; value-shaped key reject; mask preview + hash only |
| Rotation overdue chhup jaye | `next_rotation_due` + `as_of` comparison; overdue alert |
| Leaked broker API key detect na ho | Pattern + entropy scan; finding masked evidence ke saath |
| Shared credentials dev/test/prod mein | Scope + owner per ref; duplicate ref conflict |
| Egress open ho | Egress allowlist check (`unavailable` jab config na ho — default block) |
| Khali store ko "clean" dikhana | Status `unavailable`, reason named — 0 refs ka matlab 0 secrets nahi |
| API key prompt mein jaye | Reference-only design; trace/tool args digest (10.06) |

## Status

`implemented` — `secrets_governance.py` + `_tools/run_secrets_governance.py` +
`tests/test_secrets_governance.py` (31 tests); schemas `apex.secret.ref/v1`,
`apex.secret.rotation/v1`, `apex.secret.report/v1` registered in `_shared/records.py`.
Real run 2026-12-30: `status: unavailable` (`secret_store_unavailable`), 4
config-observed references (2 vault + 2 env, no values), 0 feed refs, 0 rotation
records, leak scan 0 findings in 145 file(s) / 2038 record(s); checks
`reference_only: pass`, `value_key_absent: pass`, `rotation_current: unavailable`,
`egress_allowlist: unavailable`, `leak_scan_clean: pass`. Order: 4/10.
