"""Load a source record's front-matter as a dict.

Source records are markdown with a YAML front-matter block. We only need flat
scalar fields (timezone, publication_lag, licence, rate_limit), so this reads
those without pulling in a YAML dependency.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "00_acquisition" / "01_source_registry" / "sources"

SCALAR = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$")


def _clean(value):
    value = value.strip()
    if value in ("", "null", "~"):
        return None
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def parse_front_matter(text):
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}

    fields = {}
    for line in text[3:end].splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = SCALAR.match(line)
        if match:
            fields[match.group(1)] = _clean(match.group(2))
    return fields


def load_source(source_id, registry=None):
    path = Path(registry or REGISTRY) / f"{source_id}.md"
    if not path.exists():
        return {}
    return parse_front_matter(path.read_text(encoding="utf-8"))


def load_all(registry=None):
    directory = Path(registry or REGISTRY)
    out = {}
    for path in sorted(directory.glob("*.md")):
        fields = parse_front_matter(path.read_text(encoding="utf-8"))
        if fields.get("source_id"):
            out[fields["source_id"]] = fields
    return out
