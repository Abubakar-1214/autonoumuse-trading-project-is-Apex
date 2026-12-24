"""Event and news acquisition: rank sources, deduplicate, resolve conflicts.

Contract: apex/01_integrity/09_event_news/CONTEXT.md

Economic releases arrive from many places at once. Three sources reporting the
same CPI print is one event, not three, and the official number outranks an
aggregator's copy even when the copy arrived first.

The failure this guards against is quiet: an aggregator publishes 3.2% while the
official figure is 3.4%, the pipeline keeps whichever it saw first, and every
downstream model learnt from the wrong number.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

UTC = timezone.utc

TIER_OFFICIAL = "official"
TIER_NEWSWIRE = "major_newswire"
TIER_AGGREGATOR = "aggregator"
TIER_SOCIAL = "social"

DEFAULT_TIERS = {
    TIER_OFFICIAL: 1,
    TIER_NEWSWIRE: 2,
    TIER_AGGREGATOR: 3,
    TIER_SOCIAL: 4,
}

CONFIDENCE_BY_TIER = {
    TIER_OFFICIAL: 0.99,
    TIER_NEWSWIRE: 0.85,
    TIER_AGGREGATOR: 0.70,
    TIER_SOCIAL: 0.40,
}

# A genuine feed can timestamp a few seconds early. Beyond this, the item claims
# to know something before the release happened, which is a leak or a rumour.
EARLY_TOLERANCE_SECONDS = 10


def iso(dt):
    if dt is None:
        return None
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_iso(text):
    if not text:
        return None
    value = str(text).replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class Ranking:
    """Maps a source to a tier, and a tier to a rank. Unknown sources rank last."""

    def __init__(self, tiers=None, sources=None):
        self.tiers = dict(DEFAULT_TIERS)
        self.tiers.update(tiers or {})
        self.sources = dict(sources or {})
        self.unknown_tier = TIER_SOCIAL

    @classmethod
    def load(cls, config):
        tiers = {k: int(v) for k, v in (config.get("tiers") or {}).items()}
        sources = dict(config.get("sources") or {})
        return cls(tiers, sources)

    def tier_of(self, source_id):
        return self.sources.get(source_id) or self.unknown_tier

    def rank_of(self, source_id):
        return self.tiers.get(self.tier_of(source_id), max(self.tiers.values()))

    def confidence_of(self, source_id):
        return CONFIDENCE_BY_TIER.get(self.tier_of(source_id), 0.30)


@dataclass
class Candidate:
    source_id: str
    event_type: str
    currency: str
    scheduled_at: str
    published_at: str | None
    fetched_at: str | None = None
    period: str | None = None
    actual: str | float | None = None
    consensus: str | float | None = None
    previous: str | float | None = None
    headline: str | None = None
    url: str | None = None

    @property
    def key(self):
        """Canonical identity: the same release, whatever the source calls it."""
        return (self.event_type, self.currency.upper(), self.period or self.scheduled_at)

    def value_signature(self):
        return (self.actual, self.consensus, self.previous)


@dataclass
class Event:
    event_id: str
    event_type: str
    currency: str
    period: str | None
    scheduled_at: str
    published_at: str | None
    actual: object
    consensus: object
    previous: object
    primary_source: str
    primary_tier: str
    confidence: float
    corroborating_sources: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)
    early_sources: list = field(default_factory=list)
    requires_review: bool = False

    def to_dict(self):
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "currency": self.currency,
            "period": self.period,
            "scheduled_at": self.scheduled_at,
            "published_at": self.published_at,
            "actual": self.actual,
            "consensus": self.consensus,
            "previous": self.previous,
            "primary_source": self.primary_source,
            "primary_tier": self.primary_tier,
            "confidence": self.confidence,
            "corroborating_sources": self.corroborating_sources,
            "conflicts": self.conflicts,
            "early_sources": self.early_sources,
            "requires_review": self.requires_review,
        }


def event_id_for(key):
    import hashlib

    basis = "|".join(str(part) for part in key)
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:24]


def deduplicate(candidates, ranking):
    """Collapse candidates into one event per canonical key."""
    groups = {}
    for candidate in candidates:
        groups.setdefault(candidate.key, []).append(candidate)

    events = []
    for key, group in groups.items():
        ordered = sorted(
            group,
            key=lambda c: (
                ranking.rank_of(c.source_id),
                parse_iso(c.published_at) or datetime.max.replace(tzinfo=UTC),
            ),
        )
        primary = ordered[0]
        tier = ranking.tier_of(primary.source_id)

        conflicts = []
        early = []
        for other in ordered[1:]:
            if is_early(other):
                early.append({"source_id": other.source_id, "published_at": other.published_at})
                continue
            if other.value_signature() != primary.value_signature():
                conflicts.append(
                    {
                        "source_id": other.source_id,
                        "tier": ranking.tier_of(other.source_id),
                        "actual": other.actual,
                        "consensus": other.consensus,
                        "previous": other.previous,
                        "published_at": other.published_at,
                    }
                )

        confidence = ranking.confidence_of(primary.source_id)
        corroborating = sorted({c.source_id for c in ordered[1:] if not is_early(c)})
        if corroborating:
            confidence = min(0.99, confidence + 0.01)

        events.append(
            Event(
                event_id=event_id_for(key),
                event_type=primary.event_type,
                currency=primary.currency.upper(),
                period=primary.period,
                scheduled_at=primary.scheduled_at,
                published_at=primary.published_at,
                actual=primary.actual,
                consensus=primary.consensus,
                previous=primary.previous,
                primary_source=primary.source_id,
                primary_tier=tier,
                confidence=round(confidence, 2),
                corroborating_sources=corroborating,
                conflicts=conflicts,
                early_sources=early,
                requires_review=is_early(primary)
                or (bool(conflicts) and tier != TIER_OFFICIAL),
            )
        )

    return sorted(events, key=lambda e: (e.scheduled_at, e.event_type, e.currency))


def duplicate_report(candidates, events):
    """What dedup actually removed, so the number is auditable."""
    return {
        "candidates": len(candidates),
        "events": len(events),
        "collapsed": len(candidates) - len(events),
        "by_key": [
            {
                "event_id": e.event_id,
                "event_type": e.event_type,
                "currency": e.currency,
                "sources": [e.primary_source] + e.corroborating_sources,
            }
            for e in events
            if e.corroborating_sources
        ],
    }


def accuracy_by_source(candidates, events):
    """For each source: how often it matched the primary, and its worst lag."""
    primary_by_key = {e.event_id: e for e in events}
    key_of_event = {}
    for event in events:
        key_of_event[event.event_id] = (event.event_type, event.currency, event.period)

    stats = {}
    for candidate in candidates:
        bucket = stats.setdefault(
            candidate.source_id, {"records": 0, "matched_primary": 0, "conflicted": 0}
        )
        bucket["records"] += 1
        event = primary_by_key.get(event_id_for(candidate.key))
        if event is None:
            continue
        if candidate.source_id == event.primary_source:
            bucket["matched_primary"] += 1
        elif candidate.value_signature() != (
            event.actual,
            event.consensus,
            event.previous,
        ):
            bucket["conflicted"] += 1

    for source_id, bucket in stats.items():
        bucket["conflict_rate"] = (
            round(bucket["conflicted"] / bucket["records"], 3) if bucket["records"] else 0.0
        )
    return stats


def publication_lag(candidate, event):
    published = parse_iso(candidate.published_at)
    scheduled = parse_iso(candidate.scheduled_at)
    if not published or not scheduled:
        return None
    return round((published - scheduled).total_seconds(), 1)


def is_early(candidate, tolerance=EARLY_TOLERANCE_SECONDS):
    """True when a source claims the number before the release is due."""
    published = parse_iso(candidate.published_at)
    scheduled = parse_iso(candidate.scheduled_at)
    if not published or not scheduled:
        return False
    return (published - scheduled).total_seconds() < -tolerance
