# doctor — diagnose allocation state

Run the script first; interpret second. It reports facts, you resolve them.

```
python3 ${CLAUDE_PLUGIN_ROOT}/skills/worktree-ports/scripts/doctor.py --repo <path>
```

Exit is nonzero when any `error`-severity finding exists.

## Findings

### `STALE_ENV` — error

The env file disagrees with the computed block. **This is the most common
failure and the most misleading**, because everything looks fine until two
stacks bind the same port and the second one dies with a message that names
neither worktree.

The usual cause: setup ran before the directory was linked as a worktree, so it
was detected as a primary checkout and handed block 0. A linked worktree
showing the *primary's defaults* is this, essentially every time.

Fix by rewriting the derived keys — never by hand-editing:

```
python3 .../allocate.py --worktree <path> | python3 .../write_env.py --from-allocation -
```

Then restart anything already running in that worktree; a process that read the
old value keeps holding the old port.

### `BLOCK_COLLIDE` — error

Two worktrees hashed to the same block. Possible by birthday collision — with
89 blocks it becomes likely somewhere around a dozen simultaneous worktrees,
so treat it as expected-but-rare rather than a bug.

Fix: re-allocate one of them onto a free index and write it:

```
python3 .../allocate.py --worktree <path> --block <free> | python3 .../write_env.py --from-allocation -
```

Pick the free index from the blocks doctor already listed. Renaming the
worktree also works and is preferable if the name was arbitrary, since it keeps
the allocation purely derived rather than pinned.

### `MISSING_KEYS` — warn

The manifest gained a service since this worktree was set up. Re-run allocation;
no other action needed. Expected after anyone adds a service.

### `NO_ENV` — warn

Allocation never ran here. Normal for a freshly-linked worktree; run `new`'s
allocation step. Not normal for one someone is actively using — ask before
writing, in case they keep the env file somewhere non-standard.

### `PORT_BUSY` — info

Something is listening. **Expected** when that worktree's stack is running, and
is the single most likely finding to be misread as a problem. Only act when the
holder is not the worktree's own stack — then identify it before killing
anything, because on a developer machine a mapped port frequently belongs to a
container runtime or VPN client whose death is disruptive.

### `MISSING_WORKTREE` — warn

Git has a registered worktree whose directory is gone. `git worktree prune`.

Worth one question before you prune: if the directory was deleted by hand rather
than through `rm`, its teardown hook never ran, and its containers, volumes, and
schemas are still there under a slug nothing points at any more. Pruning the git
metadata hides the only remaining evidence. Check for orphans first.

### `REAPABLE` — info

The worktree holds nothing that would be lost: the tree is clean, no commit on
its branch exists only here, and nothing is listening on its ports. It is safe
to tear down with `rm`, and it is what `prune` sweeps.

Two ways a branch qualifies, and the second is a judgment call worth knowing
about:

- **Merged** — the branch tip is an ancestor of `origin/HEAD` (falling back to
  `origin/main`, `origin/master`, `main`, `master`). Unambiguous.
- **Upstream gone** — the branch had a remote branch and the remote deleted it,
  which is what GitHub-style hosts do after a merge. A squash merge leaves no
  ancestry at all, so this is the *only* signal that ever clears a squash-merged
  branch. The inference is that work which reached the remote is not local-only.
  It is right almost always, and wrong if someone force-deleted an unmerged
  remote branch. `remove.py` still refuses on a dirty tree either way.

`REAPABLE` is informational and never blocks. It is a suggestion, not a verdict —
a worktree can be perfectly reapable and still be one the user is mid-thought on,
so show the list before removing anything.

## Reporting

State the failure predicate, the exact command that showed it, and what is left
open. Do not report "fixed" for anything you did not re-run doctor against.
