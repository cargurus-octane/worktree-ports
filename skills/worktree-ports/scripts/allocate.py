#!/usr/bin/env python3
"""Deterministic port-block allocation for git worktrees.

Every worktree owns one contiguous block of ports per pool. The block index is
derived from the worktree's directory name, so the same worktree name yields the
same ports on every machine, with no shared registry and no free-port scanning.

The primary checkout always takes block 0 (the well-known defaults). Linked
worktrees take block 1..modulus, so they can never steal the primary's ports.

Reads a ports.manifest.json (see templates/). Writes nothing; emits an
allocation for write_env.py or the caller to apply.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

MANIFEST_NAME = "ports.manifest.json"


class ManifestError(Exception):
    """The manifest is missing, malformed, or internally inconsistent."""


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]", "-", name.lower())
    slug = re.sub(r"-+", "-", slug).strip("-")
    if not slug:
        raise ManifestError(f"directory name {name!r} slugifies to an empty string")
    return slug


def find_manifest(start: Path) -> Path:
    for directory in [start, *start.parents]:
        candidate = directory / MANIFEST_NAME
        if candidate.is_file():
            return candidate
    raise ManifestError(
        f"no {MANIFEST_NAME} found in {start} or any parent. "
        f"Run the skill's `adopt` flow to create one."
    )


def load_manifest(path: Path) -> dict:
    try:
        manifest = json.loads(path.read_text())
    except FileNotFoundError as exc:
        raise ManifestError(
            f"{path} does not exist. Run the skill's `adopt` flow to create one."
        ) from exc
    except json.JSONDecodeError as exc:
        raise ManifestError(f"{path} is not valid JSON: {exc}") from exc
    validate_manifest(manifest, path)
    return manifest


def validate_manifest(manifest: dict, path: Path) -> None:
    """Reject manifests that would silently hand out overlapping ports."""
    pools = manifest.get("pools")
    if not isinstance(pools, dict) or not pools:
        raise ManifestError(f"{path}: 'pools' must be a non-empty object")

    modulus = manifest.get("modulus", 89)
    if not isinstance(modulus, int) or modulus < 1:
        raise ManifestError(f"{path}: 'modulus' must be a positive integer")

    seen: list[tuple[int, int, str]] = []
    for pool_name, pool in pools.items():
        for field in ("base", "stride", "services"):
            if field not in pool:
                raise ManifestError(f"{path}: pool {pool_name!r} is missing {field!r}")

        base, stride = pool["base"], pool["stride"]
        if not isinstance(base, int) or not 1 <= base <= 65535:
            raise ManifestError(f"{path}: pool {pool_name!r} base must be 1-65535")
        if not isinstance(stride, int) or stride < 1:
            raise ManifestError(f"{path}: pool {pool_name!r} stride must be >= 1")

        services = pool["services"]
        if not isinstance(services, dict) or not services:
            raise ManifestError(f"{path}: pool {pool_name!r} has no services")

        # A service offset at or beyond the stride bleeds into the next block,
        # which is exactly the silent collision this validation exists to stop.
        for service, offset in services.items():
            if not isinstance(offset, int) or offset < 0:
                raise ManifestError(
                    f"{path}: {pool_name}.{service} offset must be a non-negative integer"
                )
            if offset >= stride:
                raise ManifestError(
                    f"{path}: {pool_name}.{service} offset {offset} >= stride {stride}; "
                    f"it would overlap the next worktree's block. Raise the stride."
                )

        span = stride * (modulus + 1)
        high = base + span - 1
        if high > 65535:
            raise ManifestError(
                f"{path}: pool {pool_name!r} spans {base}-{high}, past 65535. "
                f"Lower the base, the stride, or the modulus."
            )
        for other_low, other_high, other_name in seen:
            if base <= other_high and other_low <= high:
                raise ManifestError(
                    f"{path}: pool {pool_name!r} ({base}-{high}) overlaps "
                    f"{other_name!r} ({other_low}-{other_high})"
                )
        seen.append((base, high, pool_name))


def git_paths(worktree: Path) -> tuple[Path, Path]:
    try:
        out = subprocess.run(
            ["git", "-C", str(worktree), "rev-parse", "--path-format=absolute",
             "--git-dir", "--git-common-dir"],
            capture_output=True, text=True, check=True,
        ).stdout.split()
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        raise ManifestError(f"could not resolve git metadata for {worktree}") from exc
    if len(out) != 2:
        raise ManifestError(f"incomplete git metadata for {worktree}")
    return Path(out[0]), Path(out[1])


def block_for(slug: str, modulus: int) -> int:
    """Map a slug to block 1..modulus.

    SHA-1 rather than a byte sum: a byte sum collides on any anagram
    (`wt-abc-1` / `wt-1-abc`), which real branch names hit more often than you
    would expect. Stable across machines and Python versions.
    """
    digest = hashlib.sha1(slug.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % modulus + 1


def allocate(worktree: Path, manifest: dict, forced_block: int | None = None) -> dict:
    slug = slugify(worktree.name)
    modulus = manifest.get("modulus", 89)

    git_dir, git_common_dir = git_paths(worktree)
    is_primary = git_dir == git_common_dir

    if forced_block is not None:
        if not 0 <= forced_block <= modulus:
            raise ManifestError(f"--block must be 0..{modulus} (got {forced_block})")
        block, source = forced_block, "explicit"
    elif is_primary:
        block, source = 0, "primary"
    else:
        block, source = block_for(slug, modulus), "hash"

    ports: dict[str, int] = {}
    prefix = manifest.get("env", {}).get("prefix", "PORT_")
    for pool in manifest["pools"].values():
        for service, offset in pool["services"].items():
            ports[f"{prefix}{service}"] = pool["base"] + block * pool["stride"] + offset

    context = {"slug": slug, "slug_snake": slug.replace("-", "_"), "block": block}
    extra = {
        key: str(value).format(**context)
        for key, value in manifest.get("env", {}).get("extra", {}).items()
    }

    return {
        "slug": slug,
        "slug_snake": context["slug_snake"],
        "worktree": str(worktree),
        "block": block,
        "source": source,
        "is_primary": is_primary,
        "env_file": manifest.get("env", {}).get("file", ".env"),
        "ports": dict(sorted(ports.items())),
        "extra": extra,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worktree", default=".", help="worktree root (default: cwd)")
    parser.add_argument("--manifest", help=f"path to {MANIFEST_NAME} (default: search upward)")
    parser.add_argument("--block", type=int, help="force a block index, bypassing the hash")
    parser.add_argument("--format", choices=("json", "env"), default="json")
    args = parser.parse_args()

    try:
        worktree = Path(args.worktree).resolve(strict=True)
        manifest_path = Path(args.manifest) if args.manifest else find_manifest(worktree)
        result = allocate(worktree, load_manifest(manifest_path), args.block)
    except (ManifestError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps(result, indent=2))
    else:
        for key, value in {**result["extra"], **result["ports"]}.items():
            print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
