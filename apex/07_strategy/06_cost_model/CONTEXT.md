---
title: 07.06 — Transaction Cost aur Capacity Model
component: cost_model
layer: 07
status: implemented
updated: 2026-12-24
---

# 07.06 — Transaction Cost aur Capacity Model

## Kaam

Har instrument ka **round-trip cost** nikalna — spread, slippage / market impact, commission,
aur holding period ka carry / roll — taake edge ka faisla **net** par ho. Jahan cost ka
record nahi, wahan conservative default `estimated` flag ke saath. Aur har horizon × side ka
**breakeven edge** (`min_edge_bps`): is se neeche koi edge "edge" nahi.

## Research basis

| Baat | Kahan se |
|---|---|
| Backtest mid-price par, trade bid/ask par — spread woh cost hai jo backtest chhupa deta hai | `../../02_microstructure/05_spread_state/CONTEXT.md`; ek spread = ek round trip (buy ask, sell bid) |
| Order ka apna impact size ke saath badhta hai; square-root law `impact = Y·σ·√participation` | `../../02_microstructure/08_market_impact/CONTEXT.md`; Almgren et al. (2005), *Direct estimation of equity market impact* |
| Slippage spread ke barabar nahi — spread aur impact alag fields | `02_microstructure/08_market_impact` ka `spread_crossover`: 3.56% participation ke neeche spread, upar own impact |
| Carry side ke saath badalta hai — broker swap asymmetric hota hai (long pays, short zero) | `../../04_rates/03_fx_forward/CONTEXT.md`; `../../06_forecasting/05_carry_premium/CONTEXT.md` |
| Carry/forward premium positive appreciation ka signal nahi (UIP fail) | `04_rates/03_fx_forward` ka `uip` limit |
| Breakeven edge = round-trip cost + safety margin; net edge isi ke upar | `07_strategy/CONTEXT.md` non-negotiable ("Cost ko ignore karna" failure mode) |
| Retail week mein 5 trading bars = 7 charged swap nights (weekend + Wednesday triple swap) | `04_rates/03_fx_forward` ka `triple_swap` limit (`rollover_3days: 3`) |

## Reads

| Input | Path |
|---|---|
| Spread state (gold, 2026-12-18, 200 bars London) | `../../02_microstructure/05_spread_state/spread/XAUUSD/2026-12-18.json` |
| Market impact curve (gold only) | `../../02_microstructure/08_market_impact/curves/XAUUSD.json` |
| Forward / swap carry (EURUSD, gold) | `../../04_rates/03_fx_forward/forward/EURUSD/2026-12-19.json`, `../../04_rates/03_fx_forward/forward/XAUUSD/2026-12-19.json` |
| Instrument intel (pip / contract) | `../../01_integrity/07_instrument_intel/CONTEXT.md` |
| Daily bars (context) | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json` |

## Research — jo data sach mein maujood hai

| Cheez | Halat | Cost model mein |
|---|---|---|
| Gold spread | **Maujood**: 0.549 bps median (p95 0.551), 200 M1 bars, ek London session | use hota hai, `estimated: false`, **`thin_evidence: true`** (200 < 500 bars, 1 session) |
| EURUSD spread | **Nahi** — koi spread record nahi | conservative default **1.0 bp**, `estimated: true` (wahi value jo `05.06` ne `cost_bp` ke liye use ki) |
| Gold slippage / impact | **Maujood**: sqrt curve Y=0.6166, σ=4.7207 bps, 199 M1 bars, bar tick volume proxy | `slippage_bps = 2 · Y · σ · √participation` (entry + exit) at 1% participation = **0.582 bps**; `thin_evidence: true` (prior hai, fills nahi; curve record mein capture date nahi) |
| EURUSD slippage | **Nahi** — koi impact curve nahi | spread ka multiple (1.0×) = **1.0 bp**, `estimated: true` |
| Commission | **Nahi** — `exness.json` mein commission field hi nahi | 0.0 bps, `estimated: true`, `available: false`; account statement se verify karna hai |
| EURUSD carry | **Maujood**: broker swap long −0.005344%/night (−1.951%/yr), short 0 | long **+0.5344 bps/night** cost, short 0; verdict `carry_asymmetric` |
| Gold carry | broker swap **maujood**: long −0.012806%/night (−4.674%/yr), short 0; **rate benchmark nahi** (`no_rate_benchmark`) | long **+1.2806 bps/night** cost, short 0; `rate_benchmark.available: false` |

**Correction (evidence-based):** pehle contract mein likha tha "gold `no_rate_benchmark` → 0
aur note". `04.03` ka `no_rate_benchmark` verdict **rate differential benchmark** ke baare
mein hai (metal carry storage/lease ka function hai) — broker swap leg record mein
maujood hai aur wohi hai jo account asal mein deta hai (long −4.674%/yr, short 0). Gold
carry 0 maan lena gold long ka 1-week breakeven 1.4 bps dikhata jabke asli charge ~10 bps
hai. Is liye gold par bhi **broker swap** use hota hai, aur `rate_benchmark.available: false`
record mein saath chalta hai.

## Does

- **Breakdown** (har component cost bps mein, positive = paid):
  `spread_bps + slippage_bps + commission_bps + carry_bps = round_trip_bps`
- **Spread**: fresh observed record (`spread_bps_median`) ya per-instrument conservative
  default (`EURUSD` 1.0, `XAUUSD` 1.5 bps — wahi jo `05.06` use karta hai); `estimated`,
  `thin_evidence`, `record_date`, `bars`, `sessions` har component ke saath
- **Slippage size-dependent**: gold par `02.08` ka sqrt curve (base participation 1%,
  legs = 2 — entry + exit, `band_low`/`band_high` curve ke Y band se); jahan curve nahi
  (EURUSD) `1.0 × spread`, `estimated: true`
- **Commission**: 0.0 bps, `estimated: true` (koi record nahi)
- **Carry**: `04.03` broker swap `pct_per_night` se, side-wise:
  `carry_bps(side) = −pct_per_night(side) × 100 × nights`,
  `nights = horizon_bars × 7/5` (5 trading bars = 7 charged nights: weekend + Wednesday
  triple swap). Positive swap credit negative cost hota hai.
- **Horizons** (`1w`=5, `1m`=21, `3m`=63 bars) × **sides** (`long`, `short`):
  `round_trip_bps`, `safety_margin_bps = 25% × round_trip_bps`, `min_edge_bps = round_trip + margin`
- **Capacity** (gold): participation space mein — `spread_dominance_participation` (jahan
  round-trip own impact = spread, 0.0089) aur `max_participation_by_edge_bps`
  (`(edge / (legs·Y·σ))²` — 5 bp → 0.738, 10 bp → 2.951, 20 bp → 11.803). Notional
  `available: false` — lots→participation identifiable nahi. EURUSD capacity `unavailable`.
- **Point-in-time**: source ka date `as_of` se aage ya `max_source_age_days` (7) se purana
  ho to use nahi hota — default + `estimated` + wajah.

## Logic design (step-by-step)

1. `spread_component`: record date = envelope date, warna aakhri row ka time. Fresh hai
   (`0 ≤ age ≤ 7`) aur `spread_bps_median` maujood → use karo; `thin_evidence = bars < 500
   or sessions < 2`. Warna default + `estimated: true`. Unknown instrument → `bps: None` →
   poora record `available: false`.
2. `slippage_component`: impact curve calibrated aur `Y`, `sigma_bps` maujood →
   `per_side = Y · sigma_bps · √base_participation`, `slippage_bps = 2 · per_side`; band
   `Y_band` se. Warna `slippage_bps = 1.0 × spread` (ek spread extra, conservative
   round-trip slippage), `estimated: true`.
3. `commission_component`: 0.0, `estimated: true`, `available: false`.
4. `carry_component`: forward record fresh (`as_of` 2026-12-19 vs 2026-12-20, age 1) aur
   `swap.available` → `per_night_bps[side] = −pct_per_night × 100`; warna 0 + `available:
   false` + `estimated: true` + wajah.
5. `horizon_costs`: `nights = days × 1.4`; per side char components ko 4 dp par round
   karke sum = `round_trip_bps`; margin = 25%; `min_edge_bps = round_trip + margin`.
6. `capacity_for`: `per_unit = legs · Y · σ`; `spread_dominance = (spread/per_unit)²`;
   `max_participation(edge) = (edge/per_unit)²`; notional unavailable.
7. `cost_state`: sab jodo; `data_through` = max(spread record date, carry as_of);
   `estimated` = koi bhi component estimated; `thin_evidence` = koi bhi thin.

**Look-ahead kyun nahi:** koi price forecast nahi — sirf cost structure. Source records
apni date ke saath pin hote hain aur `as_of` se aage ya stale source refuse hota hai
(tests stale/future dono pin karte hain). Output deterministic hai.

## Record schema — `apex.cost.model/v1`

| Key | Kya |
|---|---|
| `instrument`, `as_of`, `available`, `data_through`, `estimated`, `thin_evidence` | header |
| `components` | `spread`, `slippage`, `commission`, `carry` — har ek mein `estimated`, `thin_evidence`, `reason`; spread mein `bps`, `bps_p95`, `record_date`, `bars`, `sessions`; slippage mein `model`, `slippage_bps`, `band_low_bps`, `band_high_bps`, `Y`, `sigma_bps`; carry mein `per_night_bps` (long/short), `pct_per_year`, `carry_as_of`, `verdict`, `rate_benchmark` |
| `base` | base order size (participation 0.01, legs 2) par `round_trip_ex_carry_bps`, `min_edge_ex_carry_bps` |
| `horizons.<name>` | `days`, `nights`, `sides.long/short` = `{spread_bps, slippage_bps, commission_bps, carry_bps, round_trip_bps, safety_margin_bps, min_edge_bps}` |
| `capacity` | `available`, `thin_evidence`, `basis`, `spread_dominance_participation`, `max_participation_by_edge_bps`, `notional` (`available: false`, reason) |
| `spec`, `limits` | configuration + caveats |

Unavailable paths: unknown instrument → `available: false` + `reason`; individual
component (carry record missing/stale, commission, EURUSD slippage/capacity) →
`available: false`/`estimated: true` + `reason`, zero **sirf** flag ke saath.

## Writes

| Output | Path |
|---|---|
| Cost model | `cost/<instrument>/<date>.json` |

## Check

- `round_trip_bps` = char components ka sum (test har horizon × side par pin karta hai)
- `estimated` flags jahan data nahi (EURUSD spread, EURUSD slippage, commission, stale carry)
- `min_edge_bps` = `round_trip_bps × 1.25`; net edge test isi se
- `capacity.max_participation_by_edge_bps` par round-trip impact exactly edge ke barabar

## Failure modes

| Kya | Rok |
|---|---|
| Cost ko zero maan lena | har instrument ka cost record; missing → conservative default + `estimated` + reason |
| Gold spread ek session se generalise karna | `thin_evidence: true` (200 bars, 1 session) |
| Carry ko holding period ke liye scale na karna | `carry_bps` = per-night × nights; nights = bars × 7/5 |
| Carry ko ek hi side assume karna | `sides.long` aur `sides.short` alag; EURUSD long 1m 15.7 bps vs short 0 |
| Gold carry ko rate benchmark ke bagair 0 maan lena | broker swap use hota hai; `rate_benchmark.available: false` saath |
| Slippage spread ke barabar maan lena | spread + impact alag fields; band saath |
| Purana ya future cost record aaj use karna | `as_of` + `max_source_age_days` gate; stale/future → default + estimated |
| Impact curve ko fills samajhna | `thin_evidence: true`, `calibration_source: bar_volume_proxy`, limits mein prior |
| Lots→notional invent karna | `capacity.notional.available: false` + reason |
| Commission ko confirm samajhna | 0 par `estimated: true`, `available: false` |

## Code

| File | Kaam |
|---|---|
| `cost_model.py` | `CostSpec`, `spread_component`, `slippage_component`, `commission_component`, `carry_component`, `horizon_costs`, `capacity_for`, `cost_state` |
| `../../_tools/run_cost.py` | Daily records se `cost/<instrument>/<date>.json` |
| `../../tests/test_cost_model.py` | 32 tests (components, carry scaling, capacity, stale/as-of, schema, real captures) |

```
python _tools/run_cost.py --date 2026-12-20
```

## Evidence — 2026-12-24

```
EURUSD: spread 1.000 (estimated) | slippage 1.000 (estimated, spread_multiple) | commission 0.000 (estimated)
  carry/night: long +0.534 bps, short 0.000 bps [carry_asymmetric]
  1w: long  5.741 bps (min edge  7.176) | short 2.000 bps (min edge  2.500)
  1m: long 17.711 bps (min edge 22.139) | short 2.000 bps (min edge  2.500)
  3m: long 49.134 bps (min edge 61.418) | short 2.000 bps (min edge  2.500)
  capacity: unavailable (no impact curve)

XAUUSD: spread 0.549 (thin) | slippage 0.582 (sqrt_law) | commission 0.000 (estimated)
  carry/night: long +1.281 bps, short 0.000 bps [no_rate_benchmark]
  1w: long 10.095 bps (min edge 12.619) | short 1.131 bps (min edge  1.414)
  1m: long 38.781 bps (min edge 48.476) | short 1.131 bps (min edge  1.414)
  3m: long 114.080 bps (min edge 142.600) | short 1.131 bps (min edge  1.414)
  capacity: spread dominates below 0.0089 participation | 5bp -> 0.7377, 10bp -> 2.9507, 20bp -> 11.8027
```

Teen baatein is table se seedha nikalti hain.

**Pehli: cost side ke saath badalta hai, aur carry hi sab se bara component hai.** EURUSD
1m long ka round-trip 17.7 bps hai (carry 15.7) jabke short ka 2.0 bps — wahi signal, wahi
entry, **8.9× alag breakeven**. Gold 1w long 10.1 bps vs short 1.1 bps. Yani ek "long"
signal jo 10 bps gross edge dikhata hai gold 1w par net zero hai. Is liye `min_edge_bps`
side × horizon ke saath aata hai, ek top-level merged number nahi.

**Doosri: spread chhota hai, magar slippage aur estimate ka flag us se zyada ahem.** Gold ka
observed spread 0.549 bps thin hai (200 bars, ek London session); 1% participation par
impact 0.582 bps round trip — spread ke barabar. EURUSD ka default 1 bp + 1 bp estimated
slippage = 2.0 bps base, jisme koi observed spread data nahi (is liye min edge 2.5 bps).
Commission 0.0 par `estimated: true` — account statement se verify hoga.

**Teesri: capacity participation space mein hai, notional mein nahi.** Gold par spread
0.89% participation se neeche dominate karta hai; 5 bps edge wali strategy 0.74
participation tak hi impact se bach sakti hai, 20 bps edge 11.8 tak. Notional unavailable
hai kyunke lots→participation identifiable nahi (`02.08` ka wahi limit).

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Future spread widening / news-time cost | Spread record ek session ka snapshot; widening forecast `02.05` ka kaam |
| Realized slippage from fills | Koi fill abhi nahi — impact curve prior hai |
| Commission schedule | Broker spec mein field nahi — 0 par `estimated` |
| Notional capacity | Lots→participation → average trade size chahiye |
| Intraday cost curve per session | Gold spread sirf London session se; EURUSD spread record nahi |
| Net edge / trade decision | Cost structure hai — gross edge `06.09`/`07.02` se aata hai, net test yahan se |
| Historical carry series | Broker swap aaj ka snapshot hai (04.03 limit) |

## Status

`implemented` — 32 tests, jin mein 6 asli captures par (`TestRealCapture`); `run_cost.py`
dono instruments par real records se chala aur `cost/<instrument>/2026-12-20.json` likhe.
Tests pin karte hain: breakdown ka sum `round_trip_bps`, `min_edge = 1.25 × round_trip`,
carry horizon × side ke saath scale hota hai, stale/future source refuse hota hai,
capacity formula apni edge rest karta hai, aur missing sources zero nahi — `estimated` flag
ke saath aate hain.
