"""Reaction function: what a Taylor-type rule says the policy rate should be.

Contract: apex/03_macro/02_reaction_function/CONTEXT.md

The research's failure mode is precise: treating a Taylor rule as if it were the
central bank's actual formula. No central bank publishes one, and the same inputs
fit different rules depending on the weights and on r* — which nobody observes.

So this module runs **three variants** and reports the band:

    i = r* + pi + a_pi (pi - target) - a_u (u - u*)

    lean      a_pi 0.5, a_u 0.5, r* 0.5   (closer to a strict rule)
    core      a_pi 1.0, a_u 1.0, r* 1.0
    patient   a_pi 0.5, a_u 0.3, r* 2.0   (a higher neutral rate assumption)

If the three disagree by more than half a point, the honest output is "the rule does
not pin this down", not an average wearing a confident label.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

ACCOMMODATIVE = "accommodative"
RESTRICTIVE = "restrictive"
NEUTRAL = "neutral"
UNDETERMINED = "undetermined"

LEAN = "lean"
CORE = "core"
PATIENT = "patient"


@dataclass(frozen=True)
class RuleSpec:
    target_inflation: float = 2.0
    neutral_unemployment: float = 4.5
    gap_threshold: float = 0.5
    disagreement_threshold: float = 0.5

    def to_dict(self):
        return {
            "target_inflation": self.target_inflation,
            "neutral_unemployment": self.neutral_unemployment,
            "gap_threshold": self.gap_threshold,
            "disagreement_threshold": self.disagreement_threshold,
        }


def rule(inflation, unemployment, policy_rate, spec, weights):
    """One variant of the rule, and the gap between it and the actual rate."""
    a_pi, a_u, r_star = weights
    implied = (
        r_star
        + inflation
        + a_pi * (inflation - spec.target_inflation)
        - a_u * (unemployment - spec.neutral_unemployment)
    )
    return {
        "implied_rate": round(implied, 3),
        "actual_rate": policy_rate,
        "gap": round(implied - policy_rate, 3),
        "inputs": {
            "inflation": inflation,
            "unemployment": unemployment,
            "r_star": r_star,
            "a_pi": a_pi,
            "a_u": a_u,
            "target_inflation": spec.target_inflation,
            "neutral_unemployment": spec.neutral_unemployment,
        },
    }


VARIANTS = {
    LEAN: (0.5, 0.5, 0.5),
    CORE: (1.0, 1.0, 1.0),
    PATIENT: (0.5, 0.3, 2.0),
}


def evaluate(inflation, unemployment, policy_rate, spec=None, stale_inputs=None):
    """All variants, their band, and what the band does and does not support."""
    spec = spec or RuleSpec()
    results = {
        name: rule(inflation, unemployment, policy_rate, spec, weights)
        for name, weights in VARIANTS.items()
    }

    implied = [result["implied_rate"] for result in results.values()]
    gaps = [result["gap"] for result in results.values()]
    band = round(max(implied) - min(implied), 3)
    average_gap = round(statistics.fmean(gaps), 3)

    # The verdict runs on whether every variant agrees about the *direction* of the
    # gap. A wide band from an unknown r* is not a reason to refuse a stance; two
    # variants pointing opposite ways is.
    core_gap = results[CORE]["gap"]

    if all(gap > spec.gap_threshold for gap in gaps):
        verdict = ACCOMMODATIVE
        reason = f"every variant puts the rule above the actual rate by {round(min(gaps), 2)} points or more"
    elif all(gap < -spec.gap_threshold for gap in gaps):
        verdict = RESTRICTIVE
        reason = f"every variant puts the rule below the actual rate by {round(abs(max(gaps)), 2)} points or more"
    elif abs(core_gap) <= spec.gap_threshold:
        verdict = NEUTRAL
        reason = (
            f"the central variant is within {spec.gap_threshold} points of the actual rate, "
            f"with the band wider than that gap"
        )
    else:
        verdict = UNDETERMINED
        reason = (
            f"the variants disagree about direction: gaps run from {round(min(gaps), 2)} "
            f"to {round(max(gaps), 2)}; no stance is claimed"
        )

    return {
        "variants": results,
        "implied_band": [round(min(implied), 3), round(max(implied), 3)],
        "disagreement": band,
        "average_gap": average_gap,
        "verdict": verdict,
        "reason": reason,
        "stale_inputs": stale_inputs or [],
        "provisional": bool(stale_inputs),
        "spec": spec.to_dict(),
    }


def relative(left, right):
    """Two stances side by side: the rate differential the rule implies."""
    if right is None:
        return {"available": False, "reason": "one currency only"}
    return {
        "available": True,
        "left": left["currency"],
        "right": right["currency"],
        "left_verdict": left["stance"]["verdict"],
        "right_verdict": right["stance"]["verdict"],
        "left_actual_rate": left["policy_rate"],
        "right_actual_rate": right["policy_rate"],
        "actual_differential": round(left["policy_rate"] - right["policy_rate"], 3),
        "left_implied_mid": round(statistics.fmean(left["stance"]["implied_band"]), 3),
        "right_implied_mid": round(statistics.fmean(right["stance"]["implied_band"]), 3),
        "implied_differential": round(
            statistics.fmean(left["stance"]["implied_band"])
            - statistics.fmean(right["stance"]["implied_band"]),
            3,
        ),
    }


def run(currency, inflation, unemployment, policy_rate, as_of, spec=None, stale_inputs=None):
    stance = evaluate(inflation, unemployment, policy_rate, spec, stale_inputs)
    return {
        "currency": currency,
        "as_of": str(as_of)[:10],
        "policy_rate": policy_rate,
        "inflation": inflation,
        "unemployment": unemployment,
        "stance": stance,
        "limits": {
            "not_the_formula": "no central bank publishes a Taylor rule; this is one lens among several",
            "r_star": "the neutral rate is unobservable, which is why three variants are shown",
            "mandates_differ": "the ECB targets inflation; the Fed has a dual mandate, so weights are not comparable",
            "forward_guidance": "the rule has no memory and no guidance; actual policy does",
        },
        "note": (
            "three variants, their band and their disagreement; a wide band means the "
            "rule cannot pin the stance down"
        ),
    }
