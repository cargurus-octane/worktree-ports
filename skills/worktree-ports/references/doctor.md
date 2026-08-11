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

## Reporting

State the failure predicate, the exact command that showed it, and what is left
open. Do not report "fixed" for anything you did not re-run doctor against.
