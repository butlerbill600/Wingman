from __future__ import annotations

import base64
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
    def __init__(
        self,
        base_url: str,
        default_model: str,
        embed_model: str = "nomic-embed-text",
        temperature: float = 0.15,
        top_p: float = 0.9,
        num_ctx: int = 8192,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model
        self.embed_model = embed_model
        self.temperature = temperature
        self.top_p = top_p
        self.num_ctx = num_ctx

    def _inference_options(self) -> dict[str, Any]:
        return {
            "temperature": self.temperature,
            "top_p": self.top_p,
            "num_ctx": self.num_ctx,
        }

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
                "embed_model": self.embed_model,
                "embed_model_available": False,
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
                "embed_model": self.embed_model,
                "embed_model_available": False,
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
                "embed_model": self.embed_model,
                "embed_model_available": False,
                "installed_models": [],
                "ollama_base_url": self.base_url,
                "error": f"Error checking Ollama at {self.base_url}: {exc}",
            }

        models_raw = payload.get("models") or []
        installed = [m.get("name", "") for m in models_raw if m.get("name")]
        available = _model_matches(target_model, installed)
        embed_available = _model_matches(self.embed_model, installed)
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
            "embed_model": self.embed_model,
            "embed_model_available": embed_available,
            "installed_models": installed,
            "ollama_base_url": self.base_url,
            "error": error,
        }

    async def supports_vision(self, model: str | None = None) -> bool:
        target_model = (model or self.default_model).strip()
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                response = await client.post(
                    f"{self.base_url}/api/show",
                    json={"name": target_model},
                )
                if response.status_code == 200:
                    data = response.json()
                    caps = [str(c).lower() for c in (data.get("capabilities") or [])]
                    if "vision" in caps:
                        return True
                    if caps:
                        return False
        except httpx.HTTPError:
            pass

        lowered = target_model.lower()
        vision_hints = (
            "gemma4",
            "gemma3",
            "llava",
            "vision",
            "qwen2.5vl",
            "qwen2-vl",
            "minicpm-v",
            "moondream",
            "bakllava",
            "mistral-small3",
        )
        return any(hint in lowered for hint in vision_hints)

    async def stream_chat(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
    ) -> AsyncIterator[str]:
        target_model = model or self.default_model
        payload = {
            "model": target_model,
            "messages": messages,
            "stream": True,
            "options": self._inference_options(),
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

    async def chat_complete(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
    ) -> str:
        target_model = model or self.default_model
        payload = {
            "model": target_model,
            "messages": messages,
            "stream": False,
            "options": self._inference_options(),
        }
        timeout = httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0)

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(
                    f"{self.base_url}/api/chat",
                    json=payload,
                )
        except httpx.ConnectError as exc:
            raise OllamaError(
                f"Cannot connect to Ollama at {self.base_url}."
            ) from exc
        except httpx.TimeoutException as exc:
            raise OllamaError(
                f"Timed out waiting for Ollama ({target_model})."
            ) from exc
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama request failed: {exc}") from exc

        if response.status_code == 404:
            raise OllamaError(
                f"Model '{target_model}' was not found in Ollama."
            )
        if response.status_code >= 400:
            raise OllamaError(f"Ollama returned HTTP {response.status_code}.")

        data = response.json()
        if data.get("error"):
            raise OllamaError(str(data["error"]))
        return ((data.get("message") or {}).get("content") or "").strip()

    async def pull_model(
        self,
        model: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        target_model = (model or self.default_model).strip()
        if not target_model:
            raise OllamaError("Model name cannot be empty.")

        timeout = httpx.Timeout(connect=10.0, read=300.0, write=30.0, pool=10.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    "POST",
                    f"{self.base_url}/api/pull",
                    json={"name": target_model, "stream": True},
                ) as response:
                    if response.status_code >= 400:
                        detail = ""
                        try:
                            body = await response.aread()
                            parsed = json.loads(body.decode("utf-8"))
                            detail = parsed.get("error", "")
                        except (ValueError, UnicodeDecodeError):
                            detail = ""
                        raise OllamaError(
                            detail or f"Ollama pull failed with HTTP {response.status_code}."
                        )

                    async for line in response.aiter_lines():
                        if not line:
                            continue
                        try:
                            chunk = json.loads(line)
                        except json.JSONDecodeError as exc:
                            raise OllamaError(f"Malformed pull status from Ollama: {exc}") from exc

                        if chunk.get("error"):
                            raise OllamaError(str(chunk["error"]))

                        status = str(chunk.get("status") or "downloading")
                        completed = int(chunk.get("completed") or 0)
                        total = int(chunk.get("total") or 0)
                        percent = (
                            round((completed / total) * 100, 1)
                            if total > 0
                            else None
                        )
                        yield {
                            "model": target_model,
                            "status": status,
                            "completed": completed,
                            "total": total,
                            "percent": percent,
                            "digest": chunk.get("digest"),
                            "done": status == "success",
                        }
        except httpx.ConnectError as exc:
            raise OllamaError(
                f"Cannot connect to Ollama at {self.base_url}. "
                "Start Ollama and retry."
            ) from exc
        except httpx.TimeoutException as exc:
            raise OllamaError(
                f"Timed out pulling '{target_model}' from Ollama. Check your network and retry."
            ) from exc
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama pull failed: {exc}") from exc

    async def embed_text(
        self,
        text: str,
        model: str | None = None,
    ) -> list[float]:
        target_model = model or self.embed_model
        timeout = httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=10.0)

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(
                    f"{self.base_url}/api/embeddings",
                    json={"model": target_model, "prompt": text},
                )
        except httpx.ConnectError as exc:
            raise OllamaError(
                f"Cannot connect to Ollama at {self.base_url} for embeddings."
            ) from exc
        except httpx.TimeoutException as exc:
            raise OllamaError(
                f"Timed out generating embeddings with '{target_model}'."
            ) from exc
        except httpx.HTTPError as exc:
            raise OllamaError(f"Embedding request failed: {exc}") from exc

        if response.status_code == 404:
            raise OllamaError(
                f"Embedding model '{target_model}' is not installed in Ollama. "
                f"Run `ollama pull {target_model}` to enable semantic search."
            )
        if response.status_code >= 400:
            raise OllamaError(f"Ollama embeddings returned HTTP {response.status_code}.")

        data = response.json()
        if data.get("error"):
            raise OllamaError(str(data["error"]))

        embedding = data.get("embedding")
        if not isinstance(embedding, list) or not embedding:
            raise OllamaError("Ollama returned an empty embedding vector.")
        return [float(x) for x in embedding]

    async def describe_image(
        self,
        image_bytes: bytes,
        prompt: str = "Briefly summarize what is visible on the user's screen in 1-2 sentences.",
        model: str | None = None,
    ) -> str:
        target_model = model or self.default_model
        b64 = base64.b64encode(image_bytes).decode("ascii")
        payload = {
            "model": target_model,
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                    "images": [b64],
                }
            ],
            "stream": False,
            "options": self._inference_options(),
        }
        timeout = httpx.Timeout(connect=10.0, read=90.0, write=30.0, pool=10.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(
                    f"{self.base_url}/api/chat",
                    json=payload,
                )
        except httpx.ConnectError as exc:
            raise OllamaError(f"Cannot connect to Ollama at {self.base_url}.") from exc
        except httpx.TimeoutException as exc:
            raise OllamaError(f"Timed out waiting for vision response ({target_model}).") from exc
        except httpx.HTTPError as exc:
            raise OllamaError(f"Vision request failed: {exc}") from exc

        if response.status_code == 404:
            raise OllamaError(f"Model '{target_model}' was not found in Ollama.")
        if response.status_code >= 400:
            raise OllamaError(f"Ollama returned HTTP {response.status_code}.")

        data = response.json()
        if data.get("error"):
            raise OllamaError(str(data["error"]))
        return ((data.get("message") or {}).get("content") or "").strip()

    async def pull_model(
        self,
        model: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        target_model = (model or self.default_model).strip()
        if not target_model:
            raise OllamaError("Model name cannot be empty.")

        timeout = httpx.Timeout(connect=10.0, read=300.0, write=30.0, pool=10.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    "POST",
                    f"{self.base_url}/api/pull",
                    json={"name": target_model, "stream": True},
                ) as response:
                    if response.status_code >= 400:
                        detail = ""
                        try:
                            body = await response.aread()
                            parsed = json.loads(body.decode("utf-8"))
                            detail = parsed.get("error", "")
                        except (ValueError, UnicodeDecodeError):
                            detail = ""
                        raise OllamaError(
                            detail or f"Ollama pull failed with HTTP {response.status_code}."
                        )

                    async for line in response.aiter_lines():
                        if not line:
                            continue
                        try:
                            chunk = json.loads(line)
                        except json.JSONDecodeError as exc:
                            raise OllamaError(f"Malformed pull status from Ollama: {exc}") from exc

                        if chunk.get("error"):
                            raise OllamaError(str(chunk["error"]))

                        status = str(chunk.get("status") or "downloading")
                        completed = int(chunk.get("completed") or 0)
                        total = int(chunk.get("total") or 0)
                        percent = (
                            round((completed / total) * 100, 1)
                            if total > 0
                            else None
                        )
                        yield {
                            "model": target_model,
                            "status": status,
                            "completed": completed,
                            "total": total,
                            "percent": percent,
                            "digest": chunk.get("digest"),
                            "done": status == "success",
                        }
        except httpx.ConnectError as exc:
            raise OllamaError(
                f"Cannot connect to Ollama at {self.base_url}. "
                "Start Ollama and retry."
            ) from exc
        except httpx.TimeoutException as exc:
            raise OllamaError(
                f"Timed out pulling '{target_model}' from Ollama. Check your network and retry."
            ) from exc
        except httpx.HTTPError as exc:
            raise OllamaError(f"Ollama pull failed: {exc}") from exc
