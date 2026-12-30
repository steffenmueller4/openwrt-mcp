# AGENTS.md

Read-only MCP server for OpenWrt routers. See `README.md` for usage.

## Rules for the code

- **Read-only is enforced only here**, because the login is usually root. Every command must match
  the allowlist in `src/openwrt_mcp/commands.py`. Add only commands that cannot change the router,
  match them in full, and validate every argument before building the command.
- **Secrets are redacted by option name** in `src/openwrt_mcp/redact.py`. When a harmless setting is
  hidden, exempt its exact name in `_PUBLIC_OPTION` and do not loosen the general pattern. If other
  options of that name can be secret, exempt the full key in `_PUBLIC_KEYS`.
- stdout carries the MCP protocol. Never print to it.
- AsyncSSH replaces an empty `known_hosts` value with the user's own file, so `ssh.py` passes a
  callable.
- Use made-up example data in code and tests. The repository is public.

## Checks

```sh
uv run ruff check && uv run ruff format --check
uv run pytest -m "not docker"
docker build -t openwrt-mcp:test . && uv run pytest -m docker
```

`tests/fake_router.py` simulates the router. Rebuild the image after every code change, because the
server is run as a container.

## Docker

- The runtime image has no shell, so `RUN` fails there. Debug with `--entrypoint python`.
- Keep user ID 10001: existing `openwrt-mcp-data` volumes belong to it.
- Pin images by the digest of the multi-arch index, with the tag in front.

## GitHub

- Pin every action to a full commit SHA with the version in a comment. GitHub rejects anything
  else, and actions outside the allowed list.
- The job names in `tests.yml` are the required checks in `.github/rulesets/main.json`. Change them
  together.
- **Merging a new `## [X.Y.Z]` heading in `CHANGELOG.md` publishes that release.** Add changes under
  `## [Unreleased]`, and add a version heading only when the user asks for a release. Update the
  version in `pyproject.toml` and the image tags in `README.md` with it, and run `uv lock`.
- Work on a branch named `<area>/<short-topic>`. Ask before pushing or opening a pull request.
  Never merge, push to `main`, push a tag or force-push.
