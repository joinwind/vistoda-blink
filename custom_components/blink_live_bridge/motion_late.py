"""Turn the motion sensor on for events that Home Assistant receives late.

The provider reports motion for 90 seconds counted from the event time. Blink can publish
an event, or the provider can read it, after that window already closed: the sensor would
never turn on and no automation would run. Such an event is held on for the same window,
counted from the moment it arrives.
"""

import time
from datetime import UTC, datetime, timedelta
from typing import Any

HOLD_SECONDS = 90
# The provider reads events this far back; anything older is history.
MAX_DELAY = timedelta(minutes=15)


class LateMotion:
    """Remember which events were seen and keep late ones on for a while."""

    def __init__(self) -> None:
        # Events from before this instance existed are history, not new motion.
        self.started = datetime.now(UTC)
        self._seen: dict[str, str] = {}
        self._until: dict[str, float] = {}

    def apply(self, cameras: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        for alias, camera in cameras.items():
            event_id = camera.get("event_id")
            if isinstance(event_id, str) and self._seen.get(alias) != event_id:
                self._seen[alias] = event_id
                if not camera.get("motion_detected") and self._is_recent(camera):
                    self._until[alias] = now + HOLD_SECONDS
            if self._until.get(alias, 0) > now:
                camera["motion_detected"] = True
        return cameras

    def _is_recent(self, camera: dict[str, Any]) -> bool:
        try:
            happened = datetime.fromisoformat(str(camera.get("last_motion_at")))
            return happened >= self.started and datetime.now(UTC) - happened <= MAX_DELAY
        except (TypeError, ValueError):
            return False
