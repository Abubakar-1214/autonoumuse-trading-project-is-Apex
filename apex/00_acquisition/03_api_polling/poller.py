"""Poll loop: drive a connector on a schedule with classified backoff.

The loop never retries a non-retryable error and never advances the checkpoint
on a failure. Gaps are preferred over silent corruption: a missed cycle is
visible in the health record, a wrong watermark is not.
"""

from __future__ import annotations

import time

DEFAULT_MAX_BACKOFF = 300.0


def run_poll(connector, landing, state=None, cycles=1, interval_seconds=0.0,
             sleeper=time.sleep, max_backoff=DEFAULT_MAX_BACKOFF):
    reports = []
    backoff = 1.0

    for i in range(max(1, cycles)):
        report = connector.run_once(landing, state)
        reports.append(report)

        if not report.get("ok"):
            if not report.get("retryable"):
                break
            if i < cycles - 1:
                sleeper(min(backoff, max_backoff))
                backoff = min(backoff * 2, max_backoff)
            continue

        backoff = 1.0
        if interval_seconds and i < cycles - 1:
            sleeper(interval_seconds)

    return reports


def summarise(reports):
    ok = sum(1 for r in reports if r.get("ok"))
    new = sum(1 for r in reports if r.get("landed_new"))
    return {
        "runs": len(reports),
        "ok": ok,
        "failed": len(reports) - ok,
        "new_objects": new,
        "duplicate_writes": ok - new,
        "last_event_id": reports[-1].get("event_id") if reports else None,
        "last_error": next(
            (r.get("error") for r in reversed(reports) if not r.get("ok")), None
        ),
    }
