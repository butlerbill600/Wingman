import asyncio

import pytest

from app.config import Settings
from app.screen_watcher import ScreenCaptureError, ScreenWatcher, validate_region


def test_validate_region_accepts_and_rejects_formats() -> None:
    assert validate_region(None) is None
    assert validate_region("   ") is None
    assert validate_region(" 0,0,1280,800 ") == "0,0,1280,800"

    with pytest.raises(ValueError, match="x,y,w,h"):
        validate_region("1280x800")


def test_screen_watcher_hash_diffing_idle_checkin_and_stop() -> None:
    cfg = Settings(watch_interval_seconds=15, watch_idle_timeout_seconds=300)
    watcher = ScreenWatcher(cfg)
    assert watcher.status()["state"] == "stopped"

    vision_calls: list[bytes] = []

    async def fake_vision(frame: bytes) -> str:
        vision_calls.append(frame)
        return "VS Code open on main.py"

    watcher.start("0,0,1280,800")
    frame_a = b"PNG_FRAME_A"
    frame_b = b"PNG_FRAME_B"

    # First capture -> changed -> runs local vision
    t1 = asyncio.run(
        watcher.tick_once(capture_fn=lambda _r: frame_a, vision_fn=fake_vision, now=100.0)
    )
    assert t1["action"] == "changed"
    assert t1["observation"] == "VS Code open on main.py"
    assert len(vision_calls) == 1
    assert watcher.status(now=100.0)["has_frame"] is True

    # Identical frame -> hash unchanged -> skips vision
    t2 = asyncio.run(
        watcher.tick_once(capture_fn=lambda _r: frame_a, vision_fn=fake_vision, now=115.0)
    )
    assert t2["action"] == "unchanged"
    assert len(vision_calls) == 1

    # 300s elapsed with identical hash -> idle check-in & pause
    t3 = asyncio.run(
        watcher.tick_once(capture_fn=lambda _r: frame_a, vision_fn=fake_vision, now=400.0)
    )
    assert t3["action"] == "idle_checkin"
    assert watcher.status(now=400.0)["state"] == "paused"
    assert watcher.status(now=400.0)["idle_prompted"] is True

    # Resume -> new frame -> runs vision again
    watcher.resume()
    assert watcher.status()["state"] == "watching"
    t4 = asyncio.run(
        watcher.tick_once(capture_fn=lambda _r: frame_b, vision_fn=fake_vision, now=420.0)
    )
    assert t4["action"] == "changed"
    assert len(vision_calls) == 2

    # Stop -> clears frame from memory
    watcher.stop()
    status = watcher.status()
    assert status["state"] == "stopped"
    assert status["has_frame"] is False
    assert watcher.get_latest_frame_bytes() is None


def test_screen_watcher_pauses_on_capture_permission_error() -> None:
    cfg = Settings(watch_interval_seconds=15, watch_idle_timeout_seconds=300)
    watcher = ScreenWatcher(cfg)
    watcher.start()

    def failing_capture(_region: str | None) -> bytes:
        raise ScreenCaptureError("Screen Recording permission required")

    result = asyncio.run(watcher.tick_once(capture_fn=failing_capture, now=10.0))

    assert result["action"] == "error"
    assert "Screen Recording" in result["error"]
    assert watcher.status()["state"] == "paused"
