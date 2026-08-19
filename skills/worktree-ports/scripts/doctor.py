#!/usr/bin/env python3
"""Diagnose port/worktree allocation across every worktree of a repo.

Catches the three failures this scheme actually produces in practice:

  STALE_ENV      a worktree's committed .env disagrees with its computed block.
                 Usually a linked worktree still holding the primary's defaults
                 because setup ran before the worktree was linked. This one is
                 the classic: everything looks fine until two stacks fight.
  BLOCK_COLLIDE  two worktrees hashed to the same block. Possible by birthday;
                 the escape hatch is `--block N` on one of them.
  PORT_BUSY      a port in this worktree's block is held by something else.
  REAPABLE       a worktree that holds nothing unique: clean tree, no commits
                 that live only here, nothing listening. Safe to tear down.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from allocate import (  # noqa: E402
    ManifestError, allocate, find_manifest, load_manifest,
)


def list_worktrees(repo: Path) -> list[Path]:
    out = subprocess.run(
        ["git", "-C", str(repo), "worktree", "list", "--porcelain"],
        capture_output=True, text=True, check=True,
    ).stdout
    return [
        Path(line.split(" ", 1)[1])
        for line in out.splitlines()
        if line.startswith("worktree ")
    ]


def read_env(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values = {}
    for line in path.read_text().splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key, value = stripped.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def port_holders(ports: set[int]) -> dict[int, str]:
    """Best-effort: which process holds each port. Absent lsof is not an error."""
    if not ports or not shutil.which("lsof"):
        return {}
    args = ["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"]
    result = subprocess.run(args, capture_output=True, text=True)
    holders: dict[int, str] = {}
    for line in result.stdout.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 9:
            continue
        try:
            port = int(fields[8].rsplit(":", 1)[-1])
        except ValueError:
            continue
        if port in ports:
            holders.setdefault(port, f"{fields[0]} (pid {fields[1]})")
    return holders


def git_out(repo: Path, *args: str) -> str | None:
    """Stripped stdout of a git command, or None if it failed. Failure is a
    routine answer here — no upstream, no origin/HEAD — not an error."""
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def base_ref(repo: Path) -> str | None:
    """The ref a finished branch should have merged into."""
    head = git_out(repo, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    if head:
        return head
    for candidate in ("origin/main", "origin/master", "main", "master"):
        if git_out(repo, "rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}"):
            return candidate
    return None


def worktree_state(worktree: Path, base: str | None) -> dict:
    """The git facts that decide whether a worktree is safe to delete."""
    branch = git_out(worktree, "symbolic-ref", "--quiet", "--short", "HEAD")
    track = ""
    if branch:
        track = git_out(
            worktree, "for-each-ref", "--format=%(upstream:track)", f"refs/heads/{branch}"
        ) or ""

    merged = bool(base) and subprocess.run(
        ["git", "-C", str(worktree), "merge-base", "--is-ancestor", "HEAD", base],
        capture_output=True,
    ).returncode == 0

    # Commits reachable from HEAD and from no other ref anywhere in the repo —
    # the work that deleting this branch would actually destroy. Measured against
    # every ref except this branch's own, so anything merged, pushed, or shared
    # with a second worktree reads as zero.
    # --branches --tags --remotes rather than --all, because --all quietly
    # includes HEAD, which is this branch, so the count was always zero.
    exclude = [f"--exclude={branch}"] if branch else []
    count = git_out(worktree, "rev-list", "--count", "HEAD", "--not",
                    *exclude, "--branches", "--tags", "--remotes")
    only_here = int(count) if count and count.isdigit() else None

    if track == "[gone]":
        # The branch reached the remote and the remote deleted it — the ordinary
        # post-merge cleanup on GitHub-style hosts. Nothing here is local-only,
        # even when a squash merge left no ancestry to prove it. This is the only
        # way squash-merged branches ever become reapable, since their commits
        # are never ancestors of the base.
        only_here = 0

    return {
        "branch": branch,
        "base": base,
        "dirty": bool(git_out(worktree, "status", "--porcelain")),
        "merged": merged,
        "upstream_gone": track == "[gone]",
        "only_here": only_here,
    }


def removal_blockers(state: dict, holders: dict[int, str]) -> list[str]:
    """Reasons this worktree is not safe to delete. Empty means reapable."""
    blockers = []
    if state["dirty"]:
        blockers.append("uncommitted changes in the working tree")
    if state["only_here"] is None:
        blockers.append("could not enumerate refs, so no commit here can be proven safe")
    elif state["only_here"]:
        blockers.append(f"{state['only_here']} commit(s) exist nowhere but this branch")
    if not state["merged"] and not state["upstream_gone"]:
        blockers.append(f"branch is not merged into {state['base'] or 'the default branch'}")
    if holders:
        blockers.append(f"stack still listening on {', '.join(str(p) for p in sorted(holders))}")
    return blockers


def diagnose(repo: Path, manifest_path: Path) -> list[dict]:
    manifest = load_manifest(manifest_path)
    env_rel = manifest.get("env", {}).get("file", ".env")
    findings: list[dict] = []
    by_block: dict[int, list[str]] = {}
    base = base_ref(repo)

    for worktree in list_worktrees(repo):
        if not worktree.is_dir():
            findings.append({
                "severity": "warn", "code": "MISSING_WORKTREE", "worktree": str(worktree),
                "message": "registered worktree directory does not exist",
                "fix": f"git -C {repo} worktree prune",
            })
            continue

        try:
            result = allocate(worktree, manifest)
        except ManifestError as exc:
            findings.append({
                "severity": "error", "code": "ALLOCATE_FAILED",
                "worktree": str(worktree), "message": str(exc), "fix": "",
            })
            continue

        by_block.setdefault(result["block"], []).append(result["slug"])
        holders = port_holders({int(v) for v in result["ports"].values()})

        if not result["is_primary"]:
            state = worktree_state(worktree, base)
            if not removal_blockers(state, holders):
                why = "upstream branch is gone" if state["upstream_gone"] else f"merged into {state['base']}"
                findings.append({
                    "severity": "info", "code": "REAPABLE", "worktree": str(worktree),
                    "message": f"{state['branch'] or 'HEAD'} holds nothing unique ({why}, tree clean, nothing listening)",
                    "fix": "remove.py --worktree <path> --yes, or remove.py --all-reapable --yes",
                })

        declared = read_env(worktree / env_rel)

        if not declared:
            findings.append({
                "severity": "warn", "code": "NO_ENV", "worktree": str(worktree),
                "message": f"{env_rel} is missing or empty; ports were never written",
                "fix": f"run the skill's `new` flow in {worktree}",
            })
            continue

        drift = {
            key: (declared[key], str(value))
            for key, value in result["ports"].items()
            if key in declared and declared[key] != str(value)
        }
        if drift:
            detail = ", ".join(f"{k}: {have} != {want}" for k, (have, want) in sorted(drift.items()))
            findings.append({
                "severity": "error", "code": "STALE_ENV", "worktree": str(worktree),
                "message": f"{env_rel} disagrees with block {result['block']} ({detail})",
                "fix": f"rewrite the derived keys in {worktree / env_rel}; do not hand-edit",
            })

        missing = sorted(set(result["ports"]) - set(declared))
        if missing:
            findings.append({
                "severity": "warn", "code": "MISSING_KEYS", "worktree": str(worktree),
                "message": f"{env_rel} is missing {', '.join(missing)}",
                "fix": "re-run allocation; a service was added to the manifest since setup",
            })

        for port, holder in sorted(holders.items()):
            findings.append({
                "severity": "info", "code": "PORT_BUSY", "worktree": str(worktree),
                "message": f"port {port} is held by {holder}",
                "fix": "expected if this worktree's stack is running; otherwise free it",
            })

    for block, slugs in sorted(by_block.items()):
        if len(slugs) > 1:
            findings.append({
                "severity": "error", "code": "BLOCK_COLLIDE", "worktree": "",
                "message": f"block {block} claimed by {', '.join(sorted(slugs))}",
                "fix": f"re-run allocation for one of them with --block <free index>",
            })

    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", help="any path inside the repo (default: cwd)")
    parser.add_argument("--manifest", help="path to ports.manifest.json")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args()

    try:
        repo = Path(args.repo).resolve(strict=True)
        manifest_path = Path(args.manifest) if args.manifest else find_manifest(repo)
        findings = diagnose(repo, manifest_path)
    except (ManifestError, FileNotFoundError, subprocess.CalledProcessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps({"manifest": str(manifest_path), "findings": findings}, indent=2))
    else:
        blocking = [f for f in findings if f["severity"] == "error"]
        if not findings:
            print("ok: every worktree matches its computed block")
        for finding in findings:
            print(f"[{finding['severity']:5}] {finding['code']}: {finding['message']}")
            if finding["worktree"]:
                print(f"          worktree: {finding['worktree']}")
            if finding["fix"]:
                print(f"          fix: {finding['fix']}")
        print(f"\n{len(blocking)} error(s), {len(findings) - len(blocking)} other finding(s)")

    return 1 if any(f["severity"] == "error" for f in findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
