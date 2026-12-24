---
title: Quality Verdict
contract: quality-verdict
version: 1
used_by: [01_integrity/02_quality_validation, 01_integrity/06_cross_feed_recon, downstream layers]
---

# Quality Verdict

Har record ka ek verdict. Verdict ek **faisla** hai, correction nahi — ghalat data ko chupke se theek karke aage bhejna mana hai.

## Shape

```yaml
record_id: edb34a7ca91bb58c48dd1fe61c064924   # event_id from the envelope
source_id: fred
instrument_id: DGS10
verified_at: 2026-12-12T18:20:00Z              # UTC
verdict: pass                                   # pass | warn | quarantine
score: 0.94                                     # 0.0 – 1.0, monotone with severity
ruleset: macro.daily.v1
ruleset_version: 1
checks:
  - name: completeness
    result: pass                                # pass | warn | fail
    detail: "5 of 5 observations present"
  - name: value_range
    result: warn
    detail: "4.15 outside trailing 30-day band 3.90–4.12"
  - name: staleness
    result: pass
    detail: "provider_event_time 2026-12-11, received 2026-12-12, lag 1d within limit 3d"
review:
  required: false
  reason: null
```

## Rules

1. **Verdict ek hi ho** — `pass`, `warn`, `quarantine`. Koi "pass with caveats" jaisa ambiguous label nahi.
2. **Checks poore likho.** Sirf overall fail nahi — kaun sa check fail hua, kya value thi, kya expected tha. Bina iske quarantine ka review mumkin nahi.
3. **Quarantine reversible hai.** Original raw object kabhi delete nahi hota; quarantine sirf ek reference aur reason hai.
4. **Threshold instrument-specific hain**, global nahi. FX major ke liye 30 pips ka move normal ho sakta hai, illiquid exotic ke liye nahi. Threshold `07_instrument_intel` ki definition se aate hain.
5. **`ruleset_version` lazmi hai.** Kal threshold badla to purane verdict ka matlab badalna nahi chahiye.
6. **Verdict `warn` par data downstream ja sakta hai**, magar uske saath verdict lazmi jata hai. `quarantine` par nahi jata.
7. **`score` verdict ke saath consistent ho** — `pass` ke saath 0.5 nahi.

## Anti-patterns

| Ghalat | Kyun |
|---|---|
| Bad tick ko previous value se replace karke `pass` | Data fabrication. Correction ka rasta alag hai: naya record, naya event_id |
| Outlier ko chupchap drop karna | Genuine market shock bhi outlier lagta hai — drop karne se woh shock system se ghayab ho jata hai |
| Global threshold sab instruments par | Ek hi number majors aur exotics dono par lagana dono ko galat classify karta hai |
| Verdict ke andar corrected value | Verdict faisla hai; correction naya record hai |
