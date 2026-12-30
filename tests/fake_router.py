"""An SSH server that answers the way an OpenWrt router does."""

import asyncio
import json
from dataclasses import dataclass, field

import asyncssh

PASSWORD = "correct horse"
SECRETS = ("wifi-psk-1", "wep-key-2", "pppoe-pw-3", "wg-private-4", "wg-shared-5", "log-pw-6",
           "sae-pw-7", "$1$hash$8")  # fmt: skip

WIRELESS = {
    "radio0": {
        "up": True,
        "disabled": False,
        "config": {"band": "5g", "channel": "auto", "htmode": "HE80"},
        "interfaces": [
            {
                "section": "default_radio0",
                "ifname": "phy0-ap0",
                "config": {
                    "mode": "ap",
                    "ssid": "Home",
                    "encryption": "sae-mixed",
                    "key": "wifi-psk-1",
                    "network": ["lan"],
                },
            }
        ],
    },
    "radio1": {"up": False, "disabled": True, "config": {"band": "2g"}, "interfaces": []},
}

INTERFACES = {
    "interface": [
        {
            "interface": "wan",
            "up": True,
            "proto": "dhcp",
            "l3_device": "eth1",
            "uptime": 1000,
            "ipv4-address": [{"address": "203.0.113.5", "mask": 24}],
            "route": [{"target": "0.0.0.0", "mask": 0, "nexthop": "203.0.113.1"}],
            "dns-server": ["203.0.113.53"],
            "data": {"password": "pppoe-pw-3"},
        }
    ]
}

LOG = """\
Tue Dec 30 08:00:00 2026 daemon.info dnsmasq-dhcp[1]: DHCPACK(br-lan) 192.168.1.10 aa:bb:cc:dd:ee:01 laptop
Tue Dec 30 08:00:01 2026 daemon.info dnsmasq-dhcp[1]: DHCPACK(br-lan) 192.168.1.100 aa:bb:cc:dd:ee:02 phone
Tue Dec 30 08:00:02 2026 daemon.warn hostapd: laptop wpa_passphrase=log-pw-6
Tue Dec 30 08:00:03 2026 kern.err kernel: something broke
"""  # noqa: E501

RESPONSES: dict[str, str | tuple[str, str, int]] = {
    "ubus call system board": json.dumps(
        {
            "kernel": "6.12.1",
            "hostname": "OpenWrt",
            "model": "Test Router",
            "release": {
                "version": "25.12.0",
                "description": "OpenWrt 25.12.0",
                "target": "mediatek/filogic",
            },
        }
    ),
    "ubus call network.interface dump": json.dumps(INTERFACES),
    "ubus call network.wireless status": json.dumps(WIRELESS),
    "cat /proc/uptime": "12345.67 23456.78\n",
    "cat /proc/loadavg": "0.10 0.20 0.30 1/100 1234\n",
    "cat /proc/meminfo": "MemTotal:  1000 kB\nMemFree:  100 kB\nMemAvailable:  600 kB\n",
    "cat /tmp/dhcp.leases": "1798620000 AA:BB:CC:DD:EE:01 192.168.1.10 laptop 01:aa\n"
    "0 aa:bb:cc:dd:ee:02 192.168.1.100 * *\nduid 00:01\n",
    "nft list ruleset": "table inet fw4 {\n\tchain input {\n\t}\n}\n",
    "ip route show default": "default via 203.0.113.1 dev eth1 proto static src 203.0.113.5\n",
    "uci show wireless": "wireless.radio0=wifi-device\n"
    "wireless.default_radio0=wifi-iface\n"
    "wireless.default_radio0.ssid='It'\\''s\nhome'\n"
    "wireless.default_radio0.key='wifi-psk-1'\n"
    "wireless.default_radio0.key2='wep-key-2'\n"
    "wireless.default_radio0.sae_password='sae-pw-7' 'sae-pw-7'\n"
    "wireless.default_radio0.wpa_group_rekey='3600'\n",
    "uci show network": "network.wan=interface\nnetwork.wan.password='pppoe-pw-3'\n"
    "network.wg0.private_key='wg-private-4'\nnetwork.@wireguard_wg0[0].public_key='public'\n"
    "network.@wireguard_wg0[0].preshared_key='wg-shared-5'\n",
    "uci show rpcd": "rpcd.@login[0]=login\nrpcd.@login[0].password='$1$hash$8'\n",
    "uci show dropbear": "dropbear.@dropbear[0]=dropbear\n"
    "dropbear.@dropbear[0].PasswordAuth='on'\ndropbear.@dropbear[0].RootPasswordAuth='off'\n",
    "uci show dhcp": "dhcp.lan=dhcp\ndhcp.lan.interface='lan'\n"
    "dhcp.wan=dhcp\ndhcp.wan.interface='wan'\n"
    "dhcp.wan.ignore='1'\ndhcp.lan.ip='not-a-host'\ndhcp.@host[0]=host\n"
    "dhcp.@host[0].name='laptop'\ndhcp.@host[0].mac='AA:BB:CC:DD:EE:01' 'AA:BB:CC:DD:EE:09'\n"
    "dhcp.@host[0].ip='192.168.1.10'\n",
    "command -v opkg": ("", "", 127),
    "command -v apk": "/usr/bin/apk\n",
    "apk list --installed --manifest": "base-files 1.0\nluci-app-firewall 2.0\n",
    "iwinfo phy0-ap0 assoclist": "AA:BB:CC:DD:EE:01  -52 dBm / -95 dBm (SNR 43)  120 ms ago\n"
    "\tRX: 866.7 MBit/s, VHT-MCS 9, 80MHz      10 Pkts.\n"
    "\tTX: 1200.9 MBit/s, HE-MCS 11, 80MHz     20 Pkts.\n"
    "\texpected throughput: unknown\n\n"
    "AA:BB:CC:DD:EE:02  -70 dBm / unknown (SNR -70)  10 ms ago\n"
    "\tRX: 6.0 MBit/s   10 Pkts.\n\tTX: 6.0 MBit/s   20 Pkts.\n",
    # An SSID may contain anything, also text that looks like a channel.
    "iwinfo phy0-ap0 info": 'phy0-ap0 ESSID: "Mode: Channel: 9 (x)"\n'
    "         Access Point: AA:BB:CC:DD:EE:00\n"
    "         Mode: Master  Channel: 100 (5.500 GHz)  HT Mode: HE80\n"
    "         Center Channel 1: 106 2: unknown\n",
    "iwinfo phy0-ap0 scan": "Cell 01 - Address: 11:22:33:44:55:66\n"
    '          ESSID: "Neighbour"\n'
    "          Mode: Master  Frequency: 5.180 GHz  Band: 5 GHz  Channel: 36\n"
    "          Signal: -80 dBm  Quality: 30/70\n"
    "          Encryption: WPA2 PSK (CCMP)\n\n"
    "Cell 02 - Address: 11:22:33:44:55:67\n          ESSID: unknown\n",
    "ping -c 2 -W 2 203.0.113.1": "2 packets received\n",
    "ping -c 2 -W 2 8.8.8.8": "2 packets received\n",
    "ping -c 4 -W 2 192.0.2.1": ("4 packets transmitted, 0 packets received\n", "", 1),
    "traceroute -n -q 1 -w 2 -m 15 8.8.8.8": " 1  203.0.113.1  1.0 ms\n",
    "nslookup openwrt.org": "Name:\topenwrt.org\nAddress: 192.0.2.80\n",
    "nslookup openwrt.org 8.8.8.8": "Name:\topenwrt.org\nAddress: 192.0.2.80\n",
    "nslookup openwrt.org 127.0.0.1": "Server:\t127.0.0.1\nAddress:\t127.0.0.1:53\n\n"
    "** server can't find openwrt.org: NXDOMAIN\n",
}


@dataclass
class FakeRouter:
    host_key: asyncssh.SSHKey = field(
        default_factory=lambda: asyncssh.generate_private_key("ssh-ed25519")
    )
    commands: list[str] = field(default_factory=list)
    passwords: list[str] = field(default_factory=list)
    overrides: dict[str, str | tuple[str, str, int]] = field(default_factory=dict)
    connections: list[asyncssh.SSHServerConnection] = field(default_factory=list)
    port: int = 0
    _server: asyncssh.SSHAcceptor | None = None

    async def start(self, address: str = "127.0.0.1") -> None:
        self._server = await asyncssh.create_server(
            lambda: _Login(self),
            address,
            self.port,
            server_host_keys=[self.host_key],
            process_factory=self._handle,
        )
        self.port = self._server.get_port()

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            for connection in self.connections:
                connection.abort()
            await self._server.wait_closed()

    async def _handle(self, process: asyncssh.SSHServerProcess) -> None:
        command = process.command or ""
        self.commands.append(command)
        name = "logread" if command.startswith("logread -l ") else command
        response = self.overrides.get(name) or RESPONSES.get(name)
        if name == "logread":
            response = response or LOG
        if response == "HANG":
            await asyncio.sleep(60)
        if response is None:
            response = ("", f"fake router: unexpected command {command}\n", 1)
        stdout, stderr, code = (response, "", 0) if isinstance(response, str) else response
        process.stdout.write(stdout)
        process.stderr.write(stderr)
        process.exit(code)


class _Login(asyncssh.SSHServer):
    def __init__(self, router: FakeRouter) -> None:
        self.router = router

    def connection_made(self, conn: asyncssh.SSHServerConnection) -> None:
        self.router.connections.append(conn)

    def begin_auth(self, username: str) -> bool:
        return True

    def password_auth_supported(self) -> bool:
        return True

    def validate_password(self, username: str, password: str) -> bool:
        self.router.passwords.append(password)
        return username == "root" and password == PASSWORD
