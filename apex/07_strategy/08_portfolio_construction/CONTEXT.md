---
title: 07.08 — Portfolio Construction
component: portfolio_construction
layer: 07
status: implemented
updated: 2026-12-24
---

# 07.08 — Portfolio Construction

## Kaam

Per-instrument sized candidates (07.07) ko ek **portfolio target** mein jodna: exposure
accounting (per instrument, per currency leg, per cluster), cost net, `09_risk_limits` ka
verdict binding, aur portfolio caps. Koi sized candidate na ho to portfolio **empty** hai —
guess nahi. Aaj sizing ne dono instruments par `no_position` kaha (skill ≤ 0, route off,
0 validated strategies) aur 07.04 library khali hai; portfolio record `empty: true`,
`status: no_candidates` hai, har exposure row zero hai — koi number invent nahi kiya.

## Research basis

| Baat | Kahan se |
|---|---|
| FX pair ek currency nahi, do legs hai: EURUSD long = +EUR / −USD; exposure look-through se banti hai, instrument label se nahi | `../../06_forecasting/06_currency_strength/CONTEXT.md` (`r = s_base − s_quote`, sum-zero gauge) |
| Metals (XAU) currency nahi — strength vector mein excluded; exposure accounting mein alag `kind: metal` leg | `06.06` strength record ka `excluded` (`XAUUSD`, metal) |
| Diversification correlation par tikta hai, magar correlation permanent nahi — stable evidence hi cluster banaye | `../../04_rates/07_cross_asset/CONTEXT.md` (`stable` / `regime_dependent` / `unstable`; rolling flips) |
| Shock spillover se do instruments ek hi risk factor par load karte hain; unstable direction evidence nahi | `../../05_positioning/09_contagion_spillover/CONTEXT.md` (`shock_beta`, `label`, `same_month` stability) |
| Risk limits policy binding hai, strategy override nahi kar sakti; VaR/limits ek hi framework | `../09_risk_limits/CONTEXT.md`; Markowitz (1952) portfolio selection |
| Cost ke baad net edge hi target return hai; gross edge se trade nahi | `../06_cost_model/CONTEXT.md` (`round_trip_bps`, `min_edge_bps`) |
| Over-sizing / strategy ke bagair size nahi | `../07_position_sizing/CONTEXT.md`; `07_strategy/CONTEXT.md` failure modes |
| Currency strength portfolio tilt ke liye cross-section chahti hai (≥ 3 independent currencies) | `06.06` `coverage.cross_section`, `limits.portfolio_usefulness` |

## Research — jo data sach mein maujood hai

| Cheez | Halat | Portfolio mein |
|---|---|---|
| 06.06 currency strength | **Maujood** — sirf EURUSD, `currencies EUR/USD`, `cross_section: false`, `ranking_informative: false`, `portfolio_usefulness: {available: false}` | **context only**; koi strength tilt nahi (`tilt_applied: false`) |
| 04.07 cross-asset dependency | **Maujood EURUSD par** — 57 mahine, usable drivers `dollar −0.919 stable`, `gold +0.541 stable`, `us_10y −0.534 stable`; XAUUSD record **nahi** | context; driver correlation instrument-pair correlation nahi |
| 05.09 contagion spillover | **Maujood** — `EURUSD→GOLD shock_beta 0.948`, `label dampens`, `same_sign true`, 9 shock months; reverse `0.153 unstable_sample` | cluster link (stable direction preferred) |
| 06.02 regime | **Maujood** — EURUSD `trend_stressed` (`transition_alert: true`), XAUUSD `range_normal` | context per instrument; regime gating 07.05/07.07 ka kaam |
| 07.07 position sizing | **Maujood** (2026-12-20) — dono `result: no_position`; `notional_pct: 0.0`, sizing `pct_equity` unit | candidates absent → empty portfolio |
| 07.04 strategy library | **Khali** — 0 validated / 33 registered (`rejected 8, thin 10, unavailable 15`) | library gate: `library_empty` → sab candidates excluded |
| 07.09 risk limits | **Scaffolded** — `limits/<date>.json` record abhi nahi | missing → `limits_unavailable`, targets withheld |
| 07.06 cost model | **Maujood** dono instruments, 1w/1m/3m × long/short round-trip + min edge | per-target net edge check |
| 01.07 instrument registry | **Maujood** — EURUSD `EUR/USD`, XAUUSD `XAU/USD`, account currency USD | currency legs + `account_currency` |
| Holdings / fills / account equity / turnover | **Nahi** — Layer 08 ka kaam | turnover `available: false`, notional unit sizing se |

Jahan record nahi wahan verdict `unavailable` / `no_position` hai — number nahi.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Position sizing (07.07) | `../07_position_sizing/sizing/<instrument>/<date>.json` | haan — record na ho to sizing `unavailable` |
| Risk limit verdict (07.09) | `../09_risk_limits/limits/<date>.json` | haan — candidates hon to `limits_unavailable` (targets withheld) |
| Cost model (07.06) | `../06_cost_model/cost/<instrument>/<date>.json` | candidate ke liye zaroori |
| Strategy library index (07.04) | `../04_strategy_library/library/index.json` (+ specs) | candidate ke liye zaroori |
| Instrument intel registry (01.07) | `../../01_integrity/07_instrument_intel/instruments/registry.json` | base/quote legs |
| Currency strength (06.06) | `../../06_forecasting/06_currency_strength/strength/<date>.json` | context only |
| Cross-asset dependency (04.07) | `../../04_rates/07_cross_asset/dependency/<instrument>/<date>.json` | context |
| Spillover / contagion (05.09) | `../../05_positioning/09_contagion_spillover/spillover/<date>.json` | cluster link (fallback shared leg) |
| Regime (06.02) | `../../06_forecasting/02_market_regime/regime/<instrument>/<date>.json` | context |
| Risk appetite (04.09) | `../../04_rates/09_risk_appetite/risk/<date>.json` | context |

Har source `as_of` / `date` par pinned hai; `as_of` se aage ya `max_source_age_days` (7)
se purana source refuse hota hai.

## Does

- Sized candidates (07.07 contract: `horizons[].decision == position`, `side`,
  `notional_pct`, `risk_pct`, `stop_bps`, `edge.gross_edge_bps` / `net_edge_bps`) ko
  normalize karta hai; `candidates[]` list aur single-candidate shape bhi accepted
- **Gates, order mein**: normalise (direction/horizon/notional/unit) → strategy library
  (`active` spec, ya library empty/non-active → drop) → cost (`gross ≥ min_edge_bps`,
  `net = gross − round_trip > 0`; ya sizing ka `net_edge_bps > 0`) → 09 limits verdict
  (`allowed` / `capped` trim / `blocked` drop / no verdict drop) → portfolio caps
  (gross, net, per-instrument, per-currency, per-cluster)
- **Look-through exposure accounting**: per instrument, per currency (`EUR`, `USD`, `XAU`
  metal), per cluster, per horizon; gross = Σ |notional|, net = Σ signed
- **Correlation-aware clusters**: stable spillover link (`|shock_beta| ≥ 0.5` aur
  `unstable_sample` nahi) se union-find; spillover na ho ya link unstable ho to shared
  currency leg fallback; cluster ka total gross cap se upar nahi
- **Horizon buckets alag**: `horizons.<1w|1m|3m>` mein targets/gross/net; koi merged
  horizon target nahi
- Output: `targets[]` (instrument, horizon, direction, notional, risk_pct/stop_bps/lots
  jahan sizing ne diye, strategy_id, sizing_as_of, cost), `exposures`, `empty`
- Koi candidate na ho → `empty: true`, zero exposure rows, `status: no_candidates`,
  wajah record mein (sizing status + library state + registered/validated counts)
- Deterministic: greedy cap pass sorted `(instrument, horizon, strategy_id, direction)`

## Spec

**Record schema:** `apex.portfolio.target/v1` (`_shared/records.py`), required keys:
`as_of`, `available`, `empty`, `status`, `reason`, `data_through`, `exposure_unit`,
`inputs`, `targets`, `excluded`, `exposures`, `horizons`, `clusters`, `cost`, `context`,
`limits_applied`, `spec`, `limits`.

**Writes:** `portfolio/<date>.json` — ek portfolio record, ek as-of date.

**Status values:** `constructed` (targets non-empty) · `no_targets` (candidates the,
sab gates se drop) · `no_candidates` (koi sized candidate nahi) · `limits_unavailable`
(candidates hain magar 09 verdict missing → targets withheld) · `unavailable` (leg
definitions hi nahi).

**Exposure unit:** candidate jo de — `pct_equity` (sizing ka `notional_pct`) ya
`quote_currency` (notional USD). Mixed units wale candidates `unit_mismatch` se drop.
Policy caps usi unit ke keys se: `pct_equity` → `max_gross_exposure`, `max_net_exposure`,
`max_per_instrument_pct`, `max_per_currency_pct`, `max_cluster_pct`; `quote_currency` →
`max_gross_notional`, `max_net_notional`, `max_instrument_notional`,
`max_currency_notional`, `max_cluster_notional`. Jo cap policy mein nahi, woh enforce nahi
hota (lekin 09 ka per-candidate verdict phir bhi binding hai).

**Unavailable paths:** sizing record missing/stale/unavailable → `inputs.sizing.<inst>`
`unavailable`, portfolio `no_candidates` (agar aur koi candidate nahi). Sizing
`result: no_position` → `no_position`, empty. Library index missing/stale → har candidate
`strategy_library_unavailable`; library empty → `library_empty`. Cost record missing or
unknown horizon/side → `cost_unavailable`. 09 limits record missing with candidates →
`limits_unavailable`; candidate ka verdict match na ho → `no_limit_verdict`. `capped`
verdict bina adjustment → `capped_without_adjustment`; adjustment zero → `capped_to_zero`.
Spillover missing → shared currency leg cluster. Strength/cross-asset/regime/risk
appetite missing/stale → context block `available: false` + reason, target par asar nahi.

## Logic design (step-by-step)

1. **Legs** — registry se `symbol → {base, quote}` (EURUSD → EUR/USD, XAUUSD → XAU/USD);
   registry row na ho to 6-char symbol parse. Instruments universe = legs keys.
2. **Sizing → candidates** — record usable (fresh `as_of`) aur `result` ∈
   {`position`, ...}: `horizons` ke woh blocks jinka `decision == position`; `side` →
   `direction`, `notional_pct` → unit `pct_equity`, `edge.gross_edge_bps` /
   `edge.net_edge_bps`, `lots.value`, `stop_bps`, optional `strategy_id`. `result ==
   no_position` / `unavailable` → koi candidate nahi, status record. Invalid direction,
   unknown horizon, notional ≤ 0 → `excluded` (stage `normalise`).
3. **Unit check** — sab candidates ka ek unit; mixed → sorted pehla unit rakha, baqi
   `unit_mismatch` drop.
4. **Clusters** — spillover usable ho to link evidence per unordered instrument pair:
   dono directions mein se better `(stable, |shock_beta|)`; `stable` = `label` not in
   (`None`, `unstable_sample`) aur `same_sign` not false. link strong (`≥ 0.5`) aur stable
   → union; warna shared currency leg → union (basis `shared_currency_leg`).
5. **Library gate** — index fresh; `library_state == empty` → drop (`library_empty`).
   Warna candidate ka `strategy_id` active spec hona chahiye; sizing record mein
   `strategy_id` na ho to library mein ≥ 1 active spec hona chahiye, warna drop.
6. **Cost gate** — instrument × horizon × side row se `round_trip_bps`, `min_edge_bps`.
   `gross_edge_bps` ho to `net = gross − round_trip`; `gross < min_edge` →
   `below_min_edge`; `net ≤ 0` → `cost_exceeds_edge`. Sirf `net_edge_bps` ho to `≤ 0` →
   `net_edge_non_positive`. Dono na hon → `edge_unverified`.
7. **Limits verdict** — 09 record fresh; verdict match specificity: candidate_id (8) >
   strategy_id (4) > horizon (2) > instrument (1), field mismatch → no match. `allowed` →
   keep; `capped` → `adjusted_notional`/`size_factor` se trim (≤ original); `blocked` →
   drop with reasons; koi match nahi → `no_limit_verdict`. Record missing → sab candidates
   `limits_unavailable`.
8. **Portfolio caps** — sorted candidates par greedy: headroom = har cap ke liye
   `cap − used` (net par signed: `cap − sign × net`); `allowed = min(notional, headroom)`;
   `allowed ≤ 0` → drop `portfolio_cap` (binding cap naam ke saath); `allowed < notional` →
   trim + `adjustments` entry; state update.
9. **Targets + exposures** — targets `notional_signed = sign × notional`; look-through
   legs: base `+sign × N`, quote `−sign × N`; gross/net per instrument/currency/cluster/
   horizon; caps + utilization.
10. **Context + status** — strength (tilt false), cross-asset, regime, risk appetite,
    library; `data_through` = usable sources ka max `as_of`; status/reason upar wale rules.

**Look-ahead kyun nahi:** koi forecast ya parameter fit nahi. Har input record apni
`as_of` ke saath pin hai; future/stale source refuse hota hai (tests stale sizing,
library, spillover pin karte hain). Exposure arithmetic pure hai aur deterministic.

## Record schema — `apex.portfolio.target/v1`

| Key | Kya |
|---|---|
| `as_of`, `available`, `empty`, `status`, `reason`, `data_through`, `exposure_unit` | header + honest verdict |
| `inputs` | `instruments`, `instrument_legs`, `sizing` (per instrument status/as_of/reason), `cost_model`, `risk_limits`, `strategy_library` |
| `targets[]` | `target_id`, `instrument`, `horizon`, `direction`, `sign`, `notional`, `notional_signed`, `notional_original`, `trimmed`, `adjustments[]`, `risk_pct`, `lots`, `stop_bps`, `strategy_id`, `sizing_as_of`, `sizing_basis`, `cost{round_trip_bps, min_edge_bps, gross_edge_bps, net_edge_bps, net_edge_basis, cost_as_of}` |
| `excluded[]` | `candidate_id`, `instrument`, `horizon`, `direction`, `strategy_id`, `notional`, `stage`, `reason`, `detail` (cap par `cap` bhi) |
| `exposures` | `unit`, `gross`, `net`, `long`, `short`, `count`, `caps`, `by_instrument`, `by_currency` (kind currency/metal), `by_cluster`, `by_horizon`; har bucket `gross/net/long/short/count/cap/cap_utilization` |
| `horizons.<name>` | `count`, `gross`, `net`, `target_ids`, `status` (`targets` / `flat`) |
| `clusters` | `method`, `threshold`, `source_available`, `source_as_of`, `pairs` (evidence), `clusters[]` (`cluster_id`, `members`, `basis`) |
| `cost` | `per_target[]`, `turnover` (`available: false`, reason) |
| `context` | `currency_strength` (cross_section, portfolio_usefulness, `tilt_applied: false`), `cross_asset`, `regime`, `risk_appetite`, `strategy_library` |
| `limits_applied` | `source_available`, `as_of`, `binding: true`, `policy_caps`, `policy_cap_unit`, `verdicts_matched`, `trims[]` |
| `spec`, `limits` | configuration + caveats |

## Writes

| Output | Path |
|---|---|
| Portfolio target | `portfolio/<date>.json` |

## Check

```
python _tools/run_portfolio.py --date 2026-12-24
python -m unittest tests.test_portfolio_construction
```

- Gross/net per currency leg look-through se match; opposite legs net karte hain, gross
  sum rehta hai
- `empty: true` aur zero exposures jab koi sized candidate na ho
- Target ka `net_edge_bps` = `gross_edge_bps − round_trip_bps` (ya sizing net > 0)
- Har exclusion ka stage + reason; caps ke andar gross/net/instrument/currency/cluster
- Cluster basis stable spillover ya shared leg; library/limits gates binding

## Failure modes

| Kya | Rok |
|---|---|
| Har trade theek, portfolio limit toota | portfolio caps (gross/net/instrument/currency/cluster) greedy trim |
| Correlated positions ko diversification samajhna | stable spillover link se cluster cap; unstable link reject |
| Correlated positions alag gine | shared currency leg (USD) fallback cluster |
| Limit verdict bypass | 09 verdict binding: capped trim, blocked drop, missing drop |
| Strategy ke bagair size | library gate: `library_empty` / non-active spec drop |
| Cost bhoole hue size | cost gate: `gross ≥ min_edge_bps`, net edge record par |
| Khali candidates par "kuch to karo" | `empty: true`, zero exposures, `no_candidates` |
| Horizon merge | `horizons` buckets alag; target par ek hi horizon |
| Base/quote legs ulte | look-through `base +sign`, `quote −sign`; registry se legs |
| Metal ko currency samajhna | `XAU` leg `kind: metal` |
| Strength ko tilt samajhna | `cross_section false`, `portfolio_usefulness false` → `tilt_applied: false` |
| Mixed units sum karna | `unit_mismatch` drop; ek unit per record |
| Stale/future source | `max_source_age_days` gate; refuse |

## Code

| File | Kaam |
|---|---|
| `portfolio_construction.py` | `PortfolioSpec`, `legs_from_registry`, `normalise_candidate`, `candidates_from_sizing`, `gate_library`, `gate_cost`, `match_limit_verdict`, `apply_limit_verdict`, `policy_caps`, `apply_portfolio_caps`, `build_clusters`, `account_exposures`, `portfolio_state` |
| `../../_tools/run_portfolio.py` | Latest dated inputs se `portfolio/<date>.json` |
| `../../tests/test_portfolio_construction.py` | 50 tests (exposures, gates, caps, clusters, as-of, schema, real captures) |

## Evidence — 2026-12-24

```
python _tools/run_portfolio.py --date 2026-12-24
  2026-12-24: status no_candidates | empty True | targets 0 | excluded 0 | unit quote_currency | data_through 2026-12-24
    reason: no sized candidates: no position for EURUSD, XAUUSD; strategy library empty (0 validated of 33 hypotheses); no position without a validated strategy
    gross 0.0 | net 0.0 | long 0.0 | short 0.0
      EUR (currency): gross 0.0 net 0.0 instruments []
      USD (currency): gross 0.0 net 0.0 instruments []
      XAU (metal): gross 0.0 net 0.0 instruments []
      cluster_1 ['EURUSD', 'XAUUSD'] gross 0.0 net 0.0 basis ['spillover:EURUSD->GOLD']
    currency_strength: available True cross_section False tilt False
```

Teen baatein is output se seedha nikalti hain.

**Pehli: portfolio khali hai kyunke sizing ne dono instruments par `no_position` diya.**
07.07 record (2026-12-20): EURUSD `skill_non_positive [1w,1m,3m]`, `route_off`,
`no_validated_strategy`, `abstention_no_trade [3m]`, `gross_edge_below_min_edge [3m]`;
XAUUSD `route_off`, `no_validated_strategy`, `skill_non_positive [1m]`,
`abstention_no_trade [3m]`. Portfolio ne koi default position nahi banaya — zero gross/net,
saari currency rows (`EUR`, `USD`, `XAU`) zero par maujood.

**Doosri: strategy library ka status hi asli deewar hai.** 33 registered hypotheses mein
0 validated (8 rejected, 10 thin, 15 unavailable); library `empty`. Synthetic candidate
par bhi real library index `library_empty` deta hai — yani sizing kabhi position de bhi de
to bina validated strategy ke portfolio target nahi banega.

**Teesri: do instruments ek hi cluster mein hain.** 05.09 ka `EURUSD→GOLD` shock beta
0.948 (`dampens`, 9 shock months) stable direction hai (reverse 0.153 `unstable_sample`);
is liye cluster cap EURUSD + XAUUSD ke combined gross par lagta hai. `XAU` currency nahi
metal hai, aur `USD` leg dono pairs mein common hai — currency exposure look-through
se USD dono par ginta hai. `06.06` strength cross-section nahi (sirf EURUSD,
`portfolio_usefulness.available: false`), is liye koi strength tilt nahi.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Position sizing / Kelly | `07.07` ka kaam; yahan sirf consumer |
| VaR / CVaR / drawdown stop | `09_risk_limits` ka kaam; portfolio verdict binding use karta hai |
| Trade intent / decision gate | `10_decision_gate`; portfolio target ek size map hai, order nahi |
| Order / fills / account equity | Layer 08; turnover `available: false` |
| Currency strength se cross-sectional tilt | 2 currencies, `cross_section: false`, `portfolio_usefulness: false` |
| Instrument-pair historical correlation matrix | data mein nahi; cluster spillover shock beta + shared leg se |
| Intraday exposure / session buckets | daily records only |
| Optimizer (mean-variance / risk-parity weights) | koi validated return forecast nahi; weights sizing se, portfolio unhe gate/trim karta hai |

## Status

`implemented` — 50 tests, jin mein 7 asli captures par (`TestRealCapture`); `run_portfolio.py`
real inputs par chala aur `portfolio/2026-12-24.json` likha: `status: no_candidates`,
`empty: true`, zero exposures, cluster EURUSD+XAUUSD (spillover basis). Tests pin karte
hain: look-through currency legs aur gross/net offset, metal ka `kind: metal`, library
empty/non-active/stale gates, cost `min_edge` aur net edge, 09 limits `allowed/capped/
blocked/missing`, portfolio caps deterministic trim, mixed-unit reject, stale/future source
refuse, aur schema validation.
