"""Arming the provider noticed on its own reaches the alarm panel without a refresh."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from test_device_health import EngineError, load

MODULE = load(
    "armed_sync.py", {"EngineError": EngineError, "Any": object, "callback": lambda f: f}, set()
)


def state(armed: bool, network: str = "7") -> dict:
    return {"networks": [{"id": network, "armed": armed}]}


async def check(current: dict, cached) -> tuple[bool, Mock]:
    coordinator = SimpleNamespace(data=current, async_set_updated_data=Mock())
    answer = AsyncMock(side_effect=cached) if isinstance(cached, Exception) else None
    client = SimpleNamespace(get_json=answer or AsyncMock(return_value=cached))
    return await MODULE["async_check"](coordinator, client), coordinator.async_set_updated_data


async def test_a_changed_armed_flag_is_published() -> None:
    changed, publish = await check(state(False), state(True))
    assert changed
    publish.assert_called_once_with(state(True))


async def test_nothing_is_published_without_a_change_or_on_failure() -> None:
    for cached in (state(True), state(False, network="8"), EngineError("no answer")):
        changed, publish = await check(state(True), cached)
        assert not changed
        publish.assert_not_called()
