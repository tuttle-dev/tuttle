# Test in the running app

A change to the app is not done until it was used in the running desktop app, the way a user would. Passing unit tests, type checks or calls to the Python core are not enough. This holds for fixes in the core too: go to the view where a user meets the change.

- Operate the real app, by hand or by automation. `.ai/skills/verify/SKILL.md` describes how to drive it. Use demo data only (`user-data-privacy.md`).
- In the pull request, fill in `## Tested in the app`: the steps you took, what you saw, and at least one screenshot or video from that run. Embed it with a full web address, as GitHub does not show local paths.
- Never describe steps you did not take. If you could not run the app, say so and leave the pull request a draft.
- The PR App Test Check fails without this when files under `tuttle/`, `templates/`, `ui/src/` or `ui/electron/` change. Only a maintainer sets the label `no app test needed`; never set it yourself.
