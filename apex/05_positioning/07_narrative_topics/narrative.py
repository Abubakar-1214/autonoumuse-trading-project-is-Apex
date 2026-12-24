"""Narrative aur topic state: events se theme, novelty aur bharosa.

Contract: apex/05_positioning/07_narrative_topics/CONTEXT.md

Is component ka kaam sentiment score dena nahi hai. Teen sawal hain, aur teeno ka jawab
dokument mein maujood evidence se aata hai:

    topic      yeh event kis theme ka hai (inflation, growth, policy, labour, external)
    novelty    kya yeh naya hai, ya wohi cheez dobara likhi gayi hai
    credibility kis source ne diya, kitne sources ne confirm kiya, kya conflict hai

"Repeated headline ko new information samajhna" is layer ka sab se aam bug hai. Isi liye
novelty do jagah se aati hai: **event key** (currency + type + period) jo dobara aa jaye to
woh naya nahi, aur **headline normalization** jo sirf numbers badalne par bhi same text
ginti hai.

Narrative **shift** ke liye do windows chahiye. Ek din ke capture par woh `insufficient_history`
hai — guess nahi.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

INFLATION = "inflation"
GROWTH = "growth"
LABOUR = "labour"
POLICY = "policy"
EXTERNAL = "external"
RISK = "risk"
OTHER = "other"

POSITIVE = "positive_surprise"
NEGATIVE = "negative_surprise"
INLINE = "in_line"

TIER_WEIGHT = {
    "official": 1.0,
    "wire": 0.85,
    "aggregator": 0.6,
}

TOPIC_OF_TYPE = {
    "cpi_yoy": INFLATION,
    "cpi_mom": INFLATION,
    "core_cpi": INFLATION,
    "ppi": INFLATION,
    "gdp_qoq": GROWTH,
    "gdp_yoy": GROWTH,
    "retail_sales": GROWTH,
    "pmi": GROWTH,
    "unemployment": LABOUR,
    "payrolls": LABOUR,
    "policy_rate": POLICY,
    "minutes": POLICY,
    "speech": POLICY,
    "trade_balance": EXTERNAL,
    "current_account": EXTERNAL,
    "risk_event": RISK,
}


@dataclass(frozen=True)
class NarrativeSpec:
    min_windows: int = 5
    conflict_penalty: float = 0.15
    review_penalty: float = 0.25

    def to_dict(self):
        return {
            "min_windows": self.min_windows,
            "conflict_penalty": self.conflict_penalty,
            "review_penalty": self.review_penalty,
        }


def load_jsonl(text):
    events = []
    for line in str(text).splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def topic_of(event_type):
    return TOPIC_OF_TYPE.get(str(event_type), OTHER)


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def surprise(event):
    actual = _number(event.get("actual"))
    consensus = _number(event.get("consensus"))
    if actual is None or consensus is None:
        return {"available": False, "reason": "actual ya consensus maujood nahi"}
    delta = round(actual - consensus, 4)
    if delta > 0:
        direction = POSITIVE
    elif delta < 0:
        direction = NEGATIVE
    else:
        direction = INLINE
    relative = round(delta / abs(consensus) * 100.0, 3) if consensus else None
    return {
        "available": True,
        "actual": actual,
        "consensus": consensus,
        "previous": _number(event.get("previous")),
        "delta": delta,
        "delta_pct": relative,
        "direction": direction,
    }


def credibility(event, spec=None):
    spec = spec or NarrativeSpec()
    tier = str(event.get("primary_tier") or "unknown")
    weight = TIER_WEIGHT.get(tier)
    conflicts = len(event.get("conflicts") or [])
    review = bool(event.get("requires_review"))
    corroborating = len(event.get("corroborating_sources") or [])

    if weight is None:
        return {
            "available": False,
            "tier": tier,
            "reason": "source tier registered nahi — ranking nahi ho sakti",
            "conflicts": conflicts,
            "requires_review": review,
        }

    score = weight - spec.conflict_penalty * conflicts - (spec.review_penalty if review else 0.0)
    return {
        "available": True,
        "tier": tier,
        "weight": weight,
        "conflicts": conflicts,
        "requires_review": review,
        "corroborating_sources": corroborating,
        "score": round(max(0.0, min(1.0, score)), 3),
        "needs_human": review or conflicts > 0 or weight < 0.85,
    }


def event_key(event):
    return (str(event.get("currency")), str(event.get("event_type")), str(event.get("period")))


def normalise_headline(text):
    """Numbers aur punctuation hata do — wohi khabar dobara detect ho jaye."""
    lowered = str(text or "").lower()
    without_numbers = re.sub(r"\d+(\.\d+)?", "#", lowered)
    return re.sub(r"[^a-z# ]+", " ", without_numbers).strip()


def repeated_headlines(candidates):
    """Same normalized headline kitni baar aayi — dedupe ka naap."""
    seen = {}
    for candidate in candidates:
        key = normalise_headline(candidate.get("headline"))
        if not key:
            continue
        seen.setdefault(key, []).append(candidate.get("source_id"))
    repeated = {
        key: sources for key, sources in seen.items() if len(sources) > 1
    }
    return {
        "headlines": len(seen),
        "repeated_clusters": len(repeated),
        "repeated": [
            {"key": key, "sources": sources} for key, sources in list(repeated.items())[:5]
        ],
    }


def narrative_state(events, as_of, candidates=None, spec=None):
    spec = spec or NarrativeSpec()
    if not events:
        return {
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": "koi event record nahi mila",
        }

    rows = []
    keys_seen = set()
    duplicates = []
    for event in events:
        key = event_key(event)
        duplicate = key in keys_seen
        keys_seen.add(key)
        if duplicate:
            duplicates.append(key)
        rows.append(
            {
                "event_id": event.get("event_id"),
                "event_type": event.get("event_type"),
                "currency": event.get("currency"),
                "period": event.get("period"),
                "topic": topic_of(event.get("event_type")),
                "published_at": event.get("published_at"),
                "duplicate_period": duplicate,
                "surprise": surprise(event),
                "credibility": credibility(event, spec),
            }
        )

    topics = {}
    for row in rows:
        topic = row["topic"]
        bucket = topics.setdefault(
            topic, {"topic": topic, "currencies": set(), "events": 0, "surprises": [], "credibility": []}
        )
        bucket["currencies"].add(str(row["currency"]))
        bucket["events"] += 1
        if row["surprise"].get("available"):
            bucket["surprises"].append(
                {
                    "currency": row["currency"],
                    "event_type": row["event_type"],
                    "delta": row["surprise"]["delta"],
                    "direction": row["surprise"]["direction"],
                }
            )
        if row["credibility"].get("available"):
            bucket["credibility"].append(row["credibility"]["score"])

    topic_rows = []
    for topic, bucket in sorted(topics.items()):
        scores = bucket["credibility"]
        topic_rows.append(
            {
                "topic": topic,
                "currencies": sorted(bucket["currencies"]),
                "events": bucket["events"],
                "surprises": bucket["surprises"],
                "credibility_mean": round(sum(scores) / len(scores), 3) if scores else None,
            }
        )

    windows = len({str(row["published_at"])[:10] for row in rows})
    return {
        "as_of": str(as_of)[:10],
        "available": True,
        "events": rows,
        "topics": topic_rows,
        "event_count": len(rows),
        "duplicates": {
            "count": len(duplicates),
            "keys": [list(key) for key in duplicates][:5],
            "note": "same currency + type + period dobara aaya — naya nahi hai",
        },
        "headlines": repeated_headlines(candidates) if candidates else {"headlines": 0, "repeated_clusters": 0},
        "narrative_shift": {
            "available": windows >= spec.min_windows,
            "reason": (
                "theme counts ke do windows compare hue"
                if windows >= spec.min_windows
                else f"shift ke liye kam az kam {spec.min_windows} windows chahiye; capture mein {windows} din hain"
            ),
            "windows_seen": windows,
        },
        "needs_human": [row["event_id"] for row in rows if row["credibility"].get("needs_human")],
        "spec": spec.to_dict(),
        "limits": {
            "no_sentiment": "yeh sentiment score nahi — topic, novelty aur source tier hai",
            "single_day": "ek din ka capture; narrative drift nahi naapa ja sakta",
            "headlines": "consolidated records mein headline nahi hoti; woh candidates se aati hai",
            "direction": "positive surprise ka matlab currency direction nahi",
        },
    }
