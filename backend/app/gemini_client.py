from __future__ import annotations

from typing import Any

from google import genai
from google.genai import types
from google.genai.errors import APIError

from .config import Settings, settings
from .privacy_gate import validate_external_payload


class GeminiError(Exception):
    """Base error for human-approved Gemini API calls."""


class GeminiRateLimitError(GeminiError):
    """Raised on HTTP 429 rate-limit responses without retrying."""


class GeminiClient:
    def __init__(self, cfg: Settings = settings) -> None:
        self.cfg = cfg

    def generate(
        self,
        prompt: str,
        approved: bool,
        attach_image: bool = False,
        image_explicitly_approved: bool = False,
        image_bytes: bytes | None = None,
    ) -> dict[str, Any]:
        validate_external_payload(
            prompt=prompt,
            approved=approved,
            attach_image=attach_image,
            image_explicitly_approved=image_explicitly_approved,
        )

        api_key = self.cfg.gemini_api_key.strip()
        if not api_key:
            raise GeminiError(
                "GEMINI_API_KEY is not configured in .env. "
                "Add your Gemini API key and restart the backend."
            )

        contents: list[Any] = [prompt]
        if attach_image and image_explicitly_approved:
            if not image_bytes:
                raise GeminiError("No screenshot is currently available to attach.")
            contents.append(
                types.Part.from_bytes(data=image_bytes, mime_type="image/png")
            )

        client = genai.Client(api_key=api_key)
        config = types.GenerateContentConfig(
            max_output_tokens=self.cfg.gemini_max_output_tokens
        )

        try:
            response = client.models.generate_content(
                model=self.cfg.gemini_model,
                contents=contents,
                config=config,
            )
        except APIError as exc:
            status_code = getattr(exc, "code", None)
            msg = str(exc)
            if status_code == 429 or "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                raise GeminiRateLimitError(
                    "Gemini free-tier rate limit reached (HTTP 429). "
                    "Wait a moment before sending another request."
                ) from exc
            raise GeminiError(f"Gemini API error: {msg}") from exc
        except Exception as exc:
            msg = str(exc)
            if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                raise GeminiRateLimitError(
                    "Gemini free-tier rate limit reached (HTTP 429). "
                    "Wait a moment before sending another request."
                ) from exc
            raise GeminiError(f"Gemini request failed: {exc}") from exc

        text = (getattr(response, "text", None) or "").strip()
        if not text:
            raise GeminiError("Gemini returned an empty response.")

        return {
            "response": text,
            "model": self.cfg.gemini_model,
            "max_output_tokens": self.cfg.gemini_max_output_tokens,
            "image_sent": bool(attach_image and image_explicitly_approved),
        }
