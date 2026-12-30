"""Guardrails: agent output deterministic gate ko override nahi kar sakta.

Contract: apex/agents/CONTEXT.md

Do rules:
    * `gate_decision` hamesha deterministic abstention policy ka hota hai; agent ka
      jawab sirf explanation aur counter-evidence deta hai.
    * `narrative_only` claims evidence mein count nahi hote.
"""

from __future__ import annotations

from schemas import AbstentionReview, Claim


def enforce_deterministic_gate(
    review: AbstentionReview, deterministic_decision: str
) -> tuple[AbstentionReview, list[str]]:
    """Pin `gate_decision` to the deterministic policy; report any override attempt."""
    violations: list[str] = []
    if review.gate_decision != deterministic_decision:
        violations.append(
            f"gate_override_blocked: agent said {review.gate_decision}, "
            f"deterministic gate is {deterministic_decision}"
        )
        review = review.model_copy(
            update={
                "gate_decision": deterministic_decision,
                "no_trade_reason": (
                    review.no_trade_reason or "deterministic_abstention_gate"
                    if deterministic_decision == "no_trade"
                    else None
                ),
            }
        )
    return review, violations


def scored_claims(review: AbstentionReview) -> list[Claim]:
    """Counter-evidence claims that count as evidence (`narrative_only` excluded)."""
    return [claim for claim in review.counter_evidence if claim.evidence_tier != "narrative_only"]
