#!/usr/bin/env bash
# Team-owned hook. The skill calls this after the worktree exists and its
# .env carries the allocated ports. Everything stack-specific belongs here —
# dependency install, secret hydration, codegen, initial build.
#
# The skill never edits this file after creating it. It is yours.
#
# Contract:
#   cwd          the new worktree root
#   $1           worktree root (absolute)
#   $2           slug
#   $3           block index
#   env          every allocated PORT_* and extra key is exported
#   exit non-zero  the skill reports setup as failed and stops
set -euo pipefail

WORKTREE_ROOT="$1"
SLUG="$2"
BLOCK="$3"

echo "post-init: $SLUG (block $BLOCK) at $WORKTREE_ROOT"

# --- replace everything below with your stack's setup -------------------------

# Dependencies
#   npm ci  /  pnpm install --frozen-lockfile  /  ./gradlew build  /  uv sync

# Secrets — fetch into the worktree's own env, never share a file across worktrees.
#   vault kv get -format=json secret/team/dev > ...

# Anything that must know the ports reads them from the environment, e.g.:
#   echo "server.port=${PORT_API}" >> config/local.properties

echo "post-init: nothing configured yet — edit $0"
