---
title: 03 — Macro, Policy aur Fundamental Economics
layer: 03
status: scaffolded
updated: 2026-12-18
---

# 03 — Macro, Policy aur Fundamental Economics

## Is layer ka kaam

Yeh layer currency ki **economic foundations** aur policy transmission samajhti hai.
Layer 00 data laati hai, Layer 01 us par bharosa banati hai, Layer 02 market ki
structure batati hai — yeh layer batati hai ke **andhar economy mein kya ho raha hai**.

Ek currency ka outlook hamesha **doosri currency ke muqable** dekha jayega. "USD
strong hai" ka koi matlab nahi jab tak yeh na kaha jaye kis ke muqable, kis horizon
par, aur kis wajah se.

## Is group ki layers

| # | Folder | Kaam | Status |
|---|---|---|---|
| 01 | `01_macro_state/` | Inflation, growth, labour — economy ki current condition | `implemented` |
| 02 | `02_reaction_function/` | Central bank kaise react karta hai | `implemented` |
| 03 | `03_policy_path/` | Market ne future rates mein kya price kiya | `scaffolded` |
| 04 | `04_macro_surprise/` | Release vs consensus — surprise aur uska matlab | `scaffolded` |
| 05 | `05_communication/` | Statements, minutes, speeches ka stance | `implemented` |
| 06 | `06_shock_decomposition/` | Policy shock ya information shock | `scaffolded` |
| 07 | `07_fiscal_sovereign/` | Qarz, deficit, issuance, credibility | `implemented` |
| 08 | `08_external_balance/` | Current account, reserves, external debt | `implemented` |
| 09 | `09_terms_of_trade/` | Commodity dependence, terms of trade | `implemented` |
| 10 | `10_valuation/` | PPP, REER, long-run range | `implemented` |

## Data reality — kya maujood hai, kya nahi

Yeh section pehle likha jata hai, kyunke macro layer sab se zyada "achhe lagne wale"
numbers banane ka lalach deti hai.

| Cheez | Halat |
|---|---|
| ECB SDMX (euro area macro, BoP, fiscal, REER) | **Maujood**, keyless, live-proven |
| FRED (US series) | **Maujood aur live-proven** (2026-12-19), `FRED_API_KEY` ke saath; terms: personal non-commercial, attribution lazmi, bulk extraction mana |
| Consensus / expectations survey | **Koi approved source nahi** — iske bagair "surprise" sirf `actual vs prior` hai |
| OIS curves / rate futures | **Maujood nahi** — policy path market pricing se nahi, survey se banega |
| Central bank documents | Public hain, magar koi connector nahi likha gaya |

Jahan data nahi hai, wahan verdict `unavailable` hai — number nahi.

## Implementation order

`01` → `08` → `10` → `07` → `09` → `02` → `04` → `05` → `03` → `06`

Wajah: pehle woh components jo **ECB SDMX se aaj** ban sakte hain (`01`, `08`, `10`,
`07`, `09`), phir woh jo doosri layers par depend karte hain (`02` ko macro state
chahiye, `04` ko consensus, `05` ko documents), aur `03`/`06` sab se aakhir mein
kyunke unko market pricing aur multi-asset evidence chahiye.

## Writes (poore layer ki taraf se)

| Output | Path |
|---|---|
| Macro state | `01_macro_state/state/<currency>/<date>.json` |
| Reaction estimate | `02_reaction_function/reaction/<currency>/<date>.json` |
| Expected policy path | `03_policy_path/path/<currency>/<date>.json` |
| Surprises | `04_macro_surprise/surprise/<date>.jsonl` |
| Communication state | `05_communication/comms/<date>.json` |
| Shock classification | `06_shock_decomposition/shocks/<date>.jsonl` |
| Sovereign profile | `07_fiscal_sovereign/sovereign/<country>/<date>.json` |
| External vulnerability | `08_external_balance/external/<country>/<date>.json` |
| Terms-of-trade exposure | `09_terms_of_trade/tot/<country>/<date>.json` |
| Valuation range | `10_valuation/valuation/<pair>/<date>.json` |

Har record `_shared/records.py` ke envelope se guzarta hai —
[record-envelope](../_shared/contracts/record-envelope.md) — taake Layer 06 (decision)
inhein numbers ki tarah padh sake, prose ki tarah nahi.

## Is layer ke failure modes

| Kya | Rok |
|---|---|
| Ek indicator se poora conclusion | Multi-indicator dims, `thin_evidence` flag |
| Revised data ko real-time samajhna | Point-in-time vintages; `provider_event_time` vs `received_at` |
| "USD strong" jaise shapeless statements | Har output pair-relative aur horizon ke saath |
| Market pricing ko unbiased forecast samajhna | Risk premium aur liquidity annotate |
| Valuation gap ko entry signal banana | Horizon alag karna lazmi |

## Layer 01 aur 02 se farq

Layer 01 kehta hai *"yeh number bharosay ke qabil hai"*. Layer 02 kehta hai *"market
mein jo ho raha hai uska matlab yeh hai"*. Layer 03 kehta hai *"economy ki condition
aur policy ka raasta yeh hai"* — aur iska sab se bara khatra **intezaar** hai: macro
data mahine/quarter mein aata hai, aur market rozana chalta hai. Isliye is layer ka
har output `as_of` aur `staleness_days` ke saath aayega, aur Layer 06 ko woh dikhega.

## Status

`scaffolded` — 10 contracts likhe hue hain. Implementation order upar likhi hui hai;
jo component data ka intezaar kar raha hai, uska verdict `unavailable` hoga, guess nahi.
