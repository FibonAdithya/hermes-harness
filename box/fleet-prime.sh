#!/usr/bin/env bash
# Usage, in a fleet target's checkout: fleet-prime.sh <base> <command...>
#
# Fill the box's offline package caches from origin/<base>, then exec <command> (fleet).
# Agents install offline, because their role prompts forbid network use, so they rely on
# ~/.cache/uv and ~/.npm. A lockfile change on <base> therefore breaks every task until
# the caches hold the new packages, so we fill them at the start of every night.
#
# We install in a throwaway detached worktree at origin/<base>, so the checkout fleet runs
# in is left as it is. A fill that fails is reported in the night log and fleet still
# starts, because the caches may already hold everything from an earlier night.
set -uo pipefail
base="$1"; shift
uv="$HOME/.local/bin/uv"   # uv is not on the box's non-interactive PATH
warn() { echo "fleet-prime: $*" >&2; }

prime() {
  git fetch -q origin "$base" 2>/dev/null || { warn "git fetch origin $base failed; caches not filled"; return; }
  local tmp tree
  tmp="$(mktemp -d)" || { warn "mktemp failed; caches not filled"; return; }
  tree="$tmp/tree"
  if ! git worktree add -q --detach "$tree" "origin/$base" 2>/dev/null; then
    warn "git worktree add at origin/$base failed; caches not filled"
    rm -rf "$tmp"
    return
  fi
  (
    cd "$tree" || exit 0
    if [ -f uv.lock ]; then
      "$uv" sync --locked --quiet || warn "uv sync --locked failed at origin/$base"
    fi
    find . -maxdepth 2 -name package-lock.json | sort | while read -r lock; do
      dir="$(dirname "$lock")"
      npm --prefix "$dir" ci --ignore-scripts --no-audit --no-fund >/dev/null \
        || warn "npm ci in $dir failed at origin/$base"
    done
  )
  git worktree remove --force "$tree" 2>/dev/null || warn "could not remove the worktree $tree"
  rm -rf "$tmp"
}

prime
exec "$@"
