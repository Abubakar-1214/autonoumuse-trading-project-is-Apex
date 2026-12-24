---
title: 03.05 — Central-Bank Communication Intelligence
component: communication
layer: 03
status: implemented
updated: 2026-12-18
---

# 03.05 — Central-Bank Communication Intelligence

## Kaam

Statements, minutes, speeches aur forecasts mein stance aur uska badalna — poore context ke saath, wording ke tukde ke baghair.

## Reads

| Input | Path |
|---|---|
| Official documents | `../../00_acquisition/` |
| Previous versions | `../../00_acquisition/04_raw_landing/objects/` |

## Does

- Version-to-version diff: kya hata, kya juda, kya dohraya gaya
- Theme tags citations ke saath — har tag ke saath uski line
- Hawkish/dovish label sirf full-context comparison ke baad

## Writes

| Output | Path |
|---|---|
| Communication state | `comms/<date>.json` |

## Check

- Analyst agreement
- False signal rate

## Failure modes

| Kya | Rok |
|---|---|
| Ek indicator se poora conclusion | Multi-indicator assessment, confidence lazmi |
| Revised data ko real-time samajhna | Point-in-time vintage; `provider_event_time` aur `received_at` alag |

## Code

| File | Kaam |
|---|---|
| `comms.py` | `CommsSpec`, `clean`, `sentences`, `decision`, `themes`, `diff`, `tone`, `cross_check`, `run` |
| `../../_tools/run_comms.py` | Do captured statements ka diff + rate cross-check (`comms/<date>.json`) |

```
python _tools/run_comms.py --date 2026-12-19
```

## Status

`implemented` — **do asli ECB statements par** (29 October 2026 aur 17 December 2026):

```
decision:  raise 25bp
           "The Governing Council today decided to raise the three key ECB interest
            rates by 25 basis points..."
diff:      +47 added, -48 removed, 9 reworded
themes:    currency, energy, fiscal, growth, inflation, labour, policy, risks (har theme ka quote)

documents.comparable: false  <- sirf 22% sentences dono captures mein
cross_check:          CONFLICT  <- statement 'raise' kehta hai, rate series +0.00 points
```

### Do conflicts jo report ne khud pakre

**1. Statement aur rate data aapas mein nahi milte.** December 17, 2026 ka statement kehta hai
rates 25bp barhaye gaye; ECB ki apni DFR series 2026-12-19 tak **2.50% flat** dikhati hai.
Dono mein se aik ghalat hai. Module kisi ko chunta nahi — `CONFLICT` likhta hai: *"one of the
two is wrong and the conflict is reported, not resolved by preferring either"*.

Yeh woh cheez hai jo system ko imandar banati hai: agar woh chup chaap kisi aik side par
bharosa kar leta, to aapke paas galat rate se bani hui position hoti aur aapko pata bhi na
chalta.

**2. Diff like-for-like nahi tha.** October ka capture Q&A transcript ke saath hai, December
ka sirf opening statement — is liye sentences ka sirf 22% milta hai. `documents.comparable:
false` aur wajah likhi hui hai: *"the pages differ in structure (one likely includes the Q&A),
so the diff describes the documents more than the policy"*. Bina is guard ke 47 "added"
sentences policy change lagte jo nahi hain.

### Diff pehle, label baad mein

"Inflation remains high" apne aap mein hawkish nahi hoti — woh pichhle statement ke
"inflation is easing" ke muqable hawkish hoti hai. Isliye:

| Output | Kya hai |
|---|---|
| `decision` | jo asal mein hua, text se quote ke saath |
| `diff` | added / removed / reworded sentences |
| `themes` | counts **plus har theme ka supporting sentence** |
| `tone` | sirf word counts, `is_a_label: false` aur caveat ke saath |

### Ek bug jo test ne pakra

`diff(text, text)` (same document) mein 1 sentence "removed" aa raha tha — kyunke same
sentence do dafa aa kar ek hi purani sentence se match ho jata tha, aur doosri purani
sentence bina match ke reh jati. Ab matching **one-to-one** hai: jo purani sentence match ho
chuki, usay dobara use nahi kiya jata.

### Jo capture nahi karta

- Q&A transcript (10,000 byte par truncate) — `documents.truncated_at_bytes` likha hua hai
- Baqi governors ke views — statement official line hai, sab ki raay nahi
- Minutes ya speeches — sirf press conference statements
