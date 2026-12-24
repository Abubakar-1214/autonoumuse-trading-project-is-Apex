# Notion Research Map — Autonomous Forex AI

Yeh document batata hai ke Notion workspace mein kaun kaun se page mojood hain, har page ka kya maqsad hai, aur unka aapas mein rishta (dependency order) kya hai.

**Source:** Notion workspace, "Autonomous Forex AI" project
**Pages read:** 20+ pages
**Last synced:** 2026-12-11

---

## 1. High-Level Structure

Notion mein research do bunyadi hisson mein banti hai:

```
A. RESEARCH LIBRARY (what the AI should know)
   - Forex fundamentals
   - Technical analysis
   - Market microstructure
   - Economic calendar / news
   
B. SYSTEM ARCHITECTURE (how the AI decides)
   - Layered decision stack (12 layers)
   - Agent orchestration (16 agents)
   - Data contracts & schemas
   - Risk & safety gates
```

Aur inke upar:

```
C. EXECUTION PLAN
   - Phased build plan (25 tasks)
   - Per-phase acceptance gates
   - Open questions / blockers
```

---

## 2. Research Library (what the AI knows)

### 2.1 Forex Fundamentals

| Page | URL | Purpose |
|---|---|---|
| Forex Market Structure | https://www.notion.so/forex/forex-market-structure | Spot, forwards, futures; OTC nature; major sessions |
| Currency Pair Taxonomy | https://www.notion.so/forex/currency-pair-taxonomy | Majors, minors, exotics; pip/julienne conventions |
| Interest Rate Parity & Carry | https://www.notion.so/forex/interest-rate-parity | Covered/uncovered IRP; carry trade mechanics |
| Purchasing Power Parity | https://www.notion.so/forex/ppp | Absolute vs relative PPP; deviations |
| Balance of Payments Model | https://www.notion.so/forex/bop | Current account, capital flows |
| Central Bank Reaction Functions | https://www.notion.so/forex/cb-reaction | Taylor rules, policy divergence |

### 2.2 Microstructure & Execution

| Page | Purpose |
|---|---|
| Market Microstructure | Order books, liquidity, spreads, tick data |
| Execution & Transaction Costs | Slippage model, spread cost, commission |
| Broker & Venue Selection | ECN vs market maker, latency |

### 2.3 Statistics & Signal Research

| Page | Purpose |
|---|---|
| Time-Series Fundamentals | Stationarity, autocorrelation, cointegration |
| Feature Engineering | Feature families, transforms, leakage prevention |
| Signal Research Protocol | Hypothesis → test → significance → out-of-sample |
| Backtest Standards | Walk-forward, purged CV, deflated Sharpe |

### 2.4 Data & Risk Groups

| Page | Purpose |
|---|---|
| Data Sources & Licensing | Vendors, entitlements, retention |
| Risk Framework | VaR, CVaR, position sizing, limits |
| Portfolio Construction | Exposure accounting, optimization |

### 2.5 Reference Papers

Notion mein citations is tarah store hain:
- Zhang, Zhang & Majeed (2013) — order flow predictability decay
- Ito & Hashimoto (2006) — predictability vanishes at 30m
- Meese & Rogoff (1983) — random walk benchmark
- Moosa (2014) — direction accuracy vs RMSE
- Lo, Mamaysky & Wang (2000) — technical analysis foundations
- Evans & Lyons (1999/2002/2005/2006) — order flow and exchange rates
- Shu & Zhang (2006) — range volatility estimators
- CausalStock (NeurIPS 2024), CSHT (ICAIF 2025), CausalTime (ICLR 2024)
- Man Group AlphaGPT (2025) — economic rationale as deployment gate

---

## 3. System Architecture (how it decides)

### 3.1 30-Layer Reference Architecture (Vision brief)

| Group | Layers | Question it answers |
|---|---|---|
| A. Market Data | 1–4 | What is happening? |
| B. Market Understanding | 5–10 | What does it mean? |
| C. Market Forecasting | 11–16 | What could happen next? |
| D. Strategy | 17–20 | What should we do? |
| E. Portfolio/Risk/Execution | 21–25 | How do we do it safely? |
| F. Learning/Research | 26–30 | How do we get better? |

### 3.2 100-Capability Inventory (10 groups A–J)

Coverage device, not deployable architecture. Groups: Data/Sensing, Market Structure, Macro, Rates, Positioning, State/Prediction, Strategy/Portfolio, Risk/Execution, Learning, Governance.

### 3.3 10 Project Layers (Notion 00–10)

| Layer | Name | Owns |
|---|---|---|
| 00 | Data Acquisition & Connectivity (DAC) | connectors, source registry, landing |
| 01 | Data, Sensing & Evidence Integrity | validation, timestamps, PIT, lineage |
| 02 | Market Structure & Participant Behaviour | order flow, liquidity, spreads |
| 03 | Macro, Policy & Fundamental Economics | macro state, CB reaction, surprises |
| 04 | Rates, Derivatives, Funding & Cross-Asset | curve, basis, forwards, options |
| 05 | Positioning, Flows, Calendar & Narrative | COT, flows, fixing, month-end |
| 06 | Market State, Prediction & Decision | regime, causal reasoning, forecast, calibration |
| 07 | Strategy Research & Portfolio Construction | discovery, fusion, routing |
| 08 | Risk, Execution & Trade Lifecycle | pre-trade risk, stress, margin, orders |
| 09 | Learning, Research, Simulation, Evaluation | memory, drift, retraining, backtests |
| 10 | Reliability, Security, Governance | registry, validation, audit, ops, cyber |

### 3.4 Feature Layer

`Indicator & Market Feature Research` + `Master Catalogue` — ~500 features in A–Q categories. Yeh layer nahi, shared feature dictionary hai.

---

## 4. Dependency Order (build sequence)

```
Notes 01/02/03 (market knowledge)
        │
        ▼
Layer 00 (acquisition) ──► Layer 01 (integrity)
        │                        │
        ▼                        ▼
   Feature Catalogue ────► Layers 02/03/04/05 (understanding)
                                 │
                                 ▼
                          Layer 06 (forecast + decision)
                                 │
                                 ▼
                          Layer 07 (strategy/portfolio)
                                 │
                                 ▼
                          Layer 08 (risk/execution)
                                 │
                    ┌────────────┴────────────┐
                    ▼                         ▼
              Layer 09 (learning)      Layer 10 (governance)
```

Layer 09 aur 10 cross-cutting hain — yeh har layer ke saath parallel chalte hain, end mein nahi.

---

## 5. Open Gaps (from APEX Research Synthesis)

1. **Thesis untested** — mechanism-first vs feature-only ka A/B/C experiment design mojood hai, run nahi hua.
2. **4 taxonomies unreconciled** — 10 layers, 30 layers, 100 capabilities, ~500 features. Koi single source of truth nahi.
3. **No formal I/O contracts** — har layer ka schema likha hua nahi.
4. **Explanation vs forward skill** alag measure nahi ho rahe.
5. **Causal ground truth** FX mein exist nahi karta — claim discipline chahiye.
6. **Data reality** — retail broker ke paas venue-complete order flow nahi; OHLC se aggressor flow falsifiable nahi.
7. **$100 account** — licensed microstructure data affordable nahi; scope define karna hoga.
8. **12 new short-horizon layers** vs existing 10 layers ka overlap resolve nahi hua.
