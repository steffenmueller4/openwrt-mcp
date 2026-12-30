from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fake_router import PASSWORD, FakeRouter

from openwrt_mcp.config import Settings


@pytest.fixture
async def router() -> AsyncIterator[FakeRouter]:
    fake = FakeRouter()
    await fake.start()
    yield fake
    await fake.stop()


@pytest.fixture
def settings(router: FakeRouter, tmp_path: Path) -> Settings:
    return Settings(
        host="127.0.0.1",
        password=PASSWORD,
        port=router.port,
        timeout=5,
        known_hosts=tmp_path / "data" / "known_hosts",
    )
