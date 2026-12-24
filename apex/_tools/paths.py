"""Check relative paths written in backticks inside CONTEXT tables actually exist.

links.py only validates markdown links; the Reads/Writes tables use backticks, so
their paths need their own check.

Two rules keep the signal clean:
  * a token counts as a path only if it contains "/" — a bare filename in prose
    ("see event-envelope.md") is a reference by name, not a path
  * missing paths inside a `status: scaffolded` file are reported as planned,
    because a scaffolded component names what it will write before it writes it
    ; only implemented/approved files fail the check

Placeholder segments (<var>, *, trailing /) are skipped — they name something the
agent creates, not something that must exist.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATTERN = re.compile(r"`([^`]*?\.(?:md|py|json|yaml|yml|jsonl))`")
STATUS = re.compile(r"^status:\s*(\w+)", re.MULTILINE)
STRICT = {"implemented", "approved"}


def is_placeholder(text):
    return any(tok in text for tok in ("<", ">", "*")) or text.endswith("/")


def main():
    missing, planned = [], []
    checked = 0

    for md in sorted(ROOT.rglob("*.md")):
        if "_archive" in md.parts or md.name == "_graph.md":
            continue
        text = md.read_text(encoding="utf-8", errors="replace")
        match = STATUS.search(text)
        status = match.group(1) if match else "scaffolded"

        for raw in PATTERN.findall(text):
            candidate = raw.strip()
            if "/" not in candidate or is_placeholder(candidate):
                continue
            if candidate.startswith(("http", "drive:", "artifacts:")):
                continue

            target = (md.parent / candidate).resolve()
            if not target.exists():
                target = (ROOT / candidate).resolve()

            checked += 1
            if target.exists():
                continue
            line = f"{md.relative_to(ROOT)} -> {candidate}"
            (missing if status in STRICT else planned).append(line)

    print(f"checked {checked} path-shaped backtick refs across {ROOT.name}/")
    if planned:
        print(f"{len(planned)} planned (scaffolded components, not yet written):")
        for line in planned:
            print("  " + line)
    if missing:
        print(f"{len(missing)} MISSING in implemented/approved files:")
        for line in missing:
            print("  " + line)
        return 1
    print("no missing paths in implemented/approved files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
