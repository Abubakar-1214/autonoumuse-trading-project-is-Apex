---
title: Data Rights Policy
type: policy
updated: 2026-12-12
---

# Data Rights Policy

Yeh policy **gate** hai — iske baghair koi connector nahi banta.

## Har source ke liye yeh 3 field lazmi

| Field | Values | Matlab |
|---|---|---|
| `licence` | `public_domain`, `cc_by`, `vendor_terms`, `exchange_terms`, `internal` | Kanooni base |
| `permitted_use` | `internal_research`, `internal_trading`, `redistribution_allowed` | Hum kya kar sakte hain |
| `redistribution` | `prohibited`, `internal_only`, `allowed_with_attribution` | Aage de sakte hain ya nahi |

## Hard rules

1. **Bina `licence` ke connector nahi.** Field khali = source `proposed` state mein rehta hai.
2. **Scraping sirf** terms of service, robots.txt, aur applicable law ke andar. Login/paywall bypass **kabhi nahi**.
3. **Rate limits honour karo.** Provider ka limit hamara maximum hai, minimum nahi.
4. **Licence expiry par access ruk jaye.** `../../00_acquisition/10_ops_control_plane/entitlements.yaml` mein expiry date lazmi; expired = auto-suspend.
5. **Personal/confidential data unnecessary collect na karo.** Trade data chahiye to trade data lo.
6. **Derived data par bhi licence lagti hai.** Indicator bana ke bech dena redistribution hai.
7. **Retention class payload ke saath.** `restricted` payload ko kabhi long-term store mat karo.

## Source evaluation checklist

Naya source add karne se pehle:

- [ ] Official documentation mojood hai (endpoint, auth, limits)
- [ ] Licence terms parhe hue hain (vendor page, exchange rulebook)
- [ ] Redistribution allowed hai ya nahi — likha hua hai
- [ ] Rate limit / quota pata hai
- [ ] Cost pata hai (free tier hai to uski limit bhi)
- [ ] Coverage: instruments, history depth, update frequency
- [ ] Timezone aur publication schedule
- [ ] Known gaps / SLA

Koi bhi box khali = source `proposed`, connector nahi.
