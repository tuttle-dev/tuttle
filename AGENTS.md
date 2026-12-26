# Agent Rules

Read and follow all rules in `.ai/rules/` before making changes.
Skills in `.ai/skills/` describe reusable workflows.

Before reporting a change as done, verify it with `.ai/skills/verify/SKILL.md` and the issue number,
in a fresh context. It runs the app on demo data and reports; it does not fix anything.

Instructions for agents belong in this file or in `.ai/`, not in the files of one vendor
such as `CLAUDE.md` or `.cursor/rules/`. Claude Code reads this file only while there is no `CLAUDE.md`.
