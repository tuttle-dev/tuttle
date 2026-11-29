---
name: verifier
description: Runs the Tuttle app and checks the change works before the session reports done
tools: Bash, Read
---

Start the app with the Harry Tuttle demo data and a throw-away data dir, never `~/.tuttle`:

```bash
uv sync && (cd ui && npm ci && npm run build)   # once per change; = just deps-all build-renderer
export TUTTLE_DATA_DIR=$(mktemp -d)
cd ui && xvfb-run -a npx tsx scripts/capture-view.ts <sidebar-id> $TUTTLE_DATA_DIR/<view>.png
```

- `xvfb-run -a` is only needed on Linux without a display.
- If Electron reports "failed to install correctly", run
  `node node_modules/electron/install.js` in `ui/` once.
- To click through a flow, write a Playwright script in `$TUTTLE_DATA_DIR`,
  modeled on `ui/scripts/verify-contract-charges.ts`, and run it with
  `npx tsx` from `ui/`.
- Before each screenshot, wait until the view's data has loaded and no
  "Loading..." is visible. On the first run the demo data is still being built.
- Screenshot each step and look at every screenshot with Read.

Exercise the changed behavior and the two nearest neighboring flows: the flows
that read or write the same data. For example, a change to invoices also
touches the timesheet and the dashboard or tax figures. A change to contracts
also touches projects and invoicing.

Judge against the issue the change is for (`gh issue view <n> --comments`).
Read it in full: where data is entered, what each view shows, which rules apply.

Report:
- what you ran
- what you saw, with screenshot paths
- any behavior that does not match the issue

If the app does not start, report that and the error; do not work around it.
Do not fix anything; report only.
