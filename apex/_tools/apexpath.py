"""Make Layer 00 modules importable by flat name.

Component folders are prefixed with digits (00_, 01_, ...), so they cannot be
imported as packages. Each entry script calls bootstrap() once and then imports
modules by their plain name.
"""

import sys
from pathlib import Path

MODULE_DIRS = (
    "00_acquisition/02_connector_framework",
    "00_acquisition/03_api_polling",
    "00_acquisition/03_api_polling/connectors",
    "00_acquisition/04_raw_landing",
    "01_integrity/01_market_ingest",
    "01_integrity/02_quality_validation",
    "01_integrity/03_time_alignment",
    "01_integrity/05_point_in_time",
    "01_integrity/06_cross_feed_recon",
    "01_integrity/07_instrument_intel",
    "01_integrity/08_trading_calendar",
    "01_integrity/09_event_news",
    "01_integrity/10_entitlement_cost",
    "02_microstructure/05_spread_state",
    "02_microstructure/01_participant_intel",
    "03_macro/01_macro_state",
    "04_rates/01_yield_curve",
    "04_rates/03_fx_forward",
    "05_positioning/01_public_positioning",
    "05_positioning/02_institutional_flow",
    "05_positioning/03_corporate_hedging",
    "06_forecasting/01_multi_timeframe",
    "06_forecasting/02_market_regime",
    "06_forecasting/03_change_point",
    "06_forecasting/04_trend_momentum",
    "06_forecasting/05_carry_premium",
    "06_forecasting/06_currency_strength",
    "06_forecasting/07_mechanism",
    "06_forecasting/08_scenarios",
    "06_forecasting/09_calibration",
    "06_forecasting/10_abstention",
    "05_positioning/04_fixing_window",
    "05_positioning/05_month_end_rebalance",
    "05_positioning/06_seasonality",
    "05_positioning/07_narrative_topics",
    "05_positioning/09_contagion_spillover",
    "05_positioning/10_crowding",
    "04_rates/06_volatility",
    "04_rates/07_cross_asset",
    "04_rates/08_dollar_funding",
    "04_rates/09_risk_appetite",
    "03_macro/02_reaction_function",
    "03_macro/05_communication",
    "03_macro/07_fiscal_sovereign",
    "03_macro/09_terms_of_trade",
    "03_macro/08_external_balance",
    "03_macro/10_valuation",
    "02_microstructure/02_order_flow",
    "02_microstructure/03_liquidity_topology",
    "02_microstructure/04_dealer_inventory",
    "02_microstructure/06_depth_resilience",
    "02_microstructure/07_price_discovery",
    "02_microstructure/08_market_impact",
    "02_microstructure/09_adverse_selection",
    "02_microstructure/10_integrity_anomaly",
    "07_strategy/06_cost_model",
    "07_strategy/07_position_sizing",
    "07_strategy/01_hypothesis_registry",
    "07_strategy/02_research_protocol",
    "07_strategy/03_signal_fusion",
    "07_strategy/04_strategy_library",
    "07_strategy/05_regime_routing",
    "07_strategy/08_portfolio_construction",
    "07_strategy/09_risk_limits",
    "07_strategy/10_decision_gate",
    "08_risk_execution/01_pre_trade_risk",
    "08_risk_execution/02_stress_margin",
    "08_risk_execution/03_order_construction",
    "08_risk_execution/04_order_routing",
    "08_risk_execution/05_fill_tracking",
    "08_risk_execution/06_trade_lifecycle",
    "08_risk_execution/07_position_reconciliation",
    "08_risk_execution/08_kill_switch",
    "08_risk_execution/09_mode_gate",
    "08_risk_execution/10_audit",
    "09_learning_eval/01_experiment_registry",
    "09_learning_eval/02_evaluation_harness",
    "09_learning_eval/03_backtest_replay",
    "09_learning_eval/04_drift_detection",
    "09_learning_eval/05_decay_monitor",
    "09_learning_eval/06_retraining_queue",
    "09_learning_eval/07_track_record",
    "09_learning_eval/08_cost_mistake_ledger",
    "09_learning_eval/09_knowledge_base",
    "09_learning_eval/10_research_question_queue",
)


def bootstrap(root=None):
    apex_root = Path(root) if root else Path(__file__).resolve().parent.parent
    for rel in MODULE_DIRS:
        path = str(apex_root / rel)
        if path not in sys.path:
            sys.path.insert(0, path)
    return apex_root
