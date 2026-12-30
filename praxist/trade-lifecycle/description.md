# APEX 08.06 Trade Lifecycle — rules task

APEX is an autonomous FX / metals trading AI. Component `08_risk_execution/06_trade_lifecycle`
is the canonical order/trade state machine (pure Python, zero LLM, fail-closed).

The candidate is a single module `trade_rules.py` exposing:

```python
def run(events: list[dict], broker: dict) -> dict:
    ...
```

`events` are applied in order. Each event: `type`, `ts`, `order_id`, plus event fields
and optional `event_id`, `fill_id`, `exit_id`, `mode`. Event types and fields:
- `order_planned`: `instrument`, `side` (long/short), `lots`, `entry` (`{"price": x}`),
  `stop` (`{"price": x}`), `expiry` (`{"date": "YYYY-MM-DD"}`)
- `pretrade_verdict`: `verdict` (`approved` / `resized` / `rejected`), `approved_lots`
- `confirmation`: `decision` (`approve` / `reject`)
- `routing`: `status` (`sent` / `simulated` / `blocked` / `rejected`)
- `broker_response`: `result` (`accepted` / `rejected` / `failed`)
- `fill`: `fill_id`, `lots`, `price`
- `exit`: `exit_id`, `lots`, `price`
- `stop_hit`: `price`
- `expire`: optional `price`
- `cancel`, `close_request`

`broker` is the exness broker config: `symbols[INSTRUMENT].contract_size`
(EURUSD 100000, XAUUSD 100).

State machine (fixed table; anything else is rejected with reason `invalid_transition`
and the state does not change):
- `draft -> approved | rejected`
- `approved -> confirmed | cancelled`
- `confirmed -> submitted | failed`
- `submitted -> accepted | rejected_by_broker | failed | expired`
- `accepted -> partially_filled | filled | cancelled | expired`
- `partially_filled -> filled | cancelled`
- `filled -> open`
- `open -> partially_closed | closing | closed | stopped_out | expired`
- `partially_closed -> closed | closing | stopped_out`
- `closing -> closed`

Event mapping:
- `order_planned` starts `draft` (needs instrument, side, lots > 0)
- `pretrade_verdict` `approved`/`resized` -> `approved` (`resized` sets order lots to
  `approved_lots`), `rejected` -> `rejected`
- `confirmation` `approve` -> `confirmed`, `reject` -> `cancelled`
- `routing` `sent`/`simulated` -> `submitted`, `blocked`/`rejected` -> `failed`
- `broker_response` `accepted` -> `accepted`, `rejected` -> `rejected_by_broker`,
  `failed` -> `failed`
- `fill` only from `accepted`/`partially_filled`: accumulate lots by `fill_id`
  (duplicate `fill_id` -> duplicate, no change); a fill whose cumulative lots exceed the
  order lots -> rejected `overfill`; cumulative < order lots -> `partially_filled`;
  cumulative == order lots -> `filled` then `open` (trade created). Entry price is the
  lot-weighted average fill price. A duplicate `event_id` -> duplicate, no change.
- `exit` / `stop_hit` / `expire` (trade): close lots; a partial exit -> `partially_closed`;
  full exit -> `closed`; `stop_hit` closes the remaining lots -> `stopped_out` but only
  when the price is through the stop (long price <= stop, short price >= stop), else
  rejected `stop_not_hit`; `expire` with a price -> `expired`.
- Gross P&L = (exit_price - entry_price) * closed_lots * contract_size * (+1 long, -1 short).

Return dict keys:
`state` (final state string or None), `applied`, `rejected`, `duplicate` (counts),
`rejection_reasons` (list of reason codes in order), `trade_id`, `entry_price`,
`lots` (order lots), `remaining_lots`, `pnl_gross` (None until priced exits),
`pnl_pct_notional`, `fees_available` (bool), `fills` (accepted fill count).

Metadata: write `variant.json` with `variant_id`, `variant_name`, `summary`,
`design_dimensions`, and `changed_modules: ["trade_rules.py"]`.

Scoring is a fixed rubric of 25 checks across 8 cases (`rules_passed`, maximize).
