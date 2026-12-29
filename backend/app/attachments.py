from __future__ import annotations

import base64
import difflib
import json
import mimetypes
import re
import shutil
import subprocess
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from xml.etree import ElementTree

from .config import Settings, settings

AttachmentKind = Literal["text", "document", "image", "video", "binary"]

MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024  # 50 MB
MAX_EXTRACTED_CHARS = 24_000

TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".rst",
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
    ".json", ".jsonl", ".csv", ".tsv", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env",
    ".sh", ".zsh", ".bash", ".fish",
    ".html", ".htm", ".css", ".scss", ".less", ".svg",
    ".sql", ".xml", ".rs", ".go", ".java", ".c", ".cpp", ".cc", ".h", ".hpp",
    ".rb", ".php", ".swift", ".kt", ".kts", ".r", ".lua", ".log",
}

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic", ".tiff", ".tif"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
DOCUMENT_EXTENSIONS = {".pdf", ".docx", ".doc", ".odt", ".rtf"}

ATTACHMENT_ID_RE = re.compile(r"^att_[a-zA-Z0-9_-]{6,64}$")


class AttachmentError(Exception):
    """Raised on invalid attachment requests or missing attachment files."""


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def sanitize_filename(filename: str | None) -> str:
    raw = (filename or "attachment").strip()
    name = Path(raw).name or "attachment"
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", name).strip("._")
    if not cleaned:
        return "attachment"
    return cleaned[:120]


def validate_attachment_id(attachment_id: str) -> str:
    if not ATTACHMENT_ID_RE.match(attachment_id):
        raise AttachmentError("Invalid attachment ID.")
    return attachment_id


def _detect_kind(filename: str, content_type: str, raw_bytes: bytes) -> AttachmentKind:
    ext = Path(filename).suffix.lower()
    mime = (content_type or "").lower()

    if ext in IMAGE_EXTENSIONS or mime.startswith("image/"):
        return "image"
    if ext in VIDEO_EXTENSIONS or mime.startswith("video/"):
        return "video"
    if ext in DOCUMENT_EXTENSIONS or mime in {
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }:
        return "document"
    if ext in TEXT_EXTENSIONS or mime.startswith("text/") or mime in {
        "application/json",
        "application/xml",
        "application/javascript",
        "application/typescript",
    }:
        return "text"

    # Fallback heuristic: check if sample is valid UTF-8 text without NUL bytes
    sample = raw_bytes[:4096]
    if b"\x00" not in sample:
        try:
            sample.decode("utf-8")
            return "text"
        except UnicodeDecodeError:
            pass

    return "binary"


def _truncate_text(text: str) -> tuple[str, bool]:
    if len(text) <= MAX_EXTRACTED_CHARS:
        return text, False
    return text[:MAX_EXTRACTED_CHARS] + "\n\n... [truncated]", True


def _extract_docx_text(file_path: Path) -> tuple[str | None, str | None]:
    try:
        with zipfile.ZipFile(file_path) as zf:
            if "word/document.xml" not in zf.namelist():
                return None, "DOCX archive does not contain word/document.xml."
            xml_bytes = zf.read("word/document.xml")
        root = ElementTree.fromstring(xml_bytes)
        paragraphs: list[str] = []
        for p in root.iter():
            if p.tag.endswith("}p"):
                texts = [t.text for t in p.iter() if t.tag.endswith("}t") and t.text]
                if texts:
                    paragraphs.append("".join(texts))
        joined = "\n".join(paragraphs).strip()
        if not joined:
            return None, "DOCX file contained no extractable text."
        text, truncated = _truncate_text(joined)
        note = "Extracted text from DOCX (truncated to limit)." if truncated else "Extracted text from DOCX."
        return text, note
    except Exception as exc:
        return None, f"Could not parse DOCX file ({exc}); metadata stored."


def _extract_pdf_text(file_path: Path) -> tuple[str | None, str | None]:
    # 1. Try pypdf if installed
    try:
        import pypdf  # type: ignore[import-not-found]

        reader = pypdf.PdfReader(str(file_path))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
        joined = "\n\n".join(p for p in pages if p).strip()
        if joined:
            text, truncated = _truncate_text(joined)
            note = (
                f"Extracted text from {len(reader.pages)} PDF page(s) (truncated to limit)."
                if truncated
                else f"Extracted text from {len(reader.pages)} PDF page(s)."
            )
            return text, note
        return None, "PDF has no selectable text (may be scanned/image-based)."
    except ImportError:
        pass
    except Exception as exc:
        return None, f"PDF text extraction failed ({exc}); metadata stored."

    # 2. Fallback to pdftotext CLI if available on the host
    pdftotext_bin = shutil.which("pdftotext")
    if pdftotext_bin:
        try:
            proc = subprocess.run(
                [pdftotext_bin, str(file_path), "-"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                text, truncated = _truncate_text(proc.stdout.strip())
                note = "Extracted PDF text via pdftotext (truncated)." if truncated else "Extracted PDF text via pdftotext."
                return text, note
        except Exception:
            pass

    return None, "PDF parser (pypdf or pdftotext) is not installed; file saved and metadata stored."


def _extract_video_metadata(file_path: Path) -> tuple[str | None, str | None]:
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return None, "Video saved. ffprobe/ffmpeg is not installed, so metadata/frames were not extracted."

    try:
        proc = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(file_path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None, "Video saved, but ffprobe could not inspect the stream."
        info = json.loads(proc.stdout)
        fmt = info.get("format") or {}
        streams = info.get("streams") or []
        video_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
        audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})
        parts = []
        if fmt.get("duration"):
            try:
                parts.append(f"duration={float(fmt['duration']):.1f}s")
            except (TypeError, ValueError):
                pass
        if video_stream.get("width") and video_stream.get("height"):
            parts.append(f"resolution={video_stream['width']}x{video_stream['height']}")
        if video_stream.get("codec_name"):
            parts.append(f"video_codec={video_stream['codec_name']}")
        if audio_stream.get("codec_name"):
            parts.append(f"audio_codec={audio_stream['codec_name']}")
        summary = ", ".join(parts) if parts else "Video stream detected"
        return summary, f"Video metadata extracted via ffprobe ({summary})."
    except Exception as exc:
        return None, f"Video saved; ffprobe inspection failed ({exc})."


def _extract_content(
    file_path: Path,
    kind: AttachmentKind,
    raw_bytes: bytes,
) -> tuple[str | None, str | None, bool, bool]:
    """Return (extracted_text, extraction_note, truncated, editable)."""
    ext = file_path.suffix.lower()
    if kind == "text":
        decoded = raw_bytes.decode("utf-8", errors="replace")
        text, truncated = _truncate_text(decoded)
        note = "Text content loaded (truncated to limit)." if truncated else None
        return text, note, truncated, True

    if kind == "document":
        if ext == ".docx":
            text, note = _extract_docx_text(file_path)
            return text, note, False, False
        if ext == ".pdf":
            text, note = _extract_pdf_text(file_path)
            return text, note, False, False
        return None, f"Document ({ext or 'unknown'}) saved; text extraction is not supported for this format.", False, False

    if kind == "image":
        return None, "Image saved and ready for vision-capable models.", False, False

    if kind == "video":
        summary, note = _extract_video_metadata(file_path)
        return summary, note, False, False

    return None, "Binary file saved; content preview is not available.", False, False


class AttachmentStore:
    def __init__(self, cfg: Settings = settings) -> None:
        self.cfg = cfg

    def _attachment_dir(self, attachment_id: str) -> Path:
        safe_id = validate_attachment_id(attachment_id)
        return self.cfg.attachments_dir / safe_id

    def _meta_path(self, attachment_id: str) -> Path:
        return self._attachment_dir(attachment_id) / "meta.json"

    def save_upload(
        self,
        filename: str | None,
        content_type: str | None,
        raw_bytes: bytes,
    ) -> dict[str, Any]:
        if len(raw_bytes) > MAX_ATTACHMENT_BYTES:
            raise AttachmentError(
                f"File exceeds the {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB upload limit."
            )

        self.cfg.ensure_data_dirs()
        safe_name = sanitize_filename(filename)
        att_id = f"att_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:8]}"
        att_dir = self.cfg.attachments_dir / att_id
        att_dir.mkdir(parents=True, exist_ok=True)

        stored_path = att_dir / safe_name
        stored_path.write_bytes(raw_bytes)

        guessed_mime = mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
        resolved_mime = (content_type or "").strip() or guessed_mime
        kind = _detect_kind(safe_name, resolved_mime, raw_bytes)
        extracted_text, extraction_note, truncated, editable = _extract_content(
            stored_path, kind, raw_bytes
        )

        meta: dict[str, Any] = {
            "id": att_id,
            "filename": safe_name,
            "content_type": resolved_mime,
            "size_bytes": len(raw_bytes),
            "kind": kind,
            "stored_path": str(stored_path),
            "created_at": _utc_now_iso(),
            "extracted_text": extracted_text,
            "extraction_note": extraction_note,
            "truncated": truncated,
            "editable": editable,
            "copies": [],
        }
        self._meta_path(att_id).write_text(
            json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return self._public_meta(meta)

    def _load_raw_meta(self, attachment_id: str) -> dict[str, Any]:
        meta_path = self._meta_path(attachment_id)
        if not meta_path.exists():
            raise AttachmentError(f"Attachment '{attachment_id}' not found.")
        return json.loads(meta_path.read_text(encoding="utf-8"))

    def _save_raw_meta(self, attachment_id: str, meta: dict[str, Any]) -> None:
        self._meta_path(attachment_id).write_text(
            json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def _public_meta(self, meta: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": meta["id"],
            "filename": meta["filename"],
            "content_type": meta["content_type"],
            "size_bytes": meta["size_bytes"],
            "kind": meta["kind"],
            "stored_path": meta["stored_path"],
            "created_at": meta["created_at"],
            "extraction_note": meta.get("extraction_note"),
            "truncated": bool(meta.get("truncated", False)),
            "editable": bool(meta.get("editable", False)),
            "copies": meta.get("copies", []),
            "has_extracted_text": bool(meta.get("extracted_text")),
        }

    def get_attachment(self, attachment_id: str) -> dict[str, Any]:
        return self._load_raw_meta(attachment_id)

    def get_image_base64(self, attachment_id: str) -> str | None:
        meta = self._load_raw_meta(attachment_id)
        if meta.get("kind") != "image":
            return None
        path = Path(meta["stored_path"])
        if not path.exists():
            return None
        return base64.b64encode(path.read_bytes()).decode("ascii")

    def _next_copy_path(self, meta: dict[str, Any]) -> Path:
        original = Path(meta["stored_path"])
        stem = original.stem
        suffix = original.suffix
        parent = original.parent
        version = 2
        while True:
            candidate = parent / f"{stem}_v{version}{suffix}"
            if not candidate.exists():
                return candidate
            version += 1

    def propose_edit(
        self,
        attachment_id: str,
        proposed_content: str,
        summary: str | None = None,
    ) -> dict[str, Any]:
        meta = self._load_raw_meta(attachment_id)
        if not meta.get("editable"):
            raise AttachmentError(
                f"Attachment '{meta['filename']}' ({meta['kind']}) is not a text-editable file."
            )
        original_path = Path(meta["stored_path"])
        if not original_path.exists():
            raise AttachmentError("Original stored attachment file is missing.")

        original_text = original_path.read_text(encoding="utf-8", errors="replace")
        target_copy_path = self._next_copy_path(meta)
        diff_lines = list(
            difflib.unified_diff(
                original_text.splitlines(keepends=True),
                proposed_content.splitlines(keepends=True),
                fromfile=f"a/{meta['filename']}",
                tofile=f"b/{target_copy_path.name}",
            )
        )
        diff_text = "".join(diff_lines) or "(No textual differences detected.)"

        return {
            "attachment_id": meta["id"],
            "original_filename": meta["filename"],
            "original_path": str(original_path),
            "copy_filename": target_copy_path.name,
            "copy_path": str(target_copy_path),
            "diff": diff_text,
            "proposed_content": proposed_content,
            "summary": (summary or "").strip() or f"Edited copy of {meta['filename']}",
        }

    def apply_edit_copy(
        self,
        attachment_id: str,
        proposed_content: str,
        approved: bool,
        summary: str | None = None,
    ) -> dict[str, Any]:
        if not approved:
            raise AttachmentError("User approval is required before saving an edited copy.")

        meta = self._load_raw_meta(attachment_id)
        if not meta.get("editable"):
            raise AttachmentError(
                f"Attachment '{meta['filename']}' ({meta['kind']}) is not a text-editable file."
            )
        original_path = Path(meta["stored_path"])
        if not original_path.exists():
            raise AttachmentError("Original stored attachment file is missing.")

        target_copy_path = self._next_copy_path(meta)
        if target_copy_path.resolve() == original_path.resolve():
            raise AttachmentError("Refusing to overwrite original attachment file.")

        target_copy_path.write_text(proposed_content, encoding="utf-8")
        created_at = _utc_now_iso()
        clean_summary = (summary or "").strip() or f"Edited copy of {meta['filename']}"

        copy_record = {
            "copy_id": f"copy_{uuid.uuid4().hex[:8]}",
            "filename": target_copy_path.name,
            "stored_path": str(target_copy_path),
            "created_at": created_at,
            "summary": clean_summary,
        }
        copies = list(meta.get("copies") or [])
        copies.append(copy_record)
        meta["copies"] = copies
        self._save_raw_meta(attachment_id, meta)

        return {
            "attachment_id": meta["id"],
            "original_filename": meta["filename"],
            "original_path": str(original_path),
            "original_created_at": meta["created_at"],
            "copy_id": copy_record["copy_id"],
            "copy_filename": copy_record["filename"],
            "copy_path": copy_record["stored_path"],
            "created_at": created_at,
            "summary": clean_summary,
        }


def build_attachments_prompt_section(
    attachments: list[dict[str, Any]],
    vision_supported: bool,
) -> str:
    if not attachments:
        return ""

    lines = [
        "## Attached Files in This Message",
        "The user attached the following file(s) (stored safely as read-only originals in Wingman's attachment store):",
    ]
    for att in attachments:
        lines.append(
            f"- **ID:** `{att['id']}` | **Filename:** `{att['filename']}` | "
            f"**Type:** `{att['kind']}` ({att['content_type']}) | **Size:** {att['size_bytes']} bytes | "
            f"**Stored Path:** `{att['stored_path']}`"
        )
        if att.get("extraction_note"):
            lines.append(f"  - Note: {att['extraction_note']}")
        if att["kind"] == "image":
            if vision_supported:
                lines.append("  - Image data is attached to the user's message for visual inspection.")
            else:
                lines.append(
                    "  - Note: The currently active Ollama model does not advertise vision support, "
                    "so image pixels were not sent. Inform the user clearly if they ask you to inspect the image."
                )
        if att.get("extracted_text"):
            lines.append(f"  - Content:\n```\n{att['extracted_text']}\n```")

    lines.extend(
        [
            "",
            "### Safe File-Edit Rule (Copy-Only + Explicit Approval)",
            "- NEVER claim you edited or saved a file directly.",
            "- Only propose an edit when the user explicitly asks to update/modify/rewrite an attached text/code file.",
            "- When proposing an edit, include ONE fenced block tagged `wingman-edit-proposal` containing valid JSON:",
            '  ```wingman-edit-proposal\n  {"attachment_id": "<att_id>", "summary": "<short summary>", "proposed_content": "<complete updated file text>"}\n  ```',
            "- Wingman will show a diff review modal so the user can approve saving a versioned copy (e.g. `_v2`) or cancel.",
        ]
    )
    return "\n".join(lines)
