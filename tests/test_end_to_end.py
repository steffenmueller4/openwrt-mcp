"""Run the real program over stdio, both installed locally and as the Docker image."""

import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import asyncssh
import pytest
from fake_router import PASSWORD, SECRETS, FakeRouter
from mcp import Client, StdioServerParameters
from test_tools import TOOL_CALLS

IMAGE = "openwrt-mcp:test"


def docker(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *arguments], capture_output=True, text=True, timeout=60)


def image_exists() -> bool:
    return shutil.which("docker") is not None and docker("image", "inspect", IMAGE).returncode == 0


# CI sets this so that a missing image fails the tests instead of skipping them.
REQUIRE_IMAGE = os.environ.get("REQUIRE_DOCKER_IMAGE") == "1"
needs_image = pytest.mark.skipif(
    not REQUIRE_IMAGE and not image_exists(), reason=f"build it first: docker build -t {IMAGE} ."
)


async def call_everything(server: StdioServerParameters) -> None:
    async with Client(server) as client:
        assert len((await client.list_tools()).tools) == len(TOOL_CALLS) == 19
        for name, arguments in TOOL_CALLS.items():
            result = await client.call_tool(name, arguments)
            assert not result.is_error, (name, result.content)
            text = json.dumps(result.structured_content)
            assert not [secret for secret in (*SECRETS, PASSWORD) if secret in text], name


async def test_local_program(router: FakeRouter, tmp_path: Path):
    await call_everything(
        StdioServerParameters(
            command=str(Path(sys.executable).with_name("openwrt-mcp")),
            env={
                "OPENWRT_HOST": "127.0.0.1",
                "OPENWRT_PORT": str(router.port),
                "OPENWRT_PASSWORD": PASSWORD,
                "OPENWRT_KNOWN_HOSTS": str(tmp_path / "known_hosts"),
            },
        )
    )


def test_missing_password_is_explained():
    program = Path(sys.executable).with_name("openwrt-mcp")
    result = subprocess.run(
        [program], env={"OPENWRT_HOST": "192.168.1.1"}, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 1
    assert "OPENWRT_PASSWORD" in result.stderr
    assert not result.stdout


@pytest.fixture
def volume():
    name = f"openwrt-mcp-test-{uuid.uuid4().hex[:8]}"
    yield name
    docker("volume", "rm", name)


@pytest.mark.docker
@needs_image
async def test_docker_image(tmp_path: Path, volume: str):
    # Docker Desktop forwards to the host's loopback address; plain Linux Docker does not.
    address = "127.0.0.1" if sys.platform == "darwin" else "0.0.0.0"
    router = FakeRouter()
    await router.start(address)
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"OPENWRT_HOST=host.docker.internal\nOPENWRT_PORT={router.port}\n"
        f"OPENWRT_PASSWORD={PASSWORD}\n"
    )
    name = volume
    server = StdioServerParameters(
        command="docker",
        args=[
            *("run", "-i", "--rm", "--init", "--name", name),
            *("--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges"),
            *("--add-host", "host.docker.internal:host-gateway"),
            *("--env-file", str(env_file), "-v", f"{volume}:/data", IMAGE),
        ],
    )
    try:
        await call_everything(server)
        assert docker("ps", "-aq", "--filter", f"name={name}").stdout == ""

        # A new container still knows the router ...
        async with Client(server) as client:
            assert not (await client.call_tool("test_router_connection", {})).is_error

        # ... and therefore notices that another device has taken its place.
        await router.stop()
        router = FakeRouter(host_key=asyncssh.generate_private_key("ssh-ed25519"), port=router.port)
        await router.start(address)
        async with Client(server) as client:
            result = await client.call_tool("test_router_connection", {})
        assert result.is_error
        assert "does not match the saved one" in result.content[0].text
        assert router.connections and not router.passwords
    finally:
        await router.stop()


@pytest.mark.docker
@needs_image
def test_docker_image_runs_unprivileged():
    result = docker(
        *("run", "--rm", "--entrypoint", "python", IMAGE, "-c", "import os; print(os.getuid())")
    )
    assert result.stdout.strip() == "10001", result.stderr
