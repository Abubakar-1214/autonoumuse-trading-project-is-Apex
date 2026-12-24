---
title: As-Of Record
contract: asof-record
version: 1
used_by: [01_integrity/05_point_in_time, 01_integrity/04_provenance_lineage, backtesting, research]
---

# As-Of Record

Point-in-time sach ka contract. Yeh record batata hai ke **kis waqt kya maloom tha** — bas yahi look-ahead bias se bachata hai.

## Shape

```yaml
dataset: fred.DGS10
as_of: 2026-12-11T23:59:59Z        # query time — "is waqt tak kya pata tha"
known_at: 2026-12-11T13:30:00Z     # is record ko kab jaana ja sakta tha (provider_event_time + lag)
provider_event_time: 2026-12-11
vintage: "2026-12-12"              # revision id; FRED mein realtime_start
value: 4.07
source_id: fred
event_id: edb34a7ca91bb58c48dd1fe61c064924
quality_verdict: pass
```

## Rules

1. **`known_at` runtime par calculate hota hai**, kisi field mein hardcoded nahi rahta. Woh `provider_event_time` + source ka publication lag hai.
2. **As-of join sirf woh records leta hai jinka `known_at <= as_of`.** Baqi sab chup chaap bahar.
3. **Revised value purane `as_of` par kabhi nahi aata.** FRED revision aaye to woh naya vintage hai — purana vintage disk par waisa hi rehta hai.
4. **Vintage immutable hai.** Ek vintage ka record dobara likha nahi jata; correction naya vintage banata hai.
5. **Har as-of dataset par leakage test chalta hai** — agar koi record apne `known_at` se pehle query mein aa jaye, test fail.
6. **`provider_event_time` aur `received_at` dono raw object mein preserve rehte hain.** Point-in-time reconstruction unhe replace nahi karti, unke upar ek view banati hai.

## Kyun yeh alag contract hai

Event envelope kehta hai *record kab aaya*. As-of record kehta hai *record kab jaana ja sakta tha*. Yeh do alag cheezein hain aur inka farq hi woh bug hai jo backtest ko zameen par gira deta hai.

**Misaal:** CFTC COT Tuesday ki position batata hai, magar release Friday ko hota hai. Agar `provider_event_time` ko "known at" samajh liya jaye to backtest har hafte 3 din aage dekh raha hota hai. Woh backtest shandaar dikhega aur live mein bilkul kaam nahi karega.

Yehi wajah hai ke `01_source_registry` ke source record mein `publication_lag` lazmi field hai.
