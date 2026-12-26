from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import settings

CONVERSATION_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def create_conversation_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")[:20]


def validate_conversation_id(conversation_id: str) -> str:
    if not CONVERSATION_ID_RE.match(conversation_id):
        raise ValueError("Invalid conversation ID.")
    return conversation_id


def conversation_path(conversation_id: str, conversations_dir: Path | None = None) -> Path:
    safe_id = validate_conversation_id(conversation_id)
    base_dir = conversations_dir or settings.conversations_dir
    path = (base_dir / f"{safe_id}.md").resolve()
    if path.parent != base_dir.resolve():
        raise ValueError("Invalid conversation path.")
    return path


def derive_title(messages: list[dict[str, str]], max_len: int = 56) -> str:
    for msg in messages:
        if msg.get("role") == "user":
            first_line = next(
                (line.strip() for line in msg.get("content", "").splitlines() if line.strip()),
                "",
            )
            if first_line:
                cleaned = re.sub(r"\s+", " ", first_line).strip("# ").strip()
                if not cleaned:
                    continue
                if len(cleaned) <= max_len:
                    return cleaned
                return cleaned[: max_len - 1].rstrip() + "…"
    return "New conversation"


def _format_transcript(
    conversation_id: str,
    title: str,
    messages: list[dict[str, str]],
    model: str,
    created_at: str,
    updated_at: str,
) -> str:
    lines = [
        f"# {title}",
        "",
        f"- **ID:** `{conversation_id}`",
        f"- **Created:** `{created_at}`",
        f"- **Updated:** `{updated_at}`",
        f"- **Model:** `{model}`",
        "",
        "---",
        "",
    ]
    for msg in messages:
        role = msg.get("role", "user").capitalize()
        content = msg.get("content", "").rstrip()
        lines.append(f"## {role}")
        lines.append("")
        lines.append(content)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _parse_transcript(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    lines = raw.splitlines()

    title = path.stem
    conv_id = path.stem
    created_at = ""
    updated_at = ""
    model = ""

    idx = 0
    if idx < len(lines) and lines[idx].startswith("# "):
        title = lines[idx][2:].strip() or path.stem
        idx += 1

    # Parse metadata block until the --- separator
    while idx < len(lines):
        line = lines[idx].strip()
        idx += 1
        if line == "---":
            break
        if line.startswith("- **ID:**"):
            match = re.search(r"`([^`]+)`", line)
            if match:
                conv_id = match.group(1)
        elif line.startswith("- **Created:**"):
            match = re.search(r"`([^`]+)`", line)
            if match:
                created_at = match.group(1)
        elif line.startswith("- **Updated:**"):
            match = re.search(r"`([^`]+)`", line)
            if match:
                updated_at = match.group(1)
        elif line.startswith("- **Model:**"):
            match = re.search(r"`([^`]+)`", line)
            if match:
                model = match.group(1)

    messages: list[dict[str, str]] = []
    current_role: str | None = None
    buffer: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    def flush() -> None:
        if current_role is not None:
            content = "\n".join(buffer).strip()
            if content:
                messages.append({"role": current_role, "content": content})

    for line in lines[idx:]:
        fence_match = FENCE_RE.match(line)
        if fence_match:
            token = fence_match.group(1)
            if not in_fence:
                in_fence = True
                fence_char = token[0]
                fence_len = len(token)
            elif token[0] == fence_char and len(token) >= fence_len:
                in_fence = False
                fence_char = ""
                fence_len = 0

        if not in_fence and line.startswith("## "):
            heading = line[3:].strip().lower()
            if heading in {"user", "assistant", "system"}:
                flush()
                current_role = heading
                buffer = []
                continue

        if current_role is not None:
            buffer.append(line)

    flush()

    stat = path.stat()
    fallback_ts = (
        datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )

    return {
        "id": conv_id,
        "title": title,
        "model": model,
        "created_at": created_at or fallback_ts,
        "updated_at": updated_at or fallback_ts,
        "message_count": len(messages),
        "messages": messages,
    }


def save_conversation(
    conversation_id: str,
    messages: list[dict[str, str]],
    model: str,
    conversations_dir: Path | None = None,
) -> dict[str, Any]:
    base_dir = conversations_dir or settings.conversations_dir
    base_dir.mkdir(parents=True, exist_ok=True)
    path = conversation_path(conversation_id, base_dir)

    created_at = _utc_now_iso()
    if path.exists():
        try:
            existing = _parse_transcript(path)
            created_at = existing.get("created_at") or created_at
        except OSError:
            pass

    updated_at = _utc_now_iso()
    title = derive_title(messages)
    markdown = _format_transcript(
        conversation_id=conversation_id,
        title=title,
        messages=messages,
        model=model,
        created_at=created_at,
        updated_at=updated_at,
    )
    path.write_text(markdown, encoding="utf-8")

    return {
        "id": conversation_id,
        "title": title,
        "model": model,
        "created_at": created_at,
        "updated_at": updated_at,
        "message_count": len(messages),
        "path": f"data/conversations/{conversation_id}.md",
    }


def list_conversations(conversations_dir: Path | None = None) -> list[dict[str, Any]]:
    base_dir = conversations_dir or settings.conversations_dir
    if not base_dir.exists():
        return []

    items: list[dict[str, Any]] = []
    for path in base_dir.glob("*.md"):
        try:
            parsed = _parse_transcript(path)
        except OSError:
            continue
        items.append(
            {
                "id": parsed["id"],
                "title": parsed["title"],
                "model": parsed["model"],
                "created_at": parsed["created_at"],
                "updated_at": parsed["updated_at"],
                "message_count": parsed["message_count"],
            }
        )

    items.sort(key=lambda item: item["updated_at"], reverse=True)
    return items


def load_conversation(
    conversation_id: str, conversations_dir: Path | None = None
) -> dict[str, Any] | None:
    path = conversation_path(conversation_id, conversations_dir)
    if not path.exists():
        return None
    return _parse_transcript(path)


def delete_conversation(
    conversation_id: str, conversations_dir: Path | None = None
) -> bool:
    path = conversation_path(conversation_id, conversations_dir)
    if not path.exists():
        return False
    path.unlink()
    return True
