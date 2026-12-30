import asyncio
import subprocess
from pathlib import Path

import httpx
import pytest

from app import main as app_main
from app import screen_watcher
from app.config import Settings
from app.screen_watcher import (
    ScreenCaptureError,
    ScreenWatcher,
    capture_screen_png,
    validate_display_index,
    validate_region,
)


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


def test_validate_display_index_accepts_and_rejects_bounds() -> None:
    assert validate_display_index(None) is None
    assert validate_display_index(1) == 1
    assert validate_display_index(16) == 16

    for invalid in (0, -1, 17):
        with pytest.raises(ValueError, match="between 1 and 16"):
            validate_display_index(invalid)


def test_capture_screen_png_uses_display_index_and_falls_back_to_primary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def fake_run_screencapture(cmd: list[str], tmp_path: Path) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if "-D" in cmd and cmd[cmd.index("-D") + 1] == "2":
            return subprocess.CompletedProcess(cmd, returncode=1, stdout="", stderr="display 2 missing")
        tmp_path.write_bytes(b"PNG_PRIMARY")
        return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(screen_watcher, "_run_screencapture", fake_run_screencapture)

    data = capture_screen_png(display_index=2)
    assert data == b"PNG_PRIMARY"
    assert len(calls) == 2
    assert "-D" in calls[0] and calls[0][calls[0].index("-D") + 1] == "2"
    assert "-D" in calls[1] and calls[1][calls[1].index("-D") + 1] == "1"


def test_screen_watcher_tracks_display_index_and_passes_to_capture_fn() -> None:
    cfg = Settings(watch_interval_seconds=15, watch_idle_timeout_seconds=300)
    watcher = ScreenWatcher(cfg)
    captured_args: list[tuple[str | None, int | None]] = []

    def fake_capture(region: str | None, display_index: int | None) -> bytes:
        captured_args.append((region, display_index))
        return b"PNG_DISPLAY_2"

    async def fake_vision(_frame: bytes) -> str:
        return "External monitor"

    status = watcher.start(region=None, display_index=2)
    assert status["display_index"] == 2

    res = asyncio.run(
        watcher.tick_once(capture_fn=fake_capture, vision_fn=fake_vision, now=100.0)
    )
    assert res["action"] == "changed"
    assert captured_args == [(None, 2)]

    watcher.stop()
    assert watcher.status()["state"] == "stopped"


def test_watch_displays_and_start_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run_requests() -> tuple[httpx.Response, httpx.Response, httpx.Response]:
        monkeypatch.setattr(
            app_main,
            "list_macos_displays",
            lambda: [
                {"index": 1, "id": "1", "name": "Built-in (Primary)", "width": 1512, "height": 982, "primary": True},
                {"index": 2, "id": "2", "name": "Studio Display", "width": 2560, "height": 1440, "primary": False},
            ],
        )
        monkeypatch.setattr(app_main.screen_watcher, "_ensure_loop", lambda: None)

        transport = httpx.ASGITransport(app=app_main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            displays_resp = await client.get("/api/watch/displays")
            start_resp = await client.post("/api/watch/start", json={"display_index": 2})
            stop_resp = await client.post("/api/watch/stop")
            return displays_resp, start_resp, stop_resp

    displays_resp, start_resp, stop_resp = asyncio.run(run_requests())
    assert displays_resp.status_code == 200
    assert len(displays_resp.json()["displays"]) == 2
    assert start_resp.status_code == 200
    assert start_resp.json()["display_index"] == 2
    assert stop_resp.status_code == 200
