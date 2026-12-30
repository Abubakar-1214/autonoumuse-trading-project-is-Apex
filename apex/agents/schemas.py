"""Pydantic output schemas — the only shapes an agent in this layer may return.

Contract: apex/agents/CONTEXT.md

Har agent ka `output_schema` yahi se aata hai. Free text nahi: parse fail hone par
runtime deterministic fallback par girta hai aur review ka `gate_decision` deterministic
policy se pin hota hai (guardrails.py).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

EvidenceTier = Literal["directly_observed", "inferred_from_proxy", "narrative_only"]
GateDecision = Literal["trade_allowed", "no_trade"]

TRADE_ALLOWED = "trade_allowed"
NO_TRADE = "no_trade"


class Claim(BaseModel):
    """Ek statement jo evidence tier batati hai. `narrative_only` evidence nahi hai."""

    statement: str = Field(min_length=1)
    evidence_tier: EvidenceTier
    source_field: str = Field(min_length=1)


class AbstentionReview(BaseModel):
    """A-07 Abstention Reviewer ka jawab — advisory, gate override nahi kar sakta."""

    pair: str = Field(min_length=1)
    as_of: str = Field(min_length=1)
    gate_decision: GateDecision
    explanation: str = Field(min_length=1)
    blockers: list[str] = Field(default_factory=list)
    counter_evidence: list[Claim] = Field(default_factory=list)
    evidence_tier: EvidenceTier = "directly_observed"
    no_trade_reason: str | None = None

    @field_validator("explanation")
    @classmethod
    def _explanation_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("explanation must not be blank")
        return value

    @model_validator(mode="after")
    def _no_trade_needs_reason(self):
        if self.gate_decision == NO_TRADE and not (self.no_trade_reason or "").strip():
            raise ValueError("no_trade_reason is required when gate_decision is no_trade")
        return self
