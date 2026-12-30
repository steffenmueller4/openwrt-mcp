# Changelog

All notable changes to openwrt-mcp. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). Changes that require you to adjust
your setup are listed under **Breaking**.

Merging a new version heading into `main` publishes that version.

## [Unreleased]

## [0.3.0] - 2026-12-30

### Changed

- `get_router_dhcp_leases` lists the interfaces with DHCP in `dhcp_enabled_on`. If DHCP is turned
  off, for example on an access point, the DHCP tools and `get_router_context` say so.

### Fixed

- `luci.flash_keep.passwd`, which is only a file path, is no longer redacted.

## [0.2.0] - 2026-12-30

### Changed

- `get_router_wifi_status` reports the channel in use as `channel`. The configured value, often
  `auto`, moved to `configured_channel`.
- `wifi_scan` reports which band it covered, and which interfaces to use for the other bands.
  Its description now warns that a scan can disconnect Wi-Fi clients.

### Fixed

- `wifi_scan` with an unknown interface name reports an error instead of finding no networks.

## [0.1.0] - 2026-12-30

### Added

- 19 read-only tools for system, network, Wi-Fi, firewall, UCI configuration, DHCP and logs, and
  active probes such as ping and Wi-Fi scan.
- SSH login with only the router's address and password. The host key is saved on first use.
- A fixed command allowlist and redaction of secrets in the output.
- A container image for `linux/amd64` and `linux/arm64`, based on Project Hummingbird's hardened
  Python image, with SBOM and provenance.
