# Making this repository public

Several GitHub protections are only available for public repositories (or with a paid plan). This
is the checklist for switching. Run the commands in the repository folder.

## 1. Before: check what becomes visible

Everything becomes public, not only the current files:

- [ ] All commits, on every branch and tag. Scan them for secrets:

  ```sh
  docker run --rm -v "$PWD:/repo:ro" ghcr.io/gitleaks/gitleaks:latest git /repo
  ```

- [ ] Issues, pull requests and their comments. Look for real addresses, hostnames and logs.
- [ ] GitHub Actions logs.
- [ ] No open Dependabot alerts.

## 2. Switch

- [ ] In **Settings > General > Danger Zone**, change the visibility to public.

## 3. Right after: turn on the protections

- [ ] Secret scanning, blocking pushes that contain secrets:

  ```sh
  gh api -X PATCH repos/{owner}/{repo} --input - <<'JSON'
  {"security_and_analysis": {"secret_scanning": {"status": "enabled"},
                             "secret_scanning_push_protection": {"status": "enabled"}}}
  JSON
  ```

- [ ] Private vulnerability reports, which `SECURITY.md` refers to:

  ```sh
  gh api -X PUT repos/{owner}/{repo}/private-vulnerability-reporting
  ```

- [ ] Rules for `main` and for release tags:

  ```sh
  gh api -X POST repos/{owner}/{repo}/rulesets --input .github/rulesets/main.json
  gh api -X POST repos/{owner}/{repo}/rulesets --input .github/rulesets/release-tags.json
  ```

- [ ] Code scanning for Python and the workflows:

  ```sh
  gh api -X PATCH repos/{owner}/{repo}/code-scanning/default-setup \
    -f state=configured -f 'languages[]=python' -f 'languages[]=actions'
  ```

- [ ] Approval before workflows run for outside contributors:

  ```sh
  gh api -X PUT repos/{owner}/{repo}/actions/permissions/fork-pr-contributor-approval \
    -f approval_policy=all_external_contributors
  ```

- [ ] Open a test pull request and check that merging is blocked until all checks pass.

## 4. Optional: make the image public

The image has its own visibility: on your GitHub profile, **Packages > openwrt-mcp > Package
settings**. A public package cannot be made private again.
