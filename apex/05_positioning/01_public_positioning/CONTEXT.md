---
title: 05.01 — Public Positioning Intelligence
component: public_positioning
layer: 05
status: implemented
updated: 2026-12-19
---

# 05.01 — Public Positioning Intelligence

## Kaam

CFTC COT jaise delayed public reports se futures positioning aur crowded exposure ke proxies analyse karna.

## Reads

| Input | Path |
|---|---|
| Euro FX COT history (CFTC TFF) | `../../tests/fixtures/cftc_cot_eurfx_history.json` |
| Gold COT history (CFTC legacy) | `../../tests/fixtures/cftc_cot_gold_history.json` |
| Contract classifications | `../../00_acquisition/01_source_registry/sources/cftc-cot.md` |

## Does

- Net positioning per category (dealer, asset manager, leveraged money, retail | commercial, non-commercial)
- Percentile apni history mein, `net_side` ke saath, aur crowding label
- 4-hafte ka change aur open interest ke hisaab se position ka size
- Reporting lag (`provider_event_time` = Tuesday) aur history ki lambai har record mein
- Ek hafte ko ek row — do date labels aayen to bhi

## Writes

| Output | Path |
|---|---|
| Positioning state | `positioning/<contract>/<date>.json` |

## Check

- Reporting-lag-aware predictive value
- Percentile stability as the capture grows

## Failure modes

| Kya | Rok |
|---|---|
| Delayed futures positioning ko real-time total FX positioning samajhna | Report date = Tuesday; `lag_days` field, code mein enforced |
| Futures coverage ko poora FX market samajhna | `coverage` field: ek contract, ek exchange, ek snapshot |
| Ek hafte ke move ko trend samajhna | Percentile + 4-week change, single delta nahi |
| Chhoti history par "historic extreme" kehna | `min_history = 30` hafte; warna `insufficient_history` |
| Ek hafte ko do bar ginna | ISO-week dedupe (sources Tuesday aur Wednesday dono likhte hain) |

## Code

| File | Kaam |
|---|---|
| `public_positioning.py` | `PositioningSpec`, `net_by_category`, `report_format`, `parse_reports`, `percentile`, `crowding_label`, `category_state`, `positioning_state` |
| `../../_tools/run_positioning_state.py` | COT captures se positioning state (`positioning/<contract>/<date>.json`) |

## Evidence — 2026-12-19

```
EUR_FX: report 2026-12-16 (tff, lag 3d, 102w, OI 846693)
  asset_manager     net   +241819 (+28.56% OI) p0.27 4w +91257 -> balanced
  dealer            net   -190456 (-22.49% OI) p0.83 4w -52052 -> balanced
  leveraged_money   net    -79224 (-9.36% OI)  p0.02 4w  -2637 -> crowded_short
  other_reportable  net     -9971 (-1.18% OI)  p0.01 4w -24299 -> crowded_short
  retail            net    +37832 (+4.47% OI)  p0.51 4w  +8752 -> balanced
  crowded: ['leveraged_money', 'other_reportable']

GOLD: report 2026-12-16 (legacy, lag 3d, 129w, OI 365321)
  commercial      net  -190375 (-52.11% OI) p0.97 4w  +3375 -> crowded_long
  non_commercial  net  +168557 (+46.14% OI) p0.20 4w +11208 -> balanced
  retail          net   +21818 (+5.97% OI)  p0.04 4w  -5800 -> crowded_short
  crowded: ['commercial', 'retail']
```

Is round mein do cheezein asar dalne wali thin.

**Pehli: capture chhoti thi.** Pehle 17 hafte (EUR) aur 26 hafte (gold) thay, jin par
har category ka label `insufficient_history` aa raha tha — guard theek kaam kar raha tha,
magar component bekar tha. Ab CFTC ke Socrata API se **102 aur 129 hafte** ka real history
capture hui (quarterly windows mein, `$select` ke saath), aur percentiles ka matlab bana.

**Doosri: ek hafte do bar ginna.** Do datasets (TFF aur legacy) report date Tuesday aur
Wednesday dono likhte hain. Bina dedupe ke ek hafte ki position do bar ginti thi aur
percentile phisal jata tha. Ab ISO-week par dedupe hai.

Nateeja jo aaj dikhta hai: EUR par **leveraged money apni 102-hafte history ke 2nd
percentile** par short hai (−79,224) aur 4 hafte mein −2,637 aur short hua. Yeh woh cheez
hai jo retail ke "sab short hain" jaisi kahawat ke bar-aks hai — yahan ahem hissa leveraged
aur "other reportable" hai, jabke asset manager +241,819 ke saath long hai. Gold par
commercial apni 129-hafte history ke **97th percentile** par short hai aur retail 4th
percentile par long — classic commercial/retail divide, magar ab naap ke saath.

Aur ek cheez jo record ke andar likhi hai: `lag 3d`. Yeh position kal ki nahi, is hafte
mangalwar ki hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Spot FX positioning | COT futures-only hai; $7-trillion spot market ismein nahi |
| Retail broker sentiment | Koi source nahi — sirf exchange futures |
| Options positioning | Options data hi nahi (`04_options_surface` blocked) |
| Weekly flow (actual flow) | Net positioning **stock** hai; change uska proxy hai |

## Status

`implemented` — 23 tests, jin mein 6 asli COT captures par (`TestRealCapture`). Ek test
pin karta hai ke chhoti history par label `insufficient_history` ho magar percentile
number phir bhi record mein rahe — number chhupana bhi galat hai, label na lagana bhi.
