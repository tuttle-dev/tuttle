# Agent Rules

Read and follow all rules in `.ai/rules/` before making changes.
Skills in `.ai/skills/` describe reusable workflows.

## Before you open a pull request: the pre-flight checklist

**Complete the [pre-flight checklist](.github/PULL_REQUEST_TEMPLATE.md) before you open a pull request. Without it, the pull request is not accepted.**

- Work through every item and do what applies, then tick every item.
- It is work to do, not a form to fill in. Whatever you changed, run the app and the tests.
- If the condition of an item does not apply, tick it as well.
- Leave no item unticked, and add no notes to the checklist.
- This holds for every account, also if no check complains.

The details are in [CONTRIBUTING.md](CONTRIBUTING.md#pre-flight-checklist).

## Working with others

Before you open an issue or a pull request, or comment, read [CONTRIBUTING.md](CONTRIBUTING.md).
A pull request needs an issue. If no person approves each of your submissions, you are an
[automated account](CONTRIBUTING.md#automated-accounts) and must say so in every one.

## Before you report a change as done

Verify it with `.ai/skills/verify/SKILL.md` and the issue number,
in a fresh context. It runs the app on demo data and reports; it does not fix anything.

## Where instructions belong

Instructions for agents belong in this file or in `.ai/`, not in the files of one vendor
such as `CLAUDE.md` or `.cursor/rules/`. Claude Code reads this file only while there is no `CLAUDE.md`.
