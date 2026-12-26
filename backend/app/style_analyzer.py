from __future__ import annotations

import re
from typing import Any

from .memory_manager import MemoryManager
from .ollama_client import OllamaClient

FENCED_CODE_RE = re.compile(r"(```|~~~)[\s\S]*?(?:\1|\Z)")
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
TRACEBACK_BLOCK_RE = re.compile(
    r"Traceback \(most recent call last\):[\s\S]*?(?=\n\s*\n|\Z)"
)
STACK_FRAME_RE = re.compile(
    r'^\s*(?:at\s+\S+.*|File ".*", line \d+.*|Caused by:.*|\.{3} \d+ more)\s*$',
    re.MULTILINE,
)
LOG_LINE_RE = re.compile(
    r"^(?:\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}\S*.*|\[(?:INFO|WARN|WARNING|ERROR|DEBUG|TRACE)\].*)$",
    re.MULTILINE,
)
SHELL_CMD_RE = re.compile(r"^\s*[$>]\s+\S+.*$", re.MULTILINE)


def strip_non_prose(text: str) -> str:
    """Remove code blocks, inline code, URLs, stack traces, and log lines before style analysis."""
    cleaned = FENCED_CODE_RE.sub(" ", text)
    cleaned = TRACEBACK_BLOCK_RE.sub(" ", cleaned)
    cleaned = STACK_FRAME_RE.sub(" ", cleaned)
    cleaned = LOG_LINE_RE.sub(" ", cleaned)
    cleaned = SHELL_CMD_RE.sub(" ", cleaned)
    cleaned = INLINE_CODE_RE.sub(" ", cleaned)
    cleaned = URL_RE.sub(" ", cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


async def analyze_and_update_style(
    messages: list[dict[str, str]],
    memory_manager: MemoryManager,
    ollama_client: OllamaClient,
) -> dict[str, Any] | None:
    user_samples = [
        strip_non_prose(m.get("content", ""))
        for m in messages
        if m.get("role") == "user"
    ]
    prose = "\n\n".join(sample for sample in user_samples if len(sample) >= 8)
    if len(prose) < 25:
        return None

    current_style = memory_manager.read_memory("style_profile")["content"]
    prompt = (
        "You maintain `style_profile.md` describing the user's natural writing voice.\n"
        "Analyze ONLY the user's prose below (code, URLs, and logs have already been stripped).\n"
        "Summarize concise observations on: grammar, punctuation habits, sentence rhythm/length, "
        "formality, and vocabulary tendencies.\n"
        "Return the complete updated Markdown document starting with `# Writing Style Profile`.\n\n"
        f"### Existing style_profile.md\n{current_style}\n\n"
        f"### User Prose Samples\n{prose[:3000]}"
    )

    updated = await ollama_client.chat_complete(
        [{"role": "user", "content": prompt}]
    )
    if not updated or updated.strip() == current_style.strip():
        return None
    if not updated.lstrip().startswith("#"):
        return None
    return memory_manager.write_memory("style_profile", updated, backup=True)
