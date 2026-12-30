from pathlib import Path

import pytest

from openwrt_mcp.commands import (
    CommandNotAllowed,
    InvalidInput,
    ensure_allowed,
    validate_host,
    validate_interface,
    validate_mac,
)
from openwrt_mcp.config import ConfigError, Settings
from openwrt_mcp.redact import is_secret_key, is_secret_option, redact_text

ENV = {"OPENWRT_HOST": "192.168.1.1", "OPENWRT_PASSWORD": "pw with spaces "}


def test_only_host_and_password_are_needed():
    settings = Settings.from_env(ENV)
    assert (settings.username, settings.port, settings.timeout) == ("root", 22, 30)
    assert settings.password == "pw with spaces "
    assert settings.known_hosts == Path.home() / ".config/openwrt-mcp/known_hosts"
    assert "pw with" not in repr(settings)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"OPENWRT_HOST": ""}, "OPENWRT_HOST"),
        ({"OPENWRT_PASSWORD": ""}, "OPENWRT_PASSWORD"),
        ({"OPENWRT_HOST": "http://192.168.1.1"}, "without http://"),
        ({"OPENWRT_PORT": "0"}, "OPENWRT_PORT"),
        ({"OPENWRT_TIMEOUT": "soon"}, "OPENWRT_TIMEOUT"),
    ],
)
def test_bad_configuration_is_explained(change, message):
    with pytest.raises(ConfigError, match=message):
        Settings.from_env(ENV | change)


@pytest.mark.parametrize(
    "command",
    [
        "",
        "reboot",
        "ubus call system reboot",
        "uci set network.lan.ipaddr=10.0.0.1",
        "uci commit",
        "uci show",
        "uci show shadow",
        "ifdown wan",
        "/etc/init.d/network restart",
        "cat /etc/shadow",
        "nft flush ruleset",
        "opkg install x",
        "logread -l 5 -f",
        "logread -l 5\nreboot",
        "logread -l 5\n",
        "logread -l ٣",
        "ping -c 1 -W 2 a;reboot",
        "ping -c 1 -W 2 $(reboot)",
        "ping -c 1 -W 2 -f",
        "nslookup a b c",
        "iw dev wlan0 del",
        "iwinfo wlan0 scan | sh",
    ],
)
def test_other_commands_are_refused(command):
    with pytest.raises(CommandNotAllowed):
        ensure_allowed(command)


@pytest.mark.parametrize("host", ["8.8.8.8", "::1", "2001:db8::1", "openwrt.org", "my-host.lan."])
def test_valid_hosts(host):
    assert validate_host(host) == host
    ensure_allowed(f"ping -c 1 -W 2 {host}")


@pytest.mark.parametrize(
    "host", ["", "-f", "a b", "a;b", "a\n", "a/b", "$(x)", "fe80::1%eth0;id", "a..b", "ü.de"]
)
def test_invalid_hosts(host):
    with pytest.raises(InvalidInput):
        validate_host(host)


def test_other_validators():
    assert validate_mac("AA-BB-CC-DD-EE-FF") == "aa:bb:cc:dd:ee:ff"
    for validate, value in ((validate_mac, "aa:bb"), (validate_interface, "wlan0 del")):
        with pytest.raises(InvalidInput):
            validate(value)


@pytest.mark.parametrize(
    "name",
    ["key", "key1", "key4", "private_key", "preshared_key", "password", "sae_password",
     "auth_secret", "priv_key_pwd", "wpa_psk_file", "wps_pin", "pincode", "r0kh"],
)  # fmt: skip
def test_secret_options(name):
    assert is_secret_option(name)


@pytest.mark.parametrize(
    "name",
    ["public_key", "ssid", "wpa_group_rekey", "encryption", "ipaddr", "mac", "ping",
     "PasswordAuth", "RootPasswordAuth", "key_type", "wpa_disable_eapol_key_retries",
     "ppsk", "ft_psk_generate_local"],
)  # fmt: skip
def test_ordinary_options(name):
    assert not is_secret_option(name)


def test_only_the_exact_luci_key_is_public():
    assert not is_secret_key("luci.flash_keep.passwd")
    for key in ("luci.other.passwd", "rpcd.flash_keep.passwd", "luci.flash_keep.password"):
        assert is_secret_key(key)
    assert not is_secret_key("wireless.key")  # a section, not an option


@pytest.mark.parametrize(
    "text",
    [
        "password=hunter2",
        "wpa_passphrase: 'hunter2 more'",
        'x "key": "hunter2"',
        "key1=hunter2",
        "https://user:hunter2@example.org/",
        "Authorization: Basic hunter2",
        "-----BEGIN PRIVATE KEY-----\nhunter2",
    ],
)
def test_secrets_in_text(text):
    assert "hunter2" not in redact_text(text)


def test_ordinary_text_is_kept():
    line = "daemon.info dnsmasq-dhcp[1]: DHCPACK(br-lan) 192.168.1.10 aa:bb:cc:dd:ee:01 laptop"
    assert redact_text(line) == line
