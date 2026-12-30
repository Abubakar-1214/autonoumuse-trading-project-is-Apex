# APEX 08.03 Order Construction — rules task

APEX is an autonomous FX / metals trading AI. Component `08_risk_execution/03_order_construction`
turns a 07.10 trade intent into a concrete broker-ready order plan (pure Python, zero LLM,
fail-closed).

The candidate is a single module `order_rules.py` exposing:

```python
def build(case: dict) -> dict:
    ...
```

`case`:
- `intent`: 07.10 intent block — `instrument`, `horizon`, `direction` (`long`/`short`),
  `strategy_id`, `size` (`notional`, `lots`), `invalidation` (`stop_bps`), `expiry` (`days`),
  `entry` (`type`)
- `broker`: exness broker config — `symbols[INSTRUMENT]` with `broker_symbol`, `digits`,
  `contract_size`, `volume_min`, `volume_step`, `volume_max`
- `quote`: `{"bid": float, "ask": float}` or `None`
- `as_of`: `"YYYY-MM-DD"`

Return dict keys: `status`, `broker_symbol`, `lots`, `entry`, `stop`, `notional`,
`expiry_date`, `order_id`, `order_type`, `reason_codes`.

Metadata: write `variant.json` with `variant_id`, `variant_name`, `summary`,
`design_dimensions` (mechanism_family, intervention_surface, intent, semantic_family,
parent_lineage, novelty_axis), and `changed_modules: ["order_rules.py"]`.

Scoring is a fixed rubric of 17 checks across 6 cases (`rules_passed`, maximize). The
highest score is 17.
