"""Entry point: structural change-point report per instrument.

Run from the apex/ workspace root:

    python _tools/run_changepoint.py --date 2026-12-20

Mean aur variance CUSUM (Brownian bridge, 5%), persistence test, affected models.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from change_point import (  # noqa: E402
    ChangePointSpec,
    calibrate,
    change_point_state,
    load_context,
)
from records import CHANGEPOINT_REPORT, publish_one  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
PAIRS = {"EURUSD": "mt5_eurusd_d1_long", "XAUUSD": "mt5_xauusd_d1"}


def bars(fixture):
    return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8")).get("bars", [])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Structural change point")
    ap.add_argument("--date", default="2026-12-20")
    ap.add_argument("--trials", type=int, default=200)
    args = ap.parse_args(argv)

    spec = ChangePointSpec(calibration_trials=args.trials)
    calibration = calibrate(spec)
    null_rates = calibration["null_false_alarm_rate"]
    delays = calibration["detection_delay"]
    print(
        f"calibration: null false alarm mean {null_rates['mean']} variance {null_rates['variance']} "
        f"any {null_rates['any']} | delay mean {delays['mean']['median_bars']} bars "
        f"({delays['mean']['detected_share']} detected) variance {delays['variance']['median_bars']} bars "
        f"({delays['variance']['detected_share']} detected)"
    )

    for instrument, fixture in PAIRS.items():
        context = load_context(APEX, instrument, args.date)
        state = change_point_state(
            instrument,
            bars(fixture),
            args.date,
            spec,
            context=context,
            calibration=calibration,
        )
        out = APEX / "06_forecasting" / "03_change_point" / "changepoint" / instrument / f"{args.date}.json"
        publish_one(state, CHANGEPOINT_REPORT, out)

        if not state["available"]:
            print(f"  {instrument}: unavailable — {state['limits'].get('reason')}")
            continue

        period = f"{state['period'][0]} -> {state['period'][1]}"
        print(f"  {instrument}: {state['break_state']} | {state['observations']} returns ({period})")
        for kind in ("mean", "variance"):
            test = state["tests"][kind]
            if not test.get("available", True):
                print(f"    {kind:8s} unavailable — {test.get('reason')}")
                continue
            flag = ">=" if test["exceeded"] else "< "
            effect = test["effect"]
            if kind == "mean":
                detail = (
                    f"drift {effect['pre_drift_ann_pct']}% -> {effect['post_drift_ann_pct']}% ann "
                    f"(shift {effect['shift_ann_pct']}%/yr, {effect['shift_sd']} sd)"
                )
            else:
                detail = (
                    f"vol {effect['pre_vol_ann_pct']}% -> {effect['post_vol_ann_pct']}% ann "
                    f"(ratio {effect['ratio']}, {effect['direction']})"
                )
            persistence = state["persistence"][kind].get("verdict", "—")
            print(
                f"    {kind:8s} stat {test['statistic']} {flag} {test['critical']} | "
                f"candidate {test['break_date']} ({test['bars_since_break']} bars ago) | {detail} | "
                f"persistence {persistence}"
            )
        for row in state["breaks"]:
            print(
                f"    break {row['kind']} @ {row['break_date']} | persistence {row['persistence']} | "
                f"recent {row['recent']} | active {row['active']}"
            )
        models = [f"{row['model']}({'/'.join(row['triggers'])})" for row in state["affected_models"]]
        print(f"    affected_models: {models}")
        detections = state["detections"]
        print(
            f"    detections: {detections['count']} total | mean {detections['by_kind']['mean']['count']} "
            f"(median delay {detections['by_kind']['mean']['median_delay_bars']}) | "
            f"variance {detections['by_kind']['variance']['count']} "
            f"(median delay {detections['by_kind']['variance']['median_delay_bars']})"
        )
        vol_ctx = state["context"]["volatility"]
        rel_ctx = state["context"]["relationship"]
        print(
            f"    context: vol {'ok' if vol_ctx['available'] else 'unavailable'} | "
            f"relationship {'ok' if rel_ctx['available'] else 'unavailable'}"
        )
        print(f"    written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
