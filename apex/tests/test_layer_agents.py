"""Tests for the per-layer Agno layer agents (agents/layer_agent.py + layer_specs.py).

Sab se ahem baatein:

    * har layer 00–10 ka apna spec hai; 06 aur 09 pilot hain (verdict rule + tools)
    * dry-run default hai — koi model / key na ho to network call nahi
    * layer agent ka record `apex.layer.agent_report/v1` envelope se validate hota hai
    * agent deterministic verdict ko override nahi kar sakta (guardrail pin)
    * koi fabricated number / field / source report mein nahi aa sakta
    * unavailable stays unavailable; layer 09 promotion (auto) blocked
    * CLI `--layer 06 --date 2026-12-20` / `--layer 09 --date 2026-12-29` chalta hai
"""

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

APEX = Path(__file__).resolve().parent.parent
for _rel in ("_shared", "agents"):
    sys.path.insert(0, str(APEX / _rel))

import layer_specs  # noqa: E402
import run_layer_agent  # noqa: E402
from layer_agent import (  # noqa: E402
    LayerAgent,
    LayerAgentOutput,
    LayerToolbox,
    _resolve_field,
    _value_matches,
    apply_guardrails,
    build_dry_output,
)
from records import LAYER_AGENT_REPORT, validate  # noqa: E402

AS_OF_06 = "2026-12-20"
AS_OF_09 = "2026-12-29"


# ---------------------------------------------------------------------------
# fakes
# ---------------------------------------------------------------------------


def _result_for(tool, record_path, record):
    return {
        "component": tool.component,
        "tool": tool.name,
        "runner": tool.runner,
        "status": "ok",
        "exit_code": 0,
        "records": [
            {
                "path": record_path,
                "schema": record.get("schema"),
                "summary": tool.summarize(record),
                "valid": True,
            }
        ],
        "missing": [],
        "errors": [],
        "raw": {record_path: record},
    }


def fake_toolbox(spec, as_of, per_tool):
    """A LayerToolbox with deterministic component outputs pre-filled (no subprocess)."""
    toolbox = LayerToolbox(spec, APEX, as_of, pairs=("EURUSD",))
    for tool in spec.tools:
        entry = per_tool.get(tool.name)
        if entry is None:
            stub_path = f"stub/{tool.name}.json"
            stub = {"schema": "apex.stub/v1", "available": False}
            toolbox.results[tool.name] = _result_for(tool, stub_path, stub)
            toolbox.results[tool.name]["status"] = "partial"
        else:
            path, record = entry
            toolbox.results[tool.name] = _result_for(tool, path, record)
    return toolbox


def calibration_record(pair="EURUSD", skill=-0.1527):
    return {
        "schema": "apex.forecast.state/v1",
        "pair": pair,
        "as_of": AS_OF_06,
        "available": True,
        "regime": "trend_stressed",
        "horizons": {
            "1w": {
                "forecast": {"p_up": 0.459, "quantiles_pct": {"50": -0.09}},
                "calibration": {
                    "available": True,
                    "effective_n": 244.0,
                    "brier": {"skill_vs_random_walk": -0.0144},
                },
            },
            "3m": {
                "forecast": {"p_up": 0.538, "quantiles_pct": {"50": 0.6}},
                "calibration": {
                    "available": True,
                    "effective_n": 16.9,
                    "brier": {"skill_vs_random_walk": skill},
                },
            },
        },
    }


def abstention_record(pair="EURUSD", decision="no_trade", available=True):
    return {
        "schema": "apex.abstention.state/v1",
        "pair": pair,
        "as_of": AS_OF_06,
        "available": available,
        "decision": decision,
        "decision_reasons": [
            {"scope": "model", "rule": "min_skill_vs_random_walk", "value": -0.1527, "threshold": -0.1}
        ]
        if decision == "no_trade"
        else [],
        "uncertainty": {
            "data": {"score": 0.4},
            "model": {"score": 1.0},
            "disagreement": {"score": 0.527},
            "missing": {"score": 0.24},
        },
        "horizons": {
            "1w": {"decision": "trade_allowed", "model_uncertainty": {"score": 0.37}, "reasons": []},
            "3m": {
                "decision": decision,
                "model_uncertainty": {"score": 1.0},
                "reasons": [{"rule": "min_skill_vs_random_walk"}],
            },
        },
    }


def regime_record(pair="EURUSD"):
    return {
        "schema": "apex.regime.state/v1",
        "pair": pair,
        "available": True,
        "regime": "trend_stressed",
        "trend": "trend",
        "vol_regime": "stressed",
    }


def layer06_toolbox(decision="no_trade", available=True):
    spec = layer_specs.spec_for("06")
    per_tool = {
        "06.09_calibration": (
            "06_forecasting/09_calibration/forecast/EURUSD/2026-12-20.json",
            calibration_record(skill=-0.1527 if decision == "no_trade" else 0.05),
        ),
        "06.10_abstention": (
            "06_forecasting/10_abstention/uncertainty/EURUSD/2026-12-20.json",
            abstention_record(decision=decision, available=available),
        ),
        "06.02_market_regime": (
            "06_forecasting/02_market_regime/regime/EURUSD/2026-12-20.json",
            regime_record(),
        ),
    }
    return fake_toolbox(spec, AS_OF_06, per_tool)


def layer09_toolbox(drift_status="drift"):
    spec = layer_specs.spec_for("09")
    per_tool = {
        "09.04_drift_detection": (
            "09_learning_eval/04_drift_detection/drift/2026-12-29.json",
            {"schema": "apex.drift.report/v1", "as_of": AS_OF_09, "available": True, "status": drift_status, "reason": "drift on XAUUSD"},
        ),
        "09.06_retraining_queue": (
            "09_learning_eval/06_retraining_queue/queue/2026-12-29.json",
            {
                "schema": "apex.retrain.queue/v1",
                "as_of": AS_OF_09,
                "status": "queued",
                "reason": "1 trigger(s), 1 candidate(s)",
                "counts": {"triggers": 1, "candidates": 1, "by_status": {"blocked": 1}},
                "candidates": [],
            },
        ),
        "09.07_track_record": (
            "09_learning_eval/07_track_record/track_record/2026-12-29.json",
            {"schema": "apex.trackrecord.day/v1", "as_of": AS_OF_09, "available": False, "status": "no_track_record", "reason": "0 fills, 0 trades"},
        ),
    }
    return fake_toolbox(spec, AS_OF_09, per_tool)


class FakeAgent:
    def __init__(self, content=None, error=None):
        self.content = content
        self.error = error
        self.calls = 0

    def run(self, prompt):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return SimpleNamespace(content=self.content)


def agent_output(**overrides):
    data = {
        "layer": "06",
        "as_of": AS_OF_06,
        "status": "partial",
        "headline": "deterministic abstention: no_trade",
        "verdict": "abstain_no_trade",
        "findings": [],
        "blockers": [],
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------------------
# specs
# ---------------------------------------------------------------------------


class TestLayerSpecs(unittest.TestCase):
    def test_all_eleven_layers_registered(self):
        specs = layer_specs.all_specs()
        self.assertEqual([spec.layer for spec in specs], [f"{i:02d}" for i in range(11)])

    def test_context_files_exist(self):
        for spec in layer_specs.all_specs():
            self.assertTrue((APEX / spec.context).exists(), spec.context)

    def test_every_spec_has_instructions(self):
        for spec in layer_specs.all_specs():
            self.assertGreaterEqual(len(spec.instructions), 3, spec.layer)
            self.assertTrue(all(item.strip() for item in spec.instructions))

    def test_pilot_layers_have_verdict_rule_and_tools(self):
        for layer in ("06", "09"):
            spec = layer_specs.spec_for(layer)
            self.assertTrue(spec.pilot)
            self.assertIsNotNone(spec.verdict_rule)
            self.assertEqual(len(spec.tools), 10)
            for tool in spec.tools:
                self.assertTrue((APEX / tool.runner).exists(), tool.runner)
                self.assertTrue(tool.writes)
                self.assertTrue(callable(tool.summarize))

    def test_non_pilot_layers_are_spec_only(self):
        for layer in ("00", "01", "02", "03", "04", "05", "07", "08", "10"):
            spec = layer_specs.spec_for(layer)
            self.assertFalse(spec.pilot)
            self.assertIsNone(spec.verdict_rule)

    def test_report_path_is_in_layer_write_path(self):
        spec = layer_specs.spec_for("06")
        path = spec.report_path(APEX, AS_OF_06)
        self.assertEqual(path, APEX / "06_forecasting" / "agent" / "report" / f"{AS_OF_06}.json")


# ---------------------------------------------------------------------------
# dry-run builder + guardrails
# ---------------------------------------------------------------------------


class TestDryRunBuilder(unittest.TestCase):
    def test_layer06_builder_abstains_when_policy_breaches(self):
        toolbox = layer06_toolbox(decision="no_trade")
        output = build_dry_output(layer_specs.spec_for("06"), toolbox)
        self.assertEqual(output.verdict, "abstain_no_trade")
        self.assertEqual(output.layer, "06")
        self.assertTrue(any("min_skill_vs_random_walk" in blocker for blocker in output.blockers))
        self.assertTrue(any("skill vs random walk" in finding.claim for finding in output.findings))

    def test_layer06_builder_allows_when_policy_allows(self):
        toolbox = layer06_toolbox(decision="trade_allowed")
        output = build_dry_output(layer_specs.spec_for("06"), toolbox)
        self.assertEqual(output.verdict, "trade_allowed")

    def test_layer06_builder_unavailable_when_abstention_unavailable(self):
        toolbox = layer06_toolbox(available=False)
        output = build_dry_output(layer_specs.spec_for("06"), toolbox)
        self.assertEqual(output.verdict, "unavailable")
        self.assertEqual(output.status, "unavailable")

    def test_layer09_builder_review_required_on_drift(self):
        toolbox = layer09_toolbox(drift_status="drift")
        output = build_dry_output(layer_specs.spec_for("09"), toolbox)
        self.assertEqual(output.verdict, "review_required")
        self.assertTrue(any("track_record" in blocker for blocker in output.blockers))

    def test_dry_run_output_passes_guardrails(self):
        for layer, toolbox in (
            ("06", layer06_toolbox()),
            ("09", layer09_toolbox()),
        ):
            spec = layer_specs.spec_for(layer)
            built = spec.verdict_rule({k: {"status": v["status"]} for k, v in toolbox.results.items()}, toolbox.builder_records())
            output = build_dry_output(spec, toolbox)
            pinned, checks, violations = apply_guardrails(output, spec, toolbox, built)
            self.assertEqual(violations, [], layer)
            self.assertTrue(all(check["passed"] for check in checks), layer)
            self.assertEqual(pinned.verdict, output.verdict)


class TestGuardrails(unittest.TestCase):
    def test_agent_cannot_override_deterministic_verdict(self):
        spec = layer_specs.spec_for("06")
        toolbox = layer06_toolbox()
        agent = FakeAgent(agent_output(verdict="trade_allowed"))
        record = LayerAgent(spec, AS_OF_06, pairs=("EURUSD",), agent=agent, toolbox=toolbox).run(write=False)
        self.assertEqual(record["verdict"], "abstain_no_trade")
        self.assertFalse(record["guardrails"]["all_passed"])
        self.assertTrue(any("verdict_override_blocked" in v for v in record["guardrails"]["violations"]))
        self.assertEqual(record["runtime"]["mode"], "agno")
        self.assertEqual(record["runtime"]["model_id"], "injected")

    def test_fabricated_number_is_blocked(self):
        spec = layer_specs.spec_for("06")
        toolbox = layer06_toolbox()
        output = LayerAgentOutput(
            **agent_output(
                findings=[
                    {
                        "claim": "1w calibration skill is +0.9999",
                        "evidence_tier": "directly_observed",
                        "source": "06_forecasting/09_calibration/forecast/EURUSD/2026-12-20.json",
                        "field": "horizons.1w.calibration.brier.skill_vs_random_walk",
                        "value": 0.9999,
                    }
                ]
            )
        )
        deterministic = spec.verdict_rule(
            {k: {"status": v["status"]} for k, v in toolbox.results.items()}, toolbox.builder_records()
        )
        _, checks, violations = apply_guardrails(output, spec, toolbox, deterministic)
        self.assertTrue(any("fabrication_blocked" in v for v in violations))
        by_name = {check["name"]: check for check in checks}
        self.assertFalse(by_name["no_fabricated_values"]["passed"])

    def test_unknown_source_is_blocked(self):
        spec = layer_specs.spec_for("06")
        toolbox = layer06_toolbox()
        output = LayerAgentOutput(
            **agent_output(
                findings=[
                    {
                        "claim": "regime is trend_stressed",
                        "evidence_tier": "directly_observed",
                        "source": "06_forecasting/02_market_regime/regime/EURUSD/missing.json",
                        "field": "regime",
                        "value": "trend_stressed",
                    }
                ]
            )
        )
        deterministic = spec.verdict_rule(
            {k: {"status": v["status"]} for k, v in toolbox.results.items()}, toolbox.builder_records()
        )
        _, checks, violations = apply_guardrails(output, spec, toolbox, deterministic)
        self.assertTrue(any("unknown source" in v for v in violations))
        self.assertTrue(any("unavailable_blocked" in v for v in violations))

    def test_narrative_only_claims_are_not_scored(self):
        spec = layer_specs.spec_for("06")
        toolbox = layer06_toolbox()
        output = LayerAgentOutput(
            **agent_output(
                findings=[
                    {
                        "claim": "gold looks strong into year end (+12.5)",
                        "evidence_tier": "narrative_only",
                        "source": "prose",
                    }
                ]
            )
        )
        deterministic = spec.verdict_rule(
            {k: {"status": v["status"]} for k, v in toolbox.results.items()}, toolbox.builder_records()
        )
        _, checks, violations = apply_guardrails(output, spec, toolbox, deterministic)
        self.assertEqual(violations, [])

    def test_layer09_auto_promotion_is_blocked(self):
        spec = layer_specs.spec_for("09")
        toolbox = layer09_toolbox()
        output = LayerAgentOutput(
            layer="09",
            as_of=AS_OF_09,
            status="complete",
            headline="promoted new model",
            verdict="promoted",
        )
        deterministic = spec.verdict_rule(
            {k: {"status": v["status"]} for k, v in toolbox.results.items()}, toolbox.builder_records()
        )
        pinned, _, violations = apply_guardrails(output, spec, toolbox, deterministic)
        self.assertEqual(pinned.verdict, "review_required")
        self.assertTrue(any("verdict_override_blocked" in v for v in violations))
        self.assertTrue(any("auto_promotion_blocked" in v for v in violations))

    def test_layer06_horizon_merge_is_blocked(self):
        spec = layer_specs.spec_for("06")
        toolbox = layer06_toolbox()
        output = LayerAgentOutput(
            **agent_output(
                findings=[
                    {
                        "claim": "horizons merged show p_up 0.45",
                        "evidence_tier": "directly_observed",
                        "source": "06_forecasting/09_calibration/forecast/EURUSD/2026-12-20.json",
                        "field": "horizons",
                    }
                ]
            )
        )
        deterministic = spec.verdict_rule(
            {k: {"status": v["status"]} for k, v in toolbox.results.items()}, toolbox.builder_records()
        )
        _, checks, violations = apply_guardrails(output, spec, toolbox, deterministic)
        self.assertTrue(any("horizon_merge_blocked" in v for v in violations))

    def test_agent_failure_falls_back_to_dry_run(self):
        spec = layer_specs.spec_for("06")
        toolbox = layer06_toolbox()
        agent = FakeAgent(error=RuntimeError("provider down"))
        record = LayerAgent(spec, AS_OF_06, pairs=("EURUSD",), agent=agent, toolbox=toolbox).run(write=False)
        self.assertEqual(record["runtime"]["mode"], "dry_run")
        self.assertIn("provider down", record["runtime"]["fallback_reason"])
        self.assertTrue(record["guardrails"]["all_passed"])
        self.assertEqual(record["verdict"], "abstain_no_trade")

    def test_field_resolution_and_value_match(self):
        found, value = _resolve_field({"a": {"b": [10, 20]}}, "a.b.1")
        self.assertTrue(found)
        self.assertEqual(value, 20)
        self.assertFalse(_resolve_field({"a": 1}, "a.b")[0])
        self.assertTrue(_value_matches(0.5, 0.5000000001))
        self.assertFalse(_value_matches(True, 1))


# ---------------------------------------------------------------------------
# shipped pilot records + CLI
# ---------------------------------------------------------------------------


class TestPilotRecords(unittest.TestCase):
    def check_report(self, layer, as_of):
        spec = layer_specs.spec_for(layer)
        path = spec.report_path(APEX, as_of)
        self.assertTrue(path.exists(), path)
        record = json.loads(path.read_text(encoding="utf-8"))
        validate(record)
        self.assertEqual(record["schema"], LAYER_AGENT_REPORT)
        self.assertEqual(record["layer"], layer)
        self.assertEqual(record["as_of"], as_of)
        self.assertTrue(record["guardrails"]["all_passed"], record["guardrails"]["violations"])
        self.assertEqual(record["runtime"]["mode"], "dry_run")
        self.assertEqual(len(record["components"]), 10)
        self.assertTrue(all(item["status"] == "ok" for item in record["components"]))
        self.assertGreater(len(record["findings"]), 0)
        for finding in record["findings"]:
            record_file = APEX / finding["source"]
            self.assertTrue(record_file.exists(), finding["source"])
            data = json.loads(record_file.read_text(encoding="utf-8"))
            if finding["field"]:
                found, actual = _resolve_field(data, finding["field"])
                self.assertTrue(found, finding["field"])
                if finding["value"] is not None:
                    self.assertTrue(_value_matches(finding["value"], actual), (finding, actual))
        return record

    def test_layer06_report_on_real_records(self):
        record = self.check_report("06", "2026-12-24")
        self.assertEqual(record["verdict"], "abstain_no_trade")
        self.assertEqual(record["status"], "complete")

    def test_layer09_report_on_real_records(self):
        record = self.check_report("09", "2026-12-30")
        self.assertIn(record["verdict"], {"review_required", "eval_attention", "steady"})
        self.assertEqual(record["status"], "complete")


class TestCli(unittest.TestCase):
    def test_list_shows_pilots(self):
        self.assertEqual(run_layer_agent.main(["--list"]), 0)

    def test_spec_only_layer_is_refused(self):
        self.assertEqual(run_layer_agent.main(["--layer", "00", "--date", AS_OF_06]), 2)

    def test_unknown_layer_is_refused(self):
        self.assertEqual(run_layer_agent.main(["--layer", "99", "--date", AS_OF_06]), 2)

    def test_cli_runs_layer09_dry_run(self):
        self.assertEqual(run_layer_agent.main(["--layer", "09", "--date", "2026-12-30", "--no-write"]), 0)


if __name__ == "__main__":
    unittest.main()
