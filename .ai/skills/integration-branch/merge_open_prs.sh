#!/usr/bin/env bash
# Merge every open pull request that is not a draft into the current branch, lowest number first.
# Stops at a conflict it has not seen before. Resolve it, commit, and run this
# again: it goes on with the pull requests that are still missing.
set -euo pipefail

# rerere remembers how a conflict was resolved and does the same in the next rebuild.
git() { command git -c rerere.enabled=true -c rerere.autoUpdate=true "$@" </dev/null; }

if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    echo "Commit the current merge first."
    exit 1
fi

gh pr list --state open --limit 200 --json number,title,headRefOid,isDraft \
    --jq 'sort_by(.number)[] | select(.isDraft | not) | [.number, .headRefOid, .title] | @tsv' |
    while IFS=$'\t' read -r number head title; do
        git fetch -q origin "pull/$number/head"
        if git merge-base --is-ancestor "$head" HEAD; then
            echo "#$number ($title): already in"
        elif git merge -q --no-ff -m "Merge #$number ($title)" "$head" >/dev/null 2>&1; then
            echo "#$number ($title): merged"
        elif [ -z "$(git ls-files --unmerged)" ]; then
            git commit -q --no-edit
            echo "#$number ($title): merged, conflicts resolved as before"
        else
            echo "#$number ($title): CONFLICT in"
            git diff --name-only --diff-filter=U
            exit 1
        fi
    done
