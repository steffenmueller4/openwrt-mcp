# openwrt-mcp

A read-only [MCP](https://modelcontextprotocol.io) server for OpenWrt routers. It lets an AI
assistant inspect your router, but not change it.

- **Simple setup:** only the router's address and password. No SSH keys, nothing to install on
  the router.
- **Read-only:** there are no tools for changing settings, restarting services or rebooting.
- **Secrets removed:** Wi-Fi keys, passwords and VPN keys are replaced with `<REDACTED>`.

The server logs in over SSH, so password login must be enabled on the router. That is the
OpenWrt default.

## Run with Docker

1. Build the image:

   ```sh
   docker build -t openwrt-mcp .
   ```

2. Create the configuration, then enter your router's address and password in `.env`:

   ```sh
   cp .env.example .env
   chmod 600 .env
   ```

   Do not put quotes around the values. Use the router's IP address, because local names such as
   `openwrt.lan` may not resolve inside the container.

3. Register the server, for example in Claude Code (run this in the repository folder):

   ```sh
   claude mcp add --scope user openwrt -- docker run -i --rm --init \
     --read-only --cap-drop ALL --security-opt no-new-privileges \
     --env-file "$PWD/.env" -v openwrt-mcp-data:/data openwrt-mcp
   ```

   Other clients use JSON:

   ```json
   {
     "mcpServers": {
       "openwrt": {
         "command": "docker",
         "args": [
           "run", "-i", "--rm", "--init",
           "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
           "--env-file", "/absolute/path/to/.env",
           "-v", "openwrt-mcp-data:/data",
           "openwrt-mcp"
         ]
       }
     }
   }
   ```

4. Ask your assistant to test the router connection.

The client starts a container for each session and removes it afterwards. The `openwrt-mcp-data`
volume keeps the router's host key between sessions, so do not leave it out.

After updating the code, build the image again.

### Use the published image

Releases are published as `ghcr.io/steffenmueller4/openwrt-mcp` for `amd64` and `arm64`, tagged with
the version (such as `0.1.0`) and `latest`. To use one, skip the build and replace `openwrt-mcp` at
the end of the command with the full image name. While the package is private, you first need to log
in with `docker login ghcr.io` and a token that has the `read:packages` scope.

See [CHANGELOG.md](CHANGELOG.md) for what changed.

## Run without Docker

Requires [uv](https://docs.astral.sh/uv/), which also provides Python 3.15 if needed.

```sh
claude mcp add --scope user openwrt \
  -e OPENWRT_HOST=192.168.1.1 -e OPENWRT_PASSWORD=your-password \
  -- uv run --no-dev --directory "$PWD" openwrt-mcp
```

```json
{
  "mcpServers": {
    "openwrt": {
      "command": "uv",
      "args": ["run", "--no-dev", "--directory", "/absolute/path/to/openwrt-mcp", "openwrt-mcp"],
      "env": { "OPENWRT_HOST": "192.168.1.1", "OPENWRT_PASSWORD": "your-password" }
    }
  }
}
```

Both variants store the password in the client's configuration file.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `OPENWRT_HOST` | required | IP address or hostname, without `http://` |
| `OPENWRT_PASSWORD` | required | Login password |
| `OPENWRT_USERNAME` | `root` | Login user |
| `OPENWRT_PORT` | `22` | SSH port |
| `OPENWRT_TIMEOUT` | `30` | Seconds allowed per command |
| `OPENWRT_KNOWN_HOSTS` | `~/.config/openwrt-mcp/known_hosts`, in Docker `/data/known_hosts` | Saved host key |

## Tools

| Area | Tools |
|---|---|
| System | `test_router_connection`, `get_router_info`, `get_router_context`, `list_router_packages` |
| Network | `get_router_network_status`, `get_router_wifi_status`, `get_router_firewall_rules`, `read_router_uci_config` |
| DHCP | `get_router_dhcp_leases`, `get_dhcp_static_leases`, `get_device_dhcp_details`, `search_dhcp_logs` |
| Logs | `get_router_logs`, `search_router_logs` |
| Active probes | `ping_host`, `traceroute_host`, `nslookup_host`, `diagnose_router_connectivity`, `wifi_scan` |

Active probes change no settings, but they do send traffic from the router. A Wi-Fi scan can
disconnect Wi-Fi clients on the scanned band or make them move to another band for a while.

## Security

To report a vulnerability, see [SECURITY.md](SECURITY.md).

- **What makes it read-only:** every command must match a fixed allowlist in
  [`commands.py`](src/openwrt_mcp/commands.py) before it is sent. The router itself does not
  enforce this. The login normally has full root rights, so protect the password accordingly.
- **Host key:** the first connection saves the router's SSH host key. If the key is different
  later, the server refuses to connect and does not send the password.
- **Redaction** works on known option names and text patterns. It cannot recognise a secret in an
  unexpected place, such as a password in a free-text comment.
- **Personal data** such as MAC addresses, hostnames and log lines is passed to your assistant.

### Host key changed

This is expected after reinstalling the router. If you did not do that, find out why before you
continue. To accept the new key, delete the saved one:

```sh
docker volume rm openwrt-mcp-data                # Docker
rm ~/.config/openwrt-mcp/known_hosts             # without Docker
```

## Development

```sh
uv sync
uv run ruff check
uv run pytest                                    # includes the Docker tests if the image exists
docker build -t openwrt-mcp:test .               # image used by the Docker tests
```

The tests run against a simulated router.

Merging a new version heading in `CHANGELOG.md` into `main` tags that version and publishes its
image. `version` in `pyproject.toml` must match.

[docs/going-public.md](docs/going-public.md) lists the steps for making this repository public.

## Licence

Apache 2.0. Parts are adapted from
[paulomac1000/openwrt-mcp](https://github.com/paulomac1000/openwrt-mcp) (MIT), see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The idea of logging in with just a password comes
from [dbshadow/openwrt-mcp](https://github.com/dbshadow/openwrt-mcp).
