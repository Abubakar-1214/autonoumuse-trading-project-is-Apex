"""Layer 02 — price discovery tests: machinery proved, blockers kept honest.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The synthetic tests prove the estimator recovers a lead relationship that is
planted in the data. The real-data tests prove the component refuses to report one
when the venues are not there — which, today, they are not.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "_shared"))

import apexpath

apexpath.bootstrap(ROOT)

from discovery import (  # noqa: E402
    A_LEADS,
    B_LEADS,
    CONTEMPORANEOUS,
    INSUFFICIENT_OBSERVATIONS,
    INSUFFICIENT_RESOLUTION,
    INSUFFICIENT_VENUES,
    DiscoverySpec,
    analyse,
    correlation,
    hasbrouck_share,
    lead_lag,
    returns_bps,
    run,
)


def wave(count=200, amplitude=1.0, period=7):
    return [2000.0 + amplitude * ((i * period) % 11 - 5) for i in range(count)]


def pair(**overrides):
    base = {
        "pair": "test::XAUUSD",
        "instrument": "XAUUSD",
        "a": "venue_a",
        "b": "venue_b",
        "resolution": "intraday",
        "tradable_venues": 2,
        "a_values": wave(),
        "b_values": wave(),
    }
    base.update(overrides)
    return base


class TestStatistics(unittest.TestCase):
    def test_returns_are_in_basis_points(self):
        values = returns_bps([100.0, 101.0])
        self.assertAlmostEqual(values[0], 100.0, places=2)

    def test_correlation_is_one_for_a_line(self):
        xs = [1.0, 2.0, 3.0, 4.0]
        self.assertAlmostEqual(correlation(xs, [2 * x for x in xs]), 1.0, places=6)

    def test_correlation_needs_variation(self):
        self.assertIsNone(correlation([1.0, 1.0, 1.0], [1.0, 2.0, 3.0]))

    def test_lead_lag_has_a_row_for_every_lag(self):
        table = lead_lag(wave(), wave(), lags=2)
        self.assertEqual(sorted(table), [-2, -1, 0, 1, 2])


class TestPlantedLead(unittest.TestCase):
    def test_a_leading_b_is_recovered(self):
        a = wave()
        # B follows A with a one-step delay.
        b = [a[0]] + a[:-1]
        result = analyse(pair(a_values=a, b_values=b), DiscoverySpec())
        self.assertEqual(result["verdict"], A_LEADS)
        self.assertEqual(result["best_lag"], 1)
        self.assertGreater(result["best_correlation"], 0.5)

    def test_b_leading_a_is_recovered_too(self):
        b = wave()
        a = [b[0]] + b[:-1]
        result = analyse(pair(a_values=a, b_values=b), DiscoverySpec())
        self.assertEqual(result["verdict"], B_LEADS)
        self.assertEqual(result["best_lag"], -1)

    def test_an_identical_pair_is_contemporaneous(self):
        result = analyse(pair(), DiscoverySpec())
        self.assertIn(result["verdict"], (CONTEMPORANEOUS, INSUFFICIENT_OBSERVATIONS))


class TestBlockers(unittest.TestCase):
    def test_one_venue_is_not_a_lead_lag_question(self):
        result = analyse(pair(tradable_venues=1), DiscoverySpec())
        self.assertEqual(result["verdict"], INSUFFICIENT_VENUES)
        self.assertIsNone(result["lead_lag"])

    def test_daily_data_cannot_answer_an_intraday_question(self):
        result = analyse(pair(resolution="daily"), DiscoverySpec())
        self.assertIn(INSUFFICIENT_RESOLUTION, result["blockers"])

    def test_few_observations_are_reported_not_normalised(self):
        result = analyse(pair(a_values=wave(20), b_values=wave(20)), DiscoverySpec())
        self.assertEqual(result["verdict"], INSUFFICIENT_OBSERVATIONS)

    def test_all_blockers_are_listed_not_just_the_first(self):
        result = analyse(pair(tradable_venues=1, resolution="daily", a_values=wave(20), b_values=wave(20)), DiscoverySpec())
        self.assertEqual(
            set(result["blockers"]),
            {INSUFFICIENT_VENUES, INSUFFICIENT_RESOLUTION, INSUFFICIENT_OBSERVATIONS},
        )


class TestInformationShare(unittest.TestCase):
    def test_share_sums_to_one(self):
        share = hasbrouck_share(returns_bps(wave()), returns_bps(wave()))
        self.assertAlmostEqual(share["a_share"] + share["b_share"], 1.0, places=4)

    def test_a_series_with_no_variation_has_no_share(self):
        # Nothing moved, so there is no information to divide. Saying "100% of it
        # came from A" would be a fabricated split.
        self.assertIsNone(hasbrouck_share(returns_bps(wave()), [0.0] * 199))

    def test_a_near_constant_series_is_flagged_when_clamped(self):
        whisper = [1.0 + i * 1e-9 for i in range(200)]
        share = hasbrouck_share(returns_bps(wave()), returns_bps(whisper))
        self.assertIsNotNone(share)
        self.assertTrue(share["clamped"])
        self.assertIn(share["a_share"], (0.0, 1.0))

    def test_share_declares_its_method(self):
        share = hasbrouck_share(returns_bps(wave()), returns_bps(wave()))
        self.assertEqual(share["method"], "simplified_gonzalo_granger")
        self.assertIn("bounds", share["note"])


class TestRealState(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = run([pair(tradable_venues=1, resolution="daily", a_values=wave(50), b_values=wave(50))])

    def test_todays_answer_is_no_answer(self):
        self.assertEqual(self.report["answered"], 0)
        self.assertEqual(self.report["blocked"], 1)
        self.assertIn("0 of 1", self.report["headline"])

    def test_it_says_what_it_would_need(self):
        needs = self.report["what_this_needs"]
        self.assertIn("two tradable venues for the same instrument", needs)
        self.assertTrue(any("intraday" in item for item in needs))


if __name__ == "__main__":
    unittest.main()
