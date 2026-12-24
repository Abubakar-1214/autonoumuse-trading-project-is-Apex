---
decision_id: 0002
title: CFTC Commitments of Traders as the positioning source
status: accepted
date: 2026-12-18
supersedes: null
---

# 0002 — CFTC COT as the positioning source

## Context

Layer 02 ke `01_participant_intel` ko yeh batana hai ke bade participants kis taraf
juke hue hain. Retail account se aisi koi cheez nahi milti: broker ke paas apne
clients ka flow hai, market ka nahi, aur woh bhi share nahi karta.

CFTC ka Commitments of Traders report ek hi public cheez hai jo yeh deta hai —
weekly, exchange-reported, position categories ke saath.

## Decision

`cftc_cot` ko **approved** kiya jata hai, `permitted_use: internal_research`, aur
Socrata endpoint (`publicreporting.cftc.gov`) se pull hota hai.

Licence terms verify kiye gaye (2026-12-18), CFTC Web Policy se:

> "Government information at the CFTC website is in the public domain. Public
> domain information may be freely distributed and copied, but it is requested
> that in any subsequent use the CFTC be given appropriate acknowledgement."

Attribution request hai, requirement nahi — is liye `redistribution:
allowed_with_attribution`.

## Consequences

- Positioning weekly hai, real-time nahi. Har record par `provider_event_time`
  (Tuesday) aur `first_usable_utc` (Friday 15:30 New York) lazmi hote hain.
- Futures-only. Spot FX positioning nahi milti — EURUSD ka COT euro *futures* ka
  hai, spot ka nahi. Yeh farq har report mein likha jata hai.
- Categories aggregate hain. Kisi aik participant ki position nahi milti,
  is liye "kaun" ka sawaal is source se jawab nahi paata.
- Revisions aati hain, is liye latest report `provisional` hoti hai.

## Alternatives considered

| Option | Kyun nahi | 
|---|---|
| Broker ka apna client flow | Share nahi hota; aur woh sirf ek broker ka hai |
| Broker ka sentiment widget | Na methodology, na history, na licence |
| ICE / CME proprietary positioning | Paid, aur licence research ko restrict karti hai |

## Evidence

- Source record: [cftc-cot.md](../sources/cftc-cot.md)
- Live capture: `tests/fixtures/cftc_cot_gold.json` (26 weekly reports),
  `tests/fixtures/cftc_cot_eurfx.json` (17 weekly reports)
