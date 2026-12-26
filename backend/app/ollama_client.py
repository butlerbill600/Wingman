from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx


class OllamaError(Exception):
    """User-facing error raised when Ollama is unavailable or returns an error."""


def _model_matches(configured: str, installed: list[str]) -> bool:
    if configured in installed:
        return True
    if ":" not in configured and f"{configured}:latest" in installed:
        return True
    return False


class OllamaClient:
    def __init__(self, base_url: str, default_model: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model

    async def check_health(self, model: str | None = None) -> dict[str, Any]:
        target_model = model or self.default_model
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(f"{self.base_url}/api/tags")
                response.raise_for_status()
                payload = response.json()
        except httpx.ConnectError:
            return {
                "ok": False,
                "ollama_reachable": False,
                "model": target_model,
                "model_available": False,
                "installed_models": [],
                "ollama_base_url": self.base_url,
                "error": (
                    f"Ollama is not reachable at {self.base_url}. "
                    "Start Ollama (open the Ollama app or run `ollama serve`) and retry."
                ),
            }
        except httpx.TimeoutException:
            return {
                "ok": False,
                "ollama_reachable": False,
                "model": target_model,
                "model_available": False,
                "installed_models": [],
                "ollama_base_url": self.base_url,
                "error": (
                    f"Timed out contacting Ollama at {self.base_url}. "
                    "Check that Ollama is running and responsive."
                ),
            }
        except httpx.HTTPError as exc:
            return {
                "ok": False,
                "ollama_reachable": False,
                "model": target_model,
                "model_available": False,
                "installed_models": [],
                "ollama_base_url": self.base_url,
                "error": f"Error checking Ollama at {self.base_url}: {exc}",
            }

        models_raw = payload.get("models") or []
        installed = [m.get("name", "") for m in models_raw if m.get("name")]
        available = _model_matches(target_model, installed)
        error = None
        if not available:
            error = (
                f"Model '{target_model}' is not installed in Ollama. "
                f"Run `ollama pull {target_model}` or update LOCAL_CHAT_MODEL in .env."
            )

        return {
            "ok": available,
            "ollama_reachable": True,
            "model": target_model,
            "model_available": available,
            "installed_models": installed,
            "ollama_base_url": self.base_url,
            "error": error,
        }

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
    ) -> AsyncIterator[str]:
        target_model = model or self.default_model
        payload = {
            "model": target_model,
            "messages": messages,
            "stream": True,
        }
        timeout = httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0)

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    "POST",
                    f"{self.base_url}/api/chat",
                    json=payload,
                ) as response:
                    if response.status_code == 404:
                        raise OllamaError(
                            f"Model '{target_model}' was not found in Ollama. "
                            f"Run `ollama pull {target_model}` or update LOCAL_CHAT_MODEL in .env."
                        )
                    if response.status_code >= 400:
                        detail = ""
                        try:
                            body = await response.aread()
                            parsed = json.loads(body.decode("utf-8"))
                            detail = parsed.get("error", "")
                        except (ValueError, UnicodeDecodeError):
                            detail = ""
                        message = detail or f"Ollama returned HTTP {response.status_code}."
                        raise OllamaError(message)

                    async for line in response.aiter_lines():
                        if not line:
                            continue
                        try:
                            chunk = json.loads(line)
                        except json.JSONDecodeError as exc:
                            raise OllamaError(f"Malformed response from Ollama: {exc}") from exc

                        if chunk.get("error"):
                            raise OllamaError(str(chunk["error"]))

                        content = (chunk.get("message") or {}).get("content") or ""
                        if content:
                            yield content

                        if chunk.get("done"):
                            return
        except httpx.ConnectError as exc:
            raise OllamaError(
                f"Cannot connect to Ollama at {self.base_url}. "
                "Start Ollama (open the Ollama app or run `ollama serve`) and retry."
            ) from exc
        except httpx.TimeoutException as exc:
            raise OllamaError(
                f"Timed out waiting for Ollama ({target_model}). "
                "The model may still be loading into memory—try again in a moment."
            ) from exc
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama request failed: {exc}") from exc
