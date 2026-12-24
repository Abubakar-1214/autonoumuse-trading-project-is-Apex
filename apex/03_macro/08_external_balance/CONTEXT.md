---
title: 03.08 — Balance-of-Payments and External Vulnerability
component: external_balance
layer: 03
status: implemented
updated: 2026-12-18
---

# 03.08 — Balance-of-Payments and External Vulnerability

## Kaam

Current account, capital flows, reserves, external debt aur financing needs — aur surplus ko automatic appreciation na samajhna.

## Reads

| Input | Path |
|---|---|
| Balance of payments (ECB SDMX) | `../../00_acquisition/04_raw_landing/objects/ecb/` |
| Reserves | `../../00_acquisition/` |

## Does

- Financing profile: current account + FDI + portfolio + reserves ka milaap
- Vulnerability: short-term external debt vs reserves
- Surplus ka matlab nikalna flows ki composition se, headline se nahi

## Writes

| Output | Path |
|---|---|
| Vulnerability profile | `external/<country>/<date>.json` |

## Check

- Assessment stability across vintages

## Failure modes

| Kya | Rok |
|---|---|
| Ek indicator se poora conclusion | Multi-indicator assessment, confidence lazmi |
| Revised data ko real-time samajhna | Point-in-time vintage; `provider_event_time` aur `received_at` alag |

## Code

| File | Kaam |
|---|---|
| `external_balance.py` | `ExternalSpec`, `parse_series`, `rolling`, `structure`, `assess`, `run` |
| `../../_tools/run_external.py` | ECB BoP captures se profile (`external/<country>/<date>.json`) |

```
python _tools/run_external.py --country EUR_AREA --date 2026-12-19
```

## Status

`implemented` — **asli ECB BoP captures par** (48 monthly obs each, 2022-01 … 2025-12):

```
current account   BPS.M.N.I9.W1.S1.S1.T.B.CA...   EUR millions
goods & services  BPS.M.N.I9.W1.S1.S1.T.B.GS...
capital account   BPS.M.N.I9.W1.S1.S1.T.B.KA...

balance verdict:  unavailable — 12m rolling window 2025-12 par khatam hota hai, 353 din purana
structure @ 2025-12 (353d):  goods & services +35.9 bn EUR
                             income & transfers  -1.3 bn EUR
financing:        unavailable (reserves / external debt is capture mein nahi)
```

### Sab se pehle: jo number aata hai woh 2025 ka hai, aaj ka nahi

Current account ka latest observation **December 2025** ka hai. Yani woh "euro area ka
surplus" jo aaj dikhta hai, woh **ek saal purana** hai. Isliye `assess()` verdict deta hi
nahi — 12-month rolling window bhi 2025-12 par khatam hoti hai, 353 din purani.

Magar last observed month ki **structure** abhi bhi report hoti hai, apni tareekh aur
`staleness_days` ke saath: goods & services +35.9 bn, income & transfers −1.3 bn. Farq yeh
hai ke yeh us mahine ki tasveer hai, "aaj ka surplus" ka claim nahi.

`income & transfers` ko **derive** kiya jata hai (current account minus goods & services),
alag series nahi maangi — BoP ka identity hai, is liye arithmetic se sahi aata hai. Aur
ek chhoti haqeeqat jo report mein likhi hai: goods & services ka share CA ka **103%** ho
sakta hai jab income negative ho.

### Aadha component jaan bujh kar khaali hai

`financing` aur `vulnerability` dono `unavailable` hain, aur wajah saaf likhi hai:

> reserves, external debt and the capital/financial account are not in this capture,
> so how the balance is financed cannot be judged

Yeh wahi trap hai jo research ne bataya — current account surplus ko automatic
appreciation signal samajhna. Surplus jo portfolio inflows se bhara ja raha ho woh
retained export earnings wala surplus nahi hota, aur farq **financing** se pata chalta hai.
Jo cheez capture mein nahi hai, uska verdict nahi diya — `what_would_change_it` mein teen
cheezein likh di hain (reserves, external debt + maturity, portfolio vs direct flows).

### Jo units ke saath ghalti ho sakti thi

ECB BoP values **EUR millions** mein hain, report **billions** mein. Ek test isi liye pin
karta hai ke −30 million ka matlab −0.03 billion hai, −30 nahi. Aise 1000× ka farq pehle
bhi gold ke pip size par pakra gaya tha.
