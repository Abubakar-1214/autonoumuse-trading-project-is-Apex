---
title: 07.01 — Strategy Hypothesis Registry aur Discovery
component: hypothesis_registry
layer: 07
status: implemented
updated: 2026-12-24
---

# 07.01 — Strategy Hypothesis Registry aur Discovery

## Kaam

Har strategy hypothesis ka **pre-registered** record rakhna: economic mechanism kya hai,
falsifiable claim kya hai, kis instrument aur horizon par kaam karni hai, kis record se
aayi, aur status kya hai (proposed → testing → validated / rejected → retired).
Discovery mechanism-first ho, data mining nahi.

## Research basis

| Baat | Kahan se |
|---|---|
| Economic rationale deployment gate hai — sirf backtest se strategy deploy nahi hoti | Man Group AlphaGPT (2025), research map §2.5 |
| Signal research protocol: hypothesis → test → significance → out-of-sample | Notion "Signal Research Protocol" |
| Rejected hypotheses yaad rakhna multiple-testing budget bachata hai | deflated Sharpe / multiple testing, `../../06_forecasting/09_calibration/CONTEXT.md` |
| Time-series trend / momentum / reversal ke teen alag mechanisms | `../../06_forecasting/04_trend_momentum/CONTEXT.md` |
| Mechanism channels ka checklist (rate differential, real yield, risk appetite, dollar funding, positioning) | `../../06_forecasting/07_mechanism/CONTEXT.md` |
| Carry premium aur UIP ka empirical dawa | `../../06_forecasting/05_carry_premium/CONTEXT.md` |
| Options surface aur multi-pair cross-section ka abhi na hona | `../../07_strategy/CONTEXT.md` (Data reality) |

## Reads

| Input | Path | Halat |
|---|---|---|
| Mechanism checklist | `../../06_forecasting/07_mechanism/mechanism/EURUSD/2026-12-24.json`, `../../06_forecasting/07_mechanism/mechanism/XAUUSD/2026-12-24.json` | Maujood |
| Horizon states (context only) | `../../06_forecasting/01_multi_timeframe/state/` | Maujood (2026-12-20) |
| Trend / reversal hypotheses | `../../06_forecasting/04_trend_momentum/trend/` | Maujood (2026-12-20) |
| Carry premium | `../../06_forecasting/05_carry_premium/carry/` | Maujood (2026-12-20) |
| Tested seasonality patterns | `../../05_positioning/06_seasonality/seasonal/` | Maujood — `edges_found: []` |
| Forward points / UIP inputs | `../../04_rates/03_fx_forward/forward/` | Maujood record; forward points absent |
| Volatility / implied vol | `../../04_rates/06_volatility/vol/` | Maujood record; implied vol absent |
| Currency strength coverage | `../../06_forecasting/06_currency_strength/strength/` | Maujood (2026-12-20) — 1/45 pairs |
| Daily bars | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `../../tests/fixtures/mt5_xauusd_d1.json` | Maujood — 1500 bars |

Har input ka latest record **sirf `as_of` tak** padha jata hai (`path.stem <= as_of`).
Uske baad ka record maujood hi nahi — discovery usay nahi dekhti.

## Does

- Har candidate ka record: `id` (deterministic slug `instrument_horizon_mechanism_direction`),
  `version`, `claim` (falsifiable, instrument + horizon + direction + kya hona chahiye),
  `prediction` (testable prediction), `falsification` (`condition` + `status`),
  `mechanism` (`key`, `rationale`, `source`), `horizon` tag (`1w`/`1m`/`3m` + `horizon_days`),
  `family`, `inputs`, `data_required`, `data_ready`, `created_from`, `created_as_of`,
  `status`, `status_reason`, `status_history`, `duplicate_of`, `claim_digest`, `limits`.
- Discovery mechanism-first — har source ek maujood mechanism se aata hai:

| Source | Mechanism key(s) | Horizon | Result (2026-12-24) |
|---|---|---|---|
| `06.07` mechanism channels (applicable) | channel name (`real_yield`, `risk_appetite`, …) | `1m` | 9 (7 proposed, 2 rejected) |
| `06.04` trend / momentum / reversal × 3 horizons × 2 pairs | `trend_continuation`, `momentum_persistence`, `reversal` | `1w/1m/3m` | 18 proposed |
| `06.05` carry premium | `carry_premium` | `1m` | 3 (EURUSD proposed, gold blocked) |
| `04.03` UIP | `uncovered_interest_parity` | `3m` | 1 blocked |
| `04.06` implied vol surface | `implied_vol_surface` | `1m` | 2 blocked |
| `06.06` cross-sectional momentum | `cross_sectional_momentum` | `1m` | 1 blocked |
| `05.06` seasonality | `seasonality_<family>_<bucket>` | `1w` / `1m` | 0 — `edges_found: []`, mining guard |

- **Duplicate check**: wahi `(instrument, horizon, mechanism, direction)` pehle se ho to naya
  id nahi banta — candidate index ke `duplicates` mein `duplicate_of` link ke saath reh jata
  hai; purana claim immutable rehta hai.
- **`data_ready`**: har `data_required` item ka `available` flag; koi missing ho to
  `status: blocked` aur `status_reason` mein missing list (e.g., options surface nahi →
  `fx_options_surface` missing).
- **Mechanism channel jo capture mein falsified nikla** (`falsification.status ==
  "falsified_in_capture"`) → `status: rejected` with reason; record delete nahi hota aur
  `index.families` mein `rejected` count hota hai (tests_family ka hissa).
- Index `registry/index.json`: counts, per-family totals + by-status, hypothesis summaries,
  duplicates, source status, timeframe/bars context, spec, limits.

### Status lifecycle

```
proposed -> testing -> validated -> retired
proposed / testing -> rejected -> retired
proposed -> blocked -> proposed   (data aa jaye)
blocked -> retired ; proposed/testing -> retired
rejected -> retired (claim dobara proposed nahi ho sakti — naya id lagega)
```

- `apply_status` sirf allowed transitions leta hai, `reason` lazmi hai, `version` barhta hai,
  `status_history` mein entry jati hai, aur `claim_digest` dobara verify hota hai.
- Claim / mechanism / horizon / direction / prediction / falsification **immutable** hain:
  disk par claim badle to `verify_claim_immutable` raise karta hai (HARKing rok).

## Spec — record schema

```
07_strategy/01_hypothesis_registry/registry/<hypothesis_id>.json   schema: apex.hypothesis.record/v1
  id, version, instrument, horizon, horizon_days, direction, family
  mechanism:     { key, rationale, source }
  claim          falsifiable statement (immutable)
  prediction     testable prediction (immutable)
  falsification: { condition, status }          status: pending | holds_in_capture | falsified_in_capture
  inputs         [record paths used]
  data_required: [ { name, available, detail } ]
  data_ready     bool
  created_from:  [ { record, as_of, field, ... } ]
  created_as_of  date string
  status         proposed | testing | validated | rejected | retired | blocked
  status_reason  string
  status_history [ { as_of, status, reason, version } ]
  duplicate_of   existing hypothesis id or null
  claim_digest   sha256[:16] of immutable fields
  limits         { not_a_validation, claim_immutable, harking }

07_strategy/01_hypothesis_registry/registry/index.json            schema: apex.hypothesis.index/v1
  as_of, total, counts, hypotheses[], families{}, duplicates[],
  source_status[], context{timeframe, bars}, spec, limits
```

Unavailable paths (guess nahi):

- Record `as_of` se baad ka ho → discovery usay nahi padhti; `source_status` mein
  `available: false`, candidates 0.
- Koi record hi na ho (as_of 2026-12-01) → registry khali (0 hypotheses), sab sources
  unavailable.
- `data_required` item missing → `status: blocked`, `data_ready: false`, missing list.
- Seasonality edges `edges_found: []` → koi hypothesis nahi (insignificant patterns ko
  promote nahi kiya jata).
- Mechanism channel pair par `applicable: false` → skip (e.g., gold par rate differential).

## Logic design (step-by-step)

1. `discover(root, as_of, spec)`:
   - Har source folder mein `*.json` files jo `stem <= as_of` — aakhri wali padho.
   - `06.07` channels: applicable + falsification present ho → sign se direction
     (`expected_sign > 0` → `up`, `< 0` → `down`), claim/falsified_if record se,
     `horizon = 1m` (test monthly hai); `falsified_in_capture` → initial status `rejected`.
   - `06.04`: har rule × horizon; direction `two_sided` (signal side decide karta hai);
     rationale/claim/falsification template (static — claim sample par depend nahi karta).
   - `06.05`: carry side se direction; `rate_available: false` → blocked (gold).
   - `04.03` UIP: `forward_points.available` + `uip.measured` dono chahiye warna blocked.
   - `04.06`: `implied.available` false → blocked.
   - `06.06`: `pairs_available >= min_pairs_for_cross_section` (8) chahiye warna blocked.
   - `05.06`: sirf `edges_found` se promote; khali ho to kuch nahi.
   - `01` timeframe states sirf `context` mein; bars fixture ka latest bar `context` mein.
2. `make_hypothesis`: mechanism rationale (>= 20 chars), claim (>= 20 chars), prediction aur
   falsification non-empty lazmi; `data_ready_from` missing list nikalta hai; `claim_digest`
   compute hota hai.
3. `build_registry`: existing registry load (digest verify) → duplicate key map; har
   candidate par:
   - key maujood + same digest → skip (idempotent re-discovery); blocked + data ab ready
     → `blocked -> proposed`.
   - key maujood + different digest → naya id nahi, `duplicates` mein `duplicate_of`.
   - naya → record likho (`publish_one`, schema validate).
4. Index records se banta hai; har write `_shared/records.py` se validate hoti hai.

**Look-ahead kyun nahi hai:** discovery sirf `as_of` tak ke record files padhti hai;
record `as_of` se aage ka hoga to woh file hi select nahi hoti. Claim templates static hain
(sample ke numbers claim mein nahi ghusste), aur `created_as_of` record karta hai ke
hypothesis kis din register hua tha. Test pin karte hain ke 2026-12-20 par 2026-12-24 ka
mechanism record nahi padha jata.

## Writes

| Output | Path |
|---|---|
| Hypothesis record | `registry/<hypothesis_id>.json` |
| Registry index | `registry/index.json` |

## Check

- Har hypothesis mein mechanism aur falsifiable claim dono hon (test pin karta hai)
- Koi hypothesis bina mechanism ke nahi — data-mined list na ho
- Rejected entries maujood aur claim immutable (`claim_digest`, `verify_claim_immutable`)
- Blocked entries mein missing data list aur `data_ready: false`
- Har file `apex.hypothesis.record/v1` / `apex.hypothesis.index/v1` se validate hoti hai

## Failure modes

| Kya | Rok |
|---|---|
| Data mining — 500 patterns scan karke "best" chunna | mechanism-first; `mechanism` field lazmi, seasonality sirf tested edges se |
| Backtest dekh kar claim badalna (HARKing) | record pehle, test baad; `claim_digest` immutable; badalne par naya id |
| Ek hi bet ke paanch naam | duplicate check (instrument + horizon + mechanism + direction) |
| Rejected hypothesis bhool jana, phir dobara test karna | registry delete nahi karti; `rejected` rehta hai, family counts mein |
| Missing data par hypothesis test karna | `blocked` + missing input list; data aane par hi `proposed` |
| Future record padh lena | `stem <= as_of` filter; point-in-time tests |
| Status ke bagair claim badalna | `apply_status` digest verify karta hai aur reason lazmi rakhta hai |

## Code

| File | Kaam |
|---|---|
| `hypothesis_registry.py` | `HypothesisSpec`, `canonical_key`, `hypothesis_id`, `claim_digest`, `make_hypothesis`, `apply_status`, `verify_claim_immutable`, `latest_record`, `discover`, `build_registry`, `index_record`, `update_status` |
| `../../_tools/run_hypothesis_registry.py` | Layer 02–06 records se registry build kar ke `registry/` likhta hai |
| `../../tests/test_hypothesis_registry.py` | 34 tests (mechanism-first, identity/digest, status lifecycle, duplicate, blocked, point-in-time, real captures) |

```
python _tools/run_hypothesis_registry.py --date 2026-12-24
python _tools/run_hypothesis_registry.py --date 2026-12-24 --set-status "eurusd_1m_real_yield_down=testing:walk-forward shuru"
```

## Evidence — 2026-12-24

```
registry: 33 hypotheses | counts {proposed: 26, testing: 0, validated: 0, rejected: 2, retired: 0, blocked: 5}
  family carry            total  3 | {proposed: 1, blocked: 2}
  family cross_section    total  1 | {blocked: 1}
  family mechanism        total  9 | {proposed: 7, rejected: 2}
  family trend_momentum   total 18 | {proposed: 18}
  family volatility       total  2 | {blocked: 2}
```

Teen cheezein is registry se seedha nikalti hain.

**Pehli: 7 mechanism hypotheses proposed hain — magar registration evidence nahi hai.**
EURUSD ke `real_yield` (r −0.462, n 56), `risk_appetite` (−0.423), `dollar_funding`
(−0.919) aur gold ke `real_yield` (−0.369), `dollar_funding` (−0.543) capture mein theory
ka sign dete hain, is liye `proposed` hain (validation 07.02 ka kaam). `causal` in records
mein hamesha `false` hai.

**Doosri: do hypotheses `rejected` hain, delete nahi hui.** Gold par `risk_appetite`
(vix/sp500 ka sign theory ke khilaf, `falsified_in_capture`) aur `positioning` (COT percentile
r +0.225) — dono registry mein `rejected` rehti hain aur `families.mechanism` ke rejected
count mein aati hain, taake dobara test na hon (multiple-testing budget).

**Teesri: 5 hypotheses `blocked` hain — data ka sach.** UIP (`interbank_forward_points`,
`realised_depreciation_panel`), implied-vol surface (dono pairs, `fx_options_surface`),
cross-sectional momentum (`multi_pair_panel` — sirf 1/45 pairs), aur gold carry
(`rate_benchmark` nahi). Inke saath missing list record mein hai; number guess nahi kiya.

Aur: 18 trend/momentum/reversal hypotheses (3 rules × 3 horizons × 2 pairs) `proposed`
hain, `direction: two_sided`; seasonality ne `edges_found: []` ki wajah se kuch register
nahi kiya. `2026-12-20` par build karo to mechanism record (2026-12-24) abhi maujood nahi —
24 hypotheses bante hain, yani point-in-time filter kaam karta hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Strategy validation / walk-forward verdict | Yeh sirf pre-registration hai; walk-forward 07.02 research_protocol |
| Trade signal ya position size | Registry hypothesis ka record hai, trade intent nahi |
| Evidence ko validation ginna | `mechanism.evidence_level` sirf initial status justify karta hai; `not_a_validation` field |
| Options / multi-pair hypotheses ka number | Surface aur panel nahi — blocked + missing list |
| Live track record | Execution Layer 08 ka kaam |

## Status

`implemented` — 34 tests (real captures + synthetic), registry 2026-12-24 par 33 hypotheses
(26 proposed, 2 rejected, 5 blocked), 0 duplicates; schema `apex.hypothesis.record/v1` +
`apex.hypothesis.index/v1` validate hote hain.
