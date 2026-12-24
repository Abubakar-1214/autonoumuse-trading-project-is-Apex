"""Cross-feed reconciliation tests.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

Two rules these defend: a divergence is reported, never labelled an error, and a
single out-of-band print is not treated as a broken source — a run of them is.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "01_integrity" / "06_cross_feed_recon"))

import apexpath

apexpath.bootstrap(ROOT)

from reconcile import (
    DIVERGENCE,
    IN_TOLERANCE,
    Band,
    band_for,
    bps,
    provenanced_note,
    reconcile,
    source_profile,
    sustained_divergence,
)

ECB_FIXTURE = ROOT / "tests" / "fixtures" / "ecb_eurusd.csv"
MT5_FIXTURE = ROOT / "tests" / "fixtures" / "mt5_eurusd_d1.json"


def series(source_id, pairs):
    return {
        "source_id": source_id,
        "observations": [{"date": d, "value": v} for d, v in pairs],
    }


class TestBps(unittest.TestCase):
    def test_basis_points_math(self):
        self.assertAlmostEqual(bps(1.0, 1.0001), 1.0, places=6)

    def test_zero_left_price_is_refused(self):
        with self.assertRaises(ValueError):
            bps(0.0, 1.0)


class TestBands(unittest.TestCase):
    def test_known_instrument_gets_its_own_band(self):
        self.assertEqual(band_for("EURUSD").bps, 25.0)

    def test_unknown_instrument_gets_the_uncalibrated_band(self):
        band = band_for("USDTRY")
        self.assertEqual(band.name, "uncalibrated")
        self.assertEqual(band.basis, "no_calibration_for_this_instrument")

    def test_band_records_its_basis(self):
        self.assertEqual(band_for("EURUSD").basis, "fixing_versus_live_quote")


class TestReconcile(unittest.TestCase):
    def setUp(self):
        self.left = series("ecb", [("2026-12-01", 1.1000), ("2026-12-02", 1.1010)])
        self.right = series("mt5", [("2026-12-01", 1.1005), ("2026-12-02", 1.1400)])

    def test_small_difference_is_in_tolerance(self):
        report = reconcile(self.left, self.right, "EURUSD", Band("t", 25.0))
        self.assertEqual(report["rows"][0]["status"], IN_TOLERANCE)

    def test_large_difference_is_a_divergence(self):
        report = reconcile(self.left, self.right, "EURUSD", Band("t", 25.0))
        self.assertEqual(report["rows"][1]["status"], DIVERGENCE)
        self.assertEqual(report["divergences"], 1)

    def test_report_names_both_sources(self):
        report = reconcile(self.left, self.right, "EURUSD")
        self.assertEqual(report["left_source"], "ecb")
        self.assertEqual(report["right_source"], "mt5")

    def test_unmatched_dates_are_reported_not_dropped(self):
        left = series("ecb", [("2026-12-01", 1.1), ("2026-12-03", 1.2)])
        right = series("mt5", [("2026-12-01", 1.1), ("2026-12-02", 1.15)])
        report = reconcile(left, right, "EURUSD")
        self.assertEqual(report["unmatched_dates"], ["2026-12-02", "2026-12-03"])
        self.assertEqual(report["compared"], 1)

    def test_no_overlap_says_so(self):
        report = reconcile(
            series("a", [("2026-12-01", 1.1)]), series("b", [("2026-12-02", 1.1)]), "EURUSD"
        )
        self.assertEqual(report["compared"], 0)
        self.assertIn("nothing was compared", provenanced_note(report))

    def test_zero_valued_observation_is_skipped(self):
        report = reconcile(
            series("a", [("2026-12-01", 0.0)]), series("b", [("2026-12-01", 1.1)]), "EURUSD"
        )
        self.assertEqual(report["compared"], 0)


class TestSustainedDivergence(unittest.TestCase):
    def _report(self, statuses):
        rows = [
            {"date": f"2026-12-{i + 1:02d}", "status": s} for i, s in enumerate(statuses)
        ]
        return {"rows": rows}

    def test_one_bad_print_is_not_a_signal(self):
        result = sustained_divergence(self._report([IN_TOLERANCE, DIVERGENCE, IN_TOLERANCE]))
        self.assertFalse(result["signal"])

    def test_three_in_a_row_is_a_signal(self):
        result = sustained_divergence(
            self._report([DIVERGENCE, DIVERGENCE, DIVERGENCE, IN_TOLERANCE])
        )
        self.assertTrue(result["signal"])
        self.assertEqual(len(result["sustained"][0]), 3)

    def test_run_at_the_end_is_still_counted(self):
        result = sustained_divergence(self._report([IN_TOLERANCE, DIVERGENCE, DIVERGENCE, DIVERGENCE]))
        self.assertTrue(result["signal"])


class TestProfiles(unittest.TestCase):
    def test_profile_reports_agreement_not_a_ranking(self):
        left = series("ecb", [("2026-12-01", 1.1)])
        right = series("mt5", [("2026-12-01", 1.1)])
        report = reconcile(left, right, "EURUSD")
        profile = source_profile([report])
        self.assertEqual(profile["ecb"]["agreement_rate"], 1.0)
        self.assertIn("EURUSD", profile["ecb"]["instruments"])


class TestNoteWording(unittest.TestCase):
    def test_note_never_calls_a_divergence_an_error(self):
        left = series("ecb", [("2026-12-01", 1.1)])
        right = series("mt5", [("2026-12-01", 1.5)])
        note = provenanced_note(reconcile(left, right, "EURUSD", Band("t", 1.0)))
        self.assertIn("not by itself an error", note)
        self.assertNotIn("broken", note.lower())


class TestAgainstRealFixtures(unittest.TestCase):
    """Both sides are real captures: ECB reference rates and MT5 daily closes.

    The pair still measures a fixing against a close, so the divergence includes
    intraday movement. What is asserted here is the wiring and the known worst
    day, not a verdict on the broker's feed.
    """

    @classmethod
    def setUpClass(cls):
        import run_recon

        cls.left = run_recon.load_side(f"ecb:{ECB_FIXTURE.relative_to(ROOT)}")
        cls.right = run_recon.load_side(f"mt5:{MT5_FIXTURE.relative_to(ROOT)}")
        cls.report = reconcile(cls.left, cls.right, "EURUSD")
        cls.by_date = {row["date"]: row for row in cls.report["rows"]}

    def test_a_full_overlap_is_compared(self):
        self.assertGreaterEqual(self.report["compared"], 40)

    def test_known_worst_day_is_reproduced(self):
        row = self.by_date["2026-12-10"]
        self.assertAlmostEqual(row["left"], 1.0855, places=4)
        self.assertAlmostEqual(row["right"], 1.07613, places=5)
        self.assertEqual(row["status"], DIVERGENCE)

    def test_mt5_side_is_reduced_to_one_close_per_day(self):
        dates = [o["date"] for o in self.right["observations"]]
        self.assertEqual(len(dates), len(set(dates)))

    def test_report_is_json_serialisable(self):
        import json

        self.assertIn("band", json.loads(json.dumps(self.report)))


if __name__ == "__main__":
    unittest.main()
