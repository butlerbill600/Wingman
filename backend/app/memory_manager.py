from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from .config import Settings, settings
from .ollama_client import OllamaClient, OllamaError

MemoryName = Literal["memory", "style_profile"]

DEFAULT_MEMORY_CONTENT = """# Wingman Memory

## User Facts & Preferences
- (No facts recorded yet.)
"""

DEFAULT_STYLE_CONTENT = """# Writing Style Profile

## Voice, Grammar & Rhythm
- (No style observations recorded yet.)
"""

_PLACEHOLDER_MARKERS = {
    "(No facts recorded yet.)",
    "(No style observations recorded yet.)",
}


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")


def _utc_iso(ts: float) -> str:
    return (
        datetime.fromtimestamp(ts, tz=timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


class MemoryManager:
    def __init__(self, cfg: Settings = settings) -> None:
        self.cfg = cfg

    def _path_for(self, name: MemoryName) -> Path:
        if name == "memory":
            return self.cfg.memory_file
        if name == "style_profile":
            return self.cfg.style_profile_file
        raise ValueError(f"Unknown memory file: {name}")

    def _default_for(self, name: MemoryName) -> str:
        return DEFAULT_MEMORY_CONTENT if name == "memory" else DEFAULT_STYLE_CONTENT

    def ensure_initialized(self) -> None:
        self.cfg.ensure_data_dirs()
        for name in ("memory", "style_profile"):
            path = self._path_for(name)  # type: ignore[arg-type]
            if not path.exists():
                path.write_text(self._default_for(name), encoding="utf-8")  # type: ignore[arg-type]

    def backup_file(self, name: MemoryName) -> Path | None:
        path = self._path_for(name)
        if not path.exists():
            return None
        content = path.read_text(encoding="utf-8")
        if not content.strip():
            return None
        self.cfg.backups_dir.mkdir(parents=True, exist_ok=True)
        backup_path = self.cfg.backups_dir / f"{name}-{_utc_stamp()}.md"
        shutil.copy2(path, backup_path)
        return backup_path

    def read_memory(self, name: MemoryName) -> dict[str, Any]:
        self.ensure_initialized()
        path = self._path_for(name)
        content = path.read_text(encoding="utf-8")
        stat = path.stat()
        return {
            "name": name,
            "filename": path.name,
            "content": content,
            "updated_at": _utc_iso(stat.st_mtime),
        }

    def write_memory(
        self,
        name: MemoryName,
        content: str,
        backup: bool = True,
    ) -> dict[str, Any]:
        self.ensure_initialized()
        path = self._path_for(name)
        backup_path = self.backup_file(name) if backup else None
        normalized = content.rstrip() + "\n"
        path.write_text(normalized, encoding="utf-8")
        stat = path.stat()
        return {
            "name": name,
            "filename": path.name,
            "content": normalized,
            "updated_at": _utc_iso(stat.st_mtime),
            "backup_path": str(backup_path) if backup_path else None,
        }

    def _has_real_content(self, content: str) -> bool:
        stripped = content.strip()
        if not stripped:
            return False
        return not any(marker in stripped for marker in _PLACEHOLDER_MARKERS)

    async def build_system_prompt(
        self,
        base_prompt: str,
        query_text: str,
        vector_store: Any | None = None,
        embed_fn: Any | None = None,
        top_k: int = 4,
    ) -> str:
        sections: list[str] = [base_prompt]

        memory_doc = self.read_memory("memory")["content"]
        if self._has_real_content(memory_doc):
            sections.append(
                "## Persistent User Memory\n"
                "Use these known facts and preferences when relevant:\n\n"
                f"{memory_doc[:2000].strip()}"
            )

        style_doc = self.read_memory("style_profile")["content"]
        if self._has_real_content(style_doc):
            sections.append(
                "## Writing Style Adaptation\n"
                "Subtly mirror the user's preferred tone, rhythm, and formatting:\n\n"
                f"{style_doc[:1500].strip()}"
            )

        if vector_store is not None and embed_fn is not None and query_text.strip():
            try:
                hits = await vector_store.search(query_text, embed_fn, top_k=top_k)
            except (OllamaError, Exception):
                hits = []
            if hits:
                formatted_hits = "\n\n".join(
                    f"[{hit['path']} | score {hit['score']:.2f}]\n{hit['content']}"
                    for hit in hits
                )
                sections.append(
                    "## Relevant Local Context (Semantic Search)\n"
                    f"{formatted_hits}"
                )

        return "\n\n".join(sections)

    async def extract_facts_and_update(
        self,
        messages: list[dict[str, str]],
        ollama_client: OllamaClient,
    ) -> dict[str, Any] | None:
        recent = [m for m in messages if m.get("role") in {"user", "assistant"}][-12:]
        if not recent:
            return None

        current_memory = self.read_memory("memory")["content"]
        transcript = "\n".join(
            f"{m['role'].upper()}: {m['content'][:1200]}" for m in recent
        )

        prompt = (
            "You maintain a concise Markdown memory file (`memory.md`) for a local AI assistant.\n"
            "Given the existing `memory.md` and the recent conversation, extract ONLY durable, "
            "reusable facts about the user (preferences, tools, hardware, stack, project conventions, goals).\n"
            "Do NOT include ephemeral small talk, code snippets, or secrets/passwords.\n"
            "Return the complete updated `memory.md` Markdown document starting with `# Wingman Memory`. "
            "If nothing new should be added, return the existing `memory.md` unchanged.\n\n"
            f"### Existing memory.md\n{current_memory}\n\n"
            f"### Recent Conversation\n{transcript}"
        )

        updated = await ollama_client.chat_complete(
            [{"role": "user", "content": prompt}]
        )
        if not updated or updated.strip() == current_memory.strip():
            return None
        if not updated.lstrip().startswith("#"):
            return None
        return self.write_memory("memory", updated, backup=True)

    def record_attachment_edit(
        self,
        *,
        original_filename: str,
        original_path: str,
        original_created_at: str,
        copy_filename: str,
        copy_path: str,
        copy_created_at: str,
        summary: str,
    ) -> dict[str, Any]:
        current = self.read_memory("memory")["content"].rstrip()
        section_header = "## Attached Files & Edited Copies"
        entry = (
            f"- **{copy_filename}** (edited copy of **{original_filename}**)\n"
            f"  - Original: `{original_path}` (uploaded `{original_created_at}`)\n"
            f"  - Edited Copy: `{copy_path}` (saved `{copy_created_at}`)\n"
            f"  - Summary: {summary}"
        )
        if section_header in current:
            updated = f"{current}\n{entry}"
        else:
            updated = f"{current}\n\n{section_header}\n{entry}"
        return self.write_memory("memory", updated, backup=True)
