#!/usr/bin/env python3
"""Check that every relative markdown link and backticked path in the workspace resolves.

Usage (from workspace root):
    python -I _tools/links.py
    python -I _tools/links.py --graph      # also write _graph.md

Exits 1 if anything is broken.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
CODE_PATH_RE = re.compile(r"`((?:\.\.?/)[^`\s]+)`")
SKIP_SCHEMES = ("http://", "https://", "mailto:", "vault://", "drive://", "artifacts://")


def iter_markdown(root: Path):
    for path in root.rglob("*.md"):
        if any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        yield path


def is_placeholder(target: str) -> bool:
    """Paths with <var> or * are shapes the contract describes, not links to check."""
    return any(ch in target for ch in "<>*") or target.endswith("/")


def collect_targets(text: str):
    for match in LINK_RE.finditer(text):
        target = match.group(1).strip()
        if not is_placeholder(target):
            yield target
    for match in CODE_PATH_RE.finditer(text):
        target = match.group(1).strip()
        if not is_placeholder(target):
            yield target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--graph", action="store_true")
    args = parser.parse_args()

    root = Path.cwd()
    broken: list[tuple[Path, str]] = []
    edges: list[tuple[str, str]] = []
    checked = 0

    for md in iter_markdown(root):
        text = md.read_text(encoding="utf-8", errors="replace")
        for target in collect_targets(text):
            if not target or target.startswith(SKIP_SCHEMES) or target.startswith("#"):
                continue
            clean = target.split("#", 1)[0].strip()
            if not clean:
                continue
            checked += 1
            resolved = (md.parent / clean).resolve()
            if resolved.exists():
                try:
                    edges.append(
                        (str(md.relative_to(root)), str(resolved.relative_to(root)))
                    )
                except ValueError:
                    edges.append((str(md.relative_to(root)), str(resolved)))
            else:
                broken.append((md.relative_to(root), target))

    if args.graph:
        lines = ["# Workspace link graph", "", "| From | To |", "|---|---|"]
        for src, dst in sorted(set(edges)):
            lines.append(f"| `{src}` | `{dst}` |")
        (root / "_graph.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"wrote _graph.md ({len(set(edges))} edges)")

    print(f"checked {checked} links across {len(list(iter_markdown(root)))} files")

    if broken:
        print("\nBROKEN:")
        for where, target in broken:
            print(f"  {where} -> {target}")
        return 1

    print("all links resolve")
    return 0


if __name__ == "__main__":
    sys.exit(main())
