---
title: 07.03 — Signal Fusion aur Redundancy Filter
component: signal_fusion
layer: 07
status: implemented
updated: 2026-12-24
---

# 07.03 — Signal Fusion aur Redundancy Filter

## Kaam

Validated signals ko ek horizon-tagged composite view mein combine karna — **bina ek hi
bet ko do dafa gine**. Do signals jo aapas mein correlated hain woh ek signal hain;
disagreement record mein dikhna chahiye, chhupana nahi.

Aaj ki haqeeqat: `07.02` validation mein **0 validated**, 8 rejected, 10 thin, 15 unavailable
(33 hypotheses) hain. Is liye aaj ke fusion records `available: false`,
`status: "no_validated_signals"` hain — koi composite direction invent nahi hoti. Machinery
poori bani hui hai aur synthetic validated inputs par test hoti hai.

## Research basis

| Baat | Kahan se |
|---|---|
| Do correlated signals ek hi bet hain — effective number of bets cluster-level | `07_strategy/CONTEXT.md` failure mode ("Ek hi bet ko kai signals se count karna"); Grinold & Kahn, *Active Portfolio Management* (effective breadth) |
| Cluster ka ek vote; 5 correlated copies ko 5x weight nahi | is component ka contract (`Does`); correlation clustering (Mantegna 1999, *Hierarchical structure in financial markets*) |
| Correlated series ko "same bet" ginte hain chahe sign ulta ho (`\|r\|`), kyunke ulta signal wahi bet ka doosra side hai | `04_rates/07_cross_asset/CONTEXT.md` ka dollar–gold beta (−1.9) |
| Weights out-of-sample evidence se, capped — concentration se bachao | `07_strategy/CONTEXT.md` ("Over-sizing high confidence par" ka ulta: ek signal sab weight na le) |
| Disagreement chhupana nahi — opposing share aur conflict flag | contract (`Does`); `06_forecasting/01_multi_timeframe/CONTEXT.md` ka `conflicts` field |
| Horizon merge nahi — har horizon apna composite | `07_strategy/CONTEXT.md` ("Horizon merge" failure mode) |
| Ek validated signal ka current direction online rule se — `signal_at` sirf `rows[:i+1]` dekhta hai | `06_forecasting/04_trend_momentum/CONTEXT.md`; `07.02` `signal_directions` |
| Signal series correlation ka lookback recent history hai, future nahi | point-in-time: bars aur records sirf `as_of` tak |

## Reads

| Input | Path | Halat (2026-12-20) |
|---|---|---|
| Validation results (07.02) | `../02_research_protocol/validation/<hypothesis_id>/<date>.json` | Maujood — 33 records (EURUSD 17, XAUUSD 16); `validated: 0` |
| Cross-asset dependency | `../../04_rates/07_cross_asset/dependency/<pair>/<date>.json` | Sirf EURUSD (2026-12-19); XAUUSD dependency record nahi → context `available: false` |
| Spillover / contagion | `../../05_positioning/09_contagion_spillover/spillover/<date>.json` | Maujood (2026-12-19); XAUUSD ka node `GOLD` |
| Horizon states | `../../06_forecasting/01_multi_timeframe/state/<pair>/<date>.json` | Maujood (2026-12-20) |
| Market regime | `../../06_forecasting/02_market_regime/regime/<pair>/<date>.json` | Maujood (2026-12-20) |
| Daily bars (validated rule ka current direction + signal series) | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json` | Maujood — 1500 bars |

Har input ka latest record **sirf `as_of` tak** padha jata hai (`path.stem <= as_of`).
Baad ka record maujood hi nahi — fusion usay nahi dekhti. Cross-asset, spillover, timeframe
aur regime **context** hain: woh composite mein vote nahi dalte (woh 07.05 routing ka kaam).

## Does

- **Sirf `verdict: validated`** signals fusion mein aate hain; `rejected`/`thin`/`unavailable`
  sirf `validation_counts` mein gine jate hain, composite mein nahi.
- **Validated signal ka current direction** usi online rule se: rule-based hypotheses
  (`momentum_persistence`, `trend_continuation`, `reversal`) ke liye `06.04` ka
  `signal_directions(rows, rule)` `as_of` tak ke bars par; last bar ka direction hi aaj ka
  signal hai. Rule series nahi (non-rule mechanism, ya bars itne nahi) → single-sided
  hypothesis ka fixed side (`up` → +1, `down` → −1), `two_sided` → direction nahi →
  `inactive` (guess nahi).
- **Direction filter**: long-only hypothesis ka short signal `inactive` (`filtered_by_direction`).
- **Redundancy filter** (per instrument × horizon): har validated signal ki daily signal
  series `{-1, 0, +1}` ke last `corr_lookback_bars` (252) bars par pairwise Pearson
  correlation; `\|r\| ≥ correlation_threshold` (0.7) → same cluster (union-find, transitive).
  Anti-correlated signals bhi same cluster (wahi bet, ulta side).
- **Cluster vote**: cluster ke active members ka evidence-weighted mean direction
  `vote ∈ [−1, +1]`. Cluster-level evidence = active members ka **mean** evidence (sum nahi —
  5 copies ek hi vote).
- **Weights**: cluster weight ∝ cluster evidence, `max_weight` (0.5) par capped
  (water-filling redistribution), sum = 1 (single cluster → 1.0; cap ≥2 clusters par lagta
  hai). Signal weight = cluster weight × within-cluster evidence share; har signal weight
  ≤ cluster weight.
- **Composite score** `= Σ_c weight_c · vote_c ∈ [−1, +1]`; `direction` = `up`/`down`/`flat`
  (`flat` jab `|score| < flat_score_threshold` (0.10) ya conflict).
- **Disagreement**: `opposing_share` = composite ke khilaf wale clusters ka weight share.
  `conflict = opposing_share ≥ conflict_share_threshold` (0.40) → composite `flat`
  (`status: "composite_flat"`, `reason: "conflict"`), score record mein rehta hai.
- **`effective_signals`** = active clusters ki tadaad (redundancy ke baad); `active_n` =
  aaj active validated signals; `validated_n` = us horizon ke validated signals.
- **Horizons alag** (`1w`/`1m`/`3m`): har horizon ka apna composite; koi merged overall
  score nahi. Ek horizon khali ho to woh `no_validated_signals` / `no_active_signal` rehta
  hai baqi se independent.
- **Koi validated signal nahi** → `available: false`, `status: "no_validated_signals"`,
  horizons `flat`/score 0.0, `validation_counts` record karta hai ke kitne rejected/thin/
  unavailable the.
- **Context** (read-only): cross-asset drivers (EURUSD), spillover strong links (node
  mapping `XAUUSD → GOLD`), timeframe horizon labels, regime label.

## Spec — record schema — `apex.fusion.view/v1`

```
07_strategy/03_signal_fusion/fusion/<instrument>/<date>.json   schema: apex.fusion.view/v1
  instrument, as_of, available, status, reason
  status: no_validated_signals | no_active_signal | composite_flat | composite_signal
  inputs: [ { kind, path, as_of, available, note } ]            # validation dir + context records
  validation_counts: { records, validated, rejected, thin, unavailable, as_of, by_horizon }
  horizons: {
    "1w"|"1m"|"3m": {
      available, status, reason,
      validated_n, active_n, effective_signals,
      direction: up | down | flat, score, conflict, opposing_share,
      weights_sum, clusters[], contributing_signals[]
    }
  }
  signals: [ { hypothesis_id, horizon, rule, direction_spec, evidence, current_direction,
               direction, status, reason, validation_as_of,
               oos {n, effective_n, mean_net_pct, hit_rate_net, net_sharpe_annualised} } ]
  redundancy: { method, correlation_threshold, lookback_bars, min_corr_observations,
                min_nonzero_signals, pairs[], unverified_pairs[], clusters[] }
  context: { cross_asset{}, spillover{}, timeframe{}, regime{} }   # each available/as_of/reason
  spec: { horizons, correlation_threshold, corr_lookback_bars, min_corr_observations,
          min_nonzero_signals, max_weight, conflict_share_threshold, flat_score_threshold,
          min_bars, weight_basis, direction_basis }
  limits: { ... }
```

Per-horizon `clusters[]` entry: `{ cluster_id, members[], active_members[], size, vote,
evidence, weight, direction, capped }`.
`contributing_signals[]` entry: `{ hypothesis_id, rule, direction, evidence, weight,
cluster_id }`.
`redundancy.pairs[]` entry: `{ horizon, a, b, correlation, observations, available, reason,
same_cluster }`.
Envelope: [record-envelope](../../_shared/contracts/record-envelope.md).

Unavailable paths (guess nahi):

- Validation folder khali / koi file `as_of` se pehle nahi → `validation_counts.records: 0`,
  `available: false`, `status: "no_validated_signals"`, reason `no validation records at or
  before as_of`.
- Validation records maujood magar 0 `validated` (aaj ka case) → `available: false`,
  `status: "no_validated_signals"`, counts ke saath.
- Validated signal magar current direction 0 (rule inactive aaj / direction filter) → horizon
  `no_active_signal`, `effective_signals: 0`.
- Validated two-sided hypothesis jiski rule series maujood nahi → signal `inactive`
  (`no_executable_rule`), guess nahi.
- Rule series ke paas itne non-zero bars nahi (`< min_nonzero_signals`) ya bars `< min_bars`
  → correlation `available: false` (`insufficient_series` / `bars_short`), pair
  `unverified_pairs` mein; signals distinct gine jate hain magar flag ke saath.
- Cross-asset / time-frame / regime record missing ya `as_of` se aage → context
  `available: false` + `reason` (composite par asar nahi).
- Unknown instrument → bars nahi → rule signals direction-unavailable; record still
  validates.

## Logic design (step-by-step)

1. `load_validations(root, as_of)`: har `<validation>/<hid>/*.json` jisme `stem <= as_of`,
   aakhri wali file; JSON error → skip (count nahi). Har record ka `hypothesis_id`, `horizon`,
   `instrument`, `verdict`, `hypothesis.rule`, `hypothesis.direction`, `metrics`.
2. `validation_counts`: verdict counts (records, validated, rejected, thin, unavailable) +
   per-horizon counts. Sirf `validated` signals list mein.
3. Har validated record ke liye candidate:
   - `series` = `signal_directions(rows, rule)` (online, `rows[:i+1]`), values `long→+1`,
     `short→−1`, `none→0`; rows `as_of` tak (`rows_from_bars(bars, as_of)`).
   - `current_direction` = `series[-1]` filtered by hypothesis direction (`up`→long-only,
     `down`→short-only, `two_sided`→both).
   - `evidence` = `max(0.0, metrics.net_sharpe_annualised)`, missing → 0.0.
   - `status`: `active` jab current_direction ∈ {+1, −1}, warna `inactive` + reason.
4. `cluster(signals, spec)` per horizon: pairwise Pearson `r` on last
   `corr_lookback_bars` bars dono series ka; `n_obs`, both non-zero count chain. `|r| ≥ 0.7`
   → union. Pair record har candidate pair ke liye.
5. `fuse_horizon`: active clusters nikaalo → cluster vote (evidence-weighted mean of ±1) →
   cluster evidence (mean) → capped weights → composite score, opposing share, conflict,
   direction. Clusters ke sab members; `contributing_signals` active members with weights.
6. `fusion_state(root, instrument, as_of)`: validation records + bars + context records;
   record assemble karo; `publish_one` se likho (`apex.fusion.view/v1`).

**Look-ahead kyun nahi:** validation records `stem <= as_of` se aate hain; bars `as_of` tak
kaat kar rule series banti hai (`signal_at` online hai, `rows[:i+1]`); correlation sirf
lookback ke bars par; context records bhi `as_of` tak. Tests pin karte hain ke aage ke bars
ya aage ka validation record badalne se record nahi badalta.

## Writes

| Output | Path |
|---|---|
| Fused view | `fusion/<instrument>/<date>.json` |

## Check

- `effective_signals` redundancy ke baad; signal weights ka sum = 1; ≥2 clusters par koi
  weight > `max_weight` nahi
- Disagreement / conflict record mein (`opposing_share`, `conflict`, forced `flat`)
- Empty validated set par `available: false`, `status: "no_validated_signals"`, counts saath
- Sirf `validated` verdict composite mein; rejected/thin/unavailable kabhi nahi
- Horizons alag, koi merged score nahi

## Failure modes

| Kya | Rok |
|---|---|
| Ek hi bet ke 5 correlated signals, 5x weight | correlation clustering (`\|r\| ≥ 0.7`); `effective_signals`; cluster evidence mean |
| Rejected signal ko fusion mein ghusna | sirf `verdict == "validated"` filter; counts mein baqi |
| Disagreement chhupana | `opposing_share` + `conflict` flag; conflict → `flat` |
| Horizon merge | alag composite per horizon; koi overall field nahi |
| Signal na hone par purana score reuse | date / as_of pinned; missing → flat/unavailable |
| Future validation record ya future bar se direction | `stem <= as_of`, `rows_from_bars(bars, as_of)` |
| Ek signal ka poora weight | `max_weight` cap (≥2 clusters) + water-filling; single cluster record mein `capped: false` |
| Correlated pair verify na ho paye chupke se distinct | `unverified_pairs` + `available: false` pair record |
| Context record na ho to composite banana | context `available: false` + reason; composite sirf validated signals se |

## Code

| File | Kaam |
|---|---|
| `signal_fusion.py` | `FusionSpec`, `signal_series`, `load_validations`, `classify_signal`, `cluster_signals`, `capped_weights`, `fuse_horizon`, `fuse_instrument`, `fusion_state` |
| `../../_tools/run_fusion.py` | Validation records + bars + context → `fusion/<instrument>/<date>.json` |
| `../../tests/test_signal_fusion.py` | tests (synthetic validated signals + real captures) |

```
python _tools/run_fusion.py --date 2026-12-20
python -m unittest tests.test_signal_fusion
```

## Evidence — 2026-12-24

```
EURUSD: available=False status=no_validated_signals | validation 18 = 0 validated, 4 rejected, 5 thin, 9 unavailable
  1w/1m/3m: no_validated_signals — no validated signal in this horizon
  redundancy: threshold=0.7 lookback=252 pairs=0 unverified=0
  context: cross_asset 2026-12-19 (dollar r −0.919 stable, gold +0.541, us_10y −0.534)
           spillover 2026-12-19 | timeframe 2026-12-20 (1w flat, 1m down, 3m down)
           regime 2026-12-20 (trend_stressed)

XAUUSD: available=False status=no_validated_signals | validation 15 = 0 validated, 4 rejected, 5 thin, 6 unavailable
  1w/1m/3m: no_validated_signals — no validated signal in this horizon
  context: cross_asset unavailable (XAUUSD dependency record nahi)
           spillover 2026-12-19 (node GOLD) | timeframe 2026-12-20 (1w flat, 1m flat, 3m down)
           regime 2026-12-20 (range_normal)
```

Teen baatein is output se seedha nikalti hain.

**Pehli: aaj fusion ka jawab `no_validated_signals` hai — aur yehi sach hai.** 33
validation records mein se 0 validated hain (8 rejected, 10 thin, 15 unavailable); fusion ne
koi composite direction nahi banayi, sirf counts aur context record kiye. Horizons teeno
`flat`, `score: 0.0`, `weights_sum: 0.0`.

**Doosri: machinery real bars par kaam karti hai.** Test `TestRealCapture` mein 07.02 ke
asli EURUSD 1w records ko test fixture ke tor par `validated` override karke chalaya:
momentum_persistence ka `signal_at` 2026-12-18 par −1 (short) hai, trend_continuation aur
reversal 0 (inactive) — is liye `active_n: 1`, `effective_signals: 1`, `score: −1.0`,
`weights_sum: 1.0`, aur teeno rule series ke pairwise correlations 0.0236 / 0.1328 / −0.5005
(halka overlap, cluster merge nahi). Yeh sirf machinery ka proof hai — 07.02 ka verdict
`rejected` hai, is liye asli record `no_validated_signals` hi rehta hai.

**Teesri: context maujood hai magar vote nahi deta.** EURUSD ka dollar driver r = −0.919
stable hai aur regime `trend_stressed`; XAUUSD ka cross-asset dependency record maujood
nahi (`available: false`) magar spillover record mein node `GOLD` hai. Yeh fields 07.05
routing aur 07.08 portfolio ke liye hain; fusion composite sirf validated signals se banta
hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Naya signal / probability forecast | Composite validated signals ka weighted vote hai — forecast 06.09 ka kaam |
| Cross-instrument cluster | Clustering ek hi instrument × horizon ke andar; cross-asset/spillover sirf context |
| Intraday signal series | Daily bars se series banti hai; M1 capture thin hai |
| Non-rule mechanism ka direction | Validated non-rule two-sided signal ka direction nahi → `inactive` (guess nahi) |
| Regime / horizon routing | 07.05 ka kaam; fusion mein regime sirf context |
| Position size / trade intent | 07.07 / 07.10 ka kaam |
| Validation write-back | 07.02 ke records read hote hain; verdict 07.02 likhta hai |

## Status

`implemented` — 48 tests (synthetic validated signals + real captures), `run_fusion.py`
dono instruments par chala aur `fusion/<instrument>/2026-12-20.json` likha; dono records
`available: false`, `status: no_validated_signals` (EURUSD 18 records: 0 validated, 4
rejected, 5 thin, 9 unavailable; XAUUSD 15: 0/4/5/6); schema `apex.fusion.view/v1` validate
hota hai.
