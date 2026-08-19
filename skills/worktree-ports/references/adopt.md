# adopt — onboard a repo

Goal: produce a committed `ports.manifest.json` and `post-init.sh` /
`pre-remove.sh` skeletons that fit *this* repo. The output is the team's, not a
copy of someone else's.

Do not skip the inference step and paste the template. A wrong stride does not
fail loudly — it collides at block 2, weeks later, on someone else's machine.

## 1. Inventory the ports the repo actually binds

Read, do not guess. Look for every one of these that exists:

| Source | What to extract |
|---|---|
| `docker-compose*.yml` | `ports:` mappings — the host side is what you allocate |
| `package.json` | `scripts` with `--port`, `-p`, `PORT=` |
| `application*.yml` / `.properties` | `server.port`, management/actuator ports |
| `*.tf`, `Procfile`, `Makefile`, `justfile` | local run targets |
| `.env*`, `.env.example` | existing `*PORT*` keys — these are the names to keep |
| `settings.py`, `manage.py`, `main.go`, `vite.config.*` | dev server defaults |

Also grep for hardcoded literals: `grep -rnE ':(3[0-9]{3}|4[0-9]{3}|5[0-9]{3}|8[0-9]{3})' --include='*.ts' --include='*.py' --include='*.java' --include='*.go'`

Hardcoded ports are the single biggest blocker to adoption. List them for the
user — each one must move to an env read before the scheme works. Do not
silently fix them; that is a code change the team should own and review.

## 2. Propose pools

Group services that sit in the same numeric neighborhood into one pool. Two or
three pools is normal: app services, then infrastructure (db, cache, queue),
then anything with a fixed conventional port.

For each pool choose:

- **base** — where block 0 sits. Use the repo's existing defaults so the primary
  checkout keeps the ports everyone already knows.
- **stride** — count of services, plus headroom. Recommend `services + 2`. State
  the headroom reasoning out loud; teams under-set this.
- **modulus** — 89 is a good default (89 concurrent worktrees, comfortably
  inside a 16-bit range for typical bases). Lower it only if a pool's span
  collides with a port range the team already uses.

Validate the arithmetic by running `allocate.py`; it rejects overlapping pools,
offsets that exceed the stride, and spans past 65535.

## 3. Confirm before writing

Show the user the block-0 and one sample linked-worktree allocation side by
side, and confirm two things explicitly:

1. Block 0 matches the ports they use today.
2. No pool range collides with something else on their machines (company VPN
   tools, a shared database, another repo's stack).

## 4. Write the files

- `ports.manifest.json` at the repo root — committed.
- `post-init.sh` at the repo root — committed, executable, skeleton only.
  Move the repo's existing local-setup steps into it if there is an obvious
  existing script; otherwise leave the TODO comments and say so.
- `pre-remove.sh` at the repo root — committed, executable, skeleton only. It
  undoes `post-init.sh`, so fill it in from what you just put there: every
  container, volume, schema, or daemon that setup creates needs a line here, or
  it outlives every worktree that ever existed. Say which teardown lines you
  inferred and which the team must write. Scope each one to the slug.
- Add the env file to `.gitignore` if it is not already ignored. **Check first**
  — if the repo commits its env file, stop and raise it, because per-worktree
  env files cannot be committed and that is a real conflict with their workflow.
- Ignore the worktree directory. New worktrees default to `<repo-root>/.worktrees/`
  (`worktree.dir` in the manifest), which git does *not* ignore on its own, so
  add `/.worktrees/` to `.gitignore`. Then exclude it anywhere else the repo
  walks its own tree, because each worktree is a full second copy of the source:
  `.dockerignore` (build context), test/lint/format globs, watchers, and
  `tsconfig` / IDE index excludes. Report which of these you added and which the
  team must add themselves.
- If the repo's tooling cannot be told to skip a subdirectory, set
  `worktree.dir` to `".."` for the old sibling layout instead, and say why.

## 5. Document it where the team will actually look

Add a short section to the repo's README (or `AGENTS.md`/`CLAUDE.md` if one
exists) covering: how to create a worktree, how to tear one down (and that
`rm -rf` on the directory strands its containers), that ports come from the env
file and must never be hardcoded, and the stale-env symptom from
`references/doctor.md`. Keep it under 20 lines and link the manifest.

## 6. Verify

Run `allocate.py` against the primary checkout and confirm block 0 reproduces
today's ports exactly. Then `doctor.py` and confirm zero errors. Report both.
