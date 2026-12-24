---
title: 03.01 — Macroeconomic State Intelligence
component: macro_state
layer: 03
status: implemented
updated: 2026-12-18
---

# 03.01 — Macroeconomic State Intelligence

## Kaam

Inflation, growth, employment aur activity indicators se economy ki current condition estimate karna. Ek currency ka state doosri ke muqable hi matlab rakhta hai.

## Reads

| Input | Path |
|---|---|
| Official releases (ECB SDMX) | `../../00_acquisition/04_raw_landing/objects/ecb/` |
| Producer price index (FRED) | `../../00_acquisition/04_raw_landing/objects/fred/` |
| Quality verdicts | `../../01_integrity/02_quality_validation/verdicts/<date>.jsonl` |
| Point-in-time vintages | `../../01_integrity/05_point_in_time/` |

## Does

- Har indicator ko uske apne vintage par padhna, latest revision par nahi
- State ko 5 dims mein rakhna: inflation, growth, labour, money/credit, external
- Har dim ka `level` (expansion / slowdown / contraction) aur `momentum` (improving / deteriorating)
- Ek hi dim par aik indicator na ho — kam az kam do, warna `thin_evidence`

## Writes

| Output | Path |
|---|---|
| Macro state | `state/<currency>/<date>.json` |

## Check

- State classification quality — hindsight ke against
- Kitni baar `thin_evidence` flag hua

## Failure modes

| Kya | Rok |
|---|---|
| Ek indicator se poora conclusion | Multi-indicator assessment, confidence lazmi |
| Revised data ko real-time samajhna | Point-in-time vintage; `provider_event_time` aur `received_at` alag |

## Code

| File | Kaam |
|---|---|
| `macro_state.py` | `StateSpec`, `parse_csv`, `period_end`, `staleness_days`, `state`, `relative` |
| `../../_tools/run_macro.py` | ECB captures se state (`state/<currency>/<date>.json`) |

```
python _tools/run_macro.py --currency EUR --date 2026-12-18
```

## Status

`implemented` — **asli ECB SDMX captures par** (36 monthly obs each, 2026-12-18):

```
inflation  STALE     latest 1.9% @ 2025-12   = 351 days old  -> koi level nahi
labour     normal    latest 6.6% @ 2026-10   =  47 days old  -> loosening (+0.1)
growth     STALE     latest 0.49% @ 2026-Q1  = 261 days old  -> koi level nahi

usable:      1 / 3
confidence:  0.765  (labour ka apna, kisi average ka nahi)
relative:    unavailable — doosri currency ka state maujood nahi
```

### Yeh output hi asal sabaq hai: teen indicators, teen mukhtalif zamanay

Euro area ke teen indicators aaj ek hi waqt ke nahi hain — bekarozgari October 2026
tak, GDP sirf 2026-Q1 tak, aur mehngai December 2025 tak. Un teen ko jod kar ek
"euro area score" banana ek confident number hai jo **teen mukhtalif zamanon** se
bana hai. Isliye har dimension apna `as_of`, `staleness_days` aur `confidence`
rakhta hai, aur jo dimension 120 din se purana ho woh **level deta hi nahi** —
`stale` kehta hai.

Aaj sirf **labour** usable hai: 6.6%, apne trailing mean ke qareeb, aur momentum
`loosening` (+0.1). Inflation aur growth purane hain, is liye unka level `null` hai.
Agar poochho "euro area mein inflation kya hai", jawab **1.9% (December 2025, 351
din purana)** hai — "1.9%" nahi.

### Momentum ke label har dimension ke apne hain

Pehle labour par "heating" likha ja raha tha kyunke code ek hi label set use kar
raha tha. Bekarozgari barhna "heating" nahi, **loosening** hai. Ab:

| Dimension | Up | Down |
|---|---|---|
| inflation | heating | cooling |
| labour | loosening | tightening |
| growth | accelerating | decelerating |

Chhota farq, magar jo banda indicator jaanta hai uske liye ulta padhna sab se mehnga
bug hai.

### Koi absolute verdict nahi

`relative()` ka default jawab `available: false` hai:

> no second currency state; a currency is only strong or weak against another,
> so no absolute verdict is issued

EUR ka state akela "strong" ya "weak" nahi keh sakta. USD ka macro state FRED se
aayega, aur uske liye `FRED_API_KEY` chahiye — abhi maujood nahi. Do states milne
par `relative()` dimension-by-dimension farq nikalta hai, aur saath mein caveat
rakhta hai: *different reporting calendars; check each dimension's as_of*.

### Thresholds aur unki wajah

| Dimension | Rule | Kyun |
|---|---|---|
| inflation | 2% ± 1% band | ECB ka target; band is liye ke 2.1 par alarm bekar hai |
| labour | apne 12-period mean ke muqable ±3% | absolute level country-specific hota hai |
| growth | <0 contracting, <1% stalling | zero hi woh threshold hai jo choice nahi |

### USD ka hissa — FRED ab live proven hai

`FRED_API_KEY` milne ke baad pehli baar **live HTTP** chala (2026-12-19). Teen series capture hui
(`CPIAUCSL` 46 obs, `UNRATE` 46, `GDPC1` 31 quarterly), aur usi din ek asli bug nikla: env var
mein trailing newline tha, is liye key 33 characters ki thi aur FRED har call par **HTTP 400**
*"not a 32 character alpha-numeric lower-case string"* de raha tha. Connector ab key ko strip
karta hai — `.strip()` ek line hai, magar uske bagair "FRED kaam nahi karta" ka galat conclusion
aata.

```
USD  as of 2026-12-19
  inflation  above_band   heating        3.73% @ 2026-11   (19d, conf 0.905)
  labour     tight        tightening     4.00% @ 2026-11   (19d, conf 0.905)
  growth     expanding    accelerating   2.29% @ 2026-Q3   (80d, conf 0.600)
  usable 3/3

EUR/USD relative view
  labour     USD tight       vs EUR normal      diff -2.60   <- comparable
  inflation  USD above_band  vs EUR stale       diff null    <- comparable nahi
  growth     USD expanding   vs EUR stale       diff null    <- comparable nahi
```

Yeh woh cheez hai jo layer ka maqsad thi: **aik currency par koi verdict nahi**, sirf
do currency ke darmiyan farq — aur jahan doosre ki data purani ho, wahan farq `null` hai,
guess nahi. Aaj sirf labour comparable hai (USD 4.0 vs EUR 6.6), is liye `relative()` 2 of 3
dimensions par khamosh rehta hai.

CPI aur GDP index levels hain, is liye unhein **year-over-year %** mein badla jata hai
(`year_over_year`), aur ek test pin karta hai ke index ka level ghalti se "inflation" ban kar
report na ho jaye.
