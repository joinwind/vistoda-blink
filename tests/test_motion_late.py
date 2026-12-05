"""A motion event that arrives after its 90-second window still turns the sensor on."""

import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path

PATH = Path(__file__).parents[1] / "custom_components/blink_live_bridge/motion_late.py"
SPEC = importlib.util.spec_from_file_location("motion_late", PATH)
motion_late = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(motion_late)


def late_motion(started_minutes_ago: int = 60):
    tracker = motion_late.LateMotion()
    tracker.started = datetime.now(UTC) - timedelta(minutes=started_minutes_ago)
    return tracker


def state(event_id: str, minutes_ago: float, detected: bool = False) -> dict:
    happened = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    return {
        "yard": {
            "event_id": event_id,
            "last_motion_at": happened.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "motion_detected": detected,
        }
    }


def detected(tracker, cameras: dict) -> bool:
    return tracker.apply(cameras)["yard"]["motion_detected"]


def test_late_event_is_held_on_then_released(monkeypatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(motion_late.time, "monotonic", lambda: clock[0])
    tracker = late_motion()
    assert detected(tracker, state("7", 3))
    clock[0] += motion_late.HOLD_SECONDS - 1
    assert detected(tracker, state("7", 3))
    clock[0] += 2
    assert not detected(tracker, state("7", 3)), "the same event never turns on twice"
    assert detected(tracker, state("8", 3))


def test_on_time_event_keeps_the_provider_window() -> None:
    tracker = late_motion()
    assert detected(tracker, state("7", 0, detected=True))
    assert not detected(tracker, state("7", 2))


def test_history_does_not_turn_the_sensor_on() -> None:
    # Older than this Home Assistant run, or older than the provider's lookback.
    assert not detected(late_motion(started_minutes_ago=1), state("7", 3))
    assert not detected(late_motion(), state("7", 20))


def test_cameras_without_a_usable_event_are_left_alone() -> None:
    tracker = late_motion()
    assert not detected(tracker, {"yard": {"event_id": None, "motion_detected": False}})
    broken = {"event_id": "9", "last_motion_at": "soon", "motion_detected": False}
    assert not detected(tracker, {"yard": broken})
