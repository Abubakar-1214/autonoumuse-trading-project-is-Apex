---
title: 07.04 — Strategy Library aur Specification
component: strategy_library
layer: 07
status: implemented
updated: 2026-12-24
---

# 07.04 — Strategy Library aur Specification

## Kaam

Har validated composite ko ek **versioned strategy specification** mein badalna: entry
condition, direction, horizon / holding period, exit aur invalidation, cost assumption,
sizing model, universe aur blackout rules. Bina validated hypothesis ke koi strategy
library mein nahi aati.

Aaj **0 hypotheses validated hain** — 07.01 registry ke 33 hypotheses mein 26 proposed,
2 rejected, 5 blocked; 07.02 ke 33 validation records mein 0 validated, 8 rejected, 10
thin, 15 unavailable. Is liye library **khali** hai, aur index mein wahi sach likha hai:
`reason` (0 validated + verdict counts) aur `how_to_add` (validated hypothesis aane par
spec kaise banti hai).

## Research basis

| Baat | Kahan se |
|---|---|
| Forecast / hypothesis evidence nahi hoti jab tak walk-forward net-of-cost baseline ko na maare | `../02_research_protocol/CONTEXT.md`; `../CONTEXT.md` non-negotiable |
| Pre-registration pehle, test baad; rejected hypothesis bhi yaad rehti hai | `../01_hypothesis_registry/CONTEXT.md` |
| Cost assumption strategy ka hissa hai — breakeven side × horizon par alag | `../06_cost_model/CONTEXT.md` |
| Time exit horizon ke barabar bars me (`close[i] -> close[i+h]`) — wahi jo validation ne measure kiya | `../02_research_protocol/research_protocol.py` (`walk_forward_folds`, trade return) |
| Short horizon FX par random-walk baseline | Meese & Rogoff (1983); 07.02 ka `random_walk` baseline |
| Entry signal bar ke close par (same bar close fill) — validation ka measurement point | 07.02 `metrics` + `walk_forward` |
| Cross-section nahi — daily bars sirf EURUSD aur XAUUSD | `../CONTEXT.md` (Data reality), `06.06` coverage 1/45 |
| Trading calendar se holiday / non-trading blackout | `../../01_integrity/08_trading_calendar/CONTEXT.md` |
| Versioned immutable specs — rule badla to naya version, purana delete nahi | `../01_hypothesis_registry/CONTEXT.md` ka immutable claim pattern |

## Reads

| Input | Path | Halat |
|---|---|---|
| Hypothesis registry | `../01_hypothesis_registry/registry/` | Maujood — 33 records (26 proposed, 2 rejected, 5 blocked) |
| Validation results | `../02_research_protocol/validation/` | Maujood — 33 records (0 validated, 8 rejected, 10 thin, 15 unavailable) |
| Cost model | `../06_cost_model/cost/` | Maujood — EURUSD aur XAUUSD, 2026-12-20 |
| Trading calendar | `../../01_integrity/08_trading_calendar/CONTEXT.md` | Maujood — rule bind, holiday/event files nahi |
| Instrument intel | `../../01_integrity/07_instrument_intel/CONTEXT.md` | Maujood — universe EURUSD / XAUUSD |
| Fused view (future composite) | `../03_signal_fusion/fusion/<instrument>/<date>.json` | Scaffolded — aaj use nahi hota |

Point-in-time: hypothesis record `created_as_of <= as_of` ho, aur validation / cost ki
file date (`stem`) `<= as_of` ho. `as_of` se aage ki file maujood hi nahi — strategy
vahi hai jo us waqt pata tha.

Gate: `validation.verdict == validated` AND cost assumption available AND instrument
`universe` mein. 07.01 registry ki `status` library ka gate nahi hai — 07.02 verdict
evidence hai (registry history us se alag reh sakti hai; index `registered` vs
`validation` dono dikhata hai).

## Does

- **Strategy record**: `id`, `version`, `hypothesis_ids`, `instrument`, `horizon`,
  `horizon_days`, `direction_rule`, `entry_rule` (bar close / next open — aaj `bar_close`),
  `exit_rule` + `max_holding_days`, `invalidation` (time / price / event),
  `cost_assumption` (from `06_cost_model`, horizon × side), `sizing_model`, `universe`,
  `blackout`, `state` (`active` / `suspended` / `retired`), `state_reason`,
  `state_history`, `evidence`, `created_as_of`, `spec_digest`, `version_history`, `limits`
- **`id`**: single validated hypothesis → `strat_<hypothesis_id>`; composite (ek se zyada
  hypothesis) → `strat_composite_<digest10>`
- **Direction**: `up` → `long_only`, `down` → `short_only`, `two_sided` → dono; cost
  assumption mein sirf strategy ke sides aate hain
- **Entry**: signal bar `i` ke close par fill (`bar_close`, `price_basis: close`) — wahi
  jo 07.02 validation ne measure kiya; next-open variant is version ka hissa nahi
- **Exit**: time exit `h` bars par close; `max_holding_days = horizon_days` (5/21/63)
- **Invalidation**: time (h bars) + event (blackout); **price stop `defined: false`** —
  validation protocol ne price stop test nahi kiya, is liye invent nahi kiya
- **Cost assumption**: `06.07`/07.06 cost record se horizon × side ka `round_trip_bps`,
  `safety_margin_bps`, `min_edge_bps`; record pointer + `as_of`, `estimated`,
  `thin_evidence` flags saath
- **Sizing model**: `fractional_kelly_vol_target` ka reference, `implemented: false`
  (07.07 scaffolded) — binding 07.07 ke baad; net skill ≤ 0 → size 0
- **Universe**: `["EURUSD", "XAUUSD"]`, `cross_section: false`, `max_instruments: 1`;
  instrument universe se bahar ho to `state: suspended`
- **Blackout**: non-trading windows (weekend, Friday 17:00 NY / Sunday 17:00 NY) calendar
  rule ke saath; currency holiday aur event blackout files repo mein nahi → `available: false`
  + reason (guess nahi)
- **Versioning**: `spec_digest = sha256(immutable rule/parameter fields)[:16]`.
  - wahi digest → wahi version; evidence pointer refresh ho sakta hai
  - digest badla → naya `version`, purana `versions/<id>/v<old>.json` mein immutable archive
  - same version par badla spec → `publish_strategy` raise karta hai
  - `verify_immutable` har read par digest check karta hai
- **State**:
  - `active` sirf tab jab `evidence.verdict == validated`, cost assumption available aur
    instrument universe mein ho
  - `suspended` validated magar cost / universe missing — library mein rehti hai
  - `retired` manual; terminal hai, delete nahi hoti, rebuild usay wapas active nahi karta
  - state change version nahi badalta; `state_history` append hota hai; reason lazmi
- **Index** `library/index.json`: `as_of`, `total`, `counts`, `strategies`, `registered`,
  `validation`, `library_state` (`empty` / `populated`), `reason`, `how_to_add`, `inputs`,
  `spec`, `limits`

## Spec — record schema

```
07_strategy/04_strategy_library/library/<strategy_id>.json    schema: apex.strategy.spec/v1
  id, version, hypothesis_ids[], instrument, horizon, horizon_days
  direction_rule   long_only | short_only | two_sided
  entry_rule       { type: bar_close, signal_time, fill, price_basis, signal_rule, alignment }
  exit_rule        { type: time_exit, exit_after_bars, exit_basis, horizon, stop_loss{defined:false} }
  max_holding_days int
  invalidation     { time{max_holding_days}, price{defined:false, reason}, event{rule} }
  cost_assumption  { available, source, record, as_of, horizon, sides{long/short{round_trip_bps,
                     safety_margin_bps, min_edge_bps}}, estimated, thin_evidence, rule }
  sizing_model     { model, source, implemented:false, binding, rule }
  universe         { instruments[], strategy_instrument, in_universe, cross_section:false, basis }
  blackout         { rule, non_trading_windows[], calendar{}, currency_holidays{}, event_blackouts{} }
  state            active | suspended | retired
  state_reason     string
  state_history    [ { as_of, state, reason, version } ]
  evidence         { verdict, hypothesis_record, validation_record, validation_as_of, hypothesis_version,
                     claim, mechanism, tests_family, corrected_p, alpha, metrics{}, checks, data_period,
                     data_through }
  created_as_of    date string
  spec_digest      sha256[:16] of immutable fields
  version_history  [ { version, spec_digest, created_as_of } ]
  limits           { not_a_performance_claim, no_price_stop, cost_flags, sizing_pending, ... }

07_strategy/04_strategy_library/library/index.json              schema: apex.strategy.library/v1
  as_of, total, counts{active,suspended,retired}, strategies[], registered{total,by_status},
  validation{records,by_verdict,validated_ids,validated_without_registry},
  library_state empty|populated, reason, how_to_add{gate,steps,library_path,index_path},
  inputs{}, spec{}, limits{}
```

Unavailable paths (guess nahi):

- 0 validated hypotheses → `total: 0`, `library_state: "empty"`, `reason` mein verdict
  counts; `how_to_add` mein promotion steps. Koi `strat_*.json` nahi banti.
- Validation record hi na ho (`as_of` capture date se pehle) → `reason` "0 validation
  records ... pehle 07.02 chalao".
- Cost record maujood nahi → strategy banti hai magar `state: suspended`,
  `cost_assumption.available: false` + reason.
- Instrument universe se bahar (e.g. GBPUSD) → `suspended`, `universe.in_universe: false`.
- Holiday / event calendar files maujood nahi → `blackout.currency_holidays.available:
  false` aur `event_blackouts.available: false` + reason; rule phr bhi record mein.
- Price stop validation mein nahi → `invalidation.price.defined: false`, `exit_rule.stop_loss.defined: false`.
- Sizing 07.07 implement nahi → `sizing_model.implemented: false`, binding pending.

## Logic design (step-by-step)

1. `load_hypotheses(registry_dir, as_of)`: `*.json` (index chhod kar) jinka `created_as_of <= as_of`.
2. `load_validations(validation_dir, as_of)`: har hypothesis folder se latest `*.json` jiska
   stem `<= as_of` aur record `as_of <= as_of`.
3. Har hypothesis ke liye latest validation lo; `eligibility(validation)`:
   `available == True` aur `verdict == "validated"` — warna skip (library mein entry nahi).
4. Validated ke liye cost: `cost/<instrument>/<day>.json` jahan `day <= as_of` aur latest.
5. `build_spec(hypothesis, validation, validation_day, cost, cost_day, as_of, spec)`:
   - horizon / horizon_days (5/21/63), `direction_rule` map, mechanism key
   - `cost_assumption`: horizon × strategy sides se `round_trip_bps`, `min_edge_bps`
   - `universe`, `blackout`, `sizing_model`, `invalidation` blocks
   - gate: cost available + in universe → `active`, warna `suspended` + `state_reason`
   - `evidence`: registry path, validation path + date, claim/mechanism, `tests_family`,
     `corrected_p`, metrics, checks, data period
   - `spec_digest = sha256(canonical(immutable fields))[:16]`; `version_history[0]`
6. `build_library(..., write=True)`:
   - validated hypotheses se specs banao
   - existing record: `verify_immutable` → digest same to wahi version; digest different
     to `next_version` (v+1) aur `publish_strategy` purana `versions/<id>/vN.json` mein
     archive karta hai
   - index banao (counts, validation verdict counts, `reason`, `how_to_add`), schema
     validate karke `library/index.json` likho
7. `set_state`: allowed transitions (active → suspended/retired, suspended → active/retired,
   retired → ∅); active ke liye gate dobara check; `state_history` append; digest verify.
8. Har write `_shared/records.py` se validate hoti hai (`apex.strategy.spec/v1`,
   `apex.strategy.library/v1`).

**Look-ahead kyun nahi hai:** library sirf un records se banti hai jo `as_of` tak maujood
the — hypothesis `created_as_of` aur validation/cost file ki date dono `<= as_of` pin hote
hain. Evidence record apni date ke saath pin hota hai, aur `as_of` se pehle validation
record hi select nahi hota. Tests pin karte hain ke 2026-12-19 par koi validation record
nahi dikhta aur 2026-12-23 par 2026-12-24 ke hypothesis records nahi dikhte.

## Writes

| Output | Path |
|---|---|
| Strategy spec | `library/<strategy_id>.json` |
| Archived old version | `library/versions/<strategy_id>/v<version>.json` |
| Library index | `library/index.json` |

## Check

- Har active strategy ka validated hypothesis se link (`evidence.verdict == validated`)
- Har strategy mein exit aur invalidation maujood (`exit_rule`, `max_holding_days`, `invalidation`)
- Cost assumption record mein (horizon × side, min edge, record pointer, flags)
- `spec_digest` immutable fields ka hash hai; tamper par raise
- Version bump purana version archive karta hai; retired/suspended library mein rehti hai
- Library index empty hone par `reason` + `how_to_add` maujood

```
python _tools/run_strategy_library.py --date 2026-12-24
python -m unittest tests.test_strategy_library
```

## Failure modes

| Kya | Rok |
|---|---|
| Bina validation ke strategy "active" | `eligibility`: `verdict == validated` lazmi; active gate cost + universe bhi |
| Exit rule bhoole hue strategy | `exit_rule` + `max_holding_days` + `invalidation` lazmi schema keys |
| Parameter badal kar wahi version | `spec_digest` badla to `version` bump lazmi; `publish_strategy` warna raise |
| Purana version overwrite | `versions/<id>/vN.json` immutable archive; same-digest check |
| Multi-pair strategy ka dawa | `universe` field; cross-section na hone par `cross_section: false`, max 1 instrument |
| Blackout (calendar events) ignore | `blackout` block rule + calendar source; missing holiday/event files `available: false` + reason |
| Retired strategy wapas active | retired terminal; rebuild retired state preserve karta hai |
| Khali library ko "kuch nahi" samajhna | index `reason` + `how_to_add`; counts + verdict table |
| Future record padh lena | `created_as_of <= as_of`, validation/cost file date `<= as_of`; point-in-time tests |
| Price stop invent karna | `defined: false` + reason; stop add = naya version |

## Code

| File | Kaam |
|---|---|
| `strategy_library.py` | `LibrarySpec`, `strategy_id`, `spec_digest`, `verify_immutable`, `eligibility`, `build_spec`, `next_version`, `publish_strategy`, `set_state`, `build_library` |
| `../../_tools/run_strategy_library.py` | Registry + validation + cost se library aur index likhta hai |
| `../../tests/test_strategy_library.py` | 43 tests (gate, rule/horizon/cost/evidence, versioning/immutability, state lifecycle, point-in-time, real captures) |

## Evidence — 2026-12-24

```
as_of=2026-12-24 | registered=33 proposed=26 rejected=2 blocked=5
validation=33 validated=0 rejected=8 thin=10 unavailable=15
library: 0 strategies | state=empty | active=0 suspended=0 retired=0
reason: 0 validated hypotheses as of 2026-12-24: 33 validation records
  (validated=0, rejected=8, thin=10, unavailable=15) aur 33 registered hypotheses;
  strategy spec sirf validated hypothesis se banti hai (07.01 registry + 07.02 validation gate).
how_to_add: testing -> validated (07.01) -> run_validation -> run_cost -> run_strategy_library
```

Ta'eed ke teen numbers:

**Pehli: library khali hai kyunke gate sach mein fail hota hai.** 33 validation records
mein 0 validated (8 rejected, 10 thin, 15 unavailable); registry mein bhi 0 validated
(26 proposed, 2 rejected, 5 blocked). Library koi strategy "bana" nahi sakti — aur index
yeh reason likhta hai, koi dummy spec nahi.

**Doosri: promotion path executable hai.** Ek synthetic validated EURUSD 1w momentum
verdict (real capture ka copy) + real 07.06 cost record se `build_spec` active spec banata
hai: `direction_rule: two_sided`, `max_holding_days: 5`, `entry_rule: bar_close`,
`exit_rule: time_exit` 5 bars, cost sides long `round_trip 5.7408 bps / min_edge 7.176`,
short `2.0 / 2.5`, evidence pointer `../02_research_protocol/validation/eurusd_1w_momentum_persistence_two_sided/2026-12-20.json`
— yeh tests mein pinned hai (`TestRealCapture`).

**Teesri: point-in-time aur versioning pinned hain.** `as_of=2026-12-19` → 0 validation
records; `as_of=2026-12-23` → 0 registered (hypothesis 2026-12-24 par bane); rule badalne
par version 2 + v1 archive; tamper par `verify_immutable` raise; retired rebuild par
retired rehta hai. 43 tests pass.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Signal / direction call | Spec rule ka record hai — signal 06.04/07.03 se aata hai |
| Sizing numbers | 07.07 scaffolded — `sizing_model` reference hai, binding nahi |
| Portfolio / multi-pair cross-section | Universe EURUSD + XAUUSD, `cross_section: false` |
| Live fills / track record | Execution Layer 08 ka kaam; evidence sirf walk-forward validation |
| Price stop-loss / take-profit rules | Validation protocol ne test nahi kiya — `defined: false` |
| Holiday / event blackout dates | Calendar files repo mein nahi — rule defined, data pending |
| Registry status write-back | 07.01 ki status history 01 ka kaam — library verdict par gate karti hai |

## Status

`implemented` — 43 tests (real captures + synthetic), `run_strategy_library.py` asli
captures par chala: as_of 2026-12-24 par 33 registered / 33 validation records →
**0 validated → library khali** (`library_state: empty`) with explicit `reason` aur
`how_to_add`; schemas `apex.strategy.spec/v1` + `apex.strategy.library/v1` validate
hote hain; versioned immutable specs aur state lifecycle tests mein pinned hain.
