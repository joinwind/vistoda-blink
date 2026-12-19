"""Home Assistant runtime backed only by the standalone Rust provider."""

import logging
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import EngineClient, EngineError
from .const import DEFAULT_SCAN_INTERVAL, DOMAIN
from .device_identity import CAMERA, NETWORK, DeviceIdentity, unseen_identity
from .motion import BlinkMotionCoordinator
from .storage_status import BlinkStorageCoordinator

_LOGGER = logging.getLogger(__name__)
BRIDGE_TOKEN_ISSUE = "bridge_token_rejected"


class BlinkCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll the provider state without knowing Blink's protocol."""

    def __init__(self, hass: HomeAssistant, client: EngineClient, scan_interval: int) -> None:
        super().__init__(
            hass,
            logger=_LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client
        self._initial_update = True

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            if self._initial_update:
                cached = await self.client.get_json("/v1/state")
                if cached.get("cameras"):
                    self._initial_update = False
                    return cached
            await self.client.post("/v1/refresh")
            state = await self.client.get_json("/v1/state")
            self._initial_update = False
        except EngineError as error:
            if error.reauth_required:
                # Blink revoked the session: the existing reauth flow signs in again.
                raise ConfigEntryAuthFailed("Blink authorization was revoked") from error
            if error.status == 401:
                # The local bridge token is wrong; new Blink credentials cannot fix it.
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    BRIDGE_TOKEN_ISSUE,
                    is_fixable=False,
                    severity=ir.IssueSeverity.ERROR,
                    translation_key=BRIDGE_TOKEN_ISSUE,
                )
                raise UpdateFailed("Vistoda Blink engine rejected the bridge token") from error
            raise UpdateFailed("Standalone Blink provider is unavailable") from error
        ir.async_delete_issue(self.hass, DOMAIN, BRIDGE_TOKEN_ISSUE)
        return state


@dataclass(slots=True)
class BridgeRuntime:
    """Objects shared by all Vistoda Blink platforms and proxy views."""

    client: EngineClient
    coordinator: BlinkCoordinator
    token: str
    parent_device_id: str
    motion: BlinkMotionCoordinator | None = None
    storage: BlinkStorageCoordinator | None = None
    # Per-camera secrets accepted only by that camera's live route; they live
    # as long as the entity and its Home Assistant stream worker.
    stream_tokens: dict[str, str] = field(default_factory=dict)
    # Resolved at setup against the device registry, keyed by str(id).
    camera_identities: dict[str, DeviceIdentity] = field(default_factory=dict)
    network_identities: dict[str, DeviceIdentity] = field(default_factory=dict)

    @property
    def cameras(self) -> list[dict[str, Any]]:
        return self.coordinator.data.get("cameras", [])

    def camera_identity(self, camera: dict[str, Any]) -> DeviceIdentity:
        """The setup-time identity; a camera that appeared later gets no alias."""
        known = self.camera_identities.get(str(camera["id"]))
        return known or unseen_identity(camera, CAMERA)

    @property
    def networks(self) -> list[dict[str, Any]]:
        return self.coordinator.data.get("networks", [])

    def network_identity(self, network: dict[str, Any]) -> DeviceIdentity:
        """The setup-time identity; a network that appeared later gets no alias."""
        known = self.network_identities.get(str(network["id"]))
        return known or unseen_identity(network, NETWORK)

    def identities(self) -> list[DeviceIdentity]:
        """Identities the entities were built with, plus objects discovered since."""
        return [
            *self.camera_identities.values(),
            *self.network_identities.values(),
            *(self.camera_identity(camera) for camera in self.cameras),
            *(self.network_identity(network) for network in self.networks),
        ]


def scan_interval(options: dict[str, Any]) -> int:
    """Return a bounded refresh interval."""
    return max(30, min(3600, int(options.get("scan_interval", DEFAULT_SCAN_INTERVAL))))
