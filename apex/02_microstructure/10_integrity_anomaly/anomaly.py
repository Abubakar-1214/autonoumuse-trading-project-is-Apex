"""Market integrity: flag what is odd, never who is guilty.

Contract: apex/02_microstructure/10_integrity_anomaly/CONTEXT.md

The labels here are `unusual`, `disorderly` and `unexplained` — nothing else. A
system that writes "manipulation" from M1 OHLCV is lying to its owner: the same
one-minute spike is a stop hunt, a news print, a fat finger or a broken feed, and
no bar tells them apart. So this module produces the thing that can actually be
defended: an alert with the bars, the threshold that was crossed, the session it
happened in, and an evidence packet. Judgement goes to a human.

Four detectors carry almost all of the signal on this broker's data:

    time_gap          bars missing while the market was open
    stale_price       identical closes repeated: the feed is alive, the price is not
    spread_spike      spread a multiple above its own session baseline
    impossible_wick   range far beyond the bar's body and its neighbours

Every one of them is session-aware, because Saturday 13:00 UTC falls inside
London's wall-clock window and inside no market at all. A detector that skips
that check produces a false accusation every single weekend.
"""

from __future__ import annotations

import hashlib
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

UTC = timezone.utc

UNUSUAL = "unusual"
DISORDERLY = "disorderly"
UNEXPLAINED = "unexplained"
LABELS = (UNUSUAL, DISORDERLY, UNEXPLAINED)

INFO = "info"
WARN = "warn"
PAUSE = "pause"
SEVERITIES = (INFO, WARN, PAUSE)

# Languages that turn a data alert into a legal claim. Every label and every
# human-readable note is scanned against these before it leaves the module.
FORBIDDEN_TERMS = (
    "manipulat",
    "fraud",
    "abuse",
    "spoof",
    "cheat",
    "illegal",
    "criminal",
    "wash trade",
    "inside trading",
    "insider",
)


@dataclass(frozen=True)
class Thresholds:
    """Detection settings. All of them relative, none of them absolute."""

    gap_intervals: float = 2.0
    spread_multiple: float = 2.0
    nasty_wick_multiple: float = 3.0
    stale_bars: int = 5
    min_bars: int = 10
    context_bars: int = 2

    def to_dict(self):
        return {
            "gap_intervals": self.gap_intervals,
            "spread_multiple": self.spread_multiple,
            "nasty_wick_multiple": self.nasty_wick_multiple,
            "stale_bars": self.stale_bars,
            "min_bars": self.min_bars,
            "context_bars": self.context_bars,
        }


def _dt(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _alert_id(detector, time_iso, detail):
    seed = f"{detector}|{time_iso}|{detail}".encode("utf-8")
    return hashlib.sha256(seed).hexdigest()[:16]


def _session_of(time_iso, open_sessions_fn):
    if open_sessions_fn is None:
        try:
            from trading_calendar import open_sessions as open_sessions_fn
        except ImportError:
            return "off_session"
    names = open_sessions_fn(_dt(time_iso))
    if not names:
        return "off_session"
    for name in ("London", "NewYork", "Tokyo", "Sydney"):
        if name in names:
            return name
    return "off_session"


def _market_open_between(start, end, open_sessions_fn, step_seconds, sample_cap=2000):
    """Was the market open at any point inside (start, end)?

    Weekend and holiday gaps are not anomalies, they are the calendar. This is
    the only thing standing between the gap detector and a false accusation
    every Sunday night.
    """
    if open_sessions_fn is None or end <= start:
        return True

    span = (end - start).total_seconds()
    step = max(60.0, step_seconds, span / sample_cap)
    moment = start + timedelta(seconds=step)
    while moment < end:
        if open_sessions_fn(moment):
            return True
        moment += timedelta(seconds=step)
    return False


def _baseline_points(group):
    values = [int(b["spread"]) for b in group]
    return statistics.median(values) if values else 0


def detect(bars, thresholds=None, open_sessions_fn=None):
    """Run every detector. Returns alerts in time order, each with its evidence."""
    th = thresholds or Thresholds()
    if len(bars) < th.min_bars:
        return []

    ordered = sorted(bars, key=lambda b: b["time"])
    alerts = []
    session_cache = {}

    def session_of(time_iso):
        if time_iso not in session_cache:
            session_cache[time_iso] = _session_of(time_iso, open_sessions_fn)
        return session_cache[time_iso]

    def emit(detector, time_iso, label, severity, detail, numbers, **extra):
        alert = {
            "alert_id": _alert_id(detector, time_iso, detail),
            "detector": detector,
            "label": label,
            "severity": severity,
            "time": time_iso,
            "session": session_of(time_iso),
            "detail": detail,
            "numbers": numbers,
            "review": {"state": "open", "requires": "human", "sla_minutes": 60},
        }
        alert.update(extra)
        alerts.append(alert)

    # Duplicate and unordered timestamps are feed defects, not market events.
    seen = {}
    for bar in ordered:
        seen[bar["time"]] = seen.get(bar["time"], 0) + 1
        count = seen[bar["time"]]
        if count == 2:
            emit(
                "duplicate_timestamp",
                bar["time"],
                UNEXPLAINED,
                WARN,
                "the same bar timestamp arrived more than once",
                {"duplicates": count},
            )

    steps = [
        (_dt(b["time"]) - _dt(a["time"])).total_seconds()
        for a, b in zip(ordered, ordered[1:])
        if _dt(b["time"]) > _dt(a["time"])
    ]
    step = statistics.median(steps) if steps else 0

    for previous, current in zip(ordered, ordered[1:]):
        if _dt(current["time"]) <= _dt(previous["time"]):
            emit(
                "out_of_order",
                current["time"],
                UNEXPLAINED,
                INFO,
                "timestamp did not advance",
                {"previous": previous["time"]},
            )
            continue

        delta = (_dt(current["time"]) - _dt(previous["time"])).total_seconds()
        if step > 0 and delta > step * th.gap_intervals:
            if _market_open_between(
                _dt(previous["time"]),
                _dt(current["time"]),
                open_sessions_fn,
                step,
            ):
                missing = int(round(delta / step)) - 1
                emit(
                    "time_gap",
                    current["time"],
                    UNUSUAL,
                    WARN,
                    f"{missing} bar(s) missing while the market was open",
                    {
                        "gap_seconds": delta,
                        "expected_step_seconds": step,
                        "missing_bars": missing,
                        "last_before": previous["time"],
                    },
                )

    gaps = [a for a in alerts if a["detector"] == "time_gap"]
    if len(gaps) >= 3:
        emit(
            "gap_cluster",
            gaps[0]["time"],
            UNUSUAL,
            WARN if len(gaps) < 5 else PAUSE,
            f"{len(gaps)} gaps in one run of bars",
            {"gaps": len(gaps), "first": gaps[0]["time"], "last": gaps[-1]["time"]},
        )

    # Zero tick volume: a bar that exists but was never traded through.
    #
    # real_volume is deliberately not used. On this broker it is zero on every
    # FX and metal bar — there is no central tape — so alarming on it would fire
    # on 200 of 200 real bars. That is a false accusation dressed as vigilance.
    for bar in ordered:
        if int(bar.get("tick_volume") or 0) == 0:
            emit(
                "zero_tick_volume",
                bar["time"],
                UNUSUAL,
                INFO,
                "bar present with zero ticks behind it",
                {"tick_volume": 0},
            )

    # Stale price: the feed keeps sending, the price stops moving.
    run = [ordered[0]]
    for bar in ordered[1:]:
        if bar["close"] == run[-1]["close"]:
            run.append(bar)
        else:
            if len(run) >= th.stale_bars:
                emit(
                    "stale_price",
                    run[-1]["time"],
                    UNEXPLAINED,
                    WARN,
                    f"close identical for {len(run)} consecutive bars",
                    {"consecutive": len(run), "price": run[-1]["close"], "since": run[0]["time"]},
                )
            run = [bar]
    if len(run) >= th.stale_bars:
        emit(
            "stale_price",
            run[-1]["time"],
            UNEXPLAINED,
            WARN,
            f"close identical for {len(run)} consecutive bars",
            {"consecutive": len(run), "price": run[-1]["close"], "since": run[0]["time"]},
        )

    # Spread spike, measured against the bar's own session and no other.
    by_session = {}
    for bar in ordered:
        by_session.setdefault(session_of(bar["time"]), []).append(bar)
    baselines = {name: _baseline_points(group) for name, group in by_session.items()}

    for bar in ordered:
        session = session_of(bar["time"])
        baseline = baselines.get(session) or 0
        points = int(bar["spread"])
        if baseline and points > baseline * th.spread_multiple:
            emit(
                "spread_spike",
                bar["time"],
                UNUSUAL,
                WARN,
                f"spread {points} points against a {session} median of {baseline}",
                {
                    "spread_points": points,
                    "session_median_points": baseline,
                    "multiple": round(points / baseline, 2),
                },
            )

    # Impossible wick: a range the bar's own body cannot explain.
    typical_range = statistics.median([float(b["high"]) - float(b["low"]) for b in ordered]) or 0.0
    if typical_range > 0:
        for bar in ordered:
            high, low = float(bar["high"]), float(bar["low"])
            open_, close = float(bar["open"]), float(bar["close"])
            span, body = high - low, abs(close - open_)
            if span <= typical_range * th.nasty_wick_multiple:
                continue

            upper = high - max(open_, close)
            lower = min(open_, close) - low
            wick = max(upper, lower)
            if body > span * 0.5:
                continue

            retraced = body <= span * 0.25
            emit(
                "impossible_wick",
                bar["time"],
                DISORDERLY,
                PAUSE if retraced else WARN,
                (
                    f"range {span:.5f} is {span / typical_range:.1f}x the median bar, "
                    f"body only {body / span:.0%} of it"
                ),
                {
                    "high": high,
                    "low": low,
                    "open": open_,
                    "close": close,
                    "range": round(span, 8),
                    "body_share": round(body / span, 3),
                    "median_range": round(typical_range, 8),
                    "multiple": round(span / typical_range, 2),
                    "fully_retraced": retraced,
                },
            )

    alerts.sort(key=lambda a: a["time"])
    assert_no_accusation(alerts)
    return alerts


def evidence_packet(alert, bars, thresholds=None):
    """Everything a human needs to accept or reject one alert, in one file."""
    th = thresholds or Thresholds()
    ordered = sorted(bars, key=lambda b: b["time"])
    times = [b["time"] for b in ordered]
    try:
        index = times.index(alert["time"])
    except ValueError:
        index = None

    window = []
    if index is not None:
        lo = max(0, index - th.context_bars)
        hi = min(len(ordered), index + th.context_bars + 1)
        window = [dict(b) for b in ordered[lo:hi]]

    return {
        "alert": alert,
        "thresholds": th.to_dict(),
        "context_bars": window,
        "window": {
            "bars_before": th.context_bars,
            "bars_after": th.context_bars,
            "matched": index is not None,
        },
        "what_this_is": (
            "A data-pattern report. It states what was observed and against what "
            "threshold. It does not state why, and it does not name a cause or a party."
        ),
        "what_this_is_not": "Not evidence of wrongdoing by any participant.",
    }


def trade_pause(alerts, disorderly_limit=3):
    """The only output allowed to stop trading, and only on extreme shapes."""
    pause_severity = [a for a in alerts if a["severity"] == PAUSE]
    disorderly = [a for a in alerts if a["label"] == DISORDERLY]

    reasons = []
    if pause_severity:
        reasons.append(
            f"{len(pause_severity)} alert(s) at pause severity: "
            + ", ".join(sorted({a["detector"] for a in pause_severity}))
        )
    if len(disorderly) >= disorderly_limit:
        reasons.append(f"{len(disorderly)} disorderly alerts in one run")

    return {
        "paused": bool(reasons),
        "reasons": reasons,
        "requires_human_review": True,
        "scope": "new entries only; open positions are not touched",
    }


def assert_no_accusation(alerts):
    """Structural guarantee: no alert can leave this module as an accusation."""
    for alert in alerts:
        if alert["label"] not in LABELS:
            raise ValueError(f"label {alert['label']!r} is not neutral; allowed: {LABELS}")
        if alert["severity"] not in SEVERITIES:
            raise ValueError(f"severity {alert['severity']!r} not in {SEVERITIES}")
        text = f"{alert['detail']} {alert['detector']}".lower()
        for term in FORBIDDEN_TERMS:
            if term in text:
                raise ValueError(
                    f"alert text contains {term!r}; this module reports patterns, not conduct"
                )
    return True


def evaluate(alerts, truth):
    """Precision and recall against a labelled truth list of {time, detector?}."""
    if not truth:
        return {"precision": None, "recall": None, "matched": 0, "note": "no truth set"}

    alerts_by_time = {}
    for alert in alerts:
        alerts_by_time.setdefault(alert["time"], set()).add(alert["detector"])

    matched = 0
    for item in truth:
        detectors = alerts_by_time.get(item["time"])
        if not detectors:
            continue
        if "detector" not in item or item["detector"] in detectors:
            matched += 1

    return {
        "precision": round(matched / len(alerts), 3) if alerts else None,
        "recall": round(matched / len(truth), 3),
        "matched": matched,
        "alerts": len(alerts),
        "truth": len(truth),
    }


def run(bars, thresholds=None, open_sessions_fn=None):
    """Whole component in one call: alerts, evidence, pause state, guarantees."""
    th = thresholds or Thresholds()
    alerts = detect(bars, th, open_sessions_fn)
    evidence = {a["alert_id"]: evidence_packet(a, bars, th) for a in alerts}

    by_detector, by_label = {}, {}
    for alert in alerts:
        by_detector[alert["detector"]] = by_detector.get(alert["detector"], 0) + 1
        by_label[alert["label"]] = by_label.get(alert["label"], 0) + 1

    day = sorted(b["time"] for b in bars)[0][:10] if bars else "unknown"
    return {
        "date": day,
        "bars": len(bars),
        "thresholds": th.to_dict(),
        "alerts": alerts,
        "evidence": evidence,
        "by_detector": by_detector,
        "by_label": by_label,
        "pause": trade_pause(alerts),
        "checks": {
            "accusation_rate": 0.0,
            "labels_used": sorted(by_label),
            "agents_named": 0,
        },
        "note": (
            f"{len(alerts)} pattern(s) in {len(bars)} bars; "
            "labels are neutral by construction and every alert carries its window"
        ),
    }
