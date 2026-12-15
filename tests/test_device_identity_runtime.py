"""BridgeRuntime identities and the setup/removal hooks, without Home Assistant."""

from dataclasses import dataclass, field
from types import SimpleNamespace

from test_device_health import load
from test_device_identity import (
    ALIAS,
    CAMERA,
    COMPONENT,
    DOMAIN,
    HOME,
    HOME_OFFLINE,
    ID,
    KITCHEN,
    NETWORK,
    OFFLINE,
    SERIAL,
    device,
    live_kitchen,
)

RUNTIME = load(
    "runtime.py",
    {
        "field": field,
        "CAMERA": CAMERA,
        "NETWORK": NETWORK,
        "unseen_identity": ID.unseen_identity,
    },
    {"BlinkCoordinator"},
)
BridgeRuntime = dataclass(RUNTIME["BridgeRuntime"])


class FakeEntityRegistry:
    def __init__(self, unique_ids):
        self.entities = [
            SimpleNamespace(entity_id=f"switch.e{n}", domain="switch", unique_id=uid)
            for n, uid in enumerate(unique_ids)
        ]

    def async_get_entity_id(self, domain, platform, unique_id):
        assert platform == DOMAIN
        return next(
            (e.entity_id for e in self.entities if (e.domain, e.unique_id) == (domain, unique_id)),
            None,
        )


def setup_module_namespace(devices, entities):
    async def migrate_entries(hass, entry_id, callback):
        for entity in list(entities.entities):
            if updates := callback(entity):
                entity.unique_id = updates["new_unique_id"]

    dr = SimpleNamespace(
        async_get=lambda hass: "device-registry",
        async_entries_for_config_entry=lambda registry, entry_id: devices,
    )
    er = SimpleNamespace(async_get=lambda hass: entities, async_migrate_entries=migrate_entries)
    names = ("claimed_keys", "identity_keys", "in_use", "migrated_unique_id", "resolve_identities")
    namespace = {name: getattr(ID, name) for name in names}
    namespace.update(
        dr=dr,
        er=er,
        DOMAIN=DOMAIN,
        PARENT_IDENTIFIER=(DOMAIN, "adapter"),
        CAMERA=CAMERA,
        NETWORK=NETWORK,
        callback=lambda function: function,
    )
    return load("__init__.py", namespace, set())


def runtime_for(state, devices, entities=None):
    hooks = setup_module_namespace(devices, entities or FakeEntityRegistry([]))
    entry = SimpleNamespace(entry_id="e1")
    cameras, networks = hooks["_identities"](None, entry, state)
    runtime = BridgeRuntime(
        client=None,
        coordinator=SimpleNamespace(data=state),
        token="",
        parent_device_id="adapter-device",
        camera_identities=cameras,
        network_identities=networks,
    )
    hass = SimpleNamespace(data={DOMAIN: {"e1": runtime}})
    return hooks, hass, entry, runtime


async def test_remove_hook_protects_setup_identities_after_serials_vanish() -> None:
    network = device("net", (DOMAIN, "SYNC1"), name="Casa", serial="SYNC1", model=None)
    adapter = device("adapter", (DOMAIN, "adapter"), name="Vistoda", model=None)
    live, orphan = live_kitchen(), device("orphan", ALIAS)
    state = {"cameras": [KITCHEN], "networks": [HOME]}
    hooks, hass, entry, runtime = runtime_for(state, [network, adapter, live, orphan])
    remove = hooks["async_remove_config_entry_device"]
    # Both serials disappear from the provider after setup.
    runtime.coordinator.data = {"cameras": [OFFLINE], "networks": [HOME_OFFLINE]}
    assert not await remove(hass, entry, network)
    assert not await remove(hass, entry, live)
    assert not await remove(hass, entry, adapter)
    assert await remove(hass, entry, orphan)
    assert not await remove(SimpleNamespace(data={}), entry, orphan)


async def test_remove_hook_allows_a_network_orphan_and_unknown_devices() -> None:
    network = device("net", (DOMAIN, "SYNC1"), name="Casa", serial="SYNC1", model=None)
    orphan = device("net-orphan", (DOMAIN, "network-5"), name="Casa", model=None)
    gone = device("gone", (DOMAIN, "OLDCAM"), name="Old", serial="OLDCAM")
    state = {"cameras": [], "networks": [HOME]}
    hooks, hass, entry, runtime = runtime_for(state, [network, orphan, gone])
    assert runtime.network_identity(HOME).identifiers == {(DOMAIN, "SYNC1")}
    remove = hooks["async_remove_config_entry_device"]
    assert not await remove(hass, entry, network)
    assert await remove(hass, entry, orphan)
    assert await remove(hass, entry, gone)


def test_runtime_identity_falls_back_to_the_serial_only_for_new_objects() -> None:
    _hooks, _hass, _entry, runtime = runtime_for({"cameras": [], "networks": []}, [])
    assert runtime.camera_identity(KITCHEN).identifiers == {SERIAL}
    assert runtime.camera_identity(OFFLINE).key == "camera-284471"
    assert runtime.network_identity(HOME).identifiers == {(DOMAIN, "SYNC1")}


def test_cameras_never_claim_the_network_device() -> None:
    twin = {**OFFLINE, "name": "Casa", "camera_type": None}
    network = device("net", (DOMAIN, "SYNC1"), name="Casa", serial="SYNC1", model=None)
    state = {"cameras": [twin], "networks": [HOME]}
    _hooks, _hass, _entry, runtime = runtime_for(state, [network])
    assert runtime.camera_identity(twin).key == "camera-284471"


async def test_setup_migrates_alias_unique_ids_without_collisions() -> None:
    born_camera = device("cam", ALIAS, model="mini")
    born_network = device("net", (DOMAIN, "network-5"), name="Casa", model=None)
    entities = FakeEntityRegistry(
        [
            "camera-284471-motion_enabled",
            "camera-284471-battery",
            "G8T1940003110MK9-battery",
            "vistoda-network-5",
            "camera-99-battery",
        ]
    )
    state = {"cameras": [KITCHEN], "networks": [HOME]}
    hooks, hass, entry, runtime = runtime_for(state, [born_camera, born_network], entities)
    await hooks["_migrate_unique_ids"](
        hass, entry, runtime.camera_identities, runtime.network_identities
    )
    assert [e.unique_id for e in entities.entities] == [
        "G8T1940003110MK9-motion_enabled",
        "camera-284471-battery",
        "G8T1940003110MK9-battery",
        "vistoda-SYNC1",
        "camera-99-battery",
    ]


def test_no_entity_builds_its_own_fallback_identity() -> None:
    sources = {
        name: (COMPONENT / name).read_text(encoding="utf-8")
        for name in ("entity.py", "camera.py", "alarm_control_panel.py", "__init__.py")
    }
    for name in ("entity.py", "camera.py", "alarm_control_panel.py"):
        assert "camera-{" not in sources[name] and "network-{" not in sources[name], name
    assert "_attr_unique_id" not in sources["camera.py"], "the base entity owns the unique ID"
    assert "runtime.camera_identity(camera)" in sources["entity.py"]
    assert "runtime.network_identity(network)" in sources["entity.py"]
    assert "runtime.network_identity(network)" in sources["alarm_control_panel.py"]
    assert "await _migrate_unique_ids(" in sources["__init__.py"]
