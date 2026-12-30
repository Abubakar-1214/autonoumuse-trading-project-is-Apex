"""Task-local regression fixture for the APEX daily-edge evaluator."""
import sys
import unittest
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TASK_ROOT))

from assets.harness import edge_engine as engine  # noqa: E402


def _reference_positions(bars, instrument, horizon):
    state = (sum(ord(ch) for ch in instrument) * 131 + horizon * 17) % 2147483647 or 1
    out = []
    for _ in bars:
        state = (state * 1103515245 + 12345) % 2147483648
        r = state % 3
        out.append(1 if r == 0 else (-1 if r == 1 else 0))
    return out


def _leaky_positions(bars, instrument, horizon):
    last = bars[-1]["close"]
    return [1 if last > b["close"] else -1 for b in bars]


class EvaluatorRegression(unittest.TestCase):
    def test_random_walk_complete_summary(self):
        summary = engine.evaluate_candidate(_reference_positions, {"variant_id": "rw"}, mode="complete")
        self.assertEqual(summary["evidence_stage"], "complete")
        self.assertTrue(summary["scored_complete"])
        self.assertTrue(summary["protocol_integrity_passed"])
        self.assertAlmostEqual(summary["effort_ratio"], 1.0)
        self.assertGreater(summary["metrics"]["oos_n_trades"], 0)
        self.assertFalse(summary["metrics"]["beats_random_walk"])
        self.assertIn("oos_net_edge_bps", summary["metrics"])
        self.assertEqual(len(summary["cell_metrics"]), 6)

    def test_canary_is_not_mature(self):
        summary = engine.evaluate_candidate(_reference_positions, {"variant_id": "rw"}, mode="canary")
        self.assertEqual(summary["evidence_stage"], "canary")
        self.assertFalse(summary["scored_complete"])
        self.assertFalse(summary["parent_authorized"])
        self.assertLess(summary["effort_ratio"], 1.0)
        self.assertEqual(len(summary["cell_metrics"]), 2)

    def test_lookahead_is_detected(self):
        summary = engine.evaluate_candidate(_leaky_positions, {"variant_id": "leak"}, mode="complete")
        self.assertGreater(summary["protocol_integrity"]["lookahead_violations"], 0)
        self.assertFalse(summary["protocol_integrity_passed"])
        self.assertTrue(summary["suspect_leakage"])
        self.assertFalse(summary["metrics"]["beats_random_walk"])

    def test_random_walk_baseline_matches_cost(self):
        value = engine.baseline_random_walk_bps()
        self.assertGreater(value, -25.0)
        self.assertLess(value, -15.0)


if __name__ == "__main__":
    unittest.main()
