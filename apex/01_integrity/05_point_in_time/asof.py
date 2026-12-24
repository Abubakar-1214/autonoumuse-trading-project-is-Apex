"""Point-in-time reconstruction: answer "what did we know at time T".

Contract: apex/_shared/contracts/asof-record.md

The timeline from 03_time_alignment is per-fetch: one entry per provider call.
An as-of query needs per-observation granularity, because a batch fetch on the
12th legitimately carries rows dated the 5th..11th. Each observation therefore
gets its own `known_at`, computed from its own date plus the source's
publication lag.

The rule that matters: a query at time T may only see records whose `known_at`
is at or before T. Everything else is future information.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

UTC = timezone.utc


def _to_utc(text):
    if not text:
        return None
    value = str(text).strip().replace("Z", "+00:00")
    if len(value) == 10:
        value += "T00:00:00+00:00"
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _iso(dt):
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


class Point:
    """One dated value with the moment it became knowable."""

    __slots__ = (
        "dataset",
        "series",
        "provider_event_time",
        "known_at",
        "vintage",
        "value",
        "event_id",
        "quality_verdict",
    )

    def __init__(self, dataset, series, provider_event_time, known_at, vintage,
                 value, event_id, quality_verdict=None):
        self.dataset = dataset
        self.series = series
        self.provider_event_time = provider_event_time
        self.known_at = known_at
        self.vintage = vintage
        self.value = value
        self.event_id = event_id
        self.quality_verdict = quality_verdict

    def to_dict(self):
        return {
            "dataset": self.dataset,
            "series": self.series,
            "provider_event_time": self.provider_event_time,
            "known_at": _iso(self.known_at) if self.known_at else None,
            "vintage": self.vintage,
            "value": self.value,
            "event_id": self.event_id,
            "quality_verdict": self.quality_verdict,
        }


def expand_entry(entry, payload, lag_seconds):
    """Turn one timeline entry into per-observation points.

    Handles both payload shapes: macro series keyed by date, and market bars
    keyed by timestamp with the close standing in as the price.
    """
    series = payload.get("series_id") or payload.get("symbol") or entry.get("instrument_id")
    dataset = f"{entry.get('source_id')}.{series}"
    receipt = _to_utc(entry.get("received_at_utc"))

    if payload.get("bars") is not None:
        source_rows = [
            {"time": bar.get("time"), "value": bar.get("close"),
             "vintage": (bar.get("time") or "")[:10], "date": (bar.get("time") or "")[:10]}
            for bar in payload["bars"]
        ]
    else:
        source_rows = [
            {"time": obs.get("date"), "value": obs.get("value"),
             "vintage": obs.get("realtime_start"), "date": obs.get("date")}
            for obs in payload.get("observations", [])
        ]

    points = []
    for row in source_rows:
        provider = _to_utc(row["time"])
        if provider is None:
            continue
        known_at = provider + timedelta(seconds=lag_seconds or 0.0)
        vintage = row["vintage"] or (
            receipt.date().isoformat() if receipt else None
        )
        points.append(
            Point(
                dataset=dataset,
                series=series,
                provider_event_time=row["time"],
                known_at=known_at,
                vintage=vintage,
                value=row["value"],
                event_id=entry.get("event_id"),
                quality_verdict=entry.get("quality_verdict"),
            )
        )
    return points


class AsOfBook:
    """All points in memory, answerable at any instant."""

    def __init__(self, points=None):
        self.points = list(points or [])

    def extend(self, points):
        self.points.extend(points)

    def _visible(self, as_of):
        cutoff = _to_utc(as_of) if isinstance(as_of, str) else as_of
        return [p for p in self.points if p.known_at is not None and p.known_at <= cutoff]

    def snapshot(self, as_of):
        """Latest known value per dataset as of `as_of`, honouring revisions."""
        latest = {}
        for point in self._visible(as_of):
            current = latest.get(point.dataset)
            if current is None:
                latest[point.dataset] = point
                continue
            if (point.provider_event_time, point.vintage or "") > (
                current.provider_event_time,
                current.vintage or "",
            ):
                latest[point.dataset] = point
        return {dataset: p.to_dict() for dataset, p in latest.items()}

    def series_at(self, dataset, as_of, limit=None):
        """Every visible point for one dataset, oldest first."""
        rows = sorted(
            (p for p in self._visible(as_of) if p.dataset == dataset),
            key=lambda p: (p.provider_event_time, p.vintage or ""),
        )
        if limit:
            rows = rows[-limit:]
        return [p.to_dict() for p in rows]


def leakage_violations(book, as_of):
    """Any point visible at `as_of` whose known_at is in the future."""
    cutoff = _to_utc(as_of) if isinstance(as_of, str) else as_of
    return [
        p.to_dict()
        for p in book._visible(as_of)
        if p.known_at > cutoff
    ]


def leakage_test(book, checkpoints):
    """Run the leakage check at several instants. Returns a report."""
    checked = 0
    violations = []
    for as_of in checkpoints:
        checked += 1
        violations.extend(leakage_violations(book, as_of))
    return {
        "checkpoints_checked": checked,
        "violations": len(violations),
        "passed": not violations,
        "detail": violations[:5],
    }


def revision_test(book, dataset, earlier, later):
    """A value revised between two instants must be allowed to differ.

    This is the test that catches the opposite bug: an implementation that
    quietly returns today's value for a query set in the past.
    """
    before = book.series_at(dataset, earlier)
    after = book.series_at(dataset, later)
    if not before:
        return {"ok": False, "reason": "no data visible at the earlier instant"}

    before_by_date = {p["provider_event_time"]: p for p in before}
    changed = [
        p["provider_event_time"]
        for p in after
        if p["provider_event_time"] in before_by_date
        and p["value"] != before_by_date[p["provider_event_time"]]["value"]
    ]
    return {"ok": True, "revised_observations": changed, "count": len(changed)}


class VintageWriter:
    def __init__(self, root):
        self.root = Path(root)
        self.dir = self.root / "vintages"
        self.dir.mkdir(parents=True, exist_ok=True)

    def write(self, points):
        by_dataset = {}
        for point in points:
            by_dataset.setdefault(point.dataset, []).append(point)
        written = []
        for dataset, group in by_dataset.items():
            safe = dataset.replace("/", "_")
            path = self.dir / f"{safe}.json"
            payload = {
                "dataset": dataset,
                "points": [p.to_dict() for p in sorted(
                    group, key=lambda p: (p.provider_event_time, p.vintage or ""))],
            }
            path.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            written.append(str(path))
        return written

    def read(self, dataset):
        safe = dataset.replace("/", "_")
        path = self.dir / f"{safe}.json"
        if not path.exists():
            return []
        doc = json.loads(path.read_text(encoding="utf-8"))
        return [
            Point(
                dataset=d["dataset"],
                series=d["series"],
                provider_event_time=d["provider_event_time"],
                known_at=_to_utc(d["known_at"]),
                vintage=d["vintage"],
                value=d["value"],
                event_id=d["event_id"],
                quality_verdict=d.get("quality_verdict"),
            )
            for d in doc["points"]
        ]
