"""Stable Home Assistant identity for Blink cameras: one device per camera.

Blink sometimes returns a camera without its serial (an offline Mini). The
unique IDs and the device identifier used to switch to ``camera-{id}`` then,
which registered a second, orphan device with duplicate entities. A camera's
device now carries both its serial and the ``camera-{id}`` alias, and a
serial-less reply recovers the serial from the device registry.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from .const import DOMAIN


class RegisteredDevice(Protocol):
    """The device registry fields the resolver reads."""

    id: str
    name: str | None
    serial_number: str | None
    identifiers: set[tuple[str, str]]


@dataclass(frozen=True, slots=True)
class CameraIdentity:
    """Unique-ID prefix and device identifiers resolved once per setup."""

    key: str
    serial: str | None
    identifiers: frozenset[tuple[str, str]]


def alias_key(camera_id: Any) -> str:
    """The camera-ID key, unique-ID prefix of cameras that never had a serial."""
    return f"camera-{camera_id}"


def resolve_identities(
    cameras: list[dict[str, Any]],
    devices: Iterable[RegisteredDevice],
    reserved: set[str],
) -> dict[str, CameraIdentity]:
    """Resolve every discovered camera, keyed by ``str(camera id)``.

    ``devices`` are this entry's registered devices; ``reserved`` holds keys
    owned by non-camera devices (Sync Modules, the adapter).
    """
    devices = list(devices)
    identities = {}
    for camera in cameras:
        others = set(reserved)
        for other in cameras:
            if other["id"] != camera["id"]:
                others.add(alias_key(other["id"]))
                if other.get("serial"):
                    others.add(str(other["serial"]))
        identities[str(camera["id"])] = resolve_identity(camera, devices, others)
    return identities


def resolve_identity(
    camera: dict[str, Any],
    devices: list[RegisteredDevice],
    others: set[str],
) -> CameraIdentity:
    """Prefer the serial; recover it from the registry when Blink omits it."""
    alias = (DOMAIN, alias_key(camera["id"]))
    alias_owner = next((device for device in devices if alias in device.identifiers), None)
    serial = camera.get("serial") or _recover_serial(camera, devices, alias_owner, others)
    if not serial:
        # Never seen with a serial: keep the alias-only identity of earlier releases.
        return CameraIdentity(alias[1], None, frozenset({alias}))
    serial = str(serial)
    primary = (DOMAIN, serial)
    if alias_owner is not None and primary not in alias_owner.identifiers:
        # A pre-fix orphan still owns the alias. Merging it would make the
        # registry pick either device; leave it until it is deleted.
        return CameraIdentity(serial, serial, frozenset({primary}))
    return CameraIdentity(serial, serial, frozenset({primary, alias}))


def _recover_serial(
    camera: dict[str, Any],
    devices: list[RegisteredDevice],
    alias_owner: RegisteredDevice | None,
    others: set[str],
) -> str | None:
    if alias_owner is not None and (serial := _device_serial(alias_owner)):
        return serial
    # Devices registered before the alias existed carry only the serial: match
    # the provider name, and only when exactly one unclaimed serial matches.
    matches = {
        serial
        for device in devices
        if device.name == camera.get("name")
        and (serial := _device_serial(device))
        and not (_keys(device) & others)
        and not any(key.startswith("camera-") for key in _keys(device) - {alias_key(camera["id"])})
    }
    return matches.pop() if len(matches) == 1 else None


def _device_serial(device: RegisteredDevice) -> str | None:
    if device.serial_number:
        return str(device.serial_number)
    serials = [key for key in _keys(device) if not key.startswith("camera-")]
    return serials[0] if len(serials) == 1 else None


def _keys(device: RegisteredDevice) -> set[str]:
    return {value for domain, value in device.identifiers if domain == DOMAIN}


def in_use(
    device: RegisteredDevice, identities: Iterable[CameraIdentity], reserved: set[str]
) -> bool:
    """Whether a device still backs a camera, a Sync Module or the adapter."""
    live = {identifier for identity in identities for identifier in identity.identifiers}
    return bool(device.identifiers & live) or bool(_keys(device) & reserved)
