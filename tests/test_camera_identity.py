"""One Home Assistant device per Blink camera, with or without its serial."""

import importlib.util
import sys
import types
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).parents[1]
COMPONENT = ROOT / "custom_components/blink_live_bridge"
PACKAGE = "camera_identity_test_package"
DOMAIN = "blink_live_bridge"


def _load():
    package = sys.modules.setdefault(PACKAGE, types.ModuleType(PACKAGE))
    package.__path__ = [str(COMPONENT)]
    const = sys.modules.setdefault(f"{PACKAGE}.const", types.ModuleType(f"{PACKAGE}.const"))
    const.DOMAIN = DOMAIN
    spec = importlib.util.spec_from_file_location(
        f"{PACKAGE}.camera_identity", COMPONENT / "camera_identity.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ID = _load()
KITCHEN = {"id": 284471, "serial": "G8T1940003110MK9", "name": "Cucina", "alias": "cucina"}
OFFLINE = {**KITCHEN, "serial": None}
SERIAL = (DOMAIN, "G8T1940003110MK9")
ALIAS = (DOMAIN, "camera-284471")


def device(device_id, *identifiers, name="Cucina", serial=None):
    return SimpleNamespace(
        id=device_id, name=name, serial_number=serial, identifiers=set(identifiers)
    )


class FakeRegistry:
    """Device registry semantics: match on ANY identifier, then merge them."""

    def __init__(self, devices=()):
        self.devices = list(devices)

    def get_or_create(self, info):
        found = next((d for d in self.devices if d.identifiers & info["identifiers"]), None)
        if found is None:
            found = device(f"dev{len(self.devices)}", name=info["name"])
            self.devices.append(found)
        found.identifiers |= info["identifiers"]
        found.serial_number = info["serial_number"]
        return found


def setup(registry, cameras):
    """What one Home Assistant start does: resolve, then register every device."""
    identities = ID.resolve_identities(cameras, registry.devices, {"adapter"})
    for camera in cameras:
        identity = identities[str(camera["id"])]
        registry.get_or_create(
            {
                "identifiers": set(identity.identifiers),
                "serial_number": identity.serial,
                "name": camera["name"],
            }
        )
    return identities


def test_serial_camera_keeps_its_unique_id_and_gains_the_alias() -> None:
    identity = ID.resolve_identity(KITCHEN, [], set())
    assert identity.key == "G8T1940003110MK9", "existing serial unique IDs must not change"
    assert identity.identifiers == {SERIAL, ALIAS}


def test_never_seen_serial_keeps_the_legacy_alias_identity() -> None:
    identity = ID.resolve_identity(OFFLINE, [], set())
    assert identity.key == "camera-284471"
    assert identity.identifiers == {ALIAS}
    assert identity.serial is None


def test_serial_less_reply_reuses_the_registered_serial_device() -> None:
    known = device("live", SERIAL, ALIAS, serial="G8T1940003110MK9")
    identity = ID.resolve_identity(OFFLINE, [known], set())
    assert identity.key == "G8T1940003110MK9"
    assert identity.identifiers == {SERIAL, ALIAS}
    assert identity.serial == "G8T1940003110MK9", "never clear the device serial"


def test_pre_fix_serial_device_is_recovered_by_unique_name() -> None:
    known = device("live", SERIAL, serial="G8T1940003110MK9")
    identity = ID.resolve_identity(OFFLINE, [known], set())
    assert identity.key == "G8T1940003110MK9"


def test_name_recovery_refuses_ambiguous_or_claimed_devices() -> None:
    twins = [
        device("a", (DOMAIN, "S1"), serial="S1"),
        device("b", (DOMAIN, "S2"), serial="S2"),
    ]
    assert ID.resolve_identity(OFFLINE, twins, set()).key == "camera-284471"
    claimed = [device("a", (DOMAIN, "S1"), serial="S1")]
    assert ID.resolve_identity(OFFLINE, claimed, {"S1"}).key == "camera-284471"
    other_camera = [device("a", (DOMAIN, "S1"), (DOMAIN, "camera-9"), serial="S1")]
    assert ID.resolve_identity(OFFLINE, other_camera, set()).key == "camera-284471"


def test_orphan_owning_the_alias_is_never_merged() -> None:
    live = device("live", SERIAL, serial="G8T1940003110MK9")
    orphan = device("orphan", ALIAS)
    online = ID.resolve_identity(KITCHEN, [live, orphan], set())
    offline = ID.resolve_identity(OFFLINE, [live, orphan], set())
    for identity in (online, offline):
        assert identity.key == "G8T1940003110MK9"
        assert identity.identifiers == {SERIAL}


def test_alternating_replies_keep_one_device_across_restarts() -> None:
    registry = FakeRegistry()
    for cameras in ([KITCHEN], [OFFLINE], [KITCHEN], [OFFLINE]):
        identities = setup(registry, cameras)
        assert identities["284471"].key == "G8T1940003110MK9"
    assert len(registry.devices) == 1
    assert registry.devices[0].identifiers == {SERIAL, ALIAS}
    assert registry.devices[0].serial_number == "G8T1940003110MK9"


def test_upgrade_with_the_orphan_still_present_creates_nothing_new() -> None:
    live = device("live", SERIAL, serial="G8T1940003110MK9")
    orphan = device("orphan", ALIAS)
    registry = FakeRegistry([live, orphan])
    for cameras in ([KITCHEN], [OFFLINE]):
        setup(registry, cameras)
    assert len(registry.devices) == 2
    assert live.identifiers == {SERIAL} and orphan.identifiers == {ALIAS}
    # Once the orphan is deleted the next start gives the live device the alias.
    registry.devices.remove(orphan)
    setup(registry, [OFFLINE])
    assert registry.devices == [live] and live.identifiers == {SERIAL, ALIAS}


def test_upgrade_of_a_pre_fix_device_while_the_camera_is_offline() -> None:
    live = device("live", SERIAL, serial="G8T1940003110MK9")
    registry = FakeRegistry([live])
    setup(registry, [OFFLINE])
    assert registry.devices == [live] and live.identifiers == {SERIAL, ALIAS}


def test_only_stale_devices_may_be_deleted() -> None:
    live = device("live", SERIAL, serial="G8T1940003110MK9")
    orphan = device("orphan", ALIAS)
    adapter = device("adapter", (DOMAIN, "adapter"), name="Vistoda")
    network = device("net", (DOMAIN, "SYNC1"), name="Casa")
    identities = ID.resolve_identities([KITCHEN], [live, orphan], {"adapter", "SYNC1"})
    reserved = {"adapter", "SYNC1"}
    assert ID.in_use(live, identities.values(), reserved)
    assert ID.in_use(adapter, identities.values(), reserved)
    assert ID.in_use(network, identities.values(), reserved)
    assert not ID.in_use(orphan, identities.values(), reserved)


def test_no_entity_builds_its_own_fallback_identity() -> None:
    entity = (COMPONENT / "entity.py").read_text(encoding="utf-8")
    camera = (COMPONENT / "camera.py").read_text(encoding="utf-8")
    setup_source = (COMPONENT / "__init__.py").read_text(encoding="utf-8")
    assert "camera-{" not in entity + camera
    assert "_attr_unique_id" not in camera, "the base entity owns the unique ID"
    assert "runtime.camera_identity(camera)" in entity
    assert "camera_identities=resolve_identities(" in setup_source
    assert "async def async_remove_config_entry_device" in setup_source
