"""Standalone Blink motion detection and program switches."""

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .command_errors import blink_command
from .const import DOMAIN
from .entity import BlinkCameraEntity
from .new_cameras import new_cameras
from .program import program_switches
from .runtime import BridgeRuntime


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    runtime: BridgeRuntime = hass.data[DOMAIN][entry.entry_id]
    cameras: set[str] = set()

    @callback
    def add_cameras() -> None:
        # A camera added in the Blink app appears with a state refresh, without a reload.
        if fresh := new_cameras(runtime.cameras, cameras):
            async_add_entities(BlinkMotionSwitch(runtime, camera) for camera in fresh)

    add_cameras()
    entry.async_on_unload(runtime.coordinator.async_add_listener(add_cameras))
    known: set[str] = set()

    @callback
    def add_programs() -> None:
        # Programs arrive with the state refresh; new ones appear without a reload.
        if entities := program_switches(runtime, known):
            async_add_entities(entities)

    add_programs()
    entry.async_on_unload(runtime.coordinator.async_add_listener(add_programs))


class BlinkMotionSwitch(BlinkCameraEntity, SwitchEntity):
    """Enable or disable motion recording directly through Vistoda."""

    _attr_name = "Rilevamento movimento"
    _attr_device_class = SwitchDeviceClass.SWITCH

    def __init__(self, runtime: BridgeRuntime, camera: dict[str, Any]) -> None:
        super().__init__(runtime, camera, "motion_enabled")

    @property
    def is_on(self) -> bool | None:
        value = self.camera.get("enabled")
        return bool(value) if value is not None else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        del kwargs
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        del kwargs
        await self._set(False)

    async def _set(self, enabled: bool) -> None:
        with blink_command():
            await self.runtime.client.post(
                f"/v1/cameras/{self.alias}/commands",
                {"action": "motion", "enabled": enabled},
            )
        await self.coordinator.async_request_refresh()
