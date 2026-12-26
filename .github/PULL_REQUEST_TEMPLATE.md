## Summary

<!--
What does this PR do and why? Link its issue: Fixes #123, or Part of #123.
Automated accounts add this line, see CONTRIBUTING.md:
Automated account: <what it does and who runs it>, model: <name and version, or none>
-->

## Tested in the app

<!--
Run the desktop app (`just dev`) and use your change as a user would, by hand or with automation that operates the real app. Unit tests are not enough.
List the steps you took and what you saw, and add a screenshot or video from that run. Use the demo data only.
Remove this section if the PR does not change the app (docs, CI, tests).
-->

## Checklist

<!--
Work through every item, also those with a condition ("If my change ...", "where appropriate").
Do what it says, or make sure that it does not apply to your change. Tick it in both cases.
Only a PR with every item ticked can be merged. You can add a note after an item.
-->

- [ ] I have read the [Contributing guide](../CONTRIBUTING.md).
- [ ] I have installed and tested the application for my platform (`just dev`).
- [ ] The test suite passes locally (`just test`).
- [ ] Pre-commit hooks are installed and pass (`just precommit`).
- [ ] I have added or updated tests where appropriate.
- [ ] I have updated the documentation / docstrings where appropriate.
- [ ] If my change touches the schema (`tuttle/model.py`), I generated and reviewed an Alembic migration (`just migrate "<msg>"`).
- [ ] If my change affects the graphical user interface, I have provided screenshots.
- [ ] UI verification evidence is included for product UI changes, or this PR has no product UI surface.
- [ ] I understand and can explain all submitted changes; if AI assistance was significant, I have disclosed it in the summary above.
