from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import re
import subprocess
import tempfile
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from .config import Settings, settings
from .ollama_client import OllamaClient, OllamaError

WatchState = Literal["stopped", "watching", "paused"]
REGION_RE = re.compile(r"^\d+,\d+,\d+,\d+$")

CaptureFn = Callable[[str | None], bytes]
VisionFn = Callable[[bytes], Awaitable[str]]


class ScreenCaptureError(Exception):
    """Raised when macOS screencapture fails or lacks Screen Recording permission."""


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def validate_region(region: str | None) -> str | None:
    if region is None:
        return None
    cleaned = region.strip()
    if not cleaned:
        return None
    if not REGION_RE.match(cleaned):
        raise ValueError("Region must be formatted as x,y,w,h (e.g. 0,0,1280,800).")
    return cleaned


def capture_screen_png(region: str | None = None) -> bytes:
    """Capture screen (or x,y,w,h region) via macOS screencapture and delete temp file immediately."""
    safe_region = validate_region(region)
    fd, tmp_name = tempfile.mkstemp(prefix="wingman-watch-", suffix=".png")
    os.close(fd)
    tmp_path = Path(tmp_name)

    cmd = ["screencapture", "-x", "-t", "png"]
    if safe_region:
        cmd.extend(["-R", safe_region])
    cmd.append(str(tmp_path))

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode != 0 or not tmp_path.exists() or tmp_path.stat().st_size == 0:
            stderr = (proc.stderr or "").strip()
            detail = f" ({stderr})" if stderr else ""
            raise ScreenCaptureError(
                "macOS screencapture failed. Grant Screen Recording permission in "
                "System Settings -> Privacy & Security -> Screen Recording and retry."
                f"{detail}"
            )
        return tmp_path.read_bytes()
    except FileNotFoundError as exc:
        raise ScreenCaptureError("`screencapture` command not found (macOS required).") from exc
    except subprocess.TimeoutExpired as exc:
        raise ScreenCaptureError("macOS screencapture timed out.") from exc
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


class ScreenWatcher:
    def __init__(
        self,
        cfg: Settings = settings,
        ollama_client: OllamaClient | None = None,
    ) -> None:
        self.cfg = cfg
        self.ollama_client = ollama_client
        self.state: WatchState = "stopped"
        self.region: str | None = None
        self.last_hash: str | None = None
        self.last_change_monotonic: float | None = None
        self.last_capture_at: str | None = None
        self.idle_prompted: bool = False
        self.latest_observation: str | None = None
        self.error: str | None = None
        self._latest_frame_bytes: bytes | None = None
        self._task: asyncio.Task[None] | None = None
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def status(self, now: float | None = None) -> dict[str, Any]:
        current = now if now is not None else time.monotonic()
        unchanged = (
            max(0.0, current - self.last_change_monotonic)
            if self.last_change_monotonic is not None and self.state != "stopped"
            else 0.0
        )
        return {
            "state": self.state,
            "region": self.region,
            "interval_seconds": self.cfg.watch_interval_seconds,
            "idle_timeout_seconds": self.cfg.watch_idle_timeout_seconds,
            "last_capture_at": self.last_capture_at,
            "last_hash": self.last_hash[:12] if self.last_hash else None,
            "unchanged_seconds": round(unchanged, 1),
            "idle_prompted": self.idle_prompted,
            "latest_observation": self.latest_observation,
            "has_frame": self._latest_frame_bytes is not None,
            "error": self.error,
        }

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    def _emit(self, event: str, data: dict[str, Any]) -> None:
        payload = {"event": event, "data": data}
        for queue in list(self._subscribers):
            queue.put_nowait(payload)

    def get_latest_frame_data_url(self) -> str | None:
        if not self._latest_frame_bytes:
            return None
        b64 = base64.b64encode(self._latest_frame_bytes).decode("ascii")
        return f"data:image/png;base64,{b64}"

    def get_latest_frame_bytes(self) -> bytes | None:
        return self._latest_frame_bytes

    def start(self, region: str | None = None) -> dict[str, Any]:
        self.region = validate_region(region)
        self.state = "watching"
        self.error = None
        self.idle_prompted = False
        self.last_hash = None
        self.last_change_monotonic = time.monotonic()
        self._ensure_loop()
        snapshot = self.status()
        self._emit("status", snapshot)
        return snapshot

    def resume(self) -> dict[str, Any]:
        if self.state == "stopped":
            return self.start(self.region)
        self.state = "watching"
        self.error = None
        self.idle_prompted = False
        self.last_change_monotonic = time.monotonic()
        self._ensure_loop()
        snapshot = self.status()
        self._emit("status", snapshot)
        return snapshot

    def stop(self) -> dict[str, Any]:
        self.state = "stopped"
        self.error = None
        self.idle_prompted = False
        self.last_hash = None
        self.last_change_monotonic = None
        self._latest_frame_bytes = None
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None
        snapshot = self.status()
        self._emit("status", snapshot)
        return snapshot

    def _ensure_loop(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._task is None or self._task.done():
            self._task = loop.create_task(self._poll_loop())

    async def _poll_loop(self) -> None:
        try:
            while self.state == "watching":
                await self.tick_once()
                if self.state != "watching":
                    break
                await asyncio.sleep(max(1, self.cfg.watch_interval_seconds))
        except asyncio.CancelledError:
            return

    async def tick_once(
        self,
        capture_fn: CaptureFn | None = None,
        vision_fn: VisionFn | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        if self.state != "watching":
            return {"action": "ignored", "status": self.status(now=now)}

        current_time = now if now is not None else time.monotonic()
        do_capture = capture_fn or capture_screen_png

        try:
            frame_bytes = await asyncio.to_thread(do_capture, self.region)
        except (ScreenCaptureError, ValueError) as exc:
            self.error = str(exc)
            self.state = "paused"
            snapshot = self.status(now=current_time)
            self._emit("error", {"message": self.error, "status": snapshot})
            return {"action": "error", "error": self.error, "status": snapshot}

        frame_hash = hashlib.sha256(frame_bytes).hexdigest()
        self.last_capture_at = _utc_now_iso()
        self.error = None

        if frame_hash == self.last_hash:
            if self.last_change_monotonic is None:
                self.last_change_monotonic = current_time
            elapsed = current_time - self.last_change_monotonic
            if elapsed >= self.cfg.watch_idle_timeout_seconds and not self.idle_prompted:
                self.idle_prompted = True
                self.state = "paused"
                snapshot = self.status(now=current_time)
                self._emit(
                    "idle_checkin",
                    {
                        "message": "Are you still there?",
                        "status": snapshot,
                    },
                )
                return {"action": "idle_checkin", "status": snapshot}

            snapshot = self.status(now=current_time)
            self._emit("status", snapshot)
            return {"action": "unchanged", "status": snapshot}

        # Screen changed -> update hash, keep frame in memory, run local vision summary
        self.last_hash = frame_hash
        self.last_change_monotonic = current_time
        self.idle_prompted = False
        self._latest_frame_bytes = frame_bytes

        observation: str | None = None
        if vision_fn is not None:
            observation = await vision_fn(frame_bytes)
        elif self.ollama_client is not None:
            try:
                observation = await self.ollama_client.describe_image(frame_bytes)
            except OllamaError as exc:
                observation = f"(Vision summary unavailable: {exc})"

        if observation:
            self.latest_observation = observation
            self._emit(
                "observation",
                {
                    "observation": observation,
                    "status": self.status(now=current_time),
                },
            )
        else:
            self._emit("status", self.status(now=current_time))

        return {
            "action": "changed",
            "observation": observation,
            "status": self.status(now=current_time),
        }
