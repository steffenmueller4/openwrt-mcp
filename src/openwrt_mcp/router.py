"""Read operations on the router: run allowlisted commands and parse their output.

Several parsers are adapted from paulomac1000/openwrt-mcp (MIT), see
THIRD_PARTY_NOTICES.md.
"""

import ipaddress
import json
import re
from typing import Any

from openwrt_mcp.commands import (
    InvalidInput,
    validate_host,
    validate_interface,
    validate_ip,
    validate_mac,
    validate_uci_config,
)
from openwrt_mcp.redact import REDACTED, is_secret_key, redact_text
from openwrt_mcp.ssh import CommandResult, RouterError, RouterSSH

type Json = dict[str, Any]

LOG_LEVELS = ("emerg", "alert", "crit", "err", "warn", "notice", "info", "debug")
_LOG_WINDOW = 2000
_DHCP_OFF = (
    "The IPv4 DHCP server is turned off in this router's configuration. Devices may still be "
    "connected and get their addresses from another router."
)

_UCI_LINE = re.compile(
    r"^([\w@.\[\]-]+)="
    r"('(?:[^']|'\\'')*'(?: '(?:[^']|'\\'')*')*|[^'\s]*)$",
    re.MULTILINE,
)
_UCI_VALUE = re.compile(r"'((?:[^']|'\\'')*)'(?= |$)")
_MAC = r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}"


class Router:
    def __init__(self, ssh: RouterSSH) -> None:
        self._ssh = ssh

    async def _read(self, command: str) -> str:
        result = await self._ssh.execute(command)
        if not result.ok:
            raise RouterError(f"{command!r} failed: {redact_text(result.message)}")
        return result.stdout

    async def _read_json(self, command: str) -> Json:
        raw = await self._read(command)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RouterError(f"{command!r} returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise RouterError(f"{command!r} returned unexpected data")
        return data

    # System

    async def connection(self) -> Json:
        board = await self._read_json("ubus call system board")
        return {"connected": True, **_board_summary(board)}

    async def info(self) -> Json:
        board = await self._read_json("ubus call system board")
        uptime = float((await self._read("cat /proc/uptime")).split()[0])
        load = [float(value) for value in (await self._read("cat /proc/loadavg")).split()[:3]]
        memory = {
            name: int(kib) * 1024
            for name, kib in re.findall(
                r"^(\w+):\s+(\d+) kB$", await self._read("cat /proc/meminfo"), re.MULTILINE
            )
        }
        total = memory.get("MemTotal")
        available = memory.get("MemAvailable", memory.get("MemFree"))
        return {
            **_board_summary(board),
            "kernel": board.get("kernel"),
            "target": board.get("release", {}).get("target"),
            "uptime_seconds": int(uptime),
            "load_average": load,
            "memory_total_bytes": total,
            "memory_available_bytes": available,
            "memory_used_percent": (
                round((1 - available / total) * 100, 1) if total and available is not None else None
            ),
        }

    async def context(self) -> Json:
        """Combine the passive overviews. One failing part does not hide the others."""
        result: Json = {"system": await self.info()}
        errors: dict[str, str] = {}
        for name, read in (
            ("network", self.network_status),
            ("wifi", self.wifi_status),
            ("dhcp", self.dhcp_leases),
        ):
            try:
                result[name] = await read()
            except RouterError as exc:
                errors[name] = str(exc)
        if "wifi" in result:
            for interface in result["wifi"]["interfaces"]:
                interface.pop("clients")
        if "dhcp" in result:
            result["dhcp"].pop("leases")
        result["errors"] = errors
        return result

    async def packages(self, name_contains: str, limit: int, offset: int) -> Json:
        for manager, command, separator in (
            ("opkg", "opkg list-installed", " - "),
            ("apk", "apk list --installed --manifest", " "),
        ):
            if not (await self._ssh.execute(f"command -v {manager}")).ok:
                continue
            packages = []
            for line in (await self._read(command)).splitlines():
                name, found, version = line.partition(separator)
                if found and name_contains.casefold() in name.casefold():
                    packages.append({"name": name, "version": version.strip()})
            return {"package_manager": manager, **_page("packages", packages, limit, offset)}
        raise RouterError("Neither opkg nor apk is available on the router")

    # Network

    async def network_status(self) -> Json:
        data = await self._read_json("ubus call network.interface dump")
        interfaces = []
        for item in data.get("interface", []):
            interfaces.append(
                {
                    "name": item.get("interface"),
                    "up": item.get("up"),
                    "protocol": item.get("proto"),
                    "device": item.get("l3_device") or item.get("device"),
                    "uptime_seconds": item.get("uptime"),
                    "addresses": [
                        f"{address.get('address')}/{address.get('mask')}"
                        for family in ("ipv4-address", "ipv6-address")
                        for address in item.get(family, [])
                    ],
                    "ipv6_prefixes": [
                        f"{prefix.get('address')}/{prefix.get('mask')}"
                        for prefix in item.get("ipv6-prefix", [])
                    ],
                    "routes": [
                        {
                            "target": f"{route.get('target')}/{route.get('mask')}",
                            "via": route.get("nexthop"),
                        }
                        for route in item.get("route", [])
                    ],
                    "dns_servers": item.get("dns-server", []),
                    "errors": [error.get("code") for error in item.get("errors", [])],
                }
            )
        return {"interfaces": interfaces}

    async def _wifi_interfaces(self) -> list[Json]:
        data = await self._read_json("ubus call network.wireless status")
        interfaces = []
        for radio, status in data.items():
            settings = status.get("config", {})
            # A radio without interfaces is still worth reporting.
            for item in status.get("interfaces") or [{}]:
                config = item.get("config", {})
                interfaces.append(
                    {
                        "radio": radio,
                        "up": status.get("up"),
                        "disabled": status.get("disabled"),
                        "band": settings.get("band"),
                        "configured_channel": settings.get("channel"),
                        "htmode": settings.get("htmode"),
                        "interface": item.get("ifname"),
                        "ssid": config.get("ssid"),
                        "mode": config.get("mode"),
                        "encryption": config.get("encryption"),
                        "networks": config.get("network", []),
                    }
                )
        return interfaces

    async def _iwinfo(self, name: str, action: str, timeout: int | None = None) -> str | None:  # noqa: ASYNC109
        """Return the output, or None when iwinfo is missing or does not know the interface."""
        result = await self._ssh.execute(f"iwinfo {name} {action}", timeout=timeout)
        # For an unknown interface, iwinfo prints its usage to stderr and still exits with 0.
        if not result.ok or result.stderr.lstrip().startswith("Usage:"):
            return None
        return result.stdout

    async def _channel_in_use(self, name: str) -> int | None:
        info = await self._iwinfo(name, "info")
        if info is not None:
            match = re.search(r"^\s+Mode: .*?\bChannel: (\d+)", info, re.MULTILINE)
        else:
            result = await self._ssh.execute(f"iw dev {name} info")
            match = result.ok and re.search(r"^\s+channel (\d+) \(", result.stdout, re.MULTILINE)
        return int(match[1]) if match else None

    async def wifi_status(self) -> Json:
        interfaces = await self._wifi_interfaces()
        for item in interfaces:
            item.update({"channel": None, "client_count": 0, "clients": []})
            if not item["interface"]:
                continue
            name = validate_interface(item["interface"])
            item["channel"] = await self._channel_in_use(name)
            stations = await self._iwinfo(name, "assoclist")
            if stations is not None:
                clients = _parse_iwinfo_clients(stations)
            else:
                result = await self._ssh.execute(f"iw dev {name} station dump")
                if not result.ok:
                    item.update({"client_count": None, "clients": None})
                    item["clients_error"] = result.message
                    continue
                clients = _parse_iw_clients(result.stdout)
            item.update({"client_count": len(clients), "clients": clients})
        return {"interfaces": interfaces}

    async def firewall_rules(self, limit: int, offset: int) -> Json:
        for source, command in (
            ("nftables", "nft list ruleset"),
            ("iptables", "iptables -L -n -v"),
        ):
            result = await self._ssh.execute(command)
            if result.ok and result.stdout.strip():
                lines = redact_text(result.stdout).expandtabs(2).splitlines()
                page = _page("rules", lines, limit, offset)
                page["rules"] = "\n".join(page["rules"])
                return {"source": source, "unit": "lines", **page}
        raise RouterError("Could not read firewall rules with nft or iptables")

    async def uci_config(self, config: str, limit: int, offset: int) -> Json:
        raw = await self._read(f"uci show {validate_uci_config(config)}")
        entries = [
            {"key": key, "value": _redact_uci(key, values)} for key, values in _parse_uci(raw)
        ]
        return {"config": config, **_page("entries", entries, limit, offset)}

    # DHCP

    async def dhcp_leases(self) -> Json:
        result = await self._ssh.execute("cat /tmp/dhcp.leases")
        if not result.ok and "No such file" not in result.stderr:
            raise RouterError(f"Could not read DHCP leases: {result.message}")
        leases = []
        for line in result.stdout.splitlines() if result.ok else []:
            fields = line.split()
            if len(fields) < 4 or not fields[0].isdecimal():
                continue
            leases.append(
                {
                    "ip": fields[2],
                    "mac": fields[1].lower(),
                    "hostname": None if fields[3] == "*" else fields[3],
                    "expires_at_unix": int(fields[0]) or None,
                }
            )
        enabled_on = []
        for options in await self._dhcp_sections("dhcp"):
            ignored = options.get("ignore", ["0"])[0] in ("1", "on", "true", "yes", "enabled")
            if not ignored and options.get("dhcpv4") != ["disabled"]:
                enabled_on += options.get("interface", [])
        result: Json = {
            "dhcp_enabled_on": enabled_on,
            "lease_count": len(leases),
            "leases": leases,
        }
        if not enabled_on:
            result["note"] = _DHCP_OFF
        return result

    async def _dhcp_sections(self, kind: str) -> list[dict[str, list[str]]]:
        """Return the options of all sections of one type in the DHCP configuration."""
        sections: dict[str, dict[str, list[str]]] = {}
        types: dict[str, str] = {}
        for key, values in _parse_uci(await self._read("uci show dhcp")):
            _, section, *option = key.split(".")
            if option:
                sections.setdefault(section, {})[option[0]] = values
            else:
                types[section] = values[0]
        return [sections.get(section, {}) for section, value in types.items() if value == kind]

    async def static_leases(self) -> Json:
        leases = []
        for options in await self._dhcp_sections("host"):
            leases.append(
                {
                    "hostname": " ".join(options.get("name", [])) or None,
                    "macs": " ".join(options.get("mac", [])).lower().split(),
                    "ip": " ".join(options.get("ip", [])) or None,
                }
            )
        return {"static_lease_count": len(leases), "static_leases": leases}

    async def device(self, mac: str | None, ip: str | None) -> Json:
        if bool(mac) == bool(ip):
            raise InvalidInput("Provide either mac_address or ip_address")
        wanted = validate_mac(mac) if mac else validate_ip(ip or "")
        dhcp = await self.dhcp_leases()
        leases = dhcp["leases"]
        static = (await self.static_leases())["static_leases"]
        lease = next((item for item in leases if wanted in (item["mac"], item["ip"])), None)
        reservation = next(
            (item for item in static if wanted == item["ip"] or wanted in item["macs"]), None
        )
        # The boundaries keep 192.168.1.1 from matching 192.168.1.10.
        pattern = re.compile(rf"(?<![\w.:]){re.escape(wanted)}(?![\w:]|\.\d)", re.IGNORECASE)
        events = [
            line
            for line in await self._log_lines(_LOG_WINDOW)
            if _is_dhcp(line) and pattern.search(line)
        ]
        result: Json = {
            "device": wanted,
            "active_lease": lease,
            "static_lease": reservation,
            "recent_dhcp_events": events[-10:],
        }
        if "note" in dhcp:
            result["note"] = dhcp["note"]
        return result

    # Logs

    async def _log_lines(self, count: int) -> list[str]:
        return redact_text(await self._read(f"logread -l {count}")).splitlines()

    async def logs(self, lines: int, min_level: str | None) -> Json:
        if min_level is None:
            selected = await self._log_lines(lines)
        else:
            accepted = LOG_LEVELS[: LOG_LEVELS.index(min_level) + 1]
            pattern = re.compile(rf"\s[a-z0-9]+\.(?:{'|'.join(accepted)})\s")
            selected = [line for line in await self._log_lines(_LOG_WINDOW) if pattern.search(line)]
        selected = selected[-lines:]
        return {"line_count": len(selected), "logs": "\n".join(selected)}

    async def search_logs(self, term: str, limit: int, *, dhcp_only: bool = False) -> Json:
        needle = term.casefold()
        matches = [
            line
            for line in await self._log_lines(_LOG_WINDOW)
            if needle in line.casefold() and (not dhcp_only or _is_dhcp(line))
        ]
        return {
            "searched_lines": _LOG_WINDOW,
            "match_count": len(matches),
            "truncated": len(matches) > limit,
            "matches": "\n".join(matches[-limit:]),
        }

    # Active probes

    async def ping(self, host: str, count: int) -> Json:
        host = validate_host(host)
        result = await self._probe(f"ping -c {count} -W 2 {host}")
        return {"host": host, "reachable": result.ok, "output": _output(result)}

    async def traceroute(self, host: str) -> Json:
        host = validate_host(host)
        result = await self._probe(f"traceroute -n -q 1 -w 2 -m 15 {host}", timeout=45)
        return {"host": host, "completed": result.ok, "output": _output(result)}

    async def nslookup(self, host: str, dns_server: str | None) -> Json:
        command = f"nslookup {validate_host(host)}"
        if dns_server:
            command += f" {validate_host(dns_server)}"
        result = await self._probe(command)
        return {
            "host": host,
            "dns_server": dns_server or "router default",
            # BusyBox may exit with 0 even when the name does not exist.
            "resolved": result.ok
            and bool(re.search(r"^Name:|\bname = ", result.stdout, re.MULTILINE)),
            "output": _output(result),
        }

    async def _probe(self, command: str, timeout: int | None = None) -> CommandResult:  # noqa: ASYNC109
        result = await self._ssh.execute(command, timeout=timeout)
        if result.exit_code == 127:
            raise RouterError(f"{command.split()[0]} is not installed on the router")
        return result

    async def diagnose(self) -> Json:
        gateway = _default_gateway(await self._read("ip route show default"))
        checks: Json = {}
        if gateway:
            checks["gateway"] = await self.ping(gateway, 2)
        checks["internet"] = await self.ping("8.8.8.8", 2)
        checks["external_dns"] = await self.nslookup("openwrt.org", "8.8.8.8")
        checks["router_dns"] = await self.nslookup("openwrt.org", "127.0.0.1")
        failed = [
            name
            for name, check in checks.items()
            if not check.get("reachable", check.get("resolved"))
        ]
        return {
            "healthy": not failed,
            "failed_checks": failed,
            "gateway": gateway or "none with an IP address (normal for PPPoE and similar links)",
            "checks": checks,
        }

    async def wifi_scan(self, interface: str | None) -> Json:
        if interface:
            validate_interface(interface)
        active = {
            item["interface"]: item["band"]
            for item in await self._wifi_interfaces()
            if item["interface"]
        }
        name = interface or next(iter(active), None)
        if name is None:
            raise RouterError("The router has no active Wi-Fi interface to scan with")
        validate_interface(name)
        output = await self._iwinfo(name, "scan", timeout=45)
        if output is not None and "Scanning not possible" not in output:
            source, networks = "iwinfo", _parse_iwinfo_scan(output)
        else:
            source = "iw"
            result = await self._ssh.execute(f"iw dev {name} scan", timeout=45)
            if not result.ok:
                raise RouterError(f"Wi-Fi scan on {name} failed: {result.message}")
            networks = _parse_iw_scan(result.stdout)
        band = active.get(name)
        # One interface per band that this scan did not cover.
        others = {other: key for key, other in reversed(active.items()) if other != band}
        return {
            "interface": name,
            "band": band,
            "bands_not_scanned": [
                {"band": other, "interface": key} for other, key in others.items()
            ],
            "source": source,
            "network_count": len(networks),
            "networks": networks,
        }


def _board_summary(board: Json) -> Json:
    return {
        "hostname": board.get("hostname"),
        "model": board.get("model"),
        "openwrt_version": board.get("release", {}).get("description")
        or board.get("release", {}).get("version"),
    }


def _page(name: str, items: list[Any], limit: int, offset: int) -> Json:
    page = items[offset : offset + limit]
    end = offset + len(page)
    return {
        "total": len(items),
        "offset": offset,
        "returned": len(page),
        "next_offset": end if end < len(items) else None,
        name: page,
    }


def _parse_uci(raw: str) -> list[tuple[str, list[str]]]:
    """Parse ``uci show`` output, whose quoted values may contain quotes and newlines."""
    entries = []
    for key, value in _UCI_LINE.findall(raw):
        if value.startswith("'"):
            values = [item.replace("'\\''", "'") for item in _UCI_VALUE.findall(value)]
        else:
            values = [value]
        entries.append((key, values))
    return entries


def _redact_uci(key: str, values: list[str]) -> str | list[str]:
    if is_secret_key(key):
        return REDACTED
    cleaned = [redact_text(value) for value in values]
    return cleaned[0] if len(cleaned) == 1 else cleaned


def _is_dhcp(line: str) -> bool:
    folded = line.casefold()
    return "dhcp" in folded


def _output(result: CommandResult) -> str:
    return "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())


def _default_gateway(routes: str) -> str | None:
    match = re.search(r"^default via (\S+)", routes, re.MULTILINE)
    if not match:
        return None
    try:
        return str(ipaddress.ip_address(match[1]))
    except ValueError:
        return None


def _parse_iwinfo_clients(raw: str) -> list[Json]:
    clients = []
    for block in re.split(rf"^(?={_MAC}\s)", raw, flags=re.MULTILINE):
        head = re.match(rf"({_MAC})\s+(\S+) dBm.*?(?:(\d+) ms ago)?$", block, re.MULTILINE)
        if not head:
            continue
        rx = re.search(r"RX:\s*([\d.]+) MBit/s", block)
        tx = re.search(r"TX:\s*([\d.]+) MBit/s", block)
        clients.append(
            {
                "mac": head[1].lower(),
                "signal_dbm": _integer(head[2]),
                "inactive_ms": _integer(head[3]),
                "rx_mbit": float(rx[1]) if rx else None,
                "tx_mbit": float(tx[1]) if tx else None,
            }
        )
    return clients


def _parse_iw_clients(raw: str) -> list[Json]:
    clients = []
    for block in re.split(r"^(?=Station )", raw, flags=re.MULTILINE):
        head = re.match(rf"Station ({_MAC})", block)
        if not head:
            continue
        fields = dict(re.findall(r"^\s+([^:\n]+):\s+(-?[\d.]+)", block, re.MULTILINE))
        clients.append(
            {
                "mac": head[1].lower(),
                "signal_dbm": _integer(fields.get("signal")),
                "inactive_ms": _integer(fields.get("inactive time")),
                "rx_mbit": float(fields["rx bitrate"]) if "rx bitrate" in fields else None,
                "tx_mbit": float(fields["tx bitrate"]) if "tx bitrate" in fields else None,
            }
        )
    return clients


def _parse_iwinfo_scan(raw: str) -> list[Json]:
    networks = []
    for block in re.split(r"^(?=Cell \d+ - )", raw, flags=re.MULTILINE):
        bssid = re.search(rf"Address: ({_MAC})", block)
        if not bssid:
            continue
        ssid = re.search(r'^\s*ESSID: "(.*)"\s*$', block, re.MULTILINE)
        channel = re.search(r"\bChannel: (\d+)", block)
        signal = re.search(r"^\s*Signal: (-?\d+) dBm", block, re.MULTILINE)
        encryption = re.search(r"^\s*Encryption: (.+?)\s*$", block, re.MULTILINE)
        networks.append(
            {
                "bssid": bssid[1].lower(),
                "ssid": ssid[1] if ssid else None,
                "channel": _integer(channel[1]) if channel else None,
                "signal_dbm": _integer(signal[1]) if signal else None,
                "encryption": encryption[1] if encryption else None,
            }
        )
    return networks


def _parse_iw_scan(raw: str) -> list[Json]:
    networks = []
    for block in re.split(r"^(?=BSS )", raw, flags=re.MULTILINE):
        bssid = re.match(rf"BSS ({_MAC})", block)
        if not bssid:
            continue
        ssid = re.search(r"^\s*SSID: (.+)$", block, re.MULTILINE)
        frequency = re.search(r"^\s*freq: (\d+)", block, re.MULTILINE)
        signal = re.search(r"^\s*signal: (-?[\d.]+) dBm", block, re.MULTILINE)
        secured = re.search(r"^\s*(RSN|WPA):", block, re.MULTILINE)
        networks.append(
            {
                "bssid": bssid[1].lower(),
                "ssid": ssid[1] if ssid else None,
                "frequency_mhz": _integer(frequency[1]) if frequency else None,
                "signal_dbm": _integer(signal[1]) if signal else None,
                "encryption": secured[1] if secured else None,
            }
        )
    return networks


def _integer(value: str | None) -> int | None:
    try:
        return int(float(value)) if value is not None else None
    except ValueError:
        return None
