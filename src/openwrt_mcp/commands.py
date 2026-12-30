"""The complete set of commands this server may run on the router.

Every command passes through ``ensure_allowed`` immediately before it is sent. The
login is usually root, so this allowlist is what makes the server read-only: extend it
only with commands that cannot change the router.

Parts of the allowlist are adapted from paulomac1000/openwrt-mcp (MIT), see
THIRD_PARTY_NOTICES.md.
"""

import ipaddress
import re

UCI_CONFIGS = ("dhcp", "dropbear", "firewall", "luci", "network", "rpcd", "system", "uhttpd",
               "wireless")  # fmt: skip

_HOST = r"[A-Za-z0-9:][A-Za-z0-9.:_-]{0,252}"
_INTERFACE = r"[A-Za-z0-9][A-Za-z0-9._-]{0,14}"
_NUMBER = r"[0-9]{1,4}"

_ALLOWED = re.compile(
    "|".join(
        (
            r"ubus call system board",
            r"ubus call network\.interface dump",
            r"ubus call network\.wireless status",
            r"cat /proc/(?:uptime|meminfo|loadavg)",
            r"cat /tmp/dhcp\.leases",
            r"nft list ruleset",
            r"iptables -L -n -v",
            r"ip route show default",
            rf"uci show (?:{'|'.join(UCI_CONFIGS)})",
            rf"logread -l {_NUMBER}",
            r"command -v (?:opkg|apk)",
            r"opkg list-installed",
            r"apk list --installed --manifest",
            rf"iwinfo {_INTERFACE} (?:assoclist|info|scan)",
            rf"iw dev {_INTERFACE} (?:info|station dump|scan|scan dump)",
            rf"ping -c {_NUMBER} -W {_NUMBER} {_HOST}",
            rf"traceroute -n -q 1 -w 2 -m 15 {_HOST}",
            rf"nslookup {_HOST}(?: {_HOST})?",
        )
    )
)


class InvalidInput(ValueError):
    """A tool argument is malformed."""


class CommandNotAllowed(Exception):
    """A command is not on the read-only allowlist."""


def ensure_allowed(command: str) -> str:
    if not _ALLOWED.fullmatch(command):
        raise CommandNotAllowed("Command is not on the read-only allowlist")
    return command


def validate_host(value: str) -> str:
    """Accept an IP address or hostname and nothing that could be read as an option."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        pass
    else:
        if "%" not in value:
            return str(address)
    label = r"[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,62})"
    if len(value) <= 253 and re.fullmatch(rf"[A-Za-z0-9](?:[A-Za-z0-9_-]{{0,62}})(?:\.{label})*\.?",
                                          value):  # fmt: skip
        return value
    raise InvalidInput("Invalid hostname or IP address")


def validate_interface(value: str) -> str:
    if not re.fullmatch(_INTERFACE, value):
        raise InvalidInput("Invalid wireless interface name")
    return value


def validate_uci_config(value: str) -> str:
    if value not in UCI_CONFIGS:
        raise InvalidInput(f"Unknown UCI config. Available: {', '.join(UCI_CONFIGS)}")
    return value


def validate_mac(value: str) -> str:
    normalized = value.strip().lower().replace("-", ":")
    if not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", normalized):
        raise InvalidInput("Invalid MAC address")
    return normalized


def validate_ip(value: str) -> str:
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError as exc:
        raise InvalidInput("Invalid IP address") from exc
