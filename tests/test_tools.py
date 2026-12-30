import json
from collections.abc import AsyncIterator

import pytest
from fake_router import SECRETS, WIRELESS
from mcp import Client

from openwrt_mcp.server import build_server

TOOL_CALLS = {
    "test_router_connection": {},
    "get_router_info": {},
    "get_router_context": {},
    "list_router_packages": {},
    "get_router_network_status": {},
    "get_router_wifi_status": {},
    "get_router_firewall_rules": {},
    "read_router_uci_config": {"config_name": "wireless"},
    "get_router_dhcp_leases": {},
    "get_dhcp_static_leases": {},
    "get_device_dhcp_details": {"mac_address": "AA:BB:CC:DD:EE:01"},
    "search_dhcp_logs": {"search_term": "laptop"},
    "get_router_logs": {},
    "search_router_logs": {"search_term": "laptop"},
    "ping_host": {"host": "192.0.2.1"},
    "traceroute_host": {"host": "8.8.8.8"},
    "nslookup_host": {"host": "openwrt.org"},
    "diagnose_router_connectivity": {},
    "wifi_scan": {},
}


@pytest.fixture
async def call(router, settings) -> AsyncIterator:
    async def call_tool(name: str, /, **arguments):
        async with Client(build_server(settings)) as client:
            result = await client.call_tool(name, arguments)
        if result.is_error:
            raise AssertionError(result.content[0].text)
        return result.structured_content

    yield call_tool


async def test_tools_are_listed_as_read_only(settings):
    async with Client(build_server(settings)) as client:
        tools = (await client.list_tools()).tools
    assert {tool.name for tool in tools} == set(TOOL_CALLS)
    assert all(tool.annotations.read_only_hint for tool in tools)


async def test_no_tool_leaks_secrets(call, router):
    calls = [*TOOL_CALLS.items()]
    calls += [("read_router_uci_config", {"config_name": name}) for name in ("network", "rpcd")]
    for name, arguments in calls:
        text = json.dumps(await call(name, **arguments))
        assert not [secret for secret in SECRETS if secret in text], name


async def test_system(call):
    info = await call("get_router_info")
    assert info["model"] == "Test Router"
    assert info["uptime_seconds"] == 12345
    assert info["memory_used_percent"] == 40.0
    context = await call("get_router_context")
    assert context["dhcp"] == {"dhcp_enabled_on": ["lan"], "lease_count": 2}
    assert context["errors"] == {}


async def test_context_reports_partial_failures(call, router):
    router.overrides["ubus call network.wireless status"] = ("", "Not found", 4)
    context = await call("get_router_context")
    assert "Not found" in context["errors"]["wifi"]
    assert context["network"]["interfaces"]


async def test_packages(call, router):
    page = await call("list_router_packages", limit=1)
    assert (page["package_manager"], page["total"], page["next_offset"]) == ("apk", 2, 1)
    page = await call("list_router_packages", name_contains="LUCI")
    assert page["packages"] == [{"name": "luci-app-firewall", "version": "2.0"}]
    router.overrides["command -v opkg"] = "/bin/opkg\n"
    router.overrides["opkg list-installed"] = "base-files - 1.0 - r1\n"
    page = await call("list_router_packages")
    assert page["packages"] == [{"name": "base-files", "version": "1.0 - r1"}]


async def test_network_and_wifi(call):
    wan = (await call("get_router_network_status"))["interfaces"][0]
    assert wan["addresses"] == ["203.0.113.5/24"]
    first, second = (await call("get_router_wifi_status"))["interfaces"]
    assert (first["ssid"], first["client_count"]) == ("Home", 2)
    assert (first["channel"], first["configured_channel"]) == (100, "auto")
    assert second["channel"] is None
    assert first["clients"][0] == {
        "mac": "aa:bb:cc:dd:ee:01",
        "signal_dbm": -52,
        "inactive_ms": 120,
        "rx_mbit": 866.7,
        "tx_mbit": 1200.9,
    }
    assert (second["radio"], second["disabled"], second["client_count"]) == ("radio1", True, 0)


async def test_wifi_clients_fall_back_to_iw(call, router):
    router.overrides["iwinfo phy0-ap0 assoclist"] = ("", "ash: iwinfo: not found", 127)
    router.overrides["iw dev phy0-ap0 station dump"] = (
        "Station aa:bb:cc:dd:ee:01 (on phy0-ap0)\n\tinactive time:\t30 ms\n"
        "\tsignal:  \t-52 [-55, -56] dBm\n\ttx bitrate:\t144.4 MBit/s MCS 15\n"
    )
    router.overrides["iwinfo phy0-ap0 info"] = ("", "ash: iwinfo: not found", 127)
    router.overrides["iw dev phy0-ap0 info"] = (
        "Interface phy0-ap0\n\tssid Home\n\tchannel 100 (5500 MHz), width: 80 MHz\n"
    )
    interface = (await call("get_router_wifi_status"))["interfaces"][0]
    assert interface["channel"] == 100
    assert interface["clients"] == [
        {
            "mac": "aa:bb:cc:dd:ee:01",
            "signal_dbm": -52,
            "inactive_ms": 30,
            "rx_mbit": None,
            "tx_mbit": 144.4,
        }
    ]


async def test_uci(call):
    result = await call("read_router_uci_config", config_name="wireless")
    entries = {entry["key"]: entry["value"] for entry in result["entries"]}
    assert entries["wireless.default_radio0.ssid"] == "It's\nhome"
    assert entries["wireless.default_radio0.key"] == "<REDACTED>"
    assert entries["wireless.default_radio0.wpa_group_rekey"] == "3600"
    assert result["total"] == 7


async def test_uci_shows_ssh_password_login_setting(call):
    result = await call("read_router_uci_config", config_name="dropbear")
    entries = {entry["key"]: entry["value"] for entry in result["entries"]}
    assert entries["dropbear.@dropbear[0].PasswordAuth"] == "on"
    assert entries["dropbear.@dropbear[0].RootPasswordAuth"] == "off"


async def test_dhcp(call):
    leases = (await call("get_router_dhcp_leases"))["leases"]
    assert leases[0]["mac"] == "aa:bb:cc:dd:ee:01"
    assert (leases[1]["hostname"], leases[1]["expires_at_unix"]) == (None, None)
    static = (await call("get_dhcp_static_leases"))["static_leases"]
    assert static == [
        {
            "hostname": "laptop",
            "macs": ["aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:09"],
            "ip": "192.168.1.10",
        }
    ]
    device = await call("get_device_dhcp_details", ip_address="192.168.1.10")
    assert device["active_lease"] == leases[0]
    assert device["static_lease"] == static[0]
    assert len(device["recent_dhcp_events"]) == 1  # not 192.168.1.100


@pytest.mark.parametrize("option", ["ignore='1'", "dhcpv4='disabled'"])
async def test_a_router_without_dhcp_says_so(call, router, option):
    assert "note" not in await call("get_router_dhcp_leases")
    router.overrides["cat /tmp/dhcp.leases"] = ("", "cat: No such file or directory", 1)
    router.overrides["uci show dhcp"] = (
        f"dhcp.lan=dhcp\ndhcp.lan.interface='lan'\ndhcp.lan.{option}\n"
    )
    leases = await call("get_router_dhcp_leases")
    assert (leases["dhcp_enabled_on"], leases["lease_count"]) == ([], 0)
    device = await call("get_device_dhcp_details", ip_address="192.168.1.10")
    context = await call("get_router_context")
    for result in (leases, device, context["dhcp"]):
        assert "turned off" in result["note"]


async def test_missing_lease_file_means_no_leases(call, router):
    router.overrides["cat /tmp/dhcp.leases"] = ("", "cat: No such file or directory", 1)
    assert (await call("get_router_dhcp_leases"))["lease_count"] == 0


async def test_logs(call):
    assert (await call("get_router_logs"))["line_count"] == 4
    severe = await call("get_router_logs", min_level="err")
    assert severe["logs"].endswith("something broke")
    assert severe["line_count"] == 1
    assert (await call("search_router_logs", search_term="LAPTOP"))["match_count"] == 2
    assert (await call("search_dhcp_logs", search_term="laptop"))["match_count"] == 1


async def test_probes(call):
    assert (await call("ping_host", host="192.0.2.1"))["reachable"] is False
    assert (await call("nslookup_host", host="openwrt.org"))["resolved"] is True
    diagnosis = await call("diagnose_router_connectivity")
    assert diagnosis["failed_checks"] == ["router_dns"]
    first, hidden = (await call("wifi_scan"))["networks"]
    assert (first["ssid"], first["channel"], first["signal_dbm"]) == ("Neighbour", 36, -80)
    assert hidden["ssid"] is None


@pytest.mark.parametrize("bad", ["x; reboot", "$(reboot)", "`reboot`", "x\nreboot", "-x", "x|sh"])
@pytest.mark.parametrize(
    ("tool", "arguments", "parameter"),
    [
        ("ping_host", {}, "host"),
        ("traceroute_host", {}, "host"),
        ("nslookup_host", {}, "host"),
        ("nslookup_host", {"host": "openwrt.org"}, "dns_server"),
        ("wifi_scan", {}, "interface"),
        ("read_router_uci_config", {}, "config_name"),
        ("get_device_dhcp_details", {}, "mac_address"),
        ("get_device_dhcp_details", {}, "ip_address"),
    ],
)
async def test_injection_never_reaches_the_router(
    router, settings, bad, tool, arguments, parameter
):
    async with Client(build_server(settings)) as client:
        result = await client.call_tool(tool, arguments | {parameter: bad})
    assert result.is_error
    assert not router.connections


async def test_text_filters_never_reach_the_router(call, router):
    for tool, parameter in (
        ("search_router_logs", "search_term"),
        ("search_dhcp_logs", "search_term"),
        ("list_router_packages", "name_contains"),
    ):
        await call(tool, **{parameter: "x; reboot"})
    assert not any("reboot" in command for command in router.commands)


async def test_wifi_scan_names_its_band_and_the_missing_ones(call, router):
    scan = await call("wifi_scan")
    assert (scan["interface"], scan["band"], scan["bands_not_scanned"]) == ("phy0-ap0", "5g", [])

    status = json.loads(json.dumps(WIRELESS))
    status["radio1"]["interfaces"] = [{"ifname": "phy1-ap0"}, {"ifname": "phy1-ap1"}]
    router.overrides["ubus call network.wireless status"] = json.dumps(status)
    scan = await call("wifi_scan")
    assert scan["bands_not_scanned"] == [{"band": "2g", "interface": "phy1-ap0"}]


async def test_wifi_scan_with_an_unknown_interface_fails(router, settings):
    # This is how a real router answers: iwinfo exits with 0 and prints its usage to stderr.
    router.overrides["iwinfo wlan9 scan"] = ("", "Usage:\n\tiwinfo <device> info\n", 0)
    router.overrides["iw dev wlan9 scan"] = ("", "command failed: No such device (-19)", 237)
    async with Client(build_server(settings)) as client:
        result = await client.call_tool("wifi_scan", {"interface": "wlan9"})
    assert result.is_error
    assert "No such device" in result.content[0].text
