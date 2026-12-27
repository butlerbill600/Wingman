import asyncio
import base64
from pathlib import Path
from unittest.mock import patch

import httpx

from app.config import Settings
from app.main import app, build_watch_context_section
from app.memory_manager import MemoryManager
from app.screen_watcher import ScreenWatcher
from app.vector_store import VectorStore


def test_build_watch_context_section_active_vs_off() -> None:
    active_text = build_watch_context_section(
        {
            "state": "watching",
            "last_capture_at": "2026-12-27T03:00:00Z",
            "region": "0,0,1280,800",
            "latest_observation": "VS Code is open showing main.py.",
        },
        has_attached_image=True,
    )
    assert "Watch Mode: ON" in active_text
    assert "You CAN see the user's screen right now" in active_text
    assert "VS Code is open showing main.py." in active_text
    assert "Attached to the latest user message." in active_text

    off_text = build_watch_context_section(
        {
            "state": "stopped",
            "latest_observation": "Stale observation that must not appear.",
        },
        has_attached_image=False,
    )
    assert "Watch Mode: OFF" in off_text
    assert "do NOT have access" in off_text
    assert "Stale observation" not in off_text


def test_chat_endpoint_injects_watch_context_only_when_watching(
    tmp_path: Path,
) -> None:
    cfg = Settings(data_dir=tmp_path)
    mm = MemoryManager(cfg)
    mm.ensure_initialized()
    vs = VectorStore(cfg)
    watcher = ScreenWatcher(cfg)

    async def fake_vision(_frame: bytes) -> str:
        return "Terminal running pytest with all tests green."

    async def run_scenario() -> None:
        captured: list[list[dict]] = []

        async def fake_stream(messages, model=None):
            captured.append(messages)
            yield "I can see your terminal."

        # 1. Start Watch Mode and capture a frame
        watcher.start("0,0,1280,800")
        frame_bytes = b"FAKE_PNG_SCREENSHOT"
        await watcher.tick_once(
            capture_fn=lambda _r: frame_bytes,
            vision_fn=fake_vision,
            now=100.0,
        )

        with (
            patch("app.main.settings", cfg),
            patch("app.main.memory_manager", mm),
            patch("app.main.vector_store", vs),
            patch("app.main.screen_watcher", watcher),
            patch("app.conversations.settings.data_dir", tmp_path),
            patch("app.main.ollama_client.stream_chat", side_effect=fake_stream),
        ):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1:8000"
            ) as client:
                # Active Watching -> injects observation + image
                async with client.stream(
                    "POST",
                    "/api/chat",
                    json={
                        "conversation_id": "watch-active-test",
                        "messages": [
                            {"role": "user", "content": "Can you see my screen?"}
                        ],
                    },
                ) as res:
                    assert res.status_code == 200
                    await res.aread()

                active_msgs = captured[-1]
                assert active_msgs[0]["role"] == "system"
                assert "Watch Mode: ON" in active_msgs[0]["content"]
                assert (
                    "Terminal running pytest with all tests green."
                    in active_msgs[0]["content"]
                )
                assert active_msgs[-1]["role"] == "user"
                assert active_msgs[-1]["images"] == [
                    base64.b64encode(frame_bytes).decode("ascii")
                ]

                # Stop Watch Mode -> no observation, no image, tells model Watching is off
                watcher.stop()
                async with client.stream(
                    "POST",
                    "/api/chat",
                    json={
                        "conversation_id": "watch-off-test",
                        "messages": [
                            {"role": "user", "content": "Can you see my screen now?"}
                        ],
                    },
                ) as res:
                    assert res.status_code == 200
                    await res.aread()

                off_msgs = captured[-1]
                assert "Watch Mode: OFF" in off_msgs[0]["content"]
                assert "Terminal running pytest" not in off_msgs[0]["content"]
                assert "images" not in off_msgs[-1]

    asyncio.run(run_scenario())
