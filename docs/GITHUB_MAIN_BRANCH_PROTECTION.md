# Protecting the `main` branch

This repository uses GitHub Actions for build, security, secret scanning, and CodeQL checks. These checks run automatically, but they do **not** by themselves prevent a direct push or force-push to `main`.

GitHub branch protection is repository configuration, not a setting that can be activated by merging a source-code pull request. Apply the following rules in **GitHub → Chiku2329/Nimi → Settings → Rules → Rulesets → New branch ruleset**.

## Recommended ruleset

- **Ruleset name:** Protect main
- **Enforcement status:** Active
- **Target branches:** Include the default branch (`main`)
- **Require a pull request before merging:** On
  - Required approvals: **0** (avoids locking out a solo maintainer; increase if another reviewer is available)
  - Require conversation resolution: On
- **Require status checks to pass:** On
  - Require branches to be up to date: On
  - Add these exact checks after they appear in GitHub's check picker:
    - `build / build-pr`
    - `security-checks / tests-and-audit`
    - `secret-scan / gitleaks`
    - `codeql / Analyze (python)`
    - `codeql / Analyze (javascript-typescript)`
- **Block force pushes:** On
- **Restrict deletions:** On
- **Do not add bypass actors** unless there is a deliberate, documented emergency-access requirement.

## Important notes

1. GitHub may display required checks by their job names rather than the workflow/job pair shown above. Select the matching entries from the live status-check picker; do not create similarly named checks manually.
2. The `publish` job in the build workflow is intentionally skipped on pull requests. Require `build-pr`, not `publish`.
3. Do not require an approving review while the repository has only one active maintainer; that can make normal merging impossible. Turn on required approvals when a second trusted reviewer is available.
4. Confirm the ruleset shows **Active** and targets `main`. A ruleset left in Evaluate mode does not enforce the rules.
5. This document is an operational checklist only. Merging it does not change GitHub repository settings.

## Verification after activation

- Open a small test pull request and confirm all five required checks are selectable and run.
- Confirm GitHub blocks merging while a required check is failing.
- Confirm direct pushes and force pushes to `main` are rejected.
- Keep production deployment manual; this ruleset does not change hosting or deployment settings.
