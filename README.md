# worktree-ports

Run several branches of the same repo at once, each with a full working stack.

Every git worktree owns a deterministic block of ports derived from its
directory name. Same worktree name, same ports, on every machine — no shared
registry, no free-port scanning, nothing to coordinate.

This does not make any single feature faster. It removes the serialization:
one person can have several branches live simultaneously, which is what makes
concurrent agent sessions practical.

## Install

```
/plugin marketplace add cargurus-octane/worktree-ports
/plugin install worktree-ports@worktree-ports
```

Then, in the repo you want to onboard:

```
/worktree-ports adopt
```

That inspects the repo, proposes a port layout, and writes three committed
files:

- `ports.manifest.json` — the port layout. The only file you edit.
- `post-init.sh` — your setup hook. Dependencies, secrets, codegen.
- `pre-remove.sh` — your teardown hook. Containers, volumes, schemas.

Both hooks are yours; the skill creates them once and never touches them again.

After that: `/worktree-ports new ABC-123`, `/worktree-ports rm ABC-123` when the
ticket ships, and `/worktree-ports doctor` when something looks wrong.

New worktrees land in `<repo-root>/.worktrees/<name>`, git-ignored. Change
`worktree.dir` in the manifest to put them elsewhere — `".."` restores the
sibling-of-the-checkout layout. Only the directory's leaf name feeds the port
hash, so moving the directory never moves anyone's ports.

## How allocation works

Block `b` gets `base + b*stride + offset` in each pool.

- **Block 0 is always the primary checkout**, detected by comparing
  `git rev-parse --git-dir` to `--git-common-dir`. It keeps the well-known
  ports, so existing bookmarks and muscle memory survive.
- **Linked worktrees get blocks 1..modulus**, from a SHA-1 hash of the slug, so
  they can never take the primary's ports.
- **Stride is per-worktree headroom.** Set it above your service count so a new
  service can be added later without reallocating every worktree.

```
$ python3 skills/worktree-ports/scripts/allocate.py --worktree ../wt-abc-123 --format env
COMPOSE_PROJECT_NAME=wt-abc-123
WORKTREE_SLUG=wt-abc-123
DB_SCHEMA=wt_abc_123
PORT_API=4126
PORT_WEB=4125
```

## Cleanup

`/worktree-ports rm ABC-123` runs `pre-remove.sh`, then deletes the worktree.
`/worktree-ports prune` does it for every worktree that holds nothing unique.

Removal frees no ports. The block is a pure function of the name, so nothing is
released and recreating `wt-abc-123` tomorrow lands on the identical ports.
Cleanup is entirely about what your setup hook created — which is why deleting a
worktree with `rm -rf` is the wrong move: the containers, volumes, and schemas
survive with nothing left pointing at them.

Nothing is deleted without `--yes`, and four gates block a removal first:
uncommitted changes, commits that exist only on that branch, a branch that is
not merged, and a stack still listening on the block. `--force` overrides them
for a single worktree, never for a sweep.

## The one rule

**Ports live only in the generated env file. Nothing hardcodes a port.** One
leaked literal and every worktree past the first breaks. `adopt` greps for
hardcoded literals and reports them, but moving them to env reads is a code
change your team owns.

## Tracker-agnostic

The ticket key is a naming string. Jira `ABC-123`, Linear `TEAM-45`, a GitHub
issue number, or a plain description all work. Nothing calls a tracker API.

## Known limits

- **Hash collisions are possible.** With the default modulus of 89, a collision
  becomes likely somewhere around a dozen concurrent worktrees. `doctor`
  detects it; `allocate.py --block N` is the escape hatch.
- **Only host ports are allocated.** Container-internal ports are untouched.
- **Local development only.** CI gets a fresh container per job and needs none
  of this.

## Scripts

Usable directly, without the skill:

| Script | Purpose |
|---|---|
| `allocate.py` | slug → block → ports. Writes nothing. |
| `write_env.py` | Applies an allocation. `--force` overwrites derived keys, `--ensure` preserves hand-set ones, so re-running is safe. |
| `doctor.py` | Stale env files, block collisions, busy ports, reapable worktrees. Nonzero exit on error-severity findings. |
| `remove.py` | Teardown hook, then `git worktree remove`. Dry-run unless `--yes`; `--all-reapable` sweeps. |
