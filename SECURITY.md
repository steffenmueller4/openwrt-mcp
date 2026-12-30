# Security policy

## Reporting a vulnerability

Please do not open a public issue. Use **Report a vulnerability** on the repository's
[Security tab](https://github.com/steffenmueller4/openwrt-mcp/security) instead. Never include
your router's password or other real secrets in a report.

Only the latest release receives security fixes.

## What counts as a vulnerability

- A tool call that changes the router, or runs a command that is not on the allowlist in
  [`commands.py`](src/openwrt_mcp/commands.py).
- The password being sent to a device whose host key does not match the saved one, or appearing
  in output or logs.
- A router secret, such as a Wi-Fi or VPN key, that is not redacted.

## Known limits

- Read-only access is enforced by this server, not by the router. Anyone who has the password has
  that user's full rights, normally root.
- The first connection trusts the host key it is given.
- Redaction relies on known option names and text patterns. Reports about missed secrets are
  welcome.
- Hostnames, Wi-Fi names and log lines are controlled by other devices and may contain text meant
  to mislead an AI assistant.
