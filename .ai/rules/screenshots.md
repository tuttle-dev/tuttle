# Screenshots in pull requests

A pull request that changes what the interface shows has at least one screenshot or video of the change in its description. The PR Screenshot Check fails without one when a `.tsx` or `.css` file under `ui/src/` changes.

- Capture it from the running app, with demo data only: see `.ai/skills/verify/SKILL.md` and `user-data-privacy.md`.
- Embed it with a full web address. GitHub does not show local paths.
- If nothing visible changes, say so in the description. Only a maintainer sets the label `no visual change`; never set it yourself.
