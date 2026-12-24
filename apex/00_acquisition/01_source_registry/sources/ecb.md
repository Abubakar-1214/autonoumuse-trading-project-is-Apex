---
source_id: ecb
provider_type: central_bank
domains: [macro, rates, centralbank, fx]
instruments: [EUR, EURUSD]
access_method: sdmx
auth: none
licence: cc_by
licence_basis: cc_by_4.0_attribution_required
licence_terms_checked: 2026-12-13
permitted_use: internal_research
redistribution: allowed_with_attribution
rate_limit: "unpublished; be conservative"
update_frequency: daily
timezone: Europe/Berlin
publication_lag: "105m"
publication_lag_basis: documented
sla: best_effort
connector_owner: unassigned
connector_version: null
status: approved
docs: https://data.ecb.europa.eu/help/api/overview
---

# ECB Data Portal (SDMX)

Euro area ka macro aur rates data, SDMX REST se.

## Kyun chahiye

- EUR side ka macro state
- Policy rate path expectations
- Cross-check USD side ke saath (relative analysis)

## Khayal rakhne wali baatein

- SDMX structure (dataflow / key / dimensions) pehle samajhna padega — yeh generic REST nahi hai
- Rate limit documented nahi — conservative raho
- Attribution requirement hai

## Open

- [ ] SDMX connector alag family hoga (`03_api_polling` se zyada kaam)
- [ ] Dataflow IDs jo chahiye unki list banao
