#!/usr/bin/env bash
# Install the disk cleanup job on the laptop: script and systemd user units. Does not enable the timer.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
lib_dir="$HOME/.local/lib/disk-cleanup"
unit_dir="$HOME/.config/systemd/user"

for f in "$here/disk_cleanup.py" "$here/units/disk-cleanup.service" "$here/units/disk-cleanup.timer"; do
  if [ ! -f "$f" ]; then echo "install: missing $f" >&2; exit 1; fi
done

mkdir -p "$lib_dir" "$unit_dir"
cp "$here/disk_cleanup.py" "$lib_dir/"
cp "$here/units/disk-cleanup.service" "$here/units/disk-cleanup.timer" "$unit_dir/"
systemctl --user daemon-reload || echo "install: daemon-reload failed; run it after login" >&2

echo "next: python3 $lib_dir/disk_cleanup.py --dry-run"
echo "then: systemctl --user enable --now disk-cleanup.timer"
