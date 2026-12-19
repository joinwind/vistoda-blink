"""Shared standalone Vistoda Blink entity helpers."""

from typing import Any

from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator

from .device_identity import DeviceIdentity
from .runtime import BlinkCoordinator, BridgeRuntime


class BlinkCameraEntity(CoordinatorEntity[BlinkCoordinator]):
    """Entity bound to a provider camera by stable alias."""

    _attr_has_entity_name = True

    def __init__(self, runtime: BridgeRuntime, camera: dict[str, Any], suffix: str) -> None:
        super().__init__(runtime.coordinator)
        self.runtime = runtime
        self.alias = camera["alias"]
        identity = runtime.camera_identity(camera)
        # Serial-based for every camera ever seen with one, even if Blink omits it now.
        self._attr_unique_id = f"{identity.key}-{suffix}"
        self._attr_device_info = camera_device(camera, identity, runtime.parent_device_id)

    @property
    def camera(self) -> dict[str, Any]:
        return next(
            camera for camera in self.coordinator.data["cameras"] if camera["alias"] == self.alias
        )


def network_device(
    network: dict[str, Any], identity: DeviceIdentity, parent_device_id: str
) -> DeviceInfo:
    """The network device shared by the alarm panel and the health entities."""
    return DeviceInfo(
        identifiers=set(identity.identifiers),
        serial_number=identity.serial,
        sw_version=network.get("firmware"),
        name=network["name"],
        manufacturer="Blink",
        via_device_id=parent_device_id,
    )


def camera_device(
    camera: dict[str, Any], identity: DeviceIdentity, parent_device_id: str
) -> DeviceInfo:
    """Expose official-equivalent camera metadata under Vistoda's domain."""
    return DeviceInfo(
        identifiers=set(identity.identifiers),
        serial_number=identity.serial,
        sw_version=camera.get("firmware"),
        name=camera["name"],
        manufacturer="Blink",
        model=camera.get("camera_type"),
        via_device_id=parent_device_id,
    )


class BlinkNetworkEntity(CoordinatorEntity[DataUpdateCoordinator[Any]]):
    """Sync Module health entity on the same device as the network alarm panel."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        runtime: BridgeRuntime,
        network: dict[str, Any],
        coordinator: DataUpdateCoordinator[Any],
        suffix: str,
    ) -> None:
        super().__init__(coordinator)
        self.runtime = runtime
        self.network_id = network["id"]
        identity = runtime.network_identity(network)
        # The alarm panel owns ``vistoda-{key}``; health entities append a key.
        self._attr_unique_id = f"vistoda-{identity.key}-{suffix}"
        self._attr_device_info = network_device(network, identity, runtime.parent_device_id)

    @property
    def network(self) -> dict[str, Any]:
        return next((item for item in self.runtime.networks if item["id"] == self.network_id), {})


def sync_module_networks(runtime: BridgeRuntime) -> list[dict[str, Any]]:
    """Networks backed by a Sync Module; Mini-only systems have no module or USB."""
    return [network for network in runtime.networks if network.get("has_sync_module")]
