#!/usr/bin/env bash
# Team-owned teardown hook, the mirror of post-init.sh. The skill calls this
# immediately before the worktree directory is deleted. Everything the setup
# hook created belongs here — containers, volumes, database schemas, background
# processes.
#
# The skill never edits this file after creating it. It is yours.
#
# Contract:
#   cwd            the worktree root, still intact — compose files, manifests,
#                  and the generated env file are all still readable
#   $1             worktree root (absolute)
#   $2             slug
#   $3             block index
#   env            every allocated PORT_* and extra key is exported, with the
#                  same values post-init.sh saw
#   exit non-zero  removal is aborted and the worktree is left in place
#
# Two rules that matter more than they look:
#
#   1. Make it idempotent. It runs against half-torn-down state more often than
#      it runs against a clean stack.
#   2. Scope every command to this worktree. COMPOSE_PROJECT_NAME and the DB
#      namespace are exported for exactly that reason. A teardown that reaches
#      past its own slug will take out a teammate's running stack, or the
#      primary checkout's.
set -euo pipefail

WORKTREE_ROOT="$1"
SLUG="$2"
BLOCK="$3"

echo "pre-remove: $SLUG (block $BLOCK) at $WORKTREE_ROOT"

# --- replace everything below with your stack's teardown ----------------------

# Containers and volumes — the project name is what scopes this to one worktree,
# so it must match what post-init.sh brought up.
#   docker compose down --volumes --remove-orphans

# Databases — drop the namespace this worktree owned, not the shared instance.
#   psql -c "DROP SCHEMA IF EXISTS ${DB_SCHEMA:-$SLUG} CASCADE"

# Stray processes that outlived the stack, matched on this worktree's own ports.
#   lsof -ti "tcp:${PORT_WEB}" | xargs -r kill

echo "pre-remove: nothing configured yet — edit $0"
