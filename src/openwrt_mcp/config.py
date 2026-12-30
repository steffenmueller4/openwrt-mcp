"""Settings read from environment variables."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from openwrt_mcp.commands import InvalidInput, validate_host


class ConfigError(Exception):
    """The environment does not describe a usable router connection."""


@dataclass(frozen=True, slots=True)
class Settings:
    host: str
    password: str = field(repr=False)
    username: str = "root"
    port: int = 22
    timeout: int = 30
    known_hosts: Path = Path("~/.config/openwrt-mcp/known_hosts")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env

        host = env.get("OPENWRT_HOST", "").strip()
        password = env.get("OPENWRT_PASSWORD", "")
        missing = [
            name
            for name, value in (("OPENWRT_HOST", host), ("OPENWRT_PASSWORD", password))
            if not value
        ]
        if missing:
            raise ConfigError(f"Missing required environment variable: {', '.join(missing)}")
        try:
            validate_host(host)
        except InvalidInput as exc:
            raise ConfigError(
                "OPENWRT_HOST must be a plain hostname or IP address such as 192.168.1.1, "
                "without http:// or a port (use OPENWRT_PORT for the SSH port)"
            ) from exc

        known_hosts = env.get("OPENWRT_KNOWN_HOSTS", "").strip()
        return cls(
            host=host,
            password=password,
            username=env.get("OPENWRT_USERNAME", "").strip() or "root",
            port=_integer(env, "OPENWRT_PORT", 22, 1, 65535),
            timeout=_integer(env, "OPENWRT_TIMEOUT", 30, 1, 300),
            known_hosts=Path(known_hosts or "~/.config/openwrt-mcp/known_hosts").expanduser(),
        )


def _integer(env: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = low - 1
    if not low <= value <= high:
        raise ConfigError(f"{name} must be a whole number between {low} and {high}")
    return value
