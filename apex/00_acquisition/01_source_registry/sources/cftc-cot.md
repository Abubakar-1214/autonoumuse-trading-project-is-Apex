---
source_id: cftc_cot
provider_type: government
domains: [positioning]
instruments: [GOLD, EURUSD, GBP, JPY, CHF, AUD, CAD, NZD, MXN]
access_method: socrata
auth: none
licence: public_domain
licence_basis: cftc_web_policy_public_domain
licence_terms_checked: 2026-12-18
permitted_use: internal_research
redistribution: allowed_with_attribution
rate_limit: "unpublished; be conservative"
update_frequency: weekly
timezone: America/New_York
publication_lag: "3d"
publication_lag_basis: documented
sla: best_effort
connector_owner: unassigned
connector_version: null
status: approved
docs: https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm
data_endpoint: https://publicreporting.cftc.gov/resource/6dca-aqww.json
---

# CFTC Commitments of Traders

Weekly positioning report — commercial, non-commercial, and retail categories.

## Sab se zaroori baat

**COT Tuesday ki position batata hai, Friday ko release hota hai.**

Iska matlab: jo report aaj aayi hai, usme 3 din purana data hai. Agar aap `received_at` use karein positioning samajhne ke liye, aap 3 din peeche dekh rahe hain. **`provider_event_time` (Tuesday) use karo, release date nahi.**

Yeh lag tool ke andar enforce hona chahiye, agent par nahi.

## Khayal rakhne wali baatein

- Historical file format periodically badalta hai — parser ko versioned rakho
- Data revisions aati hain
- "Real-time positioning" samajhna galti hai

## Open

- [ ] Historical file format versions ki list
- [ ] Revision policy documented hai?
