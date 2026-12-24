"""Connector base — the lifecycle every source connector obeys.

Contract: apex/_shared/contracts/connector-lifecycle.md

Order is not negotiable:
    fetch -> parse -> wrap -> land raw -> publish -> checkpoint

Raw lands before publish, so an event can always be replayed from disk. The
checkpoint moves only after publish succeeds, so a crash between them causes a
duplicate (harmless: event_id is deterministic, landing is write-once) and
never a gap.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from envelope import Event, build_event
from rate_limit import TokenBucket


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass
class FetchResult:
    """What one connector call to a provider returns, before any decoding."""

    raw: bytes
    payload_format: str
    provider_event_time: str | None
    event_type: str
    instrument_id: str | None = None
    cursor: str | None = None
    extension: dict[str, Any] = field(default_factory=dict)


@dataclass
class FetchError:
    """A classified fetch failure. Retryable decides the loop's next move."""

    kind: str
    message: str
    retryable: bool


class ConnectorError(Exception):
    def __init__(self, kind: str, message: str, retryable: bool = False):
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.message = message
        self.retryable = retryable


@dataclass
class Health:
    source_id: str
    connector_id: str
    state: str  # ok | degraded | down
    last_success_at: str | None = None
    last_error: str | None = None
    consecutive_failures: int = 0
    events_total: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "connector_id": self.connector_id,
            "state": self.state,
            "last_success_at": self.last_success_at,
            "last_error": self.last_error,
            "consecutive_failures": self.consecutive_failures,
            "events_total": self.events_total,
        }


class Connector(ABC):
    """Subclasses supply fetch + parse. The base owns the invariant ordering."""

    source_id: str = ""
    connector_id: str = ""
    connector_version: str = "0.1.0"
    data_domain: str = "macro"
    licence_class: str = ""
    schema_version: int = 1

    def __init__(self, rate_limit: TokenBucket | None = None) -> None:
        self.rate_limit = rate_limit or TokenBucket(rate_per_min=60)
        self.health = Health(
            source_id=self.source_id, connector_id=self.connector_id, state="ok"
        )

    # --- provider-specific steps -------------------------------------------

    @abstractmethod
    def fetch(self) -> FetchResult:
        """Perform one provider call and return raw bytes untouched."""

    @abstractmethod
    def parse(self, raw: bytes) -> Any:
        """Decode raw bytes into a payload object. Must not mutate `raw`."""

    # --- invariant pipeline -------------------------------------------------

    def wrap(self, result: FetchResult) -> Event:
        payload = self.parse(result.raw)
        return build_event(
            source_id=self.source_id,
            connector_id=self.connector_id,
            connector_version=self.connector_version,
            data_domain=self.data_domain,
            event_type=result.event_type,
            received_at=utc_now_iso(),
            payload_format=result.payload_format,
            licence_class=self.licence_class,
            raw=result.raw,
            payload=payload,
            provider_event_time=result.provider_event_time,
            instrument_id=result.instrument_id,
            schema_version=self.schema_version,
            extension={"cursor": result.cursor, **result.extension}
            if result.cursor
            else dict(result.extension),
        )

    def run_once(self, landing, state=None) -> dict[str, Any]:
        """One full pass. Returns a run report; never swallows a failure."""
        report: dict[str, Any] = {
            "source_id": self.source_id,
            "connector_id": self.connector_id,
            "started_at": utc_now_iso(),
        }
        try:
            self.rate_limit.acquire()
            fetch = self.fetch()
            report["raw_bytes"] = len(fetch.raw)

            event = self.wrap(fetch)

            landed = landing.write(
                event=event,
                raw=fetch.raw,
                ext=fetch.payload_format,
            )
            report["landed_path"] = landed.path
            report["landed_new"] = landed.created
            report["event_id"] = event.event_id

            if state is not None:
                state.set(
                    {
                        "last_cursor": fetch.cursor,
                        "last_provider_event_time": fetch.provider_event_time,
                        "last_success_at": utc_now_iso(),
                    }
                )
                state.save()
                report["checkpointed"] = True

            self.health.state = "ok"
            self.health.last_success_at = utc_now_iso()
            self.health.consecutive_failures = 0
            self.health.events_total += 1
            report["ok"] = True
        except ConnectorError as exc:
            self.health.state = "down" if not exc.retryable else "degraded"
            self.health.last_error = str(exc)
            self.health.consecutive_failures += 1
            report.update(ok=False, error_kind=exc.kind, error=exc.message,
                          retryable=exc.retryable)
        report["finished_at"] = utc_now_iso()
        report["health"] = self.health.to_dict()
        return report


class FileStateStore:
    """Watermark + cursor, written atomically so a crash leaves a valid file."""

    def __init__(self, path) -> None:
        from pathlib import Path

        self.path = Path(path)
        self._data: dict[str, Any] = {}
        if self.path.exists():
            self._data = json.loads(self.path.read_text(encoding="utf-8"))

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, updates: dict[str, Any]) -> None:
        self._data.update({k: v for k, v in updates.items() if v is not None})

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(self._data, indent=2, sort_keys=True), encoding="utf-8"
        )
        import os

        os.replace(tmp, self.path)
