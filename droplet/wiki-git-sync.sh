#!/usr/bin/env bash
# Snapshot the wiki working tree, rebase onto origin/main, regenerate the indexes, push.
# Runs inside the hermes-sandbox container (git credentials live in its home; the wiki
# package is mounted at /opt/wiki and found through PYTHONPATH). Argument: repo dir.
# Once HEAD holds a generated subindex (indexes/index-<tag>.md), local edits to index.md
# and the subindexes are discarded and the run commits regenerated ones after the pull.
# If generation fails the pages are still pushed, and the run exits 1.
# Never force-pushes; on a rebase conflict it aborts and leaves the snapshot
# commit local so the next run can retry once the conflict is resolved.
# Exit 3: only a person can fix it (rebase conflict, rebase or merge in progress);
# exit 1: anything else, which the next run may get past on its own.
set -euo pipefail

cd "${1:?usage: wiki-git-sync.sh <repo dir>}"
repo=$PWD
# The name of a generated subindex, the same rule as hermes_wiki.indexes. Any other file in
# indexes/ (index-My_Notes.md, index-café.md, ...) is an ordinary page.
subindex_re='indexes/index-[a-z0-9-]+\.md'

# The generated indexes are on once HEAD holds a subindex (the migration commit adds them).
# A substitution, not `| grep -q`: grep -q stops reading early, and pipefail would turn
# git's SIGPIPE into "off".
indexes_on() {
  [ -n "$(git ls-tree -z --name-only HEAD indexes/ | LC_ALL=C grep -zxE "$subindex_re" | tr -d '\0')" ]
}

in_progress() {
  local p
  for p in rebase-merge rebase-apply MERGE_HEAD; do
    [ -e "$(git rev-parse --git-path "$p")" ] && return 0
  done
  return 1
}

# Someone (the owner, or a killed run) is mid-rebase or mid-merge: committing now would
# snapshot conflict markers, and aborting would throw the snapshot away. Leave it alone.
if in_progress; then
  echo "FATAL: rebase or merge in progress; finish or abort it by hand, not pushed" >&2
  exit 3
fi

# Generated files: only the todo commands, the nightly job and the laptop's `hermes-wiki linkedin`
# write them, through GitHub.
# A local edit (including a deletion) would be snapshotted and pushed over the generated
# copy, so restore them from HEAD first. A local copy that HEAD lacks (untracked or newly
# staged) would be pushed as if generated, so remove it.
linkedin_re='linkedin/(snapshots-[0-9]{4}\.jsonl|performance\.md)'
# As for generated_paths below: names in HEAD, in the index or in the working tree.
mapfile -d '' -t linkedin_paths < <({ git ls-tree -z --name-only HEAD linkedin/
  git ls-files -z -co -- linkedin; } | LC_ALL=C grep -zxE "$linkedin_re" | sort -zu)
for p in agent-todos.jsonl agent-todos.md "${linkedin_paths[@]}"; do
  case "$p" in
    linkedin/*) writer="hermes-wiki linkedin writes" ;;
    *) writer="the todo commands write" ;;
  esac
  if ! git cat-file -e "HEAD:$p" 2>/dev/null; then
    if [ -e "$p" ] || [ -L "$p" ] || git ls-files --error-unmatch -- "$p" >/dev/null 2>&1; then
      git rm -q --cached --ignore-unmatch -- "$p"
      rm -f -- "$p"
      echo "removed local $p; only $writer it" >&2
    fi
    continue
  fi
  if ! git diff --quiet HEAD -- "$p"; then
    git restore --staged --worktree --source=HEAD -- "$p"
    echo "discarded local edit to $p" >&2
  fi
done

# No agent writes an index: put back HEAD's copies and drop new ones. Other files in indexes/ stay.
if indexes_on; then
  # Names in HEAD or in the index or working tree (-z, so spaces and non-ASCII are safe).
  # The process substitution's status is ignored: grep finds nothing when there are no names.
  mapfile -d '' -t generated_paths < <({ git ls-tree -z --name-only HEAD index.md indexes/
    git ls-files -z -co -- index.md indexes; } | LC_ALL=C grep -zxE "index\.md|$subindex_re" | sort -zu)
  discarded=0
  for p in "${generated_paths[@]}"; do
    [ -n "$(git --literal-pathspecs status --porcelain -uall -- "$p")" ] || continue
    if git cat-file -e "HEAD:$p" 2>/dev/null; then
      git restore --staged --worktree --source=HEAD -- "$p"
    elif [ "$p" != index.md ]; then
      git rm -q --cached --ignore-unmatch -- "$p"
      rm -f -- "$p"
    else
      continue
    fi
    discarded=1
  done
  if [ "$discarded" -ne 0 ]; then
    echo "discarded local edits to the generated indexes" >&2
  fi
fi

git add -A
if ! git diff --cached --quiet; then
  git commit -q -m "wiki: auto-snapshot $(date -Iseconds)"
fi

if ! git pull -q --rebase --autostash origin main; then
  if in_progress; then
    git rebase --abort 2>/dev/null || true
    echo "FATAL: rebase conflict, not pushed" >&2
    exit 3
  fi
  echo "FATAL: pull failed (see git's error above), not pushed" >&2
  exit 1
fi

generated=0
if indexes_on; then
  if (cd / && python3 -m hermes_wiki indexes --root "$repo") >/dev/null; then
    git add -A -- index.md indexes
    if ! git diff --cached --quiet -- index.md indexes; then
      git commit -q -m "wiki: regenerate indexes" -- index.md indexes
    fi
  else
    generated=1
  fi
fi

if [ -n "$(git rev-list origin/main..HEAD)" ]; then
  git push -q origin HEAD:main
  echo "pushed"
else
  echo "no changes"
fi

if [ "$generated" -ne 0 ]; then
  echo "FATAL: index generation failed (see the error above); the pages were still synced" >&2
  exit 1
fi
