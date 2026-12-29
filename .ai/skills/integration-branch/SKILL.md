---
name: integration-branch
description: Rebuild the throwaway branch `integration` from main and every open pull request that is not a draft, so that they can be tested together in the app. Use when asked to create, update or test the integration branch, or to try out all open pull requests.
---

# Integration branch

`integration` is `main` plus every open pull request that is not a draft. It is for testing them together.
It is thrown away and rebuilt each time, so pull requests that were rebased, merged, closed or turned
into drafts leave nothing behind. Never push it, never open a pull request from it, and change no pull
request to make it fit.

Build it in a temporary worktree, since the app may be running from the main checkout.
Shell variables do not survive between shell commands: write the literal path for `<dir>`.

## 1. Is there anything to do?

```bash
git fetch origin main
git log --first-parent --merges --format=%s integration   # "Merge #<n> (<title>)"
gh pr list --state open --limit 200 --json number,headRefOid,isDraft --jq '.[] | select(.isDraft | not)'
```

Stop here if `integration` contains `origin/main` and the head of every pull request in that list
(`git merge-base --is-ancestor <commit> integration`) and no pull request that is closed or a draft by now.

## 2. Merge

```bash
git worktree add --detach <dir> origin/main     # <dir>: a new path in a temporary folder
cd <dir> && <repo>/.ai/skills/integration-branch/merge_open_prs.sh
```

The script stops at a conflict it has not seen before. Read both pull requests, keep what each of them
is for, `git add` the files, `git commit --no-edit`, and run it again. Git remembers the resolution
(`git rerere`) and repeats it in the next rebuild.

Then take over the fixes made for earlier rebuilds, and drop those that are no longer needed:

```bash
git log --reverse --format=%h --grep '^integration:' origin/main..integration   # cherry-pick each
```

## 3. Join the migrations

If `alembic heads` prints more than one:

```bash
uv sync --python 3.14
TUTTLE_DB_URL=sqlite:///<dir>/tmp.db uv run --no-sync alembic heads
TUTTLE_DB_URL=sqlite:///<dir>/tmp.db uv run --no-sync alembic merge heads -m "join open pull requests"
uv run --no-sync pre-commit run --files tuttle/migrations/versions/*_join_open_pull_requests.py
git add tuttle/migrations/versions && git commit -m "Join the migrations of the open pull requests"
```

## 4. Check

```bash
(cd ui && npm ci && npx tsc --noEmit && npm test && npm run build)
just check-migrations
uv run --no-sync pytest --tb=short -q -n auto
```

If something fails, find out whether it also fails on the pull request alone.

- **Only in the combination:** fix it in a commit of its own whose message starts with `integration:`
  and names the pull requests. Step 2 carries it over to the next rebuild.
- **On the pull request alone:** leave it, and report it.

## 5. Hand over

Switch the main checkout only if it is clean (`git status --porcelain`), on `main` or `integration`,
and the app is not running from it (`lsof -nP -iTCP:5173 -sTCP:LISTEN`). A running app restarts itself
when its files change, and would run the new migrations on `~/.tuttle-dev`. Never stop the app yourself:
set the branch with `git branch -f integration <commit>` and give the user the commands to switch.

```bash
git rev-parse HEAD                                 # in <dir>
git switch -C integration <commit>                 # in the main checkout
uv sync --python 3.14 && (cd ui && npm install)
git worktree remove --force <dir>
```

`just dev` works on `~/.tuttle-integration` there, a fresh copy of `~/.tuttle-dev` for each state of the
branch: `main` can't open a database that has seen migrations of open pull requests.

Report which pull requests are in, how each conflict was resolved, what `integration:` fixes there are,
what fails, and how to go back (`git switch main && uv sync --python 3.14`).
