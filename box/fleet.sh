#!/bin/sh
# `fleet` on adi's PATH. The agents fleet starts in herdr panes run `fleet handoff`,
# `fleet escalate` and `fleet discover` from their worktrees, so every box target needs
# it. It runs the same install the nights run (boxlib.fleet_command): ~/TIG/fleet, which
# `deploy fleet` keeps at fleet main. uv is not on the box's non-interactive PATH, so
# its path is explicit. --project keeps the caller's cwd, which fleet reads.
exec "$HOME/.local/bin/uv" run --quiet --project "$HOME/TIG/fleet" fleet "$@"
