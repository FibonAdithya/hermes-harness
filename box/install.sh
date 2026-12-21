#!/usr/bin/env bash
# Install or refresh the box side of hermes-harness. Idempotent. Runs as adi.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bin="$HOME/.local/bin"; units="$HOME/.config/systemd/user"
mkdir -p "$bin" "$units" "$HOME/nights"
ln -sfn "$here/dispatch" "$bin/dispatch"
ln -sfn "$here/run-night.sh" "$bin/run-night.sh"
ln -sfn "$here/fleet.sh" "$bin/fleet"
ln -sfn "$here/../executor/run-task.sh" "$bin/run-task.sh"
chmod +x "$here/dispatch" "$here/run-night.sh" "$here/fleet.sh" "$here/../executor/run-task.sh"
cp "$here"/units/*.service "$here"/units/*.timer "$units/"
[ -f "$HOME/nights/config.toml" ] || cp "$here/night-config.example.toml" "$HOME/nights/config.toml"
mkdir -p "$HOME/.config/chain"
[ -f "$HOME/.config/chain/config.toml" ] || cp "$here/chain-config.example.toml" "$HOME/.config/chain/config.toml"
systemctl --user daemon-reload
# chaind is a service, not a timer: enable it once the chain checkout is set up.
if [ -x "$HOME/chain/.venv/bin/chaind" ]; then
  systemctl --user enable --now chaind.service || echo "chaind failed to start; see journalctl --user -u chaind" >&2
else
  echo "chaind not set up: re-run provision.sh after gh auth login, or clone FibonAdithya/chain to ~/chain and run make setup there, then re-run install.sh"
fi
# The executor image follows the Dockerfile: rebuild when its content changed
# since the last install, so a merged Dockerfile change deploys like a verb.
stamp="$HOME/.local/share/hermes-exec.dockerfile.sha"
want="$(sha256sum "$here/../executor/Dockerfile" | cut -d" " -f1)"
if [ "$(cat "$stamp" 2>/dev/null)" != "$want" ]; then
  if docker build -q -t hermes-exec:latest -f "$here/../executor/Dockerfile" "$here/../executor" >/dev/null; then
    mkdir -p "$(dirname "$stamp")"; printf '%s' "$want" > "$stamp"; echo "rebuilt hermes-exec:latest"
  else
    echo "docker build of hermes-exec failed" >&2; exit 1
  fi
fi
# The wiki CLI: uv is not on the box's non-interactive PATH, so its path is explicit.
uv="${UV:-$HOME/.local/bin/uv}"
(cd "$here/../wiki" && "$uv" sync --no-dev -q)
ln -sfn "$here/../wiki/.venv/bin/hermes-wiki" "$bin/hermes-wiki"
wikicfg="$HOME/.config/hermes-wiki/config.json"
if [ ! -f "$wikicfg" ]; then
  mkdir -p "$(dirname "$wikicfg")"
  WIKI_GH="$(command -v gh || echo /usr/bin/gh)" python3 -c '
import json, os
home = os.environ["HOME"]
print(json.dumps({
    "root": home + "/TIG/hermes-wiki-public", "source": "claude-box", "public_only": True,
    "pull": False, "bin": home + "/.local/bin/hermes-wiki", "gh": os.environ["WIKI_GH"],
    "claude": "/usr/local/bin/claude"}, indent=2))' > "$wikicfg"
fi
# herdr learns a Claude agent's session id only from its SessionStart hook in
# ~/.claude/settings.json, and fleet finds each agent's transcript, and so its spend,
# by that id. The hook was once lost when settings.json was rewritten, and every fleet
# agent then read as free, so every install registers it again. `herdr integration
# status` checks only the hook script, not the settings entry, so it cannot tell.
herdr="$HOME/.local/bin/herdr"
if [ -x "$herdr" ]; then
  "$herdr" integration install claude >/dev/null || echo "herdr integration install claude failed; fleet will read agent spend as zero" >&2
else
  echo "herdr not installed at $herdr: fleet agents cannot run on this box" >&2
fi
# Timers are installed but never enabled here. Enabling is the owner's act after the dry night.
echo "installed verbs: $(cd "$here/verbs" && printf "%s " *)"
