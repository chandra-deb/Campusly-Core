# Install the Campusly Engineering Documentation Pack

This documentation was prepared **without modifying your GitHub repository**. Place the contents at the existing repository root, on a new branch created from `development`.

## Safe branch setup

```bash
# First check for uncommitted work:
git status
git fetch origin
git switch -c feature/activity-messaging origin/development
```

If the feature branch already exists, use a different branch name or switch to the existing one; don't overwrite it. Confirm branch ancestry with `git log --oneline --decorate -5`.

## Copy instructions

1. Inspect the ZIP contents **before extracting**.
2. Extract its contents into the repository root, **not** inside a nested `Campusly_Repo_Constitution_Pack` directory. Do not overwrite an existing `AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`, `.cursor/rules/*.mdc`, or `docs/` files blindly; merge their contents if present.
3. Review `git status` and `git diff --check`. Confirm none of the files contains credentials or real user/chat records.
4. Add and commit the documentation on the new branch:

```bash
git add AGENTS.md CLAUDE.md .github/copilot-instructions.md .cursor/rules/campusly.mdc docs/
git diff --cached --check
git commit -m "docs: add messaging and AI engineering constitution"
```

Do not push unless you intend to publish the branch and have checked the repo's policies.

## Start an AI-agent work session

Say: `Read AGENTS.md and every required linked document. Inspect the existing development-derived backend. Work only on Milestone M0 and report what you found; do not implement messaging until I approve the design.`

If your agent does not load Markdown automatically, explicitly attach/read `AGENTS.md` and `docs/engineering/CONSTITUTION.md`. Tool support varies; written instructions do **not** guarantee every AI tool will discover or obey them.

## Scope notes

- The existing backend path may not be `backend/`; inspect the tree before adding folders.
- Report drafts are explicitly unfinished. Do not treat `PENDING` as a completed result.
- `docs/templates` are templates, not completed blogs/experiments.
- The repository remains the technical source of truth; Notion sync is optional and must not be silently initiated by an agent.
