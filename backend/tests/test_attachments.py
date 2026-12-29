import asyncio
import io
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest

from app import main as app_main
from app.attachments import AttachmentStore
from app.config import Settings
from app.memory_manager import MemoryManager


def _make_docx_bytes(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body>"
            "</w:document>"
        )
        zf.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_attachment_ingestion_text_docx_pdf_and_video(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(data_dir=tmp_path)
    store = AttachmentStore(cfg)

    # 1. Text/code file
    py_meta = store.save_upload("hello.py", "text/x-python", b"print('hello')\n")
    assert py_meta["kind"] == "text"
    assert py_meta["editable"] is True
    assert py_meta["has_extracted_text"] is True
    assert Path(py_meta["stored_path"]).read_text(encoding="utf-8") == "print('hello')\n"

    # 2. DOCX document
    docx_meta = store.save_upload(
        "notes.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        _make_docx_bytes("Wingman DOCX content"),
    )
    assert docx_meta["kind"] == "document"
    raw_docx = store.get_attachment(docx_meta["id"])
    assert "Wingman DOCX content" in (raw_docx["extracted_text"] or "")

    # 3. PDF graceful fallback when pypdf/pdftotext are unavailable
    monkeypatch.setattr("app.attachments.shutil.which", lambda _name: None)
    pdf_meta = store.save_upload("report.pdf", "application/pdf", b"%PDF-1.4\n%fake")
    assert pdf_meta["kind"] == "document"
    assert pdf_meta["extraction_note"] is not None

    # 4. Video graceful fallback without ffprobe
    vid_meta = store.save_upload("clip.mp4", "video/mp4", b"\x00\x00\x00\x18ftypmp42")
    assert vid_meta["kind"] == "video"
    assert "ffprobe/ffmpeg" in (vid_meta["extraction_note"] or "")


def test_safe_edit_on_copy_workflow_and_memory_recording(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(data_dir=tmp_path)
    cfg.ensure_data_dirs()
    store = AttachmentStore(cfg)
    mgr = MemoryManager(cfg)

    monkeypatch.setattr(app_main, "attachment_store", store)
    monkeypatch.setattr(app_main, "memory_manager", mgr)
    monkeypatch.setattr(app_main, "settings", cfg)

    indexed_paths: list[str] = []

    class FakeVectorStore:
        async def index_file(self, path: Path, _embed_fn: Any) -> None:
            indexed_paths.append(str(path))

    monkeypatch.setattr(app_main, "vector_store", FakeVectorStore())

    async def run_flow() -> None:
        transport = httpx.ASGITransport(app=app_main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            upload_resp = await client.post(
                "/api/attachments/upload",
                files=[("files", ("script.py", b"x = 1\n", "text/x-python"))],
            )
            assert upload_resp.status_code == 200
            att = upload_resp.json()["attachments"][0]
            att_id = att["id"]
            original_path = Path(att["stored_path"])

            # Propose edit: returns diff without writing copy to disk
            propose_resp = await client.post(
                f"/api/attachments/{att_id}/propose-edit",
                json={"proposed_content": "x = 2\n", "summary": "Update x to 2"},
            )
            assert propose_resp.status_code == 200
            proposed = propose_resp.json()
            assert proposed["copy_filename"] == "script_v2.py"
            assert "-x = 1" in proposed["diff"]
            assert "+x = 2" in proposed["diff"]
            assert not Path(proposed["copy_path"]).exists()

            # Unapproved apply MUST be rejected
            unapproved_resp = await client.post(
                f"/api/attachments/{att_id}/apply-edit",
                json={"proposed_content": "x = 2\n", "approved": False},
            )
            assert unapproved_resp.status_code == 400
            assert not Path(proposed["copy_path"]).exists()

            # Approved apply writes versioned copy, preserves original, updates memory
            apply_resp = await client.post(
                f"/api/attachments/{att_id}/apply-edit",
                json={
                    "proposed_content": "x = 2\n",
                    "approved": True,
                    "summary": "Update x to 2",
                },
            )
            assert apply_resp.status_code == 200
            applied = apply_resp.json()
            assert applied["copy_filename"] == "script_v2.py"
            assert Path(applied["copy_path"]).read_text(encoding="utf-8") == "x = 2\n"
            assert original_path.read_text(encoding="utf-8") == "x = 1\n"

    asyncio.run(run_flow())

    memory_text = mgr.read_memory("memory")["content"]
    assert "script_v2.py" in memory_text
    assert "script.py" in memory_text
    assert "Update x to 2" in memory_text
    assert any(p.endswith("script_v2.py") for p in indexed_paths)


def test_chat_passes_image_attachment_only_when_vision_supported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = Settings(data_dir=tmp_path)
    cfg.ensure_data_dirs()
    store = AttachmentStore(cfg)
    mgr = MemoryManager(cfg)

    monkeypatch.setattr(app_main, "attachment_store", store)
    monkeypatch.setattr(app_main, "memory_manager", mgr)
    monkeypatch.setattr(app_main, "save_conversation", lambda cid, msgs, model: {"title": "T", "path": "p", "model": model})
    monkeypatch.setattr(app_main, "_track_task", lambda coro: coro.close())

    class EmptyVectorStore:
        async def search(self, _q: str, _embed: Any, top_k: int = 4) -> list[dict[str, Any]]:
            return []

    monkeypatch.setattr(app_main, "vector_store", EmptyVectorStore())

    img_meta = store.save_upload("photo.png", "image/png", b"\x89PNG\r\n\x1a\nFAKEPNG")

    captured_calls: list[list[dict[str, Any]]] = []

    async def fake_stream_chat(messages: list[dict[str, Any]]):
        captured_calls.append(messages)
        yield "ok"

    monkeypatch.setattr(app_main.ollama_client, "stream_chat", fake_stream_chat)

    async def run_chat(vision_flag: bool) -> None:
        async def fake_supports_vision() -> bool:
            return vision_flag

        monkeypatch.setattr(app_main.ollama_client, "supports_vision", fake_supports_vision)
        transport = httpx.ASGITransport(app=app_main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            resp = await client.post(
                "/api/chat",
                json={
                    "messages": [{"role": "user", "content": "Describe this image"}],
                    "attachment_ids": [img_meta["id"]],
                },
            )
            assert resp.status_code == 200

    asyncio.run(run_chat(True))
    assert "images" in captured_calls[0][-1]

    asyncio.run(run_chat(False))
    assert "images" not in captured_calls[1][-1]
    assert "does not advertise vision support" in captured_calls[1][0]["content"]
