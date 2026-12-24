---
title: 05.08 — Geopolitical and Policy-Risk Intelligence
component: geopolitical_risk
layer: 05
status: scaffolded
updated: 2026-12-19
---

# 05.08 — Geopolitical and Policy-Risk Intelligence

## Kaam

Elections, conflict, sanctions, tariffs, capital controls aur political uncertainty ke currency channels analyse karna.

## Reads

| Input | Path |
|---|---|
| Official notices | abhi koi connector nahi |
| Verified events | `../../01_integrity/09_event_news/` |
| Country exposures | `../../03_macro/08_external_balance/` |

## Does

- Event se affected currency map (exposure based)
- Scenario, certainty nahi
- Human escalation jab headline aur evidence mein farq ho

## Writes

| Output | Path |
|---|---|
| Risk map | `riskmap/<date>.json` |

## Check

- Event mapping accuracy
- False-alert rate

## Failure modes

| Kya | Rok |
|---|---|
| Sensational headlines par overreact karna | Verified source + tier lazmi |
| Har event ko currency event samajhna | Exposure link ke bagair `no_channel` |
| Scenario ko forecast banana | Scenario label, probability ke saath, prediction nahi |

## Status

`scaffolded`

## Blocker — 2026-12-20

Is component ke teen inputs hain: official notices (sanctions, tariffs, capital controls),
verified news, aur country exposures. Pehla aur doosra **maujood nahi**, teesra sirf BoP
aggregate ke tor par hai (aur woh bhi 2025-12 par khatam).

Layer 01 ke consolidated events capture ho chuke hain, magar woh **macro releases** hain
(CPI, policy rate) — geopolitical events nahi. Un par "affected currency map" banana
matlab ek template ko analysis kehna, aur yeh is layer ke usool ke khilaf hai.

Unblock karne ke liye chahiye: (1) official notices ka connector — sanctions lists (OFAC,
EU), tariff announcements, capital-control notices; (2) country exposure table (trade aur
financial links) jo BoP aur IMF data se ban sakta hai; (3) verification policy jo headline
ko official notice se match kare. Teen ke bagair verdict `unavailable` rahega.


