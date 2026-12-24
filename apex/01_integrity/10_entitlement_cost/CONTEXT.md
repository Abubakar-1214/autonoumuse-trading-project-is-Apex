---
title: 01.10 — Data Entitlement and Cost Governance
component: entitlement_cost
layer: 01
status: implemented
updated: 2026-12-12
---

# 01.10 — Data Entitlement and Cost Governance

## Kaam

Data licences, usage restrictions, redistribution, retention, vendor cost aur access permissions **consumption par** enforce karna.

Layer 00 ke `10_ops_control_plane` se farq: woh **acquisition gate** hai (bina licence ke connector banta hi nahi). Yeh **consumption gate** hai — kis service ne kya padha, kitna kharcha hua, koi subscription expire to nahi ho rahi.

## Reads

| Input | Path |
|---|---|
| Entitlements | `../../00_acquisition/10_ops_control_plane/entitlements.yaml` |
| Source licence terms | `../../00_acquisition/01_source_registry/sources/<id>.md` |
| Data rights policy | `../../_shared/policies/data-rights.md` |
| Consumer registry | `consumers.yaml` |
| Vendor invoices | `cost/invoices/<yyyy-mm>.yaml` |

## Does

- Access decision har read par: yeh service is dataset ko parh sakti hai ya nahi
- `permitted_use` enforce: research-only data model training mein na jaye
- Spend tracking: per vendor, per dataset, per month
- Expiry alerts: subscription khatam hone se pehle
- Retention enforcement: licence kehti hai 30 din, to 30 din baad delete
- Audit log: kaun ne kya kab padha

## Writes

| Output | Path |
|---|---|
| Access log | `ledger/<yyyy-mm>.jsonl` |
| Spend record | `cost/actuals/<yyyy-mm>.json` |
| Compliance alert | `alerts/<yyyy-mm-dd>.jsonl` |

## Check

- Entitlement violations — zero target
- Spend variance against budget
- Expired-feed incidents — koi bhi feed expire hokar chup chaap band na ho
- Retention sweeps chale hon aur audit mein record hon

## Failure modes

| Kya | Rok |
|---|---|
| Unauthorized use | Least privilege; har read par check |
| Expired subscription | Expiry alert 14 din pehle |
| Unexpected data bill | Spend limit + alert, hard cap nahi (warna kaam ruk jayega) |
| Retention violation | Scheduled sweep + audit line |
| Licence terms guess karna | Terms source record se aate hain; `unverified` ho to default `deny` |

## Code

| File | Kaam |
|---|---|
| `entitlement.py` | `EntitlementRegistry`, `check`, `access_matrix`, `expiring_soon`, `retention_candidates`, `spend_summary`, `ledger_line` |
| `consumers.yaml` | Kaun sa service kis maqsad ke liye padh sakta hai |
| `../../_tools/run_entitlement.py` | Poora access matrix, expiry alerts, retention, spend |

```
python _tools/run_entitlement.py
python _tools/run_entitlement.py --today 2027-12-20
python _tools/run_entitlement.py --check fred research_engine internal_research
```

## Default deny

Teen cheezein hamesha refuse hoti hain: **unknown source**, **unknown consumer**, **unknown use**. "Pata nahi" ka jawab "haan" nahi hota. Har deny ke saath ek reason aata hai jo reviewer action le sake — sirf `false` nahi.

## Status

`implemented` — asli config par chal chuka hai: **10 decisions, 2 allowed, 8 denied**.

Isi ne do asli masle pakre:

1. **`tradingview` ka entitlement maujood hai magar uska source record nahi.** Gate ne deny kar diya: *"unknown source 'tradingview'; default deny"*. Yani hum ne ek aisi cheez ka access grant kiya jise hum define hi nahi kiye.
2. **`fred` ka source record khud se mutazad hai** — `licence: public_domain` magar `redistribution: prohibited`. Public domain data redistribution allow karta hai. Yeh record verify hona chahiye; jab tak aisa hai gate conservative (deny) hi rahega.

Spend: `data_available: false` — koi invoice file nahi hai, isliye koi kharcha claim nahi kiya. Retention: kisi source par `retention_days` nahi likha, isliye kuch delete candidate nahi.
