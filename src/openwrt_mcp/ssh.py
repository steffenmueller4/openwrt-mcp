"""Password-authenticated SSH connection that only runs allowlisted commands."""

import asyncio
import logging
import os
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

import asyncssh

from openwrt_mcp.commands import ensure_allowed
from openwrt_mcp.config import Settings

logger = logging.getLogger(__name__)

MAX_OUTPUT_BYTES = 1024 * 1024
_FIRST_USE_KEY_ALGS = ["ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384",
                       "ecdsa-sha2-nistp521", "rsa-sha2-512", "rsa-sha2-256"]  # fmt: skip


class RouterError(Exception):
    """The router could not be reached or a command could not be completed."""


class _OutputTooLarge(Exception):
    pass


@dataclass(frozen=True, slots=True)
class CommandResult:
    stdout: str
    stderr: str
    exit_code: int

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    @property
    def message(self) -> str:
        return (self.stderr.strip() or self.stdout.strip() or f"exit code {self.exit_code}")[:300]


class _HostKeyClient(asyncssh.SSHClient):
    """Accepts an unknown host key only when no key has been saved for the router yet."""

    def __init__(self, first_use: bool) -> None:
        self.first_use = first_use
        self.new_key: asyncssh.SSHKey | None = None

    def validate_host_public_key(
        self, host: str, addr: str, port: int, key: asyncssh.SSHKey
    ) -> bool:
        if self.first_use:
            self.new_key = key
        return self.first_use


class RouterSSH:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._connection: asyncssh.SSHClientConnection | None = None
        self._lock = asyncio.Lock()

    async def execute(self, command: str, *, timeout: int | None = None) -> CommandResult:  # noqa: ASYNC109
        """Run one allowlisted command. A failed command is never repeated automatically."""
        ensure_allowed(command)
        limit = max(self._settings.timeout, timeout or 0)
        async with self._lock:
            connection = await self._connect()
            try:
                async with asyncio.timeout(limit):
                    return await self._run(connection, command)
            except TimeoutError as exc:
                await self._discard()
                raise RouterError(f"Command timed out after {limit} seconds") from exc
            except _OutputTooLarge as exc:
                await self._discard()
                raise RouterError("Command output exceeded the 1 MiB limit") from exc
            except (asyncssh.Error, OSError) as exc:
                await self._discard()
                raise RouterError("SSH connection to the router was lost") from exc
            except BaseException:
                await self._discard()
                raise

    async def close(self) -> None:
        async with self._lock:
            await self._discard()

    async def _run(self, connection: asyncssh.SSHClientConnection, command: str) -> CommandResult:
        process: Any = await connection.create_process(
            command, encoding=None, stdin=asyncssh.DEVNULL
        )
        received = 0

        async def read(stream: Any) -> bytes:
            nonlocal received
            chunks = []
            while chunk := await stream.read(16384):
                received += len(chunk)
                if received > MAX_OUTPUT_BYTES:
                    raise _OutputTooLarge
                chunks.append(chunk)
            return b"".join(chunks)

        try:
            # gather, not TaskGroup: callers need the plain exception, not a group.
            stdout, stderr = await asyncio.gather(read(process.stdout), read(process.stderr))
            await process.wait_closed()
        except BaseException:
            # Stop the remote program too; closing the connection may leave it running.
            with suppress(OSError):
                process.kill()
            process.close()
            raise
        if process.exit_status is None:
            raise asyncssh.ConnectionLost("Command ended without an exit status")
        return CommandResult(
            stdout.decode(errors="replace"), stderr.decode(errors="replace"), process.exit_status
        )

    async def _connect(self) -> asyncssh.SSHClientConnection:
        if self._connection is not None:
            if not self._connection.is_closed():
                return self._connection
            await self._discard()

        settings = self._settings
        target = f"{settings.host}:{settings.port}"
        known = self._load_known_hosts()
        first_use = not known[0]
        client = _HostKeyClient(first_use)
        options: dict[str, Any] = {}
        if first_use:
            options["server_host_key_algs"] = _FIRST_USE_KEY_ALGS
        try:
            async with asyncio.timeout(settings.timeout):
                connection, _ = await asyncssh.create_connection(
                    lambda: client,
                    settings.host,
                    settings.port,
                    username=settings.username,
                    password=settings.password,
                    preferred_auth=["password", "keyboard-interactive"],
                    client_keys=None,
                    agent_path=None,
                    config=[],
                    # A callable, because AsyncSSH replaces an empty value with the
                    # user's own ~/.ssh/known_hosts.
                    known_hosts=lambda host, addr, port: known,
                    keepalive_interval=30,
                    **options,
                )
        except asyncssh.PermissionDenied as exc:
            raise RouterError(
                f"The router at {target} rejected the login for user {settings.username!r}. "
                "Check OPENWRT_USERNAME and OPENWRT_PASSWORD, and that password login is "
                "enabled in the router's SSH settings"
            ) from exc
        except (asyncssh.HostKeyNotVerifiable, asyncssh.KeyExchangeFailed) as exc:
            if first_use:
                raise RouterError(
                    f"Could not agree on a secure SSH connection with {target}: {exc}"
                ) from exc
            raise RouterError(
                f"The SSH host key of {target} does not match the saved one, so the password was "
                "not sent. This is expected after reinstalling the router, but it can also mean "
                "another device is impersonating it. If you trust the change, remove the entry "
                f"for {_known_hosts_name(settings)} from {settings.known_hosts}"
            ) from exc
        except TimeoutError as exc:
            raise RouterError(f"Connecting to {target} timed out") from exc
        except (asyncssh.Error, OSError) as exc:
            raise RouterError(f"Could not connect to {target}: {exc}") from exc

        if client.new_key is not None:
            try:
                self._save_host_key(client.new_key)
            except OSError as exc:
                connection.abort()
                raise RouterError(
                    f"Could not save the router's host key to {settings.known_hosts}: "
                    f"{exc.strerror}. The file must be writable so that a changed key is noticed"
                ) from exc
        self._connection = connection
        return connection

    async def _discard(self) -> None:
        connection, self._connection = self._connection, None
        if connection is None:
            return
        connection.close()
        try:
            async with asyncio.timeout(2):
                await connection.wait_closed()
        except TimeoutError, asyncssh.Error, OSError:
            connection.abort()

    def _load_known_hosts(self) -> Any:
        path = self._settings.known_hosts
        try:
            data = path.read_text()
        except FileNotFoundError:
            data = ""
        except (OSError, UnicodeError) as exc:
            raise RouterError(f"Could not read the saved host keys in {path}") from exc
        port = None if self._settings.port == 22 else self._settings.port
        try:
            return asyncssh.import_known_hosts(data).match(self._settings.host, "", port)
        except ValueError as exc:
            raise RouterError(f"The saved host keys in {path} are not valid: {exc}") from exc

    def _save_host_key(self, key: asyncssh.SSHKey) -> None:
        path = self._settings.known_hosts
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        algorithm, data = key.export_public_key("openssh").decode().split()[:2]
        line = f"{_known_hosts_name(self._settings)} {algorithm} {data}\n"
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(descriptor, "r+b", buffering=0) as handle:
            size = handle.seek(0, os.SEEK_END)
            if size:
                handle.seek(size - 1)
                if handle.read(1) != b"\n":
                    line = "\n" + line
            handle.write(line.encode())
        logger.warning("First connection: saved host key %s to %s", key.get_fingerprint(), path)


def _known_hosts_name(settings: Settings) -> str:
    return settings.host if settings.port == 22 else f"[{settings.host}]:{settings.port}"
