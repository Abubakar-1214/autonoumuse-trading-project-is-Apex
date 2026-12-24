---
source_id: mt5
provider_type: broker
domains: [fx, metals, indices, crypto]
instruments: [XAUUSD, XAUEUR, XAUGBP, XAUAUD, EURUSD]
access_method: mt5_bridge
auth: env:MT5_TERMINAL_PATH
licence: broker_agreement
licence_basis: client_agreement_2.5
licence_terms_checked: 2026-12-13
permitted_use: own_trading
redistribution: prohibited
rate_limit: "terminal-mediated; no published cap"
update_frequency: realtime
timezone: UTC
publication_lag: "0s"
publication_lag_basis: documented
sla: best_effort
connector_owner: unassigned
connector_version: null
status: approved
docs: https://www.mql5.com/en/docs/python_metatrader5
---

# MetaTrader 5 — broker feed (gold, FX)

Broker terminal se seedha price data. Yeh APEX ka **primary price source** hoga, kyunki jo price hum trade karte hain wohi price hum dekhna chahte hain.

## Kyun MT5

- Broker ka apna quote — jo execution par milega wohi data par model chalega
- Tick, M1 se MN1 tak, do saal se zyada history
- Windows par free, MIT-licensed Python package

## Verified — 2026-12-13, build 6230

Yeh numbers guess nahi hain, local terminal se `mt5.symbol_info()` aur `mt5.copy_rates_range()` se aaye hain:

| Cheez | Value |
|---|---|
| Terminal | `C:\Program Files\MetaTrader 5`, build 6230 |
| Server | `Exness-MT5Trial15`, account currency USD, leverage 500 |
| Gold symbol | **`XAUUSDm`** — canonical `XAUUSD` nahi |
| Gold digits / point | 3 / 0.001 |
| Gold contract size | **100 troy oz** |
| Gold spread (observed) | 200 points = 0.20 USD |
| EURUSD symbol | `EURUSDm`, digits **5**, point 0.00001 |
| M1 history | 704,531 bars, back to 2024-12-13 |
| H1 history | 11,784 bars, back to 2024-12-13 |
| Last tick seen | 2026-12-11T21:57:59Z (Friday NY close) |

**Timestamps UTC hain.** Aakhri tick Friday 21:57:59Z tha, aur NY close 22:00Z hai — do minute ka farq normal hai. Agar broker server EET par hota to woh 3 ghante shift dikhta. Docs bhi yehi kehte hain: *"Data received from the MetaTrader 5 terminal has UTC time."*

## Khayal rakhne wali baatein

- **Symbol suffix.** Broker ke symbols `m` suffix ke saath hain: `XAUUSDm`, `EURUSDm`. Canonical mapping `01_integrity/07_instrument_intel/instruments/brokers/exness.json` mein hai.
- **Point ≠ pip.** EURUSDm ka point 0.00001 hai magar pip 0.0001 — yani 1 pip = 10 points. Gold ka point 0.001 hai, pip 0.01.
- **Contract size instrument-specific hai.** Gold ka lot 100 oz hai, FX ka 100,000 units.
- **Terminal chal raha hona chahiye.** `initialize()` terminal launch kar sakta hai, magar data tab hi aata hai jab terminal logged in aur connected ho.
- **Windows-only.** Package ke wheels sirf `win_amd64` / `win32` hain. Linux par yeh connector nahi chalega.
- **`trade_allowed: false`** is terminal par. Ingestion ke liye farq nahi padta, magar execution layer ko pata hona chahiye.
- **Tick depth verify nahi hui.** Market band tha (Sunday 14:46 UTC), isliye `copy_ticks_range` ne 0 ticks diye. Market khulne par naapna hoga.

## Licence — parh liya, aur jawab "conditional" hai

Exness B.V. Client Agreement (v07 December 2026), **clause 2.5** kehta hai ke yeh mana hai:

> "accessing, collecting, scraping, extracting, copying, storing, transmitting, redistributing, reselling or otherwise using the Company's market data, price feeds, quotes or other platform data **for any purpose other than the Client's own genuine trading with the Company**, including for use on or in connection with any third-party or external platform, system, product or service beyond the Company"

Padhne ka matlab:

- **Apni trading ke liye data use karna — allowed.** Clause khud yeh carve-out deta hai.
- **Redistribute / resell / kisi teesre ko dena — saaf mana.**
- **APEX khud "external platform, system" hai ya "the Client's own genuine trading"?** Yehi ambiguity hai. Closure: Exness EAs aur algorithmic trading ki ijazat deta hai aur khud `MetaTrader5` Python package ship karta hai, isliye apna automated system chalana usi "own trading" ke andar aata hai. Magar clause ka lafz "external system" ko bhi naam leta hai, isliye yeh commercial practice par depend karta hai, lafz par nahi.

**Isliye condition:** data sirf apni trading decisions ke liye, kabhi redistribute nahi. Yeh condition **machine-enforced** hai — `01_integrity/10_entitlement_cost` mein `permitted_use: own_trading` ke saath, aur `public_dashboard` ko `mt5` par access nahi milta.

**Jo main verify nahi kar saka:** yeh agreement Exness B.V. (Curaçao) ka hai. Pakistan ke clients aksar `Exness (SC) Ltd` ke tehat aate hain — uski agreement mein bhi wahi clause hai, magar **exact entity aur version tumhare account se confirm karna hoga**. Written confirmation ke liye Exness support ko email karna behtar hai.

## Open

- [ ] Apne account ki exact entity aur agreement version confirm karo
- [ ] Exness support se written confirmation le lo (draft tayyar hai)
- [ ] Tick history depth naapi, market khulne par
- [ ] Live account hai ya sirf trial? (`MT5Trial15` server trial lagta hai)
- [ ] Kya demo aur live dono feeds chahiye?
