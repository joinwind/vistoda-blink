"""A camera added in the Blink app gets its entities without reloading the integration."""

import importlib.util
from pathlib import Path

COMPONENT = Path(__file__).parents[1] / "custom_components/blink_live_bridge"
spec = importlib.util.spec_from_file_location("new_cameras", COMPONENT / "new_cameras.py")
MODULE = importlib.util.module_from_spec(spec)
spec.loader.exec_module(MODULE)

OUTDOOR = {"id": 1, "serial": "AAA", "alias": "outdoor"}
MINI = {"id": 2, "serial": "BBB", "alias": "mini"}


def test_each_camera_is_returned_once_and_new_ones_later() -> None:
    known: set[str] = set()
    assert MODULE.new_cameras([OUTDOOR], known) == [OUTDOOR]
    assert MODULE.new_cameras([OUTDOOR], known) == []
    assert MODULE.new_cameras([OUTDOOR, MINI], known) == [MINI]
    assert MODULE.new_cameras([OUTDOOR, MINI], known) == []


def test_a_camera_without_a_serial_is_told_apart_by_its_id() -> None:
    odd = {"id": 7, "alias": "odd"}
    known: set[str] = set()
    assert MODULE.new_cameras([odd], known) == [odd]
    assert known == {"camera-7"}
    assert MODULE.identity(OUTDOOR) == "AAA"


def test_every_platform_adds_cameras_as_they_appear() -> None:
    for name in ("camera", "binary_sensor", "sensor", "switch"):
        source = (COMPONENT / f"{name}.py").read_text(encoding="utf-8")
        assert "new_cameras(runtime.cameras" in source, name
        assert "async_add_listener(add_cameras)" in source, name
