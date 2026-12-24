---
title: 03.07 — Fiscal and Sovereign-Risk Intelligence
component: fiscal_sovereign
layer: 03
status: implemented
updated: 2026-12-18
---

# 03.07 — Fiscal and Sovereign-Risk Intelligence

## Kaam

Qarz, deficit, issuance, credibility aur political constraints ka currency par mumkin asar — headline debt ratio se seedha forecast nahi.

## Reads

| Input | Path |
|---|---|
| Fiscal data (ECB SDMX) | `../../00_acquisition/04_raw_landing/objects/ecb/` |
| Sovereign spreads | `../../00_acquisition/` |

## Does

- Sustainability: debt level ke saath growth, rate aur currency denomination
- Issuance calendar aur rollover needs
- Ratings aur political constraints ko alag signals rakhna

## Writes

| Output | Path |
|---|---|
| Sovereign profile | `sovereign/<country>/<date>.json` |

## Check

- Risk-state calibration
- Scenario usefulness

## Failure modes

| Kya | Rok |
|---|---|
| Ek indicator se poora conclusion | Multi-indicator assessment, confidence lazmi |
| Revised data ko real-time samajhna | Point-in-time vintage; `provider_event_time` aur `received_at` alag |

## Code

| File | Kaam |
|---|---|
| `fiscal.py` | `FiscalSpec`, `parse_fred`, `trend`, `trend_of_magnitude`, `profile`, `summary` |
| `../../_tools/run_fiscal.py` | FRED fiscal captures se profile (`sovereign/<country>/<date>.json`) |

```
python _tools/run_fiscal.py --country US --date 2026-12-19
```

## Status

`implemented` — **asli FRED captures par** (US, 2015 se, as of 2026-12-19):

```
debt      121.53% of GDP @ 2026-Q3   (80 din purana, trend flat)
deficit    -5.75% of GDP @ 2025      (353 din purana, trend narrowing)
interest  1,328.83 bn USD @ 2026-Q3  (80 din purana, trend rising, YoY +7.31%)

flags:   [high_debt, large_deficit]
verdict: pressured
not_a_currency_forecast: true
```

### Chaar pressures, kyunke har aik alag mechanism hai

| Flag | Kya batata hai |
|---|---|
| `high_debt` | stock pehle hi itna bara hai ke matlab rakhta hai (>90% GDP) |
| `large_deficit` | flow jo usay barha raha hai (>3% GDP) |
| `rising_interest` | bill jo budget mein har cheez se muqabla karta hai (YoY >10%) |
| `debt_rising` | simt — jo stable tasveer badalti hai |

Do flags = `pressured`, aik = `watch`, koi nahi = `stable`. Aaj US par do hain.

### Deficit ke liye "rising"/"falling" ghalat lafz hain

Deficit barhne par `rising` likhna reader ko ulta bata deta hai (kyunke number zyada
negative hota hai). Isliye magnitude par naap kar `widening` / `narrowing` likha jata hai.
Aaj data kehta hai **narrowing** — kyunke 2021 ke COVID blowout ke muqable ab deficit
chhota hai. Yeh woh cheez hai jo headline dekh kar koi nahi kehta.

### Sab se zaroori: `not_a_currency_forecast`

121% debt ratio ek balance-sheet fact hai. Uska currency par asar is baat par depend
karta hai ke qarz kis currency mein hai, kis maturity ka hai, aur growth rate se rate
upar hai ya neeche. Isliye:

- `not_a_currency_forecast: true` har profile mein (test usay assert karta hai)
- `limits` mein chaar cheezein: gross debt (intragovernmental bhi shamil), koi maturity
  profile nahi, denomination ka sawaal, aur euro-area side ka **na hona**

`currency_denomination` limit saaf kehta hai: *"the euro-area side is absent, so the
relative question cannot be asked"*. Yani US "pressured" hai, magar "USD girna chahiye"
is output mein kahin nahi likha.
