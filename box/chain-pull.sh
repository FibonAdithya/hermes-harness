#!/usr/bin/env bash
# Deploy chain's main to the box when it moves (owner decision 2026-12-21; spec
# docs/ai/specs/2026-12-21-chain-pull-design.md). The deploy itself is the gated
# verb's deploy_chain (make setup, make check, rollback, stamp, chaind restart); this
# script only decides when to run it.
#
# A sha the verb refused is written to chain-pull-failed.sha, reported once (this
# unit fails, and job watch reports the failed timer) and not tried again until
# main moves. A refusal because another deploy holds the lock, or because main moved
# between this fetch and the verb's, is retried next tick.
# CHAIN_DIR and CHAIN_PULL_VERB exist for the tests.
set -euo pipefail
chain="${CHAIN_DIR:-$HOME/chain}"
verb="${CHAIN_PULL_VERB:-$HOME/TIG/hermes-harness/box/verbs/deploy}"
share="$HOME/.local/share"
stamp="$share/chain-deployed.sha"
failed="$share/chain-pull-failed.sha"

git -C "$chain" fetch -q origin
want=$(git -C "$chain" rev-parse origin/main)

if [ "$(cat "$stamp" 2>/dev/null)" = "$want" ]; then
  exit 0
fi
if [ "$(cat "$failed" 2>/dev/null)" = "$want" ]; then
  echo "chain ${want:0:12} failed to deploy before; waiting for main to move"
  exit 0
fi

rc=0
out=$(printf '{"target": "chain", "sha": "%s"}' "$want" | "$verb") || rc=$?
if [ "$rc" -eq 0 ]; then
  rm -f "$failed"
  echo "deployed chain ${want:0:12}: $out"
  exit 0
fi
if [ "$out" = '{"error": "a deploy is already running"}' ]; then
  echo "another deploy is running; chain ${want:0:12} is tried next tick"
  exit 0
fi
case "$out" in
  '{"error": "main is at '*)
    echo "main moved during the deploy; the new main is tried next tick: $out"
    exit 0 ;;
esac
mkdir -p "$share"
printf '%s\n' "$want" > "$failed"
echo "chain ${want:0:12} was not deployed: $out" >&2
exit 1
