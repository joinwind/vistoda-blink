"""One Home Assistant device per Blink camera or network, with or without its serial."""

import importlib.util
import sys
import types
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).parents[1]
COMPONENT = ROOT / "custom_components/blink_live_bridge"
PACKAGE = "device_identity_test_package"
DOMAIN = "blink_live_bridge"


def _load():
    package = sys.modules.setdefault(PACKAGE, types.ModuleType(PACKAGE))
    package.__path__ = [str(COMPONENT)]
    const = sys.modules.setdefault(f"{PACKAGE}.const", types.ModuleType(f"{PACKAGE}.const"))
    const.DOMAIN = DOMAIN
    spec = importlib.util.spec_from_file_location(
        f"{PACKAGE}.device_identity", COMPONENT / "device_identity.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ID = _load()
CAMERA, NETWORK = ID.CAMERA, ID.NETWORK
KITCHEN = {
    "id": 284471,
    "serial": "G8T1940003110MK9",
    "name": "Cucina",
    "alias": "cucina",
    "camera_type": "mini",
}
OFFLINE = {**KITCHEN, "serial": None}
SERIAL = (DOMAIN, "G8T1940003110MK9")
ALIAS = (DOMAIN, "camera-284471")
HOME = {"id": 5, "serial": "SYNC1", "name": "Casa"}
HOME_OFFLINE = {**HOME, "serial": None}


def device(device_id, *identifiers, name="Cucina", serial=None, model="mini"):
    return SimpleNamespace(
        id=device_id,
        name=name,
        model=model,
        serial_number=serial,
        identifiers=set(identifiers),
    )


def live_kitchen(*extra):
    return device("live", SERIAL, *extra, serial="G8T1940003110MK9")


class FakeRegistry:
    """Device registry semantics: match on ANY identifier, then merge them."""

    def __init__(self, devices=()):
        self.devices = list(devices)

    def get_or_create(self, identity, name, model):
        identifiers = set(identity.identifiers)
        found = next((d for d in self.devices if d.identifiers & identifiers), None)
        if found is None:
            found = device(f"dev{len(self.devices)}", name=name, model=model)
            self.devices.append(found)
        found.identifiers |= identifiers
        found.serial_number = identity.serial
        return found


def setup(registry, cameras):
    """What one Home Assistant start does: resolve, then register every device."""
    identities = ID.resolve_identities(cameras, registry.devices, {"adapter"}, CAMERA)
    for camera in cameras:
        registry.get_or_create(identities[str(camera["id"])], camera["name"], "mini")
    return identities


def test_serial_camera_keeps_its_unique_id_and_gains_the_alias() -> None:
    identity = ID.resolve_identity(KITCHEN, [], set(), CAMERA)
    assert identity.key == "G8T1940003110MK9", "existing serial unique IDs must not change"
    assert identity.identifiers == {SERIAL, ALIAS}
    assert identity.migrate_from is None


def test_never_seen_serial_keeps_the_legacy_alias_identity() -> None:
    identity = ID.resolve_identity(OFFLINE, [], set(), CAMERA)
    assert (identity.key, identity.serial, identity.identifiers) == (
        "camera-284471",
        None,
        {ALIAS},
    )


def test_serial_less_reply_reuses_the_registered_serial_device() -> None:
    identity = ID.resolve_identity(OFFLINE, [live_kitchen(ALIAS)], set(), CAMERA)
    assert identity.key == "G8T1940003110MK9"
    assert identity.identifiers == {SERIAL, ALIAS}
    assert identity.serial == "G8T1940003110MK9", "never clear the device serial"


def test_pre_fix_serial_device_is_recovered_by_name_and_model() -> None:
    assert ID.resolve_identity(OFFLINE, [live_kitchen()], set(), CAMERA).key == ("G8T1940003110MK9")
    other_model = device("live", SERIAL, serial="G8T1940003110MK9", model="outdoor")
    assert ID.resolve_identity(OFFLINE, [other_model], set(), CAMERA).key == "camera-284471"


def test_serial_is_never_guessed_from_an_identifier() -> None:
    no_stored_serial = device("live", SERIAL)
    assert ID.resolve_identity(OFFLINE, [no_stored_serial], set(), CAMERA).key == ("camera-284471")
    network = device("net", (DOMAIN, "network-5"), name="Casa", model=None)
    assert ID.resolve_identity(HOME_OFFLINE, [network], set(), NETWORK).key == "network-5"


def test_name_recovery_refuses_ambiguous_or_claimed_devices() -> None:
    twins = [device("a", (DOMAIN, "S1"), serial="S1"), device("b", (DOMAIN, "S2"), serial="S2")]
    assert ID.resolve_identity(OFFLINE, twins, set(), CAMERA).key == "camera-284471"
    claimed = [device("a", (DOMAIN, "S1"), serial="S1")]
    assert ID.resolve_identity(OFFLINE, claimed, {"S1"}, CAMERA).key == "camera-284471"
    other_camera = [device("a", (DOMAIN, "S1"), (DOMAIN, "camera-9"), serial="S1")]
    assert ID.resolve_identity(OFFLINE, other_camera, set(), CAMERA).key == "camera-284471"


def test_orphan_owning_the_alias_is_never_merged() -> None:
    devices = [live_kitchen(), device("orphan", ALIAS)]
    for camera in (KITCHEN, OFFLINE):
        identity = ID.resolve_identity(camera, devices, set(), CAMERA)
        assert identity.key == "G8T1940003110MK9"
        assert identity.identifiers == {SERIAL}
        assert identity.migrate_from is None


def test_camera_first_seen_without_serial_migrates_to_the_serial_form() -> None:
    registry = FakeRegistry()
    assert setup(registry, [OFFLINE])["284471"].key == "camera-284471"
    identity = setup(registry, [KITCHEN])["284471"]
    assert identity.key == "G8T1940003110MK9"
    assert identity.migrate_from == "camera-284471"
    assert len(registry.devices) == 1, "the alias device gains the serial"
    assert registry.devices[0].identifiers == {SERIAL, ALIAS}
    renamed = ID.migrated_unique_id("camera-284471-motion_enabled", [identity], CAMERA)
    assert renamed == "G8T1940003110MK9-motion_enabled"
    assert ID.migrated_unique_id("camera-2844710-motion", [identity], CAMERA) is None
    # The next start has nothing left to migrate.
    assert setup(registry, [OFFLINE])["284471"].migrate_from is None


def test_alternating_replies_keep_one_device_across_restarts() -> None:
    registry = FakeRegistry()
    for cameras in ([KITCHEN], [OFFLINE], [KITCHEN], [OFFLINE]):
        assert setup(registry, cameras)["284471"].key == "G8T1940003110MK9"
    assert len(registry.devices) == 1
    assert registry.devices[0].identifiers == {SERIAL, ALIAS}
    assert registry.devices[0].serial_number == "G8T1940003110MK9"


def test_upgrade_with_the_orphan_still_present_creates_nothing_new() -> None:
    live, orphan = live_kitchen(), device("orphan", ALIAS)
    registry = FakeRegistry([live, orphan])
    for cameras in ([KITCHEN], [OFFLINE]):
        setup(registry, cameras)
    assert len(registry.devices) == 2
    assert live.identifiers == {SERIAL} and orphan.identifiers == {ALIAS}
    # Once the orphan is deleted the next start gives the live device the alias.
    registry.devices.remove(orphan)
    setup(registry, [OFFLINE])
    assert registry.devices == [live] and live.identifiers == {SERIAL, ALIAS}


def test_networks_follow_the_same_rules_with_their_own_prefix() -> None:
    synced = device("net", (DOMAIN, "SYNC1"), name="Casa", serial="SYNC1", model=None)
    identity = ID.resolve_identity(HOME_OFFLINE, [synced], set(), NETWORK)
    assert identity.key == "SYNC1"
    assert identity.identifiers == {(DOMAIN, "SYNC1"), (DOMAIN, "network-5")}
    born = device("net", (DOMAIN, "network-5"), name="Casa", model=None)
    adopted = ID.resolve_identity(HOME, [born], set(), NETWORK)
    assert adopted.migrate_from == "network-5"
    assert ID.migrated_unique_id("vistoda-network-5", [adopted], NETWORK) == "vistoda-SYNC1"
    assert ID.migrated_unique_id("vistoda-network-5-online", [adopted], NETWORK) == (
        "vistoda-SYNC1-online"
    )


def test_unseen_identity_registers_only_the_serial() -> None:
    assert ID.unseen_identity(KITCHEN, CAMERA).identifiers == {SERIAL}
