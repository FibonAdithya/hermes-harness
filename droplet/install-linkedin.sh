#!/usr/bin/env bash
# Install the weekly LinkedIn script and the linkedin-post-notes skill on the droplet, as the
# `hermes` user. Safe to re-run. It copies files only and does not touch Hermes config or cron.
# Manual steps are in runbooks/content.md, section "LinkedIn analytics".
set -euo pipefail

repo="$HOME/hermes-harness"
scripts="$HOME/.hermes/scripts"
skills="$HOME/.hermes/skills/content"

for f in droplet/linkedin-weekly.py droplet/skills/linkedin-post-notes; do
  if [ ! -e "$repo/$f" ]; then
    echo "FATAL: $repo/$f is missing; pull a hermes-harness checkout that includes it" >&2
    exit 1
  fi
done

mkdir -p "$scripts" "$skills"

# A copy, not a symlink: Hermes refuses --script paths outside ~/.hermes/scripts.
install -m 644 "$repo/droplet/linkedin-weekly.py" "$scripts/linkedin-weekly.py"
echo "installed $scripts/linkedin-weekly.py"

rm -rf "${skills:?}/linkedin-post-notes"
cp -R "$repo/droplet/skills/linkedin-post-notes" "$skills/linkedin-post-notes"
echo "installed $skills/linkedin-post-notes"

echo "Remaining manual steps: see $repo/runbooks/content.md"
