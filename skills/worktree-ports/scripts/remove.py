#!/usr/bin/env python3
"""Tear down a worktree: run its teardown hook, then delete it.

Allocation is a pure function of the worktree's name, so removal frees nothing.
The block stays derivable from that name forever, and recreating the worktree
tomorrow lands on the identical ports. What removal is actually for is the
resources the setup hook created — containers, volumes, database schemas,
stray processes. Those are stack-specific, so tearing them down is
`pre-remove.sh`'s job; this script only sequences and guards it.

Nothing is deleted without --yes. Safety gates (dirty tree, commits that exist
only here, an unmerged branch, a stack still listening) block a removal unless
--force, which never applies to --all-reapable.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from allocate import (  # noqa: E402
    ManifestError, allocate, find_manifest, load_manifest,
)
from doctor import (  # noqa: E402
    base_ref, list_worktrees, port_holders, removal_blockers, worktree_state,
)

HOOK_NAME = "pre-remove.sh"


def repo_root(path: Path) -> Path:
    """The primary checkout, where worktree bookkeeping lives."""
    out = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    return Path(out).parent


def find_hook(worktree: Path, repo: Path) -> Path | None:
    """The worktree's own copy wins: it matches the stack that branch brought up."""
    for candidate in (worktree / HOOK_NAME, repo / HOOK_NAME):
        if candidate.is_file():
            return candidate
    return None


def plan(worktree: Path, manifest: dict, repo: Path, base: str | None) -> dict:
    allocation = allocate(worktree, manifest)
    holders = port_holders({int(v) for v in allocation["ports"].values()})
    state = worktree_state(worktree, base)

    # Hard blockers are facts about the removal itself, not about whether the
    # work is safe, so --force cannot override them.
    hard = []
    if allocation["is_primary"]:
        hard.append("this is the primary checkout; it is never removable")
    cwd = Path.cwd().resolve()
    if cwd == worktree or worktree in cwd.parents:
        hard.append("you are inside this worktree; cd out before removing it")

    hook = find_hook(worktree, repo)
    return {
        "worktree": str(worktree),
        "slug": allocation["slug"],
        "block": allocation["block"],
        "branch": state["branch"],
        "hook": str(hook) if hook else None,
        "hard": hard,
        "gates": removal_blockers(state, holders),
        "allocation": allocation,
    }


def run_hook(hook: Path, allocation: dict, worktree: Path) -> int:
    """Same contract post-init.sh gets, so teardown sees the values setup saw."""
    env = {
        **os.environ,
        **allocation["extra"],
        **{key: str(value) for key, value in allocation["ports"].items()},
    }
    return subprocess.run(
        ["bash", str(hook), str(worktree), allocation["slug"], str(allocation["block"])],
        cwd=str(worktree), env=env,
    ).returncode


def execute(item: dict, repo: Path, delete_branch: bool, force: bool) -> tuple[bool, list[str]]:
    worktree = Path(item["worktree"])
    steps: list[str] = []

    if item["hook"]:
        code = run_hook(Path(item["hook"]), item["allocation"], worktree)
        if code != 0 and not force:
            steps.append(f"{HOOK_NAME} exited {code}; worktree left in place")
            return False, steps
        steps.append(f"ran {HOOK_NAME}" if code == 0
                     else f"{HOOK_NAME} exited {code}; continued because --force")
    else:
        steps.append(f"no {HOOK_NAME} found; nothing stack-specific was torn down")

    args = ["git", "-C", str(repo), "worktree", "remove", str(worktree)]
    if force:
        args.append("--force")
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode != 0:
        steps.append(f"git worktree remove failed: {result.stderr.strip()}")
        return False, steps
    steps.append(f"removed {worktree}")

    if delete_branch and item["branch"]:
        flag = "-D" if force else "-d"
        deleted = subprocess.run(
            ["git", "-C", str(repo), "branch", flag, item["branch"]],
            capture_output=True, text=True,
        )
        steps.append(f"deleted branch {item['branch']}" if deleted.returncode == 0
                     else f"kept branch {item['branch']}: {deleted.stderr.strip()}")

    subprocess.run(["git", "-C", str(repo), "worktree", "prune"], capture_output=True)
    steps.append("pruned worktree metadata")
    return True, steps


def report(item: dict, applied: bool, ok: bool, steps: list[str]) -> None:
    print(f"{item['slug']}  block {item['block']}  {item['worktree']}")
    if item["branch"]:
        print(f"  branch: {item['branch']}")
    print(f"  hook:   {item['hook'] or f'none ({HOOK_NAME} not found)'}")
    for blocker in item["hard"]:
        print(f"  BLOCKED (not overridable): {blocker}")
    for gate in item["gates"]:
        print(f"  BLOCKED: {gate}")
    if not applied:
        if not item["hard"] and not item["gates"]:
            print("  would remove (re-run with --yes)")
        return
    for step in steps:
        print(f"  {'ok' if ok else '..'}: {step}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--worktree", help="worktree root to remove")
    target.add_argument("--all-reapable", action="store_true",
                        help="every worktree that passes all gates on its own")
    parser.add_argument("--repo", default=".", help="any path inside the repo (default: cwd)")
    parser.add_argument("--manifest", help="path to ports.manifest.json")
    parser.add_argument("--delete-branch", action="store_true",
                        help="also delete the worktree's branch")
    parser.add_argument("--force", action="store_true",
                        help="override the safety gates; single --worktree only")
    parser.add_argument("--yes", action="store_true",
                        help="actually do it; without this the plan is printed and nothing changes")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args()

    if args.force and args.all_reapable:
        print("error: --force does not apply to --all-reapable; remove those one at a time",
              file=sys.stderr)
        return 1

    try:
        anchor = Path(args.worktree or args.repo).resolve(strict=True)
        repo = repo_root(anchor)
        manifest_path = Path(args.manifest) if args.manifest else find_manifest(anchor)
        manifest = load_manifest(manifest_path)
        base = base_ref(repo)

        if args.worktree:
            items = [plan(anchor, manifest, repo, base)]
        else:
            items = [
                plan(worktree, manifest, repo, base)
                for worktree in list_worktrees(repo)
                if worktree.is_dir()
            ]
            items = [i for i in items if not i["hard"] and not i["gates"]]
    except (ManifestError, FileNotFoundError, subprocess.CalledProcessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if not items:
        print("nothing reapable" if args.all_reapable else "nothing to do")
        return 0

    results = []
    failed = False
    for item in items:
        blocked = bool(item["hard"]) or (bool(item["gates"]) and not args.force)
        applied = args.yes and not blocked
        ok, steps = execute(item, repo, args.delete_branch, args.force) if applied else (False, [])
        failed = failed or blocked or (applied and not ok)
        if args.format == "text":
            report(item, applied, ok, steps)
        results.append({
            "worktree": item["worktree"], "slug": item["slug"], "block": item["block"],
            "branch": item["branch"], "hook": item["hook"],
            "hard": item["hard"], "gates": item["gates"],
            "applied": applied, "ok": ok, "steps": steps,
        })

    if args.format == "json":
        print(json.dumps({"applied": args.yes, "removals": results}, indent=2))
    elif not args.yes:
        print("\ndry run: nothing was changed. Add --yes to apply.")

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
