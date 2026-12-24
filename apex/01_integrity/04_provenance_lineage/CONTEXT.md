---
title: 01.04 — Data Provenance and Lineage
component: provenance_lineage
layer: 01
status: implemented
updated: 2026-12-12
---

# 01.04 — Data Provenance and Lineage

## Kaam

Har record ke liye record karna: **kahan se aya, kis waqt, kis licence ke tehat, kis transformation se guzra, aur kis model ne use kiya.**

Lineage ka imtihaan seedha hai — ek result pakdo aur poora rasta peeche tak batao. Agar bata nahi sakte, lineage adhoori hai.

## Reads

| Input | Path |
|---|---|
| Event envelope | `../../_shared/contracts/event-envelope.md` |
| Source record | `../../00_acquisition/01_source_registry/sources/<source-id>.md` → `licence`, `redistribution` |
| Quality verdict | `../02_quality_validation/verdicts/<date>.jsonl` |
| Transformation versions | `transforms/<name>.yaml` |

## Does

- Lineage node banana: `(event_id, source_id, transform_id, transform_version, output_id)`
- Licence class aur `permitted_use` ko aage propagate karna — downstream ko pata ho ke is data par kya jaiz hai
- Pipeline version pin karna taake 6 mahine baad bhi result reproduce ho sake
- Model registry se link: kis model ne kaun sa data dekha

## Writes

| Output | Path |
|---|---|
| Lineage graph | `graph/<source-id>.json` |
| Transform registry | `transforms/<name>.yaml` |
| Audit metadata | `audit/<yyyy-mm-dd>.jsonl` |

## Check

- `traceable-data` percentage: kitne records ka poora rasta pata hai
- Audit completeness: har model input ka lineage maujood
- Reproduction test: purana result aaj dobara banao, same aaye
- Licence propagation: `proprietary` data kahin `redistributable` mark na ho gaya ho

## Failure modes

| Kya | Rok |
|---|---|
| Undocumented transformation | Transform registry; pipeline mein transform_id lazmi |
| Licence violation | `permitted_use` propagate; `10_entitlement_cost` enforce kare |
| Result reproduce na ho pana | Versioned pipelines + pinned dependencies |
| Lineage optional samajhna | Envelope mein `source_id` already lazmi hai — yeh uska natural extension hai |

## Code

| File | Kaam |
|---|---|
| `lineage.py` | `LineageGraph`, `build_graph`, `trace_report`, `licence_violations` |
| `../../_tools/run_lineage.py` | Graph banata hai aur kisi bhi output ko bytes tak trace karta hai |

```
python _tools/run_lineage.py --date 2026-12-12 --trace "point:fred.DGS10@2026-12-11"
```

Chain jo asal mein banti hai:

```
source:fred
  → raw:<event_id>            (sha256, bytes, provider time, received time)
  → payload:<event_id>        (connector_id + connector_version)
  → verdict:<event_id>        (verdict, ruleset + version)
  → point:fred.DGS10@<date>   (value, known_at, vintage)
```

## Status

`implemented` — asli artifacts se graph bana: **11 nodes, 13 edges**, aur ek point ka poora trace 5 hops mein source tak pahunchta hai. `root_sha256` disk par rakhi file ke hash se match karta hai.

Licence propagation bhi mechanical hai: bachcha apne parent se zyada "khula" nahi ho sakta. FRED `redistribution: prohibited` hai, isliye aage koi bhi node `redistributable` mark nahi kar sakta — checker violation pakar leta hai.
