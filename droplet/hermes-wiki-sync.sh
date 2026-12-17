#!/usr/bin/env bash
# Pull, commit and push the Hermes wiki every 15 minutes (hermes-wiki-sync.timer).
# Invoked through the ~/.local/bin symlink; the git logic lives in
# wiki-git-sync.sh next to this file and runs inside the sandbox container, with the
# repo's wiki/ package mounted read-only for the index generator.
#
# Failed runs are counted in $HOME/.hermes/state/wiki-sync-failing. The owner gets
# one Telegram alert per failing streak (through remind-owner.sh next to this file):
# at once when the container exits 3 (rebase conflict or rebase in progress: only a
# person can fix it), else at the 4th failed run in a row. The first good run after
# an alert sends a "recovered" message. stdout, stderr and the exit status are the
# container's (or 1 when the wiki repo is missing), whatever the alert does.
set -euo pipefail

here="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
SBX="$HOME/.hermes/sandboxes/docker/default/home"
state_dir="$HOME/.hermes/state"
state="$state_dir/wiki-sync-failing"
alert_after=4

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
out="$tmp/out"
err="$tmp/err"

if [ ! -d "$SBX/hermes-wiki/.git" ]; then
  : > "$out"
  echo "FATAL: wiki repo missing at $SBX/hermes-wiki" > "$err"
  rc=1
else
  rc=0
  docker run --rm \
    -v "$SBX:/root" \
    -v "$here/wiki-git-sync.sh:/opt/wiki-git-sync.sh:ro" \
    -v "$here/../wiki:/opt/wiki:ro" \
    -e HOME=/root \
    -e PYTHONPATH=/opt/wiki \
    hermes-sandbox:latest \
    bash /opt/wiki-git-sync.sh /root/hermes-wiki >"$out" 2>"$err" || rc=$?
fi

# Print a file byte for byte with builtins, so that this shell is the process that
# writes it. journald finds a line's unit from the cgroup of the process that wrote
# the line. In a user unit a writer that has already exited (cat, tee) gets no unit,
# so its lines are missing from `journalctl --user -u hermes-wiki-sync`. This shell
# is the unit's main process, and its lines keep the unit.
emit() {
  local line
  while IFS= read -r line; do printf '%s\n' "$line"; done < "$1"
  printf '%s' "$line" # a last line that has no newline
}
emit "$out"
emit "$err" >&2

# Send a message to the owner; returns remind-owner's status. Its stdout goes to
# stderr so the run's stdout stays the container's. The unit's PATH lacks hermes.
remind() {
  local r=0
  PATH="$HOME/.local/bin:$PATH" "$here/remind-owner.sh" 1m "wiki sync" <<<"$1" >&2 || r=$?
  return "$r"
}

# State file: "count first alerted" on one line (first is an epoch second).
count=0 first="" alerted=0
if [ -f "$state" ]; then
  read -r count first alerted < "$state" || true
  [[ "$count" =~ ^[0-9]+$ ]] || count=0
  [[ "$first" =~ ^[0-9]+$ ]] || first=""
  [ "$alerted" = 1 ] || alerted=0
fi

if [ "$rc" -eq 0 ]; then
  if [ -f "$state" ]; then
    rm -f "$state"
    if [ "$alerted" = 1 ]; then
      remind "Wiki sync on the droplet recovered after $count failed run(s)." \
        || echo "hermes-wiki-sync: recovery message not sent" >&2
    fi
  fi
  exit 0
fi

count=$((count + 1))
[ -n "$first" ] || first=$(date -u +%s)

if [ "$alerted" != 1 ] && { [ "$rc" -eq 3 ] || [ "$count" -ge "$alert_after" ]; }; then
  fatal=$(cat "$out" "$err" | grep -E '^FATAL:' | tail -n 1 || true)
  [ -n "$fatal" ] || fatal="exit status $rc"
  conflicts=$(cat "$out" "$err" | grep -E '^CONFLICT' || true)
  msg="Wiki sync on the droplet is failing: $fatal"
  if [ -n "$conflicts" ]; then
    n=$(printf '%s\n' "$conflicts" | wc -l)
    # A here-string, not `printf | head`: head stops reading after 10 lines, so with
    # more CONFLICT lines than a pipe holds (64 KB) printf would die of SIGPIPE and,
    # under pipefail and -e, end this script before the alert and the state write.
    msg+=$'\n'$(head -n 10 <<<"$conflicts")
    [ "$n" -le 10 ] || msg+=$'\n'"(+$((n - 10)) more)"
  fi
  msg+=$'\n'"failed runs: $count, first at $(date -u -d "@$first" '+%Y-%m-%d %H:%M UTC')"
  msg+=$'\n''See runbooks/wiki.md, "Sync fails".'
  if remind "$msg"; then
    alerted=1
  else
    echo "hermes-wiki-sync: alert not sent; will retry on the next failed run" >&2
  fi
fi

{ mkdir -p "$state_dir" && printf '%s %s %s\n' "$count" "$first" "$alerted" > "$state.tmp" \
    && mv -f "$state.tmp" "$state"; } \
  || echo "hermes-wiki-sync: cannot write $state" >&2
exit "$rc"
