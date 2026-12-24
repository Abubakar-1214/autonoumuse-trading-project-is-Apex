---
decision: 0001
title: MT5 as the primary price source
date: 2026-12-13
status: accepted
deciders: [owner]
---

# 0001 — MT5 as the primary price source

## Context

APEX ko price data chahiye — gold pehle, phir FX. Options yeh thay:

1. **MT5 broker feed** — jo price hum trade karte hain wohi
2. Retail aggregator API (Polygon, Twelve Data, etc.)
3. Institutional feed (Refinitiv, Bloomberg) — out of scope for now

## Faisla

MT5 primary price source hoga, `mt5_bridge` access method ke saath.

Wajah: **execution aur signal ka same price hona.** Agar model ek feed par bane aur order doosre par jaye, to slippage ka pata hi nahi chalega — backtest aur live ka farq explain karna namumkin ho jayega.

## Evidence

Local terminal se verify kiya gaya (2026-12-13, build 6230):

- `XAUUSDm` connect hota hai, bid 3731.786 / ask 3731.986
- M1 history 704,531 bars (2 saal), H1 11,784 bars
- Timestamps UTC hain — aakhri tick Friday 21:57:59Z, NY close 22:00Z ke saath match

Poori detail `../sources/mt5.md` mein hai.

## Licence — resolved with a condition

Exness B.V. Client Agreement (v07 December 2026), clause 2.5 prohibits using the Company's market data "for any purpose other than the Client's own genuine trading with the Company, including for use on or in connection with any third-party or external platform, system, product or service beyond the Company".

Reading taken: **using the data for the client's own trading is the carve-out the clause itself provides**; redistribution and third-party use are out. Whether an in-house automated system counts as "the Client's own genuine trading" or as an "external system" is the one word the agreement leaves open.

Because that ambiguity is real, the condition is enforced in code rather than assumed: `10_entitlement_cost` grants `own_trading` only, and every other use — including redistribution — is denied with a reason. Verified: `mt5 + live_execution + own_trading` → allow; `mt5 + public_dashboard + redistribution` → deny.

**Not verified:** which Exness entity holds this account. The agreement read is Exness B.V. (Curaçao); Pakistan-resident clients are often under Exness (SC) Ltd. Same clause, different document, so the owner should confirm the entity and, ideally, get written confirmation.

## Trade-offs jo accept kiye

| Trade-off | Kyun theek hai |
|---|---|
| Windows-only | APEX pehle isi machine par chalega; cloud move ka masla baad mein |
| Terminal chalna zaroori | Ek dependency, magar data ka source hi wohi hai |
| Broker-specific symbols (`XAUUSDm`) | Canonical mapping file se handle, code mein hardcode nahi |
| Broker trial server par data | Trial feed kabhi kabhi live se alag hota hai — live account par re-verify karna hoga |

## Jo abhi decided nahi

- **Licence terms.** `status: proposed` — broker agreement parhna baaki hai. Jab tak verify na ho, connector nahi banega.
- **Tick depth.** Market band tha, naap nahi saka.
- **Demo vs live.** Dono feeds chahiye ya sirf live?

## Iska asar

- `06_cross_feed_recon` ab ban sakta hai jab doosra source ho (ECB macro ya doosra broker)
- `01_market_ingest` ka pehla real connector `mt5_bridge` hoga, `03_api_polling` ke bajaye — MT5 poll nahi, terminal se pull karta hai
- Layer 01 #7 ko broker override file chahiye thi — woh ab `../../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` mein hai
