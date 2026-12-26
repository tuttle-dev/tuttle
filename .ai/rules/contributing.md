# Contributing features

- A feature starts from an issue. Before writing code, read the issue and its comments and follow the design agreed there: where data is entered, what each view shows, which rules apply. If the issue leaves a design question open, settle it in the issue before writing code.
- Pull requests go to `tuttle-dev/tuttle`. Write the description with the sections of `.github/PULL_REQUEST_TEMPLATE.md`: `## Summary` with `Fixes #<issue>`, and `## Checklist` copied in full. Work through every item, also those with a condition: do what it says, or make sure that it does not apply to the change, then tick it in both cases. Never tick an item that you have not worked through, and never remove or reword one. The PR Template Check fails if an item is missing or unticked.
