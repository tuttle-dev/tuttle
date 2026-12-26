---
name: verify
description: Run the app on demo data and check a change against .ai/rules before reporting it done. Use after implementing a fix or feature, with the issue number.
---

# Verify a change

Check that a change works and follows `.ai/rules/` before reporting it done.
Use it after implementing a feature or fix, with the issue number. Run it in a
fresh context (a subagent where the tool has one) so it does not trust the
implementer's summary.

Start the app with the Harry Tuttle demo data and a throw-away data dir, never `~/.tuttle`.
Run every command from the repo root. Shell variables do not survive between
shell commands, so create the dir once and write its literal path into every command:

```bash
uv sync && (cd ui && npm ci && npm run build)   # once per change; = just deps-all build-renderer
mktemp -d                                       # once; prints e.g. /tmp/tmp.AbC123 = <dir>
(cd ui && TUTTLE_DATA_DIR=<dir> xvfb-run -a npx tsx scripts/capture-view.ts <sidebar-id> <dir>/<view>.png)
```

- `xvfb-run -a` is only needed on Linux without a display.
- If Electron reports "failed to install correctly", run
  `node node_modules/electron/install.js` in `ui/` once.
- To click through a flow, write a Playwright script to `<dir>/flow.ts` with a
  `cat <<'EOF'` heredoc, modeled on `ui/scripts/verify-contract-charges.ts`,
  and run it the same way as `capture-view.ts`.
- Before each screenshot, wait until the view's data has loaded: `capture-view.ts`
  does this; in a flow script wait until `[aria-busy="true"]` (the loading
  placeholder) is hidden. On the first run the demo data is still being built.
- Screenshot each step and open and look at every screenshot.

Exercise the changed behavior and the two nearest neighboring flows: the flows
that read or write the same data. For example, a change to invoices also
touches the timesheet and the dashboard or tax figures. A change to contracts
also touches projects and invoicing.

Judge against the issue the change is for (`gh issue view <n> --comments`).
Read it in full: where data is entered, what each view shows, which rules apply.

Then check the change against `.ai/rules/` (read them first). Look at
`git diff main...HEAD` plus uncommitted changes, and run:

```bash
uv run pytest --tb=short -q                          # full suite, no -k / --deselect
(cd ui && npx tsc --noEmit)                          # if ui/ changed
uv run pre-commit run --files <changed files>        # ruff, format, yaml, whitespace
just check-migrations                                # if model.py or migrations/ changed
```

- **Tests** (`testing-workflow.md`): new behavior that could regress has a
  test. No test was weakened, skipped or deleted. Tests that check PDF output
  carry `@pytest.mark.real_pdf_engine`.
- **Env** (`python-env.md`): no system Python or `.venv/bin/python` in scripts, docs or the justfile.
- **Imports** (`python-imports.md`): no imports inside function bodies.
- **Schema** (`schema-migrations.md`): a `model.py` change comes with a new
  revision in the same change. No existing `versions/*.py` was edited. No
  `drop_column` + `add_column` pair that is really a rename. No
  `from tuttle.model import` in a revision. `downgrade()` raises
  `NotImplementedError`. No DDL in `db_schema.py`.
- **i18n** (`i18n.md`): client-facing text is in `_()`, one message per
  sentence, no f-string inside `_()`. Dates and amounts go through Babel. New or
  changed text comes with its entries in `tuttle/locales/*/LC_MESSAGES/messages.po`,
  translated (`tuttle_tests/test_i18n.py` fails on empty ones). Do not run
  `just i18n`: it rewrites the catalogs.
- **Dialogs** (`dialog-scroll-safety.md`): a new dialog uses the shared
  `Dialog`, or is capped at `max-h-[85vh]` with `shrink-0` header and footer and
  a scrolling body. No single pane has more than ~6 fields.
- **Privacy** (`user-data-privacy.md`): no real client names, amounts, hours or
  dates in code, tests, fixtures, comments, commit messages or screenshots.
  Only demo data.
- **Contributing** (`contributing.md`): the change follows the design agreed
  in the issue. If a PR exists, it has `## Summary` with `Fixes #<n>` and the
  full `## Checklist`, with every item ticked. Report each ticked item that was not done although it applies.

Report:
- what you ran, and each command's result (pass/fail, last lines)
- what you saw, with screenshot paths
- any behavior that does not match the issue
- each rule broken, with `file:line`
- anything you could not check, and why

If the app does not start, report that and the error, and do not work around it;
still do the rule checks.
Do not fix anything; report only.
