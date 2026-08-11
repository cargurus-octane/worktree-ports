#!/usr/bin/env python3
"""Idempotent env-file writer with two distinct semantics.

  --force KEY=VAL    always overwrite (derived values: ports, project name)
  --ensure KEY=VAL   write only when the key is absent (values a human may tune)

That split is what makes re-running setup safe. Everything derived is
recomputed; everything hand-set survives. Comments, ordering, and unrelated keys
are preserved.

Prefer `--from-allocation` over hand-building --force flags: it pipes
allocate.py's JSON straight in, which avoids depending on the caller's shell
word-splitting (bash and zsh disagree here, and the zsh failure is silent).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def parse_pair(pair: str) -> tuple[str, str]:
    if "=" not in pair:
        raise ValueError(f"expected KEY=VALUE, got {pair!r}")
    key, value = pair.split("=", 1)
    key = key.strip()
    if not key:
        raise ValueError(f"empty key in {pair!r}")
    return key, value


def apply(lines: list[str], force: dict[str, str], ensure: dict[str, str]) -> tuple[list[str], list[str]]:
    """Return (new_lines, changes). Rewrites in place; appends what is missing."""
    out: list[str] = []
    changes: list[str] = []
    written: set[str] = set()

    for line in lines:
        stripped = line.lstrip()
        # Only a real assignment counts as "present" — a commented-out key does not,
        # otherwise `# PORT_WEB=...` would suppress the value we need to write.
        key = stripped.split("=", 1)[0].strip() if "=" in stripped else None
        if key and not stripped.startswith("#") and key in force and key not in written:
            if line.rstrip("\n") != f"{key}={force[key]}":
                changes.append(f"set {key}={force[key]}")
            out.append(f"{key}={force[key]}\n")
            written.add(key)
        elif key and not stripped.startswith("#") and key in ensure:
            written.add(key)
            out.append(line)
        else:
            out.append(line)

    if out and not out[-1].endswith("\n"):
        out[-1] += "\n"

    for key, value in {**force, **ensure}.items():
        if key not in written:
            out.append(f"{key}={value}\n")
            changes.append(f"add {key}={value}")

    return out, changes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", help="env file to write (default: the allocation's env_file)")
    parser.add_argument("--from-allocation", metavar="PATH",
                        help="allocate.py JSON ('-' for stdin); forces every port and extra key")
    parser.add_argument("--force", action="append", default=[], metavar="KEY=VAL")
    parser.add_argument("--ensure", action="append", default=[], metavar="KEY=VAL")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    try:
        force = dict(parse_pair(p) for p in args.force)
        ensure = dict(parse_pair(p) for p in args.ensure)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    target = args.file
    if args.from_allocation:
        try:
            raw = sys.stdin.read() if args.from_allocation == "-" else Path(args.from_allocation).read_text()
            allocation = json.loads(raw)
            for key, value in {**allocation["extra"], **allocation["ports"]}.items():
                force.setdefault(key, str(value))
        except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
            print(f"error: could not read allocation: {exc}", file=sys.stderr)
            return 1
        if not target:
            target = str(Path(allocation["worktree"]) / allocation["env_file"])

    if not target:
        print("error: --file is required unless --from-allocation supplies one", file=sys.stderr)
        return 1

    overlap = set(force) & set(ensure)
    if overlap:
        print(f"error: {sorted(overlap)} passed as both --force and --ensure", file=sys.stderr)
        return 1

    path = Path(target)
    lines = path.read_text().splitlines(keepends=True) if path.is_file() else []
    new_lines, changes = apply(lines, force, ensure)

    if not changes:
        print(f"{path}: already current")
        return 0

    if args.dry_run:
        print(f"{path}: would apply {len(changes)} change(s)")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(new_lines))
        print(f"{path}: applied {len(changes)} change(s)")
    for change in changes:
        print(f"  {change}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
