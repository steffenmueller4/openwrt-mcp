import asyncio
import stat
from dataclasses import replace

import asyncssh
import pytest
from fake_router import FakeRouter

from openwrt_mcp.commands import CommandNotAllowed
from openwrt_mcp.config import Settings
from openwrt_mcp.ssh import RouterError, RouterSSH

BOARD = "ubus call system board"


async def run_once(settings: Settings, command: str = BOARD):
    ssh = RouterSSH(settings)
    try:
        return await ssh.execute(command)
    finally:
        await ssh.close()


def with_(settings: Settings, **changes) -> Settings:
    return replace(settings, **changes)


async def test_first_use_saves_the_key_and_reuses_the_connection(router, settings):
    ssh = RouterSSH(settings)
    assert (await ssh.execute(BOARD)).ok
    assert (await ssh.execute(BOARD)).ok
    await ssh.close()
    assert len(router.connections) == 1
    saved = settings.known_hosts.read_text()
    assert saved.startswith(f"[127.0.0.1]:{router.port} ssh-ed25519 ")
    assert stat.S_IMODE(settings.known_hosts.stat().st_mode) == 0o600
    await run_once(settings)
    assert settings.known_hosts.read_text() == saved


@pytest.mark.parametrize("new_type", ["ssh-ed25519", "ecdsa-sha2-nistp256"])
async def test_changed_key_is_refused_before_sending_the_password(router, settings, new_type):
    await run_once(settings)
    await router.stop()
    other = FakeRouter(host_key=asyncssh.generate_private_key(new_type), port=router.port)
    await other.start()
    try:
        with pytest.raises(RouterError, match="does not match the saved one") as error:
            await run_once(settings)
        assert str(settings.known_hosts) in str(error.value)
        assert other.connections and not other.passwords and not other.commands
    finally:
        await other.stop()


async def test_wrong_password_is_explained_and_saves_no_key(router, settings):
    with pytest.raises(RouterError, match="OPENWRT_PASSWORD") as error:
        await run_once(with_(settings, password="wrong-password"))
    assert "wrong-password" not in str(error.value)
    assert not settings.known_hosts.exists()


async def test_users_own_ssh_files_are_ignored(router, settings, tmp_path, monkeypatch):
    # This file trusts a different key. If it were used, the connection would be refused.
    other = asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode()
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh/known_hosts").write_text(f"[127.0.0.1]:{router.port} {other}")
    (tmp_path / ".ssh/config").write_text("Host *\n  User nobody\n  Port 1\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert (await run_once(settings)).ok


async def test_unwritable_key_file_fails(router, settings, tmp_path):
    (tmp_path / "locked").mkdir(mode=0o500)
    with pytest.raises(RouterError, match="Could not save"):
        await run_once(with_(settings, known_hosts=tmp_path / "locked" / "known_hosts"))
    assert not router.commands


async def test_unreachable_router(router, settings):
    await router.stop()
    with pytest.raises(RouterError, match="Could not connect"):
        await run_once(settings)


async def test_timeout_then_recovery(router, settings):
    router.overrides["cat /proc/uptime"] = "HANG"
    ssh = RouterSSH(with_(settings, timeout=2))
    with pytest.raises(RouterError, match="timed out after 2 seconds"):
        await ssh.execute("cat /proc/uptime")
    assert (await ssh.execute(BOARD)).ok
    assert len(router.connections) == 2
    await ssh.close()


async def test_output_limit(router, settings):
    router.overrides["nft list ruleset"] = "x" * (1024 * 1024 + 1)
    with pytest.raises(RouterError, match="1 MiB"):
        await run_once(settings, "nft list ruleset")


async def test_reconnects_after_a_drop(router, settings):
    ssh = RouterSSH(settings)
    await ssh.execute(BOARD)
    router.connections[0].abort()
    await asyncio.sleep(0.1)
    assert (await ssh.execute(BOARD)).ok
    await ssh.close()


async def test_drop_during_a_command_is_reported_and_not_repeated(router, settings):
    router.overrides["cat /proc/uptime"] = "HANG"
    ssh = RouterSSH(settings)
    task = asyncio.create_task(ssh.execute("cat /proc/uptime"))
    async with asyncio.timeout(5):
        while not router.commands:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    router.connections[0].abort()
    with pytest.raises(RouterError, match="lost"):
        await task
    assert router.commands == ["cat /proc/uptime"]


async def test_forbidden_command_never_connects(router, settings):
    with pytest.raises(CommandNotAllowed):
        await run_once(settings, "reboot")
    assert not router.connections
