---
title: 05.07 — News Narrative and Topic Intelligence
component: narrative_topics
layer: 05
status: implemented
updated: 2026-12-19
---

# 05.07 — News Narrative and Topic Intelligence

## Kaam

News themes, novelty, source credibility aur narrative shifts identify karna.

## Reads

| Input | Path |
|---|---|
| Consolidated events (Layer 01) | `../../01_integrity/09_event_news/events/<day>.jsonl` |
| Candidates aur headlines | `../../tests/fixtures/events_sample.json` |
| Source tiers | `../../00_acquisition/01_source_registry/sources/` |
| Central bank documents | `../../03_macro/05_communication/` |

## Does

- Event se topic (inflation, growth, labour, policy, external, risk) aur currency map
- Surprise: actual − consensus, direction aur relative size
- Credibility: source tier (official 1.0 / wire 0.85 / aggregator 0.6), conflict penalty, review penalty
- Novelty do jagah se: **event key** (currency + type + period) aur **headline normalization** (numbers ignore)
- `needs_human` list jahan conflict ya aggregator ho

## Writes

| Output | Path |
|---|---|
| Narrative state | `narrative/<date>.json` |

## Check

- Event classification accuracy
- Reaction relevance

## Failure modes

| Kya | Rok |
|---|---|
| Repeated headlines ko new information samajhna | Event key + normalized headline clusters |
| Aggregator ko official samajhna | Source tier weights, `needs_human` flag |
| Sentiment score ko direction samajhna | `limits.no_sentiment` + `limits.direction` |
| Ek din ke capture se narrative shift dawa karna | `min_windows = 5` warna `narrative_shift.available = false` |
| Conflict ko chhupana | `conflicts` field aur human escalation |

## Code

| File | Kaam |
|---|---|
| `narrative.py` | `NarrativeSpec`, `load_jsonl`, `topic_of`, `surprise`, `credibility`, `event_key`, `normalise_headline`, `repeated_headlines`, `narrative_state` |
| `../../_tools/run_narrative.py` | Layer 01 events se narrative state (`narrative/<date>.json`) |

## Evidence — 2026-12-19

```
as of 2026-12-19 | 2 events from 2026-12-10
  inflation  1 event(s) [USD] cred 0.85 | USD cpi_yoy +0.10 (positive_surprise)
  policy     1 event(s) [EUR] cred 1.0   | EUR policy_rate +0.00 (in_line)
duplicates 0 | headlines 5 repeated clusters 0 | needs human ['3918a7d602988347403b06fc']
narrative shift: shift ke liye kam az kam 5 windows chahiye; capture mein 2 din hain
```

Teesri line is component ka sab se ahem output hai. **Headlines 5 hain aur repeated clusters
0** — yani chaar sources ne ek hi CPI event report kiya, magar unke headline **text** alag
alag thay ("US CPI rises 3.2%…" vs aggregator ka 3.4%), is liye text-dedupe ne unhein alag
gina. Isi liye novelty sirf **event key** (currency + type + period) par bhi rakhi jati hai:
chaar headline ho sakti hain, event **ek** hai. Agar hum sirf headlines par bharosa karte to
ek hi khabar ko chaar "themes" samajh lete.

Doosri line: CPI event ka credibility **0.85** hai (official BLS 1.0, magar ek conflict ne
−0.15 liya) aur woh `needs_human` list mein hai. Policy event 1.0 par hai aur in-line
(policy_rate 4.00 = consensus 4.00).

Aur `narrative_shift` **withheld** hai: capture mein 2 din hain, `min_windows = 5`. Narrative
drift ek din se nahi naapa jata — us par "theme badal rahi hai" kehna guess hota.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Headline sentiment / tone score | Koi NLP model approved nahi; yeh topic + novelty hai |
| Narrative drift over time | Capture 1 din ka hai; `min_windows` se guard |
| News feed connector | Layered pipeline sirf Layer 01 ke consolidated events par khara hai |
| Headline text ki semantics | Normalization numbers/punctuation hata deti hai, meaning nahi samajhti |

## Status

`implemented` — 23 tests, jin mein 6 asli captures par (`TestRealCapture`). Ek test pin karta
hai ke teesri source same story ho to **ek** cluster bane, aur `min_windows` se kam capture
par shift **withheld** rahe.
