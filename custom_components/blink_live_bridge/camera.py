"""Standalone Blink snapshot and live camera entities."""

import secrets
from pathlib import Path
from typing import Any, override
from uuid import uuid4

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from yarl import URL

from .auth import STREAM_TOKEN_PARAM
from .client import EngineError
from .command_errors import blink_command
from .const import API_PREFIX, DOMAIN
from .entity import BlinkCameraEntity, camera_device, identity
from .new_cameras import new_cameras
from .runtime import BridgeRuntime


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create one compatible snapshot/live camera per provider device."""
    runtime: BridgeRuntime = hass.data[DOMAIN][entry.entry_id]
    known: set[str] = set()

    @callback
    def add_cameras() -> None:
        # A camera added in the Blink app appears with a state refresh, without a reload.
        if fresh := new_cameras(runtime.cameras, known):
            async_add_entities(BlinkLiveCamera(runtime, camera) for camera in fresh)

    add_cameras()
    entry.async_on_unload(runtime.coordinator.async_add_listener(add_cameras))


class BlinkLiveCamera(BlinkCameraEntity, Camera):
    """Official-parity camera extended with bounded MPEG-TS live."""

    _attr_has_entity_name = False
    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(self, runtime: BridgeRuntime, camera: dict[str, Any]) -> None:
        BlinkCameraEntity.__init__(self, runtime, camera, "live-camera")
        Camera.__init__(self)
        self.runtime = runtime
        self._image: bytes | None = None
        self._thumbnail_url = camera.get("thumbnail_url")
        self._attr_name = f"{camera['name']} Live"
        self._attr_suggested_object_id = f"{camera['alias']}_live"
        self._attr_unique_id = f"{identity(camera)}-live-camera"
        self._attr_device_info = camera_device(camera, runtime.parent_device_id)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        camera = self.camera
        clips = self._camera_clips()
        latest = clips[0] if clips else None
        temperature = camera.get("temperature_f")
        return {
            **camera,
            "battery": camera.get("battery_state"),
            "camera_id": camera["id"],
            "last_record": latest.get("created_at") if latest else None,
            "motion_enabled": camera.get("enabled"),
            "name": camera["name"],
            "recent_clips": [self._clip_attributes(clip) for clip in clips],
            "sync_module": self._network_name(),
            "sync_signal_strength": None,
            "temperature": temperature,
            "temperature_alerts": camera.get("temperature_alerts"),
            "temperature_min_f": camera.get("temperature_min_f"),
            "temperature_max_f": camera.get("temperature_max_f"),
            "temperature_c": round((temperature - 32) * 5 / 9, 1)
            if isinstance(temperature, int | float)
            else None,
            "temperature_calibrated": None,
            "thumbnail": camera.get("thumbnail_url"),
            "type": camera.get("product_type"),
            "version": camera.get("firmware"),
            "video": self._clip_url(latest) if latest else None,
            "wifi_strength": camera.get("wifi_dbm"),
        }

    @property
    @override
    def motion_detection_enabled(self) -> bool:
        return bool(self.camera.get("enabled"))

    @override
    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        await self._refresh_image()

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        if self.camera.get("thumbnail_url") != self._thumbnail_url:
            self.hass.async_create_task(self._refresh_image())
        super()._handle_coordinator_update()

    @override
    def camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        del width, height
        return self._image

    @override
    async def stream_source(self) -> str:
        # The stream worker reuses this URL for every reconnect, so it carries
        # a per-entity token instead of an expiring signed path.
        token = self.runtime.stream_tokens.setdefault(self.alias, secrets.token_urlsafe(32))
        api = self.hass.config.api
        return str(
            URL.build(
                scheme="https" if api.use_ssl else "http",
                host="127.0.0.1",
                port=api.port,
                path=f"{API_PREFIX}/v1/cameras/{self.alias}/live.ts",
                query={STREAM_TOKEN_PARAM: token},
            )
        )

    @override
    async def async_enable_motion_detection(self) -> None:
        await self._command("motion", enabled=True)

    @override
    async def async_disable_motion_detection(self) -> None:
        await self._command("motion", enabled=False)

    async def record(self) -> None:
        with blink_command():
            await self.runtime.client.post(
                f"/v1/cameras/{self.alias}/recordings",
                {"duration_seconds": 30, "request_id": str(uuid4())},
            )

    async def trigger_camera(self) -> None:
        await self._command("snapshot")
        await self._refresh_image()

    async def save_video(self, filename: str) -> None:
        await self._validate_path(filename)
        await self.coordinator.async_request_refresh()
        clips = self._camera_clips()
        if not clips:
            return
        content = await self.runtime.client.bytes(f"/v1/clips/{clips[0]['id']}")
        await self.hass.async_add_executor_job(Path(filename).write_bytes, content)

    async def save_recent_clips(self, file_path: str) -> None:
        await self._validate_path(file_path)
        await self.coordinator.async_request_refresh()
        directory = Path(file_path)
        for index, clip in enumerate(self._camera_clips(), start=1):
            content = await self.runtime.client.bytes(f"/v1/clips/{clip['id']}")
            target = directory / f"{self.alias}-{index}.mp4"
            await self.hass.async_add_executor_job(target.write_bytes, content)

    async def _command(self, action: str, **values: Any) -> None:
        with blink_command():
            await self.runtime.client.post(
                f"/v1/cameras/{self.alias}/commands",
                {"action": action, **values},
            )
        await self.coordinator.async_request_refresh()

    async def _refresh_image(self) -> None:
        self._thumbnail_url = self.camera.get("thumbnail_url")
        try:
            self._image = await self.runtime.client.bytes(f"/v1/cameras/{self.alias}/snapshot.jpg")
        except EngineError:
            self._image = None

    def _camera_clips(self) -> list[dict[str, Any]]:
        clips = self.coordinator.data.get("clips", [])
        camera = self.camera
        return sorted(
            (
                clip
                for clip in clips
                if not clip.get("deleted")
                and (
                    str(clip.get("camera_id")) == str(camera["id"])
                    if clip.get("camera_id") is not None
                    else clip["camera_name"] == camera["name"]
                )
            ),
            key=lambda clip: clip["created_at"],
            reverse=True,
        )

    def _clip_attributes(self, clip: dict[str, Any]) -> dict[str, str]:
        return {"time": clip["created_at"], "clip": self._clip_url(clip)}

    def _clip_url(self, clip: dict[str, Any]) -> str:
        return f"{API_PREFIX}/v1/clips/{clip['id']}"

    def _network_name(self) -> str | None:
        network_id = str(self.camera["network_id"])
        network = next(
            (
                item
                for item in self.coordinator.data.get("networks", [])
                if str(item["id"]) == network_id
            ),
            None,
        )
        return network.get("name") if network else None

    async def _validate_path(self, path: str) -> None:
        # is_allowed_path resolves the path on disk; keep it off the event loop.
        if not await self.hass.async_add_executor_job(self.hass.config.is_allowed_path, path):
            raise ServiceValidationError(f"Path is not allowed: {path}")
