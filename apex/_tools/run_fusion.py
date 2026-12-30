"""Entry point: signal fusion aur redundancy filter (07.03).

Run from the apex/ workspace root:

    python _tools/run_fusion.py --date 2026-12-20

07.02 validation records (sirf `validated`), daily bars se validated rule ka current
direction, aur cross-asset / spillover / timeframe / regime context -> 
`07_strategy/03_signal_fusion/fusion/<instrument>/<date>.json`.
"""

import argparse
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import FUSION_VIEW, publish_one  # noqa: E402
from signal_fusion import FusionSpec, fusion_state  # noqa: E402

INSTRUMENTS = ("EURUSD", "XAUUSD")


def describe(state):
    counts = state["validation_counts"]
    print(
        f"  {state['instrument']}: available={state['available']} status={state['status']} | "
        f"validation {counts['records']} = {counts['validated']} validated, "
        f"{counts['rejected']} rejected, {counts['thin']} thin, {counts['unavailable']} unavailable"
    )
    for name, horizon in state["horizons"].items():
        if not horizon["available"]:
            print(f"    {name}: {horizon['status']} — {horizon['reason']}")
            continue
        print(
            f"    {name}: {horizon['status']} direction={horizon['direction']} "
            f"score={horizon['score']:+.4f} effective={horizon['effective_signals']} "
            f"active={horizon['active_n']}/{horizon['validated_n']} "
            f"opposing={horizon['opposing_share']:.3f} conflict={horizon['conflict']} "
            f"weights_sum={horizon['weights_sum']}"
        )
        for cluster in horizon["clusters"]:
            print(
                f"      cluster {cluster['cluster_id']}: weight={cluster['weight']:.4f} "
                f"vote={cluster['vote']:+.4f} evidence={cluster['evidence']:.4f} "
                f"members={cluster['members']}"
            )
    redundancy = state["redundancy"]
    print(
        f"    redundancy: threshold={redundancy['correlation_threshold']} "
        f"lookback={redundancy['lookback_bars']} pairs={len(redundancy['pairs'])} "
        f"unverified={len(redundancy['unverified_pairs'])}"
    )
    for kind, item in state["context"].items():
        if item["available"]:
            print(f"    context {kind}: {item.get('record')} (as_of {item.get('as_of')})")
        else:
            print(f"    context {kind}: unavailable — {item.get('reason')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Signal fusion + redundancy filter")
    ap.add_argument("--date", default="2026-12-20")
    args = ap.parse_args(argv)

    spec = FusionSpec()
    for instrument in INSTRUMENTS:
        state = fusion_state(APEX, instrument, args.date, spec=spec)
        out = APEX / "07_strategy" / "03_signal_fusion" / "fusion" / instrument / f"{args.date}.json"
        publish_one(state, FUSION_VIEW, out)
        describe(state)
        print(f"    written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
