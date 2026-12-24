"""Time alignment: put every record on one UTC basis without merging its times.

Contract: apex/01_integrity/03_time_alignment/CONTEXT.md

Three times stay three times, and each one keeps its own precision:

    provider_event_time  when the provider says it happened
    known_at             provider_event_time + publication lag (when it could be known)
    received_at          when we actually got it

Merging them is how look-ahead bias gets into a backtest, so they never collapse
into a single "timestamp" field here.
"""

from __future__ import annotations

import statistics
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = timezone.utc

LAG_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}

FLAG_DATE_PRECISION = "date_precision"
FLAG_TZ_MISSING = "timezone_missing"
FLAG_TZ_UNKNOWN = "timezone_unknown"
FLAG_LAG_ASSUMED = "publication_lag_assumed"
FLAG_NEGATIVE_LATENCY = "negative_latency"
FLAG_KNOWN_AFTER_RECEIVED = "known_after_received"
FLAG_OUT_OF_ORDER = "out_of_order"


def parse_lag(text):
    """Parse "3d", "90m", "4h", "PT4H" or "P1D" into seconds. Returns None if unknown."""
    if not text:
        return None
    value = str(text).strip()
    if value.upper().startswith("PT"):
        value = value[2:].lower()
    elif value.upper().startswith("P"):
        value = value[1:].lower()
    if len(value) < 2:
        return None
    unit = value[-1]
    if unit not in LAG_UNITS:
        return None
    try:
        return float(value[:-1]) * LAG_UNITS[unit]
    except ValueError:
        return None


def resolve_tz(name):
    """Return (ZoneInfo | None, flag). Never guesses a near-miss zone."""
    if not name:
        return None, FLAG_TZ_MISSING
    try:
        return ZoneInfo(name), None
    except (ZoneInfoNotFoundError, ValueError):
        return None, FLAG_TZ_UNKNOWN


def parse_time(text, tz):
    """Parse an ISO timestamp or a bare date. Date-only means midnight in `tz`.

    Returns (datetime, precision) where precision is "date", "second" or None.
    """
    if not text:
        return None, None
    value = str(text).strip()

    if len(value) == 10 and value[4] == "-" and value[7] == "-":
        day = datetime.fromisoformat(value)
        if tz is not None:
            day = day.replace(tzinfo=tz)
        else:
            day = day.replace(tzinfo=UTC)
        return day.astimezone(UTC), "date"

    normalised = value.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalised)
    except ValueError:
        return None, None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz or UTC)
    return dt.astimezone(UTC), "second"


def uncertainty_seconds(precision):
    """A date-only timestamp is true for a whole day; that ambiguity is real."""
    if precision == "date":
        return 86400.0
    return 0.0


def iso(dt):
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


class TimeAligner:
    """Aligns records for one source. Source record supplies timezone + lag."""

    def __init__(self, source):
        self.source = source or {}
        self.tz, self.tz_flag = resolve_tz(self.source.get("timezone"))
        self.lag_seconds = parse_lag(self.source.get("publication_lag"))
        self.lag_basis = self.source.get("publication_lag_basis", "unknown")

    def align(self, meta):
        flags = []
        if self.tz_flag:
            flags.append(self.tz_flag)
        if self.lag_seconds is None:
            flags.append(FLAG_LAG_ASSUMED)

        precision = (meta.get("extension") or {}).get("provider_time_precision")
        provider, parsed_precision = parse_time(meta.get("provider_event_time"), self.tz)
        precision = precision or parsed_precision
        if precision == "date" and FLAG_DATE_PRECISION not in flags:
            flags.append(FLAG_DATE_PRECISION)

        received, _ = parse_time(meta.get("received_at"), UTC)

        known_at = None
        if provider is not None:
            known_at = provider + timedelta(seconds=self.lag_seconds or 0.0)

        latency = None
        if provider is not None and received is not None:
            latency = (received - provider).total_seconds()
            if latency < 0:
                flags.append(FLAG_NEGATIVE_LATENCY)

        if known_at is not None and received is not None and known_at > received:
            flags.append(FLAG_KNOWN_AFTER_RECEIVED)

        return {
            "event_id": meta.get("event_id"),
            "source_id": meta.get("source_id"),
            "connector_id": meta.get("connector_id"),
            "connector_version": meta.get("connector_version"),
            "instrument_id": meta.get("instrument_id"),
            "data_domain": meta.get("data_domain"),
            "raw_path": meta.get("path"),
            "quality_verdict": meta.get("quality_verdict"),
            "provider_event_time": meta.get("provider_event_time"),
            "provider_time_precision": precision,
            "provider_timezone": self.source.get("timezone"),
            "provider_event_time_utc": iso(provider) if provider else None,
            "received_at_utc": iso(received) if received else None,
            "publication_lag": self.source.get("publication_lag"),
            "publication_lag_basis": self.lag_basis,
            "known_at_utc": iso(known_at) if known_at else None,
            "latency_seconds": round(latency, 3) if latency is not None else None,
            "timestamp_uncertainty_seconds": uncertainty_seconds(precision),
            "flags": flags,
        }

    def align_batch(self, metas):
        """Align a batch and mark records that arrived out of known_at order."""
        entries = [self.align(m) for m in metas]

        played = [e for e in entries if e["received_at_utc"] and e["known_at_utc"]]
        receive_order = sorted(played, key=lambda e: e["received_at_utc"])
        known_order = sorted(played, key=lambda e: e["known_at_utc"])

        rank = {e["event_id"]: i for i, e in enumerate(known_order)}
        for i, entry in enumerate(receive_order):
            if rank.get(entry["event_id"]) != i:
                if FLAG_OUT_OF_ORDER not in entry["flags"]:
                    entry["flags"].append(FLAG_OUT_OF_ORDER)

        return entries


def clock_summary(entries):
    """Clock-quality numbers the research asks us to measure."""
    latencies = [e["latency_seconds"] for e in entries if e["latency_seconds"] is not None]
    flagged = {}
    for entry in entries:
        for flag in entry["flags"]:
            flagged[flag] = flagged.get(flag, 0) + 1

    return {
        "records": len(entries),
        "latency_median_seconds": round(statistics.median(latencies), 1) if latencies else None,
        "latency_max_seconds": round(max(latencies), 1) if latencies else None,
        "negative_latency_count": sum(1 for l in latencies if l < 0),
        "out_of_order_count": flagged.get(FLAG_OUT_OF_ORDER, 0),
        "date_precision_count": flagged.get(FLAG_DATE_PRECISION, 0),
        "max_timestamp_uncertainty_seconds": max(
            (e["timestamp_uncertainty_seconds"] for e in entries), default=0.0
        ),
        "flags": flagged,
    }
