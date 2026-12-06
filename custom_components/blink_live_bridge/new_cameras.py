"""Cameras that appear after setup (a device added in the Blink app) get their entities too."""

from typing import Any


def identity(camera: dict[str, Any]) -> str:
    """Prefer the physical serial while tolerating incomplete devices."""
    return str(camera.get("serial") or f"camera-{camera['id']}")


def new_cameras(cameras: list[dict[str, Any]], known: set[str]) -> list[dict[str, Any]]:
    """Cameras not seen before; each one is returned once and then remembered in ``known``."""
    fresh = [camera for camera in cameras if identity(camera) not in known]
    known.update(identity(camera) for camera in fresh)
    return fresh
