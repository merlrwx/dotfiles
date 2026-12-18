#!/usr/bin/env bash

# Give zoxide a starting set of directories so `z <name>` works on the first
# login, instead of waiting for the shell hook to learn them. Only repositories
# under the shared repos folder are seeded; zoxide ranks them as they are used.

set -euo pipefail

command -v zoxide >/dev/null 2>&1 || exit 0

repos="$HOME/jd/20-29-code/repos"
[[ -d $repos ]] || exit 0

find "$repos" -mindepth 1 -maxdepth 3 -name .git -type d -prune -print0 |
    while IFS= read -r -d '' git_dir; do
        zoxide add -- "${git_dir%/.git}"
    done
