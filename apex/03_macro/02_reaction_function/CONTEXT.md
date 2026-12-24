---
title: 03.02 — Central-Bank Reaction-Function Intelligence
component: reaction_function
layer: 03
status: implemented
updated: 2026-12-18
---

# 03.02 — Central-Bank Reaction-Function Intelligence

## Kaam

Central bank apne mandate aur conditions ke mutabiq policy kaise adjust karta hai — is pattern ko model karna, aur usko exact formula samajhne se inkaar.

## Reads

| Input | Path |
|---|---|
| Macro state | `../01_macro_state/state/` |
| Policy decisions | `../../00_acquisition/01_source_registry/sources/` |

## Does

- Taylor-type rule ko **ek** model rakhna, sach nahi — doosre ke saath
- Estimate: implied rate vs actual rate ka faasla, aur uska band
- Institution-specific context: mandate, dot plot ya staff forecasts, statement language
- Jab models aapas mein na milen, wohi likhna

## Writes

| Output | Path |
|---|---|
| Reaction estimate | `reaction/<currency>/<date>.json` |

## Check

- Policy-path forecast error
- Model disagreement kitna tha

## Failure modes

| Kya | Rok |
|---|---|
| Ek indicator se poora conclusion | Multi-indicator assessment, confidence lazmi |
| Revised data ko real-time samajhna | Point-in-time vintage; `provider_event_time` aur `received_at` alag |

## Code

| File | Kaam |
|---|---|
| `reaction.py` | `RuleSpec`, `rule`, `VARIANTS`, `evaluate`, `relative`, `run` |
| `../../_tools/run_reaction.py` | Macro state + policy rate captures se stance (`reaction/<currency>/<date>.json`) |

```
python _tools/run_reaction.py --date 2026-12-19
```

Rule: `i = r* + pi + a_pi (pi - 2) - a_u (u - 4.5)`, teen variants:

| Variant | a_pi | a_u | r* |
|---|---|---|---|
| `lean` | 0.5 | 0.5 | 0.5 |
| `core` | 1.0 | 1.0 | 1.0 |
| `patient` | 0.5 | 0.3 | 2.0 |

## Status

`implemented` — **asli data par** (2026-12-19):

```
EUR  policy 2.50%  implied [0.70, 3.22]   avg gap -0.76   undetermined  (provisional)
USD  policy 3.88%  implied [5.35, 6.97]   avg gap +2.47   accommodative

differential (EUR - USD):  actual -1.38 pts   implied -4.20 pts
```

### USD par rule kehta hai rates barhne chahiye — aur woh "accommodative" hai

US: mehngai 3.73%, bekarozgari 4.0%, policy 3.88%. Teenon variants 5.35 se 6.97 ke
darmiyan rate kehte hain, yani rule ki nazar mein policy **dhili** hai. Yeh koī faisla nahi,
aik lens hai — magar lens ka jawab saaf hai.

### EUR par jawab jaan bujh kar nahi diya

Euro area: mehngai 1.9% (magar capture **2025-12** ka hai), bekarozgari 6.6%, policy 2.50%.
`lean` variant rule ko 1.30 kehta hai (gap −1.20), `patient` 3.22 (gap +0.72) — yani
variants **ulte simt** hain. Is liye verdict `undetermined` hai, aur `provisional: true`
bhi kyunke inflation ka input ek saal purana hai.

### Verdict ka rule badla — aur wajah ahem hai

Pehle main band ki chaurai par verdict rok raha tha. Magar `r*` (neutral rate) khud 0.5 se
2.0 tak assume kiya gaya hai, is liye band **lazmi** 1.5 points chaura hota hai — us par
rokna har currency ko hamesha "undetermined" bana deta. Ab:

| Surat-e-haal | Verdict |
|---|---|
| sab variants threshold se upar | `accommodative` |
| sab variants threshold se neeche | `restrictive` |
| central variant threshold ke andar | `neutral` |
| variants ulte simt | `undetermined` |

Yani level par ikhtilaf stance rokta nahi, **simt** par ikhtilaf rokta hai.

### Ek input bug jo yahan pakra gaya

Pehle run mein EUR ka implied rate **−44%** aa raha tha. Wajah: `ecb_hicp_ea.csv` pehle se
**annual rate** (ANR) hai, aur main us par `year_over_year()` laga raha tha — rate ka rate
nikal kar −78% ban gaya. Ab woh series jaisi hai waisi hi use hoti hai, aur code mein comment
likha hai ke us par dobara transform na kiya jaye.

### Jo yeh kabhi claim nahi karta

- Ke yeh central bank ka asli formula hai (*"no central bank publishes a Taylor rule"*)
- Ke ECB aur Fed ke weights comparable hain (mandate hi mukhtalif hai)
- Ke forward guidance ya memory model mein hai (rule ke paas nahi hoti)
