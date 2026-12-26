## Summary

<!--
What does this PR do and why? Link its issue: Fixes #123, or Part of #123.
Automated accounts add this line, see CONTRIBUTING.md:
Automated account: <what it does and who runs it>, model: <name and version, or none>
-->

## Tested in the app

<!--
Run the app (`just dev`) with the demo data and use your change as a user would.
If your change does not touch the app, check that it starts and its main views load.
List your steps and what you saw, with a screenshot or video if your change is visible in the app.
-->

## Checklist

<!--
This is a pre-flight checklist: complete it before you open the PR. The PR is accepted only with a completed checklist.
It is not a menu: do every item. Only a condition in the item itself ("If my change ...") can exempt you from its work.
Tick every item, also those whose condition does not apply. Change nothing else here. Remarks go in the summary.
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
