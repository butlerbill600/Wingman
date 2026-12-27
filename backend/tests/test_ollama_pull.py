import asyncio
from unittest.mock import AsyncMock, patch

import httpx

from app.main import app
from app.ollama_client import OllamaError


def test_ollama_models_and_pull_sse_stream() -> None:
    async def fake_pull_success(model: str | None = None):
        yield {
            "model": model or "gemma4:12b-mlx",
            "status": "downloading",
            "completed": 50,
            "total": 100,
            "percent": 50.0,
            "digest": "sha256:abc",
            "done": False,
        }
        yield {
            "model": model or "gemma4:12b-mlx",
            "status": "success",
            "completed": 100,
            "total": 100,
            "percent": 100.0,
            "digest": "sha256:abc",
            "done": True,
        }

    async def fake_pull_error(_model: str | None = None):
        raise OllamaError("no space left on device")
        yield  # pragma: no cover

    async def run() -> None:
        health_payload = {
            "ok": False,
            "ollama_reachable": True,
            "model": "gemma4:12b-mlx",
            "model_available": False,
            "embed_model": "nomic-embed-text",
            "embed_model_available": True,
            "installed_models": ["nomic-embed-text:latest"],
            "ollama_base_url": "http://localhost:11434",
            "error": "Model 'gemma4:12b-mlx' is not installed in Ollama.",
        }

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:8000"
        ) as client:
            with patch(
                "app.main.ollama_client.check_health",
                new=AsyncMock(return_value=health_payload),
            ):
                res_models = await client.get("/api/ollama/models")
                assert res_models.status_code == 200
                data = res_models.json()
                assert data["ollama_reachable"] is True
                assert data["model_available"] is False

            with patch(
                "app.main.ollama_client.pull_model", side_effect=fake_pull_success
            ):
                async with client.stream(
                    "POST",
                    "/api/ollama/pull",
                    json={"model": "gemma4:12b-mlx"},
                ) as res_pull:
                    assert res_pull.status_code == 200
                    assert res_pull.headers["content-type"].startswith(
                        "text/event-stream"
                    )
                    body = (await res_pull.aread()).decode("utf-8")

                assert "event: progress" in body
                assert '"percent": 50.0' in body
                assert "event: done" in body

            with patch(
                "app.main.ollama_client.pull_model", side_effect=fake_pull_error
            ):
                async with client.stream(
                    "POST",
                    "/api/ollama/pull",
                    json={"model": "gemma4:12b-mlx"},
                ) as res_err:
                    assert res_err.status_code == 200
                    err_body = (await res_err.aread()).decode("utf-8")

                assert "event: error" in err_body
                assert "no space left on device" in err_body

    asyncio.run(run())
