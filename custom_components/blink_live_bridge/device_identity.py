"""Stable Home Assistant identity for Blink cameras and networks.

Blink sometimes returns a camera or a Sync Module without its serial (an
offline Mini). The unique IDs and the device identifier used to switch to
``camera-{id}`` / ``network-{id}`` then, which registered an orphan device
with duplicate entities. A device now carries both its serial and that
alias, and a serial-less reply recovers the serial from the device registry.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from .const import DOMAIN


class RegisteredDevice(Protocol):
    """The device registry fields the resolver reads."""

    id: str
    name: str | None
    model: str | None
    serial_number: str | None
    identifiers: set[tuple[str, str]]


@dataclass(frozen=True, slots=True)
class Kind:
    """How one provider object type maps to identifiers and unique IDs."""

    alias_prefix: str
    unique_id_prefix: str
    model_field: str | None


CAMERA = Kind("camera-", "", "camera_type")
NETWORK = Kind("network-", "vistoda-", None)


@dataclass(frozen=True, slots=True)
class DeviceIdentity:
    """Unique-ID key and device identifiers resolved once per setup.

    ``migrate_from`` is the alias key whose entities must be renamed to
    ``key``: the object was first seen without a serial and now reports one.
    """

    key: str
    serial: str | None
    identifiers: frozenset[tuple[str, str]]
    migrate_from: str | None = None


def alias_key(kind: Kind, item_id: Any) -> str:
    """The ID-based key, unique-ID base of objects never seen with a serial."""
    return f"{kind.alias_prefix}{item_id}"


def unseen_identity(item: dict[str, Any], kind: Kind) -> DeviceIdentity:
    """Identity of an object that appeared after setup: no alias, no lookup."""
    if serial := item.get("serial"):
        return DeviceIdentity(str(serial), str(serial), frozenset({(DOMAIN, str(serial))}))
    alias = alias_key(kind, item["id"])
    return DeviceIdentity(alias, None, frozenset({(DOMAIN, alias)}))


def claimed_keys(items: list[dict[str, Any]], kind: Kind) -> set[str]:
    """Every serial and alias the discovered objects of one kind own."""
    keys = {alias_key(kind, item["id"]) for item in items}
    return keys | {str(item["serial"]) for item in items if item.get("serial")}


def resolve_identities(
    items: list[dict[str, Any]],
    devices: Iterable[RegisteredDevice],
    reserved: set[str],
    kind: Kind,
) -> dict[str, DeviceIdentity]:
    """Resolve every discovered object of one kind, keyed by ``str(id)``.

    ``devices`` are this entry's registered devices; ``reserved`` holds keys
    owned by other kinds of device (the adapter, the other provider objects).
    """
    devices = list(devices)
    identities = {}
    for item in items:
        others = reserved | claimed_keys([i for i in items if i["id"] != item["id"]], kind)
        identities[str(item["id"])] = resolve_identity(item, devices, others, kind)
    return identities


def resolve_identity(
    item: dict[str, Any],
    devices: list[RegisteredDevice],
    others: set[str],
    kind: Kind,
) -> DeviceIdentity:
    """Prefer the serial; recover it from the registry when Blink omits it."""
    alias = (DOMAIN, alias_key(kind, item["id"]))
    alias_owner = next((device for device in devices if alias in device.identifiers), None)
    serial = item.get("serial") or _recover_serial(item, devices, alias_owner, others, kind)
    if not serial:
        # Never seen with a serial: keep the alias-only identity of earlier releases.
        return DeviceIdentity(alias[1], None, frozenset({alias}))
    serial = str(serial)
    primary = (DOMAIN, serial)
    both = frozenset({primary, alias})
    if alias_owner is None or primary in alias_owner.identifiers:
        return DeviceIdentity(serial, serial, both)
    if any(primary in device.identifiers for device in devices):
        # A pre-fix orphan owns the alias while the serial device exists.
        # Merging would let the registry pick either device: leave the orphan.
        return DeviceIdentity(serial, serial, frozenset({primary}))
    # First seen without a serial: its device gains the serial and its
    # entities are renamed to the serial form before the platforms load.
    return DeviceIdentity(serial, serial, both, alias[1])


def _recover_serial(
    item: dict[str, Any],
    devices: list[RegisteredDevice],
    alias_owner: RegisteredDevice | None,
    others: set[str],
    kind: Kind,
) -> str | None:
    if alias_owner is not None and alias_owner.serial_number:
        return str(alias_owner.serial_number)
    # Devices registered before the alias existed carry only the serial. Match
    # name and model, and only when exactly one unclaimed stored serial matches.
    model = item.get(kind.model_field) if kind.model_field else None
    own_alias = alias_key(kind, item["id"])
    matches = {
        str(device.serial_number)
        for device in devices
        if device.serial_number
        and device.name == item.get("name")
        and device.model == model
        and not (_keys(device) & others)
        and not any(key.startswith(kind.alias_prefix) for key in _keys(device) - {own_alias})
    }
    return matches.pop() if len(matches) == 1 else None


def _keys(device: RegisteredDevice) -> set[str]:
    return {value for domain, value in device.identifiers if domain == DOMAIN}


def identity_keys(identities: Iterable[DeviceIdentity]) -> set[str]:
    """Every identifier value the identities register."""
    return {value for identity in identities for _domain, value in identity.identifiers}


def migrated_unique_id(
    unique_id: str, identities: Iterable[DeviceIdentity], kind: Kind
) -> str | None:
    """The serial-form unique ID for an entity born under an alias, if any."""
    for identity in identities:
        if identity.migrate_from is None:
            continue
        old = f"{kind.unique_id_prefix}{identity.migrate_from}"
        new = f"{kind.unique_id_prefix}{identity.key}"
        if unique_id == old:
            return new
        if unique_id.startswith(f"{old}-"):
            return new + unique_id[len(old) :]
    return None


def in_use(
    device: RegisteredDevice, identities: Iterable[DeviceIdentity], reserved: set[str]
) -> bool:
    """Whether a device still backs a camera, a network or the adapter."""
    live = {identifier for identity in identities for identifier in identity.identifiers}
    return bool(device.identifiers & live) or bool(_keys(device) & reserved)
