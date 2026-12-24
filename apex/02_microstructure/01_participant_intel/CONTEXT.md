---
title: 02.01 — Participant and Motive Intelligence
component: participant_intel
layer: 02
status: implemented
updated: 2026-12-18
---

# 02.01 — Participant and Motive Intelligence

## Kaam

Banks, dealers, asset managers, hedge funds, corporates, central banks aur retail participants ke mumkin objectives classify karna. Classification **evidence-based aur probabilistic** hogi — koi identity claim nahi.

## Reads

| Input | Path |
|---|---|
| Aane wala flow | `../02_order_flow/flow/<instrument>/<date>.jsonl` |
| Positioning | `../../00_acquisition/01_source_registry/sources/cftc-cot.md` |
| Corporate calendars | `../../01_integrity/08_trading_calendar/sessions/<year>.yaml` |
| Market context | `../../01_integrity/context/<instrument-id>/<yyyy-mm-dd>.json` |

## Does

- Har participant class ke liye hypothesis banana, saath mein `confidence` aur `evidence`
- `observed` (data mein dikha) aur `inferred` (humara andaza) ko **alag fields** mein rakhna
- Alternative explanations list karna — ek observation ke do teen wajah ho sakte hain
- Hypothesis ko uske against aane wale evidence par band karna, defend na karna

## Writes

| Output | Path |
|---|---|
| Hypotheses | `hypotheses/<date>.jsonl` |

## Check

- Hypothesis calibration: jo 70% confidence ke saath kaha, woh 70% baar sahi nikla?
- False attribution rate — kitni baar ghalat participant ko assign kiya
- Source coverage — kis class par data hi nahi hai (woh bhi likho)

## Failure modes

| Kya | Rok |
|---|---|
| Kisi trade ko bina evidence kisi institution se attribute karna | `inferred` vs `observed`; no identity claims |
| Ek hi flow ko do tarah se explain karna aur ek chun lena | Alternative explanations lazmi field |
| Central bank ko flow se pehchaan lena | Sirf official communication se, flow se nahi |

## Code

| File | Kaam |
|---|---|
| `participants.py` | `parse_reports`, `first_usable_utc`, `usable`, `summarise`, `build_hypotheses`, `coverage`, `run` |
| `../../_tools/run_positioning.py` | COT captures se hypotheses (`hypotheses/<date>.jsonl`) |

```
python _tools/run_positioning.py
```

Source: [cftc-cot.md](../../00_acquisition/01_source_registry/sources/cftc-cot.md) —
`approved` 2026-12-18, decision [0002](../../00_acquisition/01_source_registry/decisions/0002-cftc-cot-positioning-source.md).

## Status

`implemented` — **asli CFTC captures par** (gold 26 weekly reports, euro FX 17):

```
GOLD    as of 2026-12-14, usable 2026-12-17T20:30Z   (3 hypotheses)
  non_commercial  net +167,713  = 46.0% of OI  | 23rd percentile | balanced
  commercial      net -189,393  = -51.9% of OI | 81st percentile | balanced
  non_reportable  net  +21,680  = +5.9% of OI  |  8th percentile | crowded_short

EURO FX as of 2026-12-14, usable 2026-12-17T20:30Z   (4 hypotheses)
  dealer          net -196,239  = -19.4% of OI
  asset_manager   net +246,047  = +24.4% of OI  <-- 32 pts apart from...
  leveraged_money net  -76,438  =  -7.6% of OI  <-- ...leveraged money, opposed
  other_reportable net  -6,955  =  -0.7% of OI  |  6th percentile | crowded_short
```

### Sab se zaroori cheez: do ghadiyan

COT **Tuesday** ki position batata hai aur **Friday 15:30 New York** ko release hota hai.
Har record par do waqt hote hain:

```
provider_event_time   2026-12-14      (position us din maujood thi)
first_usable_utc      2026-12-17T20:30Z  (us waqt duniya ko pata chal sakta tha)
```

Release clock New York ki hai, is liye DST ke saath badalta hai: December mein 20:30 UTC,
June mein 19:30 UTC — dono tests mein pin hain. `usable(record, now)` wahi aik sawaal
ka jawab deta hai: kya kisi ne is par amal kar sakta tha? Agar `received_at` use karte to
har baar teen din peeche dekh rahe hote.

### Jo gold ke numbers ne bataya (aur jo naive reading galat kehti)

Specs (non-commercial) net long hain — **OI ka 46%**, jo sunne mein bohat bullish lagta hai.
Magar apni hi 26-hafte range mein woh **23rd percentile** par hain, yani is window ke hisaab
se neeche ke sire par. "Specs massively long" kehna number ko dekh kar, history ko na dekh
kar aata hai. Doosri taraf commercial −51.9% (81st percentile) — aur woh hedging hai, koi
directional view nahi. Dono labels `balanced` hain, aur wohi sach hai.

Euro FX par asli cheez yeh hai: **asset managers +24.4% aur leveraged money −7.6%**, yani
~32 points of open interest ka faasla, aur dono ulte side (`opposed: true`). Ek hi market
mein do reported classes ek doosre ke khilaf — yeh "positioning" ka woh hissa hai jo asli
mein information rakhta hai.

### Hypotheses: observed aur inferred alag

Har hypothesis mein `observed` (jo report kehti hai: net, percentile, weekly change,
same_side_share, trend) aur `inferred` (jo module sochta hai) **alag fields** hain.
`inferred.motive` har jagah `"not identifiable from a positioning report"` hai — kyunke
hai hi nahi. Har hypothesis ke saath:

- 4 `alternatives` — hedging, month-end rebalancing, aik bara participant, category ke
  badalte rehne ka classification effect
- `closes_if` — sign flip teen consecutive reports, ya OI ek tihai gir jaye
- `confidence` ek khuli formula se (0.45×consistency + 0.25×depth + 0.15×change + 0.15×history),
  aur 0.9 se upar kabhi nahi. Jo hypothesis 0.4 se kamzor hai woh report hi nahi hoti.

### Coverage — jo yeh source dekh hi nahi sakta

`coverage()` har report ke saath likhta hai: central banks (sirf official communication se,
flow se kabhi nahi), retail spot positioning (koi public source nahi), aur individual desks.
GOLD ke liye `dealer / asset_manager / leveraged_money` categories **maujood hi nahi** hain
(legacy report unhein alag nahi karta) — report wahi kehti hai, khali jagah guess se nahi
bharti.
