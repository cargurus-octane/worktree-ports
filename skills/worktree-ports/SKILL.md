---
name: worktree-ports
description: Gives a repo isolated parallel dev environments — one git worktree per ticket, each owning a deterministic block of ports so several stacks run at once without colliding. Use whenever the user asks to set up parallel worktrees, work on multiple branches or tickets at the same time, run more than one copy of the app locally, add worktree support to a repo, create a worktree for a ticket, or fix port conflicts and "address already in use" between branches. Also use for "why is my worktree on the wrong port", "which worktree owns port N", or "my .env has the wrong ports". Also use to delete a finished worktree, clean up after a merged ticket, or sweep a machine full of dead worktrees and orphaned containers. Subcommands - adopt (onboard a repo, generate its ports manifest and hooks), new (create a worktree and allocate its ports), doctor (diagnose stale env files, block collisions, busy ports, reapable worktrees), rm (tear one down through its teardown hook, then delete it), prune (sweep every worktree that holds nothing unique). Tracker-agnostic and stack-agnostic; the ticket key is just a naming string, so Jira, Linear, GitHub issues, or no tracker all work. Not for merging or syncing branches between worktrees.
argument-hint: "[adopt|new <ticket-key>|rm <ticket-key>|prune|doctor] (optional; defaults to routing on repo state)"
user_invocable: true
---

# worktree-ports

## What This Does

Lets one developer run several branches of the same repo at once, each with a
full working stack, by giving every git worktree its own deterministic block of
ports. The block is derived from the worktree's directory name, so the same
worktree yields the same ports on every machine with no shared registry, no
free-port scanning, and nothing to coordinate between teammates.

The deterministic work lives in `scripts/`. This skill owns the parts that
resist scripting: inferring a repo's services during `adopt`, reading messy
real-world state during `doctor`, and judging whether a worktree is really
finished during `rm`.

## When to Use

- "Set up worktrees for this repo" / "I want to work on two tickets at once"
- "Create a worktree for ABC-123"
- "Port 4010 is already in use" / "my two branches keep fighting"
- "Why is this worktree using the main checkout's ports?"
- "I'm done with ABC-123" / "clean up the worktrees I've finished with"

## When NOT to Use

- **Merging or propagating commits between worktrees.** This skill allocates,
  diagnoses, and tears down; it never touches branch content. `rm` deletes a
  worktree that is already finished — it will not land the work for you.
- **A repo that runs exactly one service with no local ports.** The scheme costs
  a manifest and two hooks; below roughly two ports it does not pay for itself.
- **Deploy or CI port assignment.** This is a local-development scheme. CI gets
  a fresh container per job and needs none of it.

## Core Model

Read this before running anything; every subcommand assumes it.

| Concept | Rule |
|---|---|
| Slug | Worktree directory basename, lowercased, non-alphanumerics to `-`. The one identifier that scopes ports, container project, and DB namespace. |
| Block | An index. Block `b` gets `base + b*stride + offset` in every pool. |
| Block 0 | Always the primary checkout (detected via `git rev-parse --git-dir` equal to `--git-common-dir`). Its ports are the familiar defaults, so muscle memory survives. |
| Blocks 1..modulus | Linked worktrees, assigned by hashing the slug. Never 0, so a worktree can never steal the primary's ports. |
| Stride | Ports reserved per worktree per pool. Leave headroom so a new service can be added later without reallocating anyone. |
| Manifest | `ports.manifest.json` at the repo root, committed. The only file a team edits. |
| Hooks | `post-init.sh` and `pre-remove.sh`, team-owned. Everything stack-specific, on the way in and on the way out. The skill creates them once and never edits them again. |

Ports live only in the generated env file. **Nothing hardcodes a port** — one
leaked literal and every worktree past the first breaks.

**Removal frees nothing.** The block is a pure function of the slug, so deleting
a worktree releases no reservation and unblocks no one; recreating the same name
lands on the identical ports. Cleanup exists for what `post-init.sh` created —
containers, volumes, schemas, stray processes — which is why `rm` is a hook call
first and a `git worktree remove` second.

## Trace Contract

Emit one record per subcommand run, so a failure is attributable:

```json
{"step": "adopt|new|rm|prune|doctor", "repo": "<path>", "slug": "<slug|null>",
 "block": "<int|null>", "result": "ok|blocked|failed",
 "evidence": ["<command run + what it showed>"], "unresolved": ["<what is still open>"]}
```

## Router

Resolve the manifest first: look for `ports.manifest.json` from cwd upward.

| Situation | Route |
|---|---|
| No manifest, or user asks to onboard a repo | `adopt` → load `references/adopt.md` |
| Manifest exists, user wants a worktree | `new` → the workflow below |
| Symptoms: wrong ports, conflicts, "already in use" | `doctor` → load `references/doctor.md` |
| User is finished with one worktree | `rm` → the workflow below |
| User wants dead worktrees swept generally | `prune` → the workflow below |

### `new <ticket-key>`

The ticket key is a naming string only. Never call a tracker API; if the user
wants a descriptive suffix, ask for it rather than looking it up.

1. **Derive the path.** Name is `<prefix><ticket-key>` lowercased, e.g.
   `wt-abc-123`; prefix comes from the manifest's `worktree.prefix`, else `wt-`.
   Place it in `<repo-root>/<worktree.dir>/<name>`, where `worktree.dir`
   defaults to `.worktrees`. `dir` is resolved relative to the repo root, so
   `".."` gives the old sibling layout. Only the leaf name feeds the hash, so
   moving the directory does not move anyone's ports.
   Before the first worktree lands in an in-repo `dir`, confirm it is ignored —
   `git check-ignore -q <dir>` — and add it to `.gitignore` if not. An
   unignored `.worktrees/` shows up as untracked content in every `git status`
   and can be swept by `git clean -xdff`.
2. **Branch from an updated base.** `git fetch origin`, then create the worktree
   off `origin/<default-branch>` — not off whatever the current checkout has.
3. **Create it.** `git worktree add <path> -b <branch> origin/<default-branch>`
4. **Allocate and write, in one pipe** — do not build `--force` flags by hand,
   because unquoted expansion word-splits in bash but not zsh and the zsh
   failure is silent:
   ```
   python3 ${CLAUDE_PLUGIN_ROOT}/skills/worktree-ports/scripts/allocate.py --worktree <path> \
     | python3 ${CLAUDE_PLUGIN_ROOT}/skills/worktree-ports/scripts/write_env.py --from-allocation -
   ```
5. **Run the hook** if `post-init.sh` exists, from the worktree root, with the
   allocated values exported and `<path> <slug> <block>` as arguments. A nonzero
   exit is a failed setup — report it, do not press on.
6. **Report the block** as a table of service → port, and name the env file. Do
   not claim the stack runs; you have not started it.

### `rm <ticket-key>`

Deletion is the one irreversible thing this skill does. Every step below exists
to keep it from eating work.

1. **Resolve the path** the same way `new` derives it, and confirm the worktree
   is the one the user means by naming its branch back to them.
2. **Dry-run first.** `remove.py` without `--yes` changes nothing and prints the
   gates:
   ```
   python3 ${CLAUDE_PLUGIN_ROOT}/skills/worktree-ports/scripts/remove.py --worktree <path>
   ```
3. **Read the gates out loud** if any fired — uncommitted changes, commits that
   exist only here, an unmerged branch, a stack still listening. Each one means
   the user is about to lose something. Hand them back and ask; do not reach for
   `--force` on their behalf.
4. **Apply** with `--yes`, plus `--delete-branch` when the branch is finished too.
   The script runs `pre-remove.sh` before deleting anything, and aborts the
   removal if that hook fails — a failed teardown that still deleted the
   directory would strand containers no one can find.
5. **Report** what the hook tore down and what survived, especially a branch kept
   because it was not merged.

`--force` overrides the gates for a single worktree. It never applies to
`prune`, and it is the user's call, never yours.

### `prune`

The batch form: every worktree that passes all gates on its own.

1. `doctor` first — `REAPABLE` findings are the candidate list, and doctor is
   read-only.
2. Dry-run the sweep, then show the user the full list before applying:
   ```
   python3 ${CLAUDE_PLUGIN_ROOT}/skills/worktree-ports/scripts/remove.py --all-reapable
   ```
3. Apply with `--yes` only after they have seen exactly which worktrees are in
   the list. A worktree can be reapable and still be one someone is mid-thought
   on.

## Anti-patterns

- **Do not scan for a free port.** It destroys reproducibility — the same
  worktree gets different ports on different machines, and the manifest stops
  being the source of truth.
- **Do not hand-edit ports in an env file.** The next allocation overwrites
  them, so the edit reads as a mysterious regression. Change the manifest.
- **Do not reuse a block to "save ports".** Ports are free; a collision costs an
  afternoon.
- **Do not copy another repo's manifest wholesale.** Bases and strides must suit
  that team's services, and a wrong stride collides silently at block 2.
- **Do not add tracker, cloud, or stack specifics to the manifest or scripts.**
  They belong in the hooks, which the team owns.
- **Do not `rm -rf` a worktree directory.** It skips teardown, so the containers,
  volumes, and schemas survive with nothing left pointing at them, and git keeps
  the worktree registered until someone runs `git worktree prune`.
- **Do not reach for `--force` to make a gate go away.** Every gate names work
  that only exists in that worktree. Hand it to the user instead.
- **Do not delete a worktree to "free its ports".** Nothing is freed; the block
  belongs to the name, not to the directory.

## Verification

A subcommand is done only when:

- `adopt` — `allocate.py` succeeds against the new manifest, and `doctor.py`
  reports zero errors for the repo.
- `new` — the env file exists and contains every `PORT_*` key from the manifest,
  and `doctor.py` reports no `STALE_ENV` or `BLOCK_COLLIDE` for the new worktree.
- `rm` — the hook exited zero, the directory is gone, `git worktree list` no
  longer shows it, and any branch left behind was named with the reason.
- `prune` — the user saw the candidate list before it ran, and `doctor` reports
  no `MISSING_WORKTREE` afterward.
- `doctor` — every finding is either resolved or explicitly handed back with the
  reason it cannot be.

`PORT_BUSY` on a worktree whose stack is running is expected, not a failure.
