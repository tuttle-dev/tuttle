# Contributing

Contributions are welcome: bug reports, ideas, code and documentation.

# Report a Bug or Propose a Feature

[Open an issue](https://github.com/tuttle-dev/tuttle/issues).

-   **Bug:** your operating system and its version, details of your setup that might help, and the steps to reproduce it.
-   **Feature:** how it would work, with a scope as narrow as possible.

# Find Something to Work On

Everyone can open a pull request for any issue. For a feature, the issue must describe the design first: where data is entered and what the app shows. If it doesn't, settle that in the issue.

If an issue is assigned to you, open a draft PR within **7 days**. Otherwise you are unassigned, and you can ask to be assigned again.

# Development Setup

You need [uv](https://docs.astral.sh/uv/), which also installs Python, [just](https://github.com/casey/just) and Node.js 22.

Fork the repository, then:

```shell
git clone git@github.com:<your-name>/tuttle.git
cd tuttle
just deps-all    # install all dependencies
just precommit   # install the pre-commit hooks
just dev         # start the app
```

| Command | What it does |
|---|---|
| `just dev` | Starts the app and reloads it when you change the UI |
| `just test` | Runs all tests and type checks |
| `just test tuttle_tests/test_model.py` | Runs the UI checks and one Python test file |
| `just migrate "<msg>"` | Generates a database migration after a change of `tuttle/model.py` |
| `just demo-reset` | Resets the demo data |
| `just reset` | Deletes all development data |

`just --list` shows the rest.

**Your real data is safe.** Everything you run from the source code uses `~/.tuttle-dev`, not the `~/.tuttle` of the installed app. To test with a copy of your real data, run `just sync-data`.

# Pull Requests

1. **Start from an issue.** If there is none, open one. Link it in the description: `Fixes #123`, or `Part of #123` if work remains.
2. Make your change on a branch of your fork, with tests where they make sense.
3. [Test it in the app](#test-in-the-app).
4. Complete the [pre-flight checklist](#pre-flight-checklist) and open the PR.

## Test in the App

Passing tests are not enough. Whatever you change, run the app from your branch with `just dev` and the demo data:

-   **Your change shows in the app:** use it the way a user would.
-   **It doesn't:** check that the app starts and its main views load.

In the PR description, fill in **Tested in the app**: your steps and what you saw, with a screenshot or video if the change is visible. AI automation may do this if it operates the real app; [this skill](/.ai/skills/verify/SKILL.md) shows how.

## Pre-flight Checklist

The [PR template](/.github/PULL_REQUEST_TEMPLATE.md) contains a checklist. **Do every item, then tick every item, before you open the PR or mark a draft as ready.** This also holds if you change only docs or CI.

If an item starts with a condition that does not apply, such as "If my change touches the schema", just tick it. Don't change the text of the items; remarks go in the summary.

## Checks

Your PR is merged only if all of these pass:

| Check | When | What it verifies | Who fixes it |
|---|---|---|---|
| `test (3.14)` | PR, merge queue | The test suite passes | You |
| `Core smoke gate` | PR | The bundled Python core builds and starts on Windows and Linux | You |
| `check-template` | PR | Every checklist item is there, unchanged and ticked | You |
| `conflict-check` | PR | The branch has no merge conflicts with `main` | You |
| Packaging | Merge queue | The app can be packaged on macOS, Windows and Linux. Skipped if only Markdown files changed | A maintainer |

You don't have to keep your branch up to date with `main`, as long as there are no conflicts.

## After You Open a Pull Request

1. **The checks run.** For new contributors, a bot starts them, or a maintainer if CI, scripts, build files or dependencies are changed.
2. **A bot comments what is left to do** and keeps the list up to date.
3. **A maintainer reviews the PR.** Resolve all conversations.
4. **A maintainer adds it to the merge queue**, which tests it together with the current `main` and merges it. If the queue removes it, the bot comments why and what to do.

**Respond in time** when the list has open items or a review waits for your answer:

| | Labeled `stale` after | Closed after |
|---|---|---|
| Contributors | 1 week | 1 more week |
| Automated accounts | 2 days | 2 more days |

A push or reply restarts the time. Drafts and maintainers are exempt. To continue after closing, ask there to reopen it.

# AI and Automation

AI tools and automated accounts are welcome, as long as someone answers for the work and automation is disclosed.

## If You Use AI

-   You are responsible for what you submit: understand it and check it. Unreviewed AI output may be rejected.
-   Say in the PR description if AI helped significantly.
-   Write your own comments. Mark text that an AI wrote.

## Automated Accounts

An account is automated if it submits issues, pull requests or comments without a person approving each one. Every submission must contain this line:

```
Automated account: <what it does and who runs it>, model: <name and version, or none>
```

Issues and pull requests with this line are labeled `automated`.

**Hiding the automation is deceptive, and all submissions of the account are rejected.** A maintainer sets the label `undisclosed automation` on one of them, and a bot closes them all, including later ones.

# Architecture

Tuttle is a desktop app with two parts, which talk to each other through JSON-RPC over stdio:

-   **UI** (`ui/`): Electron, React and TypeScript.
-   **Python core** (`tuttle/`): data, business logic, invoices and taxes.

The core has four layers. Each one uses only the layers below it, except that the model also uses `i18n.py` and `currency.py`:

| Layer | Where | What it does |
|---|---|---|
| RPC server | `tuttle/rpc_server.py`, `tuttle/app/core/dispatch.py` | Passes a call from the UI, such as `clients.save`, to the intent of that domain |
| Intents | `tuttle/app/<domain>/intent.py`, `data_source.py` of some domains | Answer the calls: validate input, load and save the data, and return an `IntentResult`. They may use other intents |
| Subjects | Packages and modules such as `tuttle/finance/`, `tuttle/documents/` and `tuttle/tax.py` | Calculate, write documents, read calendars and contacts. They never import from `tuttle/app/` |
| Data | `tuttle/model.py`, `tuttle/storage/` | Define the entities and how they are stored |

A subject is a file, such as `currency.py`, or a package if it has several parts. New code goes where its subject is, and only what answers a call from the UI goes in `tuttle/app/`.

[`.ai/rules/`](/.ai/rules) describes details such as database migrations, translations and dialogs.
