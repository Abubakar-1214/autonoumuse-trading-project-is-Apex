---
source_id: fred
provider_type: government
domains: [macro, rates]
instruments: [USD]
access_method: rest
auth: env:FRED_API_KEY
licence: fred_services_terms
licence_basis: fred_services_terms_personal_noncommercial
licence_terms_checked: 2026-12-19
permitted_use: internal_research
redistribution: prohibited
attribution: required
rate_limit: "120/min"
bulk_extraction: prohibited
live_proven: 2026-12-19
update_frequency: daily
timezone: America/Chicago
publication_lag: "1d"
publication_lag_basis: assumed_unverified
sla: best_effort
connector_owner: unassigned
connector_version: null
status: approved
docs: https://fred.stlouisfed.org/docs/api/fred/overview.html
---

# FRED / ALFRED

US Federal Reserve ka economic data. ALFRED vintage-aware hai — **historical revisions dekhne ke liye** yahi zaroori hai, warna point-in-time backtest jhoot bolta hai.

## Kyun chahiye

- Macro state (Layer 03) ka primary input
- ALFRED se "us waqt kya pata tha" reconstruct hota hai
- Release timing ka record

## Khayal rakhne wali baatein

- Revision history ke baghair PIT test invalid hai — ALFRED hi use karo, raw FRED nahi
- Series IDs stable hain magar discontinued hoti hain
- Rate limit IP-based hai

## Open

- [ ] API key mila?
- [ ] ALFRED endpoints ka exact shape verify hua?
- [ ] Licence terms parhe (redistribution)?
