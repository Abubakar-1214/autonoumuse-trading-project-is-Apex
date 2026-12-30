"""A-07 Abstention Reviewer — the pilot Agno agent.

Reads the deterministic evidence packet (06.09 calibration numbers + 06.10 uncertainty
and abstention policy) and returns a typed `AbstentionReview`. Its judgment is advisory:
`guardrails.enforce_deterministic_gate` pins `gate_decision` to the deterministic policy,
so the agent can explain a `no_trade` but never turn it into a trade.

Dry-run (default): a deterministic reviewer fills the same schema from the packet; no
network call. Live: needs `APEX_AGENT_MODEL` + provider key (runtime.live_model_id).
"""

from __future__ import annotations

from runtime import agno_available, live_model_id
from schemas import NO_TRADE, TRADE_ALLOWED, AbstentionReview, Claim

AGENT_NAME = "Abstention Reviewer"

INSTRUCTIONS = [
    "Tumhe 06.09 calibration aur 06.10 abstention ka deterministic evidence packet milta hai.",
    "Sirf packet ke numbers par baat karo; packet se bahar koi number ya fact na banao.",
    "gate_decision wahi likho jo packet['decision'] hai — tum gate badal nahi sakte.",
    "Agar gate_decision no_trade hai to no_trade_reason lazmi do; blockers wahi likho jo packet ke decision_reasons mein hain.",
    "Har counter_evidence claim ke saath evidence_tier do: directly_observed / inferred_from_proxy / narrative_only.",
]


def _blockers(packet) -> list[str]:
    return [f"{item.get('scope')}.{item.get('rule')}" for item in packet.get("decision_reasons", [])]


def _counter_claims(packet) -> list[Claim]:
    claims = []
    for name, item in (packet.get("horizons") or {}).items():
        if item.get("decision") != TRADE_ALLOWED:
            continue
        score = item.get("model_uncertainty")
        skill = item.get("skill_vs_random_walk")
        parts = [f"model_uncertainty={score}"]
        if skill is not None:
            parts.append(f"skill_vs_random_walk={skill:+.4f}")
        claims.append(
            Claim(
                statement=f"{name} horizon policy ne allow kiya ({', '.join(parts)})",
                evidence_tier="directly_observed",
                source_field=f"horizons.{name}.model_uncertainty",
            )
        )
    return claims


def dry_run_review(packet) -> AbstentionReview:
    """Deterministic reviewer — same schema, zero network."""
    decision = packet.get("decision", NO_TRADE)
    blockers = _blockers(packet)
    horizons = packet.get("horizons") or {}
    allowed = [name for name, item in horizons.items() if item.get("decision") == TRADE_ALLOWED]
    rejected = [name for name, item in horizons.items() if item.get("decision") == NO_TRADE]
    if decision == NO_TRADE:
        explanation = (
            f"{packet.get('pair')} @ {packet.get('as_of')}: deterministic abstention policy ne "
            f"no_trade kaha ({len(blockers)} breach). Allowed horizons: {allowed or 'none'}; "
            f"rejected: {rejected or 'none'}."
        )
        no_trade_reason = ", ".join(blockers) if blockers else "abstention_policy_no_trade"
    else:
        explanation = (
            f"{packet.get('pair')} @ {packet.get('as_of')}: policy ne trade_allowed kaha; "
            f"allowed horizons: {allowed or 'none'}."
        )
        no_trade_reason = None
    return AbstentionReview(
        pair=packet["pair"],
        as_of=packet["as_of"],
        gate_decision=decision,
        explanation=explanation,
        blockers=blockers,
        counter_evidence=_counter_claims(packet),
        evidence_tier="directly_observed",
        no_trade_reason=no_trade_reason,
    )


def build_reviewer_agent(model_id: str):
    """The Agno Agent for live runs. No tools: the evidence packet is all it gets."""
    from agno.agent import Agent
    from agno.models.openai import OpenAIChat

    return Agent(
        name=AGENT_NAME,
        model=OpenAIChat(id=model_id),
        instructions=INSTRUCTIONS,
        output_schema=AbstentionReview,
        tool_call_limit=0,
        markdown=False,
    )


def _coerce(content) -> AbstentionReview:
    if isinstance(content, AbstentionReview):
        return content
    if isinstance(content, dict):
        return AbstentionReview.model_validate(content)
    if isinstance(content, str):
        return AbstentionReview.model_validate_json(content)
    raise TypeError(f"cannot coerce reviewer output of type {type(content).__name__}")


def review_abstention(packet, model_id=None, agent=None) -> tuple[AbstentionReview, dict]:
    """Run the reviewer. Returns (review, meta). Never raises on provider failure."""
    meta = {"agent": AGENT_NAME, "runtime": "dry_run", "model_id": None, "fallback_reason": None}
    if agent is not None:
        meta["runtime"] = "agno"
        meta["model_id"] = "injected"
        try:
            response = agent.run(str(packet))
            review = _coerce(response.content)
            return review, meta
        except Exception as error:  # provider down, schema parse fail — fail-safe
            meta["runtime"] = "dry_run"
            meta["fallback_reason"] = f"{type(error).__name__}: {error}"
            return dry_run_review(packet), meta

    model_id = model_id if model_id is not None else live_model_id()
    if model_id and agno_available():
        meta["runtime"] = "agno"
        meta["model_id"] = model_id
        try:
            live_agent = build_reviewer_agent(model_id)
            response = live_agent.run(str(packet))
            return _coerce(response.content), meta
        except Exception as error:
            meta["runtime"] = "dry_run"
            meta["fallback_reason"] = f"{type(error).__name__}: {error}"
            return dry_run_review(packet), meta

    return dry_run_review(packet), meta
