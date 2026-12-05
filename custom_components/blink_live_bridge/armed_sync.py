"""Show on the alarm panel an arm state the provider noticed on its own.

The provider learns of arming done in the Blink app between two full refreshes. Its cached
state costs no Blink request, so it is compared after every motion update and published
only when an armed flag differs.
"""

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

from .client import EngineClient, EngineError
from .const import DOMAIN


def _armed(state: dict[str, Any] | None) -> dict[Any, Any]:
    return {item.get("id"): item.get("armed") for item in (state or {}).get("networks", [])}


async def async_check(coordinator, client: EngineClient) -> bool:
    """Publish the provider's cached state when an armed flag changed."""
    try:
        state = await client.get_json("/v1/state")
    except EngineError:
        return False
    current, cached = _armed(coordinator.data), _armed(state)
    # Only the same systems with another flag: inventory changes wait for a refresh.
    if current.keys() != cached.keys() or current == cached:
        return False
    coordinator.async_set_updated_data(state)
    return True


@callback
def async_setup(hass: HomeAssistant, entry: ConfigEntry, motion, coordinator, client) -> None:
    """Check after each motion update; one check at a time."""
    pending: list[Any] = []

    @callback
    def schedule() -> None:
        if pending and not pending[0].done():
            return
        pending[:] = [
            entry.async_create_background_task(
                hass, async_check(coordinator, client), f"{DOMAIN}_armed_sync"
            )
        ]

    entry.async_on_unload(motion.async_add_listener(schedule))
