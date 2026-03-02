# Automation Runbook (Minimal Human Interaction)

This repository is configured for agent-first automation through workflows in `.github/workflows/`.

## Already Automated

- CI matrix checks (`ci.yml`)
- Security dependency audit (`security.yml`)
- Dependabot dependency and actions updates (`dependabot.yml`)
- Dependabot patch/minor auto-approve + auto-merge (`automerge-dependabot.yml`)
- PR path and size labels (`pr-triage.yml`, `labeler.yml`)
- Stale issue/PR lifecycle (`stale.yml`)
- Release artifacts on tags (`release.yml`)
- Copilot review thread auto-reply + auto-resolve (`copilot-thread-autoresolve.yml`)
- Copilot review readiness label sync (`copilot-thread-ready-label.yml`)

## Dependabot Merge Gate

Dependabot auto-merge requires the `copilot-threads-resolved` label.

- If Copilot has no unresolved threads, the label is added automatically.
- If new unresolved Copilot threads appear, the label is removed automatically.
- A scheduled bulk sync runs every 30 minutes to keep existing open PRs aligned.
- When unresolved Copilot threads exist, a sticky bot comment is added/updated to explain the auto-merge blocker.
- The blocker comment is removed automatically once Copilot threads are fully resolved.

## One-Time Repository Settings (Recommended)

> Some features require org/repo plan support.

1. **Allow auto-merge**
   - Settings → General → Pull Requests → Enable **Allow auto-merge**.

2. **Branch protection / ruleset for `main`**
   - Settings → Branches (or Rulesets) → Add rule for `main`:
     - Require pull request before merging
     - Require status checks to pass
     - Require conversation resolution
     - Disallow force pushes
     - (Optional) Require linear history

3. **Actions permissions**
   - Settings → Actions → General:
     - Workflow permissions: **Read and write permissions**
     - Allow GitHub Actions to create/approve pull requests

4. **Merge method policy**
   - Prefer **Squash merge** for clean history with bot PRs.

## Suggested Required Status Checks

- `lint-test (3.10)`
- `lint-test (3.11)`
- `lint-test (3.12)`
- `lint-test (3.13)`
- `pip-audit`

## AI Review Add-on (Optional)

If you want automated AI review comments, install one of:

- GitHub Copilot code review features (org policy permitting)
- CodeRabbit app (or equivalent)

Then make AI review a required check in branch protection.
