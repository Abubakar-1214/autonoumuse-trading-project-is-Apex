"""Event envelope — the one shape every Layer 00 record carries.

Contract: apex/_shared/contracts/event-envelope.md
Stdlib only. No I/O here; this module is pure.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, asdict
from typing import Any

REQUIRED_FIELDS = (
    "event_id",
    "source_id",
    "connector_id",
    "connector_version",
    "data_domain",
    "event_type",
    "received_at",
    "schema_version",
    "payload_format",
    "payload",
    "payload_hash",
    "licence_class",
)


class EnvelopeError(ValueError):
    """Raised when an event violates the envelope contract."""


def sha256_hex(payload: bytes) -> str:
    """Hash over raw bytes, never over a re-serialised object."""
    return hashlib.sha256(payload).hexdigest()


def make_event_id(
    source_id: str,
    connector_id: str,
    provider_event_time: str | None,
    payload_hash: str,
) -> str:
    """Deterministic id.

    Same source + connector + provider time + payload bytes always yields the
    same id. That is what makes raw landing write-once and re-polling free of
    duplicates. It deliberately excludes received_at: a retry of the same
    payload must not mint a new event.
    """
    basis = "|".join(
        [source_id, connector_id, provider_event_time or "", payload_hash]
    )
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:32]


@dataclass
class Event:
    event_id: str
    source_id: str
    connector_id: str
    connector_version: str
    data_domain: str
    event_type: str
    received_at: str
    schema_version: int
    payload_format: str
    payload: Any
    payload_hash: str
    licence_class: str
    provider_event_time: str | None = None
    instrument_id: str | None = None
    extension: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> "Event":
        missing = [f for f in REQUIRED_FIELDS if getattr(self, f) in (None, "")]
        if missing:
            raise EnvelopeError(f"missing required fields: {missing}")
        if not self.event_id:
            raise EnvelopeError("event_id must be non-empty")
        if not self.received_at:
            raise EnvelopeError("received_at must never be null")
        if not self.payload_hash:
            raise EnvelopeError("payload_hash must be non-empty")
        return self

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)


def build_event(
    *,
    source_id: str,
    connector_id: str,
    connector_version: str,
    data_domain: str,
    event_type: str,
    received_at: str,
    payload_format: str,
    licence_class: str,
    raw: bytes,
    payload: Any,
    provider_event_time: str | None = None,
    instrument_id: str | None = None,
    schema_version: int = 1,
    extension: dict[str, Any] | None = None,
) -> Event:
    """Assemble and validate an event from raw bytes plus a decoded payload."""
    ph = sha256_hex(raw)
    ev = Event(
        event_id=make_event_id(source_id, connector_id, provider_event_time, ph),
        source_id=source_id,
        connector_id=connector_id,
        connector_version=connector_version,
        data_domain=data_domain,
        event_type=event_type,
        received_at=received_at,
        schema_version=schema_version,
        payload_format=payload_format,
        payload=payload,
        payload_hash=ph,
        licence_class=licence_class,
        provider_event_time=provider_event_time,
        instrument_id=instrument_id,
        extension=extension or {},
    )
    return ev.validate()
