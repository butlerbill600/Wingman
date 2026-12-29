import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app import main as app_main
from app.config import Settings
from app.memory_manager import MemoryManager
from app.ollama_client import OllamaClient


def test_settings_default_ollama_inference_options() -> None:
    cfg = Settings()
    assert cfg.ollama_temperature == 0.15
    assert cfg.ollama_top_p == 0.9
    assert cfg.ollama_num_ctx == 8192


def test_ollama_client_sends_inference_options(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_payloads: list[dict[str, Any]] = []

    class FakeResponse:
        status_code = 200

        def __init__(self, payload: dict[str, Any]) -> None:
            self._payload = payload

        def json(self) -> dict[str, Any]:
            return self._payload

        async def aiter_lines(self):
            yield json.dumps({"message": {"content": "hi"}, "done": True})

        async def aread(self) -> bytes:
            return b""

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        def stream(self, _method: str, _url: str, json: dict[str, Any]):
            captured_payloads.append(json)
            return FakeResponse({})

        async def post(self, _url: str, json: dict[str, Any]):
            captured_payloads.append(json)
            return FakeResponse({"message": {"content": "ok"}})

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

    client = OllamaClient(
        base_url="http://127.0.0.1:11434",
        default_model="test-model",
        temperature=0.15,
        top_p=0.9,
        num_ctx=8192,
    )

    async def run_calls() -> None:
        chunks = [c async for c in client.stream_chat([{"role": "user", "content": "hello"}])]
        assert chunks == ["hi"]
        assert await client.chat_complete([{"role": "user", "content": "hello"}]) == "ok"
        assert await client.describe_image(b"PNG_DATA") == "ok"

    asyncio.run(run_calls())

    assert len(captured_payloads) == 3
    for payload in captured_payloads:
        assert payload["options"] == {
            "temperature": 0.15,
            "top_p": 0.9,
            "num_ctx": 8192,
        }


def test_chat_injects_memory_semantic_search_and_general_knowledge_prompt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(data_dir=tmp_path)
    cfg.ensure_data_dirs()
    mgr = MemoryManager(cfg)
    mgr.write_memory("memory", "# Wingman Memory\n\n## User Facts & Preferences\n- Prefers pytest and FastAPI.", backup=False)

    class FakeVectorStore:
        async def search(self, _query: str, _embed_fn: Any, top_k: int = 4) -> list[dict[str, Any]]:
            assert top_k == 4
            return [
                {
                    "path": "conversations/conv_prev.json",
                    "score": 0.91,
                    "content": "USER: We set up Electron on macOS.",
                }
            ]

    captured_messages: list[list[dict[str, Any]]] = []

    async def fake_stream_chat(messages: list[dict[str, Any]]):
        captured_messages.append(messages)
        yield "Hello!"

    monkeypatch.setattr(app_main, "memory_manager", mgr)
    monkeypatch.setattr(app_main, "vector_store", FakeVectorStore())
    monkeypatch.setattr(app_main.ollama_client, "stream_chat", fake_stream_chat)
    monkeypatch.setattr(app_main, "save_conversation", lambda cid, msgs, model: {"title": "Test", "path": "x", "model": model})
    monkeypatch.setattr(app_main, "_track_task", lambda coro: coro.close())

    async def run_chat() -> httpx.Response:
        transport = httpx.ASGITransport(app=app_main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            return await client.post(
                "/api/chat",
                json={"messages": [{"role": "user", "content": "What is my stack?"}]},
            )

    resp = asyncio.run(run_chat())
    assert resp.status_code == 200
    assert len(captured_messages) == 1

    system_msg = captured_messages[0][0]
    assert system_msg["role"] == "system"
    content = system_msg["content"]
    assert "full general knowledge" in content
    assert "I don't know" in content
    assert "Prefers pytest and FastAPI." in content
    assert "We set up Electron on macOS." in content
