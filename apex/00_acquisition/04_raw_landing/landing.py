"""Raw landing: write-once, as-received, checksummed.

Rules enforced here:
  * bytes are written exactly as received, never re-serialised
  * a path is written once; a second identical write is a no-op, not a duplicate
  * a second write with different bytes at the same path is a hard error
  * the write is atomic (temp file plus os.replace), so no half-object is visible
  * every landed object gets a line in a daily JSONL index
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class LandingConflict(RuntimeError):
    """Same path, different bytes. Never resolve silently."""


@dataclass
class LandingRecord:
    path: str
    created: bool
    sha256: str
    bytes: int
    event_id: str


_EXT = {"json": "json", "xml": "xml", "csv": "csv", "text": "txt", "yaml": "yaml"}


class RawLanding:
    def __init__(self, root):
        self.root = Path(root)
        self.objects_dir = self.root / "objects"
        self.index_dir = self.root / "index"
        self.index_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _day(event):
        # Group by provider time when we have a date, so a replayed event lands
        # at the same path and stays a no-op instead of a duplicate.
        pet = event.provider_event_time or ""
        if len(pet) >= 10 and pet[4] == "-" and pet[7] == "-":
            return pet[:10]
        return event.received_at[:10]

    def _object_path(self, event, ext):
        day = self._day(event)
        y, m, d = day.split("-")
        suffix = _EXT.get(ext, ext)
        return self.objects_dir / event.source_id / y / m / d / (str(event.event_id) + "." + suffix)

    def write(self, event, raw, ext=None):
        from envelope import sha256_hex

        actual = sha256_hex(raw)
        if actual != event.payload_hash:
            raise ValueError(
                "payload_hash does not match raw bytes; refusing to land a torn object"
            )

        target = self._object_path(event, ext or event.payload_format)
        target.parent.mkdir(parents=True, exist_ok=True)

        if target.exists():
            existing = target.read_bytes()
            if sha256_hex(existing) == actual:
                return LandingRecord(str(target), False, actual, len(raw), event.event_id)
            raise LandingConflict(
                str(target) + " exists with different bytes; raw landing is write-once"
            )

        tmp = target.with_suffix(target.suffix + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)

        self._append_index(event, target, actual, len(raw))
        return LandingRecord(str(target), True, actual, len(raw), event.event_id)

    def _append_index(self, event, path, digest, size):
        day = event.received_at[:10]
        line = {
            "event_id": event.event_id,
            "source_id": event.source_id,
            "connector_id": event.connector_id,
            "connector_version": event.connector_version,
            "instrument_id": event.instrument_id,
            "data_domain": event.data_domain,
            "event_type": event.event_type,
            "provider_event_time": event.provider_event_time,
            "received_at": event.received_at,
            "licence_class": event.licence_class,
            "payload_format": event.payload_format,
            "payload_hash": digest,
            "bytes": size,
            "path": str(path.relative_to(self.root)).replace(chr(92), "/"),
        }
        with open(self.index_dir / (day + ".jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def read_index(self, day=None):
        day = day or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        p = self.index_dir / (day + ".jsonl")
        if not p.exists():
            return []
        return [
            json.loads(line)
            for line in p.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
