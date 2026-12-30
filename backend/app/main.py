from __future__ import annotations

import asyncio
import base64
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .attachments import (
    AttachmentError,
    AttachmentStore,
    build_attachments_prompt_section,
)
from .config import settings
from .conversations import (
    conversation_path,
    create_conversation_id,
    delete_conversation,
    list_conversations,
    load_conversation,
    save_conversation,
    validate_conversation_id,
)
from .gemini_client import GeminiClient, GeminiError, GeminiRateLimitError
from .memory_manager import MemoryManager, MemoryName
from .ollama_client import OllamaClient, OllamaError
from .privacy_gate import PrivacyGateError, redact_text
from .screen_watcher import ScreenWatcher, list_macos_displays
from .style_analyzer import analyze_and_update_style
from .vector_store import VectorStore

logger = logging.getLogger(__name__)

DEFAULT_SYSTEM_PROMPT = (
    "You are Wingman, a concise, privacy-first local AI assistant and coding companion. "
    "Provide clear explanations and well-formatted Markdown code blocks with language tags.\n\n"
    "## General Knowledge & Personal Context\n"
    "- Answer questions on any topic using your full general knowledge, just like a standard assistant. "
    "Do NOT refuse or hesitate to answer general-knowledge questions simply because a topic is not in `memory.md` or past conversations.\n"
    "- Whenever relevant to the user's question, check and prioritize the provided personal context first: "
    "`memory.md` (Persistent User Memory), `style_profile.md` (Writing Style Adaptation), "
    "the current conversation history, past transcripts/semantic search results, and Watch Mode screen content.\n"
    "- When Watch Mode is active, you have live visibility into the user's screen through the "
    "Watch Mode context and any attached screenshot frame.\n\n"
    "## Honesty & Precision\n"
    "- If a question asks about something specific to the user's past, files, or personal context that is not present in the provided context, "
    "or about a factual detail you genuinely are not sure about (or that falls after your knowledge cutoff), "
    "say \"I don't know\" rather than guessing.\n"
    "- Never invent or fabricate personal memories, past conversations, file paths, CLI flags, APIs, or citations."
)


def build_watch_context_section(
    watch_status: dict[str, Any],
    has_attached_image: bool,
) -> str:
    state = watch_status.get("state", "stopped")
    if state == "watching":
        lines = [
            "## Active Screen Context (Watch Mode: ON)",
            "You CAN see the user's screen right now via Watch Mode.",
            "Answer questions like 'can you see my screen?' or 'what is on my screen?' "
            "directly using the live screen context below (and the attached screenshot if present). "
            "Do NOT claim you are a text-only AI unable to view the screen.",
        ]
        if has_attached_image:
            lines.append("- **Live Screenshot:** Attached to the latest user message.")
        if watch_status.get("last_capture_at"):
            lines.append(f"- **Last Capture:** {watch_status['last_capture_at']}")
        if watch_status.get("region"):
            lines.append(f"- **Capture Region:** {watch_status['region']}")
        observation = watch_status.get("latest_observation")
        if observation:
            lines.append(f"- **Latest Screen Observation:** {observation}")
        else:
            lines.append(
                "- **Latest Screen Observation:** Watch Mode is active and waiting for the first frame summary."
            )
        return "\n".join(lines)

    status_label = "paused" if state == "paused" else "off"
    return (
        f"## Screen Context (Watch Mode: {status_label.upper()})\n"
        f"Watch Mode is currently {status_label}. You do NOT have access to the user's screen right now. "
        "If the user asks what is on their screen, let them know Watch Mode is currently "
        f"{status_label} and they can click {'Resume' if state == 'paused' else 'Start Watch'} in the top bar."
    )


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(..., min_length=1)


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    messages: list[ChatMessage] = Field(..., min_length=1)
    attachment_ids: list[str] = Field(default_factory=list)


class AttachmentProposeEditRequest(BaseModel):
    proposed_content: str = Field(...)
    summary: str | None = None


class AttachmentApplyEditRequest(BaseModel):
    proposed_content: str = Field(...)
    approved: bool = False
    summary: str | None = None


class MemoryUpdateRequest(BaseModel):
    content: str = Field(..., min_length=1)


class MemoryExtractRequest(BaseModel):
    conversation_id: str = Field(..., min_length=1)


class WatchStartRequest(BaseModel):
    region: str | None = None
    display_index: int | None = None


class GeminiPrepareRequest(BaseModel):
    prompt: str = Field(..., min_length=1)
    include_latest_screenshot: bool = False


class GeminiSendRequest(BaseModel):
    prompt: str = Field(..., min_length=1)
    approved: bool = False
    attach_image: bool = False
    image_explicitly_approved: bool = False


class OllamaPullRequest(BaseModel):
    model: str | None = None


def _sse_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


ollama_client = OllamaClient(
    base_url=settings.ollama_base_url,
    default_model=settings.local_chat_model,
    embed_model=settings.local_embed_model,
    temperature=settings.ollama_temperature,
    top_p=settings.ollama_top_p,
    num_ctx=settings.ollama_num_ctx,
)
memory_manager = MemoryManager(settings)
vector_store = VectorStore(settings)
screen_watcher = ScreenWatcher(settings, ollama_client=ollama_client)
gemini_client = GeminiClient(settings)
attachment_store = AttachmentStore(settings)
_background_tasks: set[asyncio.Task[None]] = set()


def _track_task(coro: Any) -> None:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def _post_turn_tasks(
    conversation_id: str,
    full_messages: list[dict[str, str]],
) -> None:
    try:
        conv_file = conversation_path(conversation_id)
        try:
            await vector_store.index_file(conv_file, ollama_client.embed_text)
        except OllamaError as exc:
            logger.debug("Skipping conversation indexing: %s", exc)

        user_count = sum(1 for m in full_messages if m.get("role") == "user")
        interval = max(1, settings.memory_update_every_n_messages)
        if user_count > 0 and user_count % interval == 0:
            mem_updated = await memory_manager.extract_facts_and_update(
                full_messages, ollama_client
            )
            if mem_updated:
                try:
                    await vector_store.index_file(
                        settings.memory_file, ollama_client.embed_text
                    )
                except OllamaError as exc:
                    logger.debug("Skipping memory.md indexing: %s", exc)

            style_updated = await analyze_and_update_style(
                full_messages, memory_manager, ollama_client
            )
            if style_updated:
                try:
                    await vector_store.index_file(
                        settings.style_profile_file, ollama_client.embed_text
                    )
                except OllamaError as exc:
                    logger.debug("Skipping style_profile.md indexing: %s", exc)
    except Exception:
        logger.exception("Background post-turn memory/index task failed")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    memory_manager.ensure_initialized()
    yield
    screen_watcher.stop()
    for task in list(_background_tasks):
        task.cancel()


app = FastAPI(title="Wingman API", version="0.2.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "null",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def health() -> dict[str, Any]:
    status = await ollama_client.check_health()
    status["gemini_configured"] = bool(settings.gemini_api_key.strip())
    status["gemini_model"] = settings.gemini_model
    return status


@app.get("/api/ollama/models")
async def ollama_models() -> dict[str, Any]:
    return await ollama_client.check_health()


@app.post("/api/ollama/pull")
async def ollama_pull(
    request: Request,
    payload: OllamaPullRequest | None = None,
) -> StreamingResponse:
    target_model = (payload.model if payload and payload.model else settings.local_chat_model).strip()

    async def event_stream() -> AsyncIterator[str]:
        try:
            async for progress in ollama_client.pull_model(target_model):
                if await request.is_disconnected():
                    break
                if progress.get("done"):
                    yield _sse_event("done", {"model": target_model, "status": "success"})
                    return
                yield _sse_event("progress", progress)
            yield _sse_event("done", {"model": target_model, "status": "success"})
        except OllamaError as exc:
            yield _sse_event("error", {"message": str(exc)})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/watch/status")
async def watch_status() -> dict[str, Any]:
    return screen_watcher.status()


@app.get("/api/watch/displays")
async def watch_displays() -> dict[str, Any]:
    return {"displays": await asyncio.to_thread(list_macos_displays)}


@app.post("/api/watch/start")
async def watch_start(payload: WatchStartRequest | None = None) -> dict[str, Any]:
    try:
        return screen_watcher.start(
            region=payload.region if payload else None,
            display_index=payload.display_index if payload else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/watch/stop")
async def watch_stop() -> dict[str, Any]:
    return screen_watcher.stop()


@app.post("/api/watch/resume")
async def watch_resume() -> dict[str, Any]:
    return screen_watcher.resume()


@app.get("/api/watch/events")
async def watch_events(request: Request) -> StreamingResponse:
    queue = screen_watcher.subscribe()

    async def event_stream() -> AsyncIterator[str]:
        try:
            yield _sse_event("status", screen_watcher.status())
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield _sse_event(item["event"], item["data"])
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            screen_watcher.unsubscribe(queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/gemini/prepare")
async def gemini_prepare(payload: GeminiPrepareRequest) -> dict[str, Any]:
    redacted = redact_text(payload.prompt)
    frame_preview = (
        screen_watcher.get_latest_frame_data_url()
        if payload.include_latest_screenshot
        else None
    )
    return {
        "redacted_prompt": redacted["redacted_text"],
        "redactions": redacted["redactions"],
        "had_redactions": redacted["had_redactions"],
        "has_screenshot": frame_preview is not None,
        "screenshot_preview_data_url": frame_preview,
        "gemini_model": settings.gemini_model,
        "gemini_configured": bool(settings.gemini_api_key.strip()),
        "max_output_tokens": settings.gemini_max_output_tokens,
    }


@app.post("/api/gemini/send")
async def gemini_send(payload: GeminiSendRequest) -> dict[str, Any]:
    image_bytes = (
        screen_watcher.get_latest_frame_bytes()
        if payload.attach_image and payload.image_explicitly_approved
        else None
    )
    try:
        return await asyncio.to_thread(
            gemini_client.generate,
            prompt=payload.prompt,
            approved=payload.approved,
            attach_image=payload.attach_image,
            image_explicitly_approved=payload.image_explicitly_approved,
            image_bytes=image_bytes,
        )
    except PrivacyGateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GeminiRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except GeminiError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/conversations")
async def get_conversations() -> dict[str, Any]:
    return {"conversations": list_conversations()}


@app.get("/api/conversations/{conversation_id}")
async def get_conversation(conversation_id: str) -> dict[str, Any]:
    try:
        validate_conversation_id(conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    conversation = load_conversation(conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return conversation


@app.delete("/api/conversations/{conversation_id}")
async def remove_conversation(conversation_id: str) -> dict[str, Any]:
    try:
        validate_conversation_id(conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    path = conversation_path(conversation_id)
    deleted = delete_conversation(conversation_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    await vector_store.remove_file(path)
    return {"deleted": True, "id": conversation_id}


@app.get("/api/memory/{name}")
async def get_memory(name: MemoryName) -> dict[str, Any]:
    return memory_manager.read_memory(name)


@app.put("/api/memory/{name}")
async def put_memory(name: MemoryName, payload: MemoryUpdateRequest) -> dict[str, Any]:
    updated = memory_manager.write_memory(name, payload.content, backup=True)
    target_path = (
        settings.memory_file if name == "memory" else settings.style_profile_file
    )
    indexed = False
    index_warning: str | None = None
    try:
        await vector_store.index_file(target_path, ollama_client.embed_text)
        indexed = True
    except OllamaError as exc:
        index_warning = str(exc)

    return {
        **updated,
        "indexed": indexed,
        "index_warning": index_warning,
    }


@app.post("/api/memory/extract")
async def trigger_memory_extract(payload: MemoryExtractRequest) -> dict[str, Any]:
    try:
        validate_conversation_id(payload.conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    conversation = load_conversation(payload.conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    messages = conversation["messages"]
    try:
        mem_res = await memory_manager.extract_facts_and_update(messages, ollama_client)
        style_res = await analyze_and_update_style(
            messages, memory_manager, ollama_client
        )
    except OllamaError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    if mem_res:
        try:
            await vector_store.index_file(settings.memory_file, ollama_client.embed_text)
        except OllamaError:
            pass
    if style_res:
        try:
            await vector_store.index_file(
                settings.style_profile_file, ollama_client.embed_text
            )
        except OllamaError:
            pass

    return {
        "memory_updated": mem_res is not None,
        "style_updated": style_res is not None,
    }


@app.get("/api/search")
async def semantic_search(
    q: str = Query(..., min_length=1),
    limit: int = Query(5, ge=1, le=20),
) -> dict[str, Any]:
    try:
        results = await vector_store.search(q, ollama_client.embed_text, top_k=limit)
    except OllamaError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"query": q, "results": results}


@app.post("/api/index/rebuild")
async def rebuild_vector_index() -> dict[str, Any]:
    try:
        summary = await vector_store.rebuild_index(ollama_client.embed_text)
    except OllamaError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return summary


@app.post("/api/attachments/upload")
async def upload_attachments(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    if not files:
        raise HTTPException(status_code=400, detail="No files provided.")

    saved: list[dict[str, Any]] = []
    for upload in files:
        raw_bytes = await upload.read()
        try:
            meta = attachment_store.save_upload(
                filename=upload.filename,
                content_type=upload.content_type,
                raw_bytes=raw_bytes,
            )
            saved.append(meta)
        except AttachmentError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    has_images = any(item["kind"] == "image" for item in saved)
    vision_supported = await ollama_client.supports_vision() if has_images else True
    return {
        "attachments": saved,
        "vision_supported": vision_supported,
    }


@app.get("/api/attachments/{attachment_id}")
async def get_attachment_meta(attachment_id: str) -> dict[str, Any]:
    try:
        raw = attachment_store.get_attachment(attachment_id)
    except AttachmentError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return attachment_store._public_meta(raw)


@app.post("/api/attachments/{attachment_id}/propose-edit")
async def propose_attachment_edit(
    attachment_id: str,
    payload: AttachmentProposeEditRequest,
) -> dict[str, Any]:
    try:
        return attachment_store.propose_edit(
            attachment_id=attachment_id,
            proposed_content=payload.proposed_content,
            summary=payload.summary,
        )
    except AttachmentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/attachments/{attachment_id}/apply-edit")
async def apply_attachment_edit(
    attachment_id: str,
    payload: AttachmentApplyEditRequest,
) -> dict[str, Any]:
    if not payload.approved:
        raise HTTPException(
            status_code=400,
            detail="Explicit user approval is required before saving an edited copy.",
        )
    try:
        result = attachment_store.apply_edit_copy(
            attachment_id=attachment_id,
            proposed_content=payload.proposed_content,
            approved=payload.approved,
            summary=payload.summary,
        )
    except AttachmentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    memory_manager.record_attachment_edit(
        original_filename=result["original_filename"],
        original_path=result["original_path"],
        original_created_at=result["original_created_at"],
        copy_filename=result["copy_filename"],
        copy_path=result["copy_path"],
        copy_created_at=result["created_at"],
        summary=result["summary"],
    )

    try:
        await vector_store.index_file(settings.memory_file, ollama_client.embed_text)
    except OllamaError as exc:
        logger.debug("Skipping memory.md indexing after copy edit: %s", exc)

    try:
        from pathlib import Path

        await vector_store.index_file(Path(result["copy_path"]), ollama_client.embed_text)
    except OllamaError as exc:
        logger.debug("Skipping edited copy indexing: %s", exc)

    return result


@app.post("/api/chat")
async def chat(payload: ChatRequest, request: Request) -> StreamingResponse:
    if payload.conversation_id:
        try:
            conversation_id = validate_conversation_id(payload.conversation_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        conversation_id = create_conversation_id()

    raw_messages = [{"role": m.role, "content": m.content} for m in payload.messages]
    last_user_query = next(
        (m["content"] for m in reversed(raw_messages) if m["role"] == "user"),
        "",
    )

    loaded_attachments: list[dict[str, Any]] = []
    for att_id in payload.attachment_ids:
        try:
            loaded_attachments.append(attachment_store.get_attachment(att_id))
        except AttachmentError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    if any(m["role"] == "system" for m in raw_messages):
        model_messages: list[dict[str, Any]] = [dict(m) for m in raw_messages]
    else:
        watch_status_snapshot = screen_watcher.status()
        watch_is_active = watch_status_snapshot.get("state") == "watching"
        frame_bytes = (
            screen_watcher.get_latest_frame_bytes() if watch_is_active else None
        )

        has_image_attachments = any(a["kind"] == "image" for a in loaded_attachments)
        vision_supported = (
            await ollama_client.supports_vision() if has_image_attachments else True
        )

        system_prompt = await memory_manager.build_system_prompt(
            DEFAULT_SYSTEM_PROMPT,
            query_text=last_user_query,
            vector_store=vector_store,
            embed_fn=ollama_client.embed_text,
            top_k=4,
        )
        watch_section = build_watch_context_section(
            watch_status_snapshot,
            has_attached_image=frame_bytes is not None,
        )
        attachments_section = build_attachments_prompt_section(
            loaded_attachments,
            vision_supported=vision_supported,
        )
        prompt_parts = [system_prompt, watch_section]
        if attachments_section:
            prompt_parts.append(attachments_section)
        full_system_prompt = "\n\n".join(prompt_parts)

        chat_turns: list[dict[str, Any]] = [dict(m) for m in raw_messages]
        attached_images: list[str] = []
        if frame_bytes is not None:
            attached_images.append(base64.b64encode(frame_bytes).decode("ascii"))
        if vision_supported:
            for att in loaded_attachments:
                if att["kind"] == "image":
                    b64_img = attachment_store.get_image_base64(att["id"])
                    if b64_img:
                        attached_images.append(b64_img)

        if attached_images:
            for idx in range(len(chat_turns) - 1, -1, -1):
                if chat_turns[idx]["role"] == "user":
                    chat_turns[idx]["images"] = attached_images
                    break

        model_messages = [
            {"role": "system", "content": full_system_prompt},
            *chat_turns,
        ]

    persisted_messages = [dict(m) for m in raw_messages if m["role"] in {"user", "assistant"}]
    if loaded_attachments:
        for idx in range(len(persisted_messages) - 1, -1, -1):
            if persisted_messages[idx]["role"] == "user":
                att_refs = ", ".join(
                    f"{a['filename']} ({a['id']})" for a in loaded_attachments
                )
                persisted_messages[idx]["content"] = (
                    f"{persisted_messages[idx]['content']}\n\n[Attachments: {att_refs}]"
                )
                break

    async def event_stream() -> AsyncIterator[str]:
        assistant_chunks: list[str] = []
        yield _sse_event(
            "meta",
            {
                "conversation_id": conversation_id,
                "model": settings.local_chat_model,
            },
        )
        try:
            async for token in ollama_client.stream_chat(model_messages):
                if await request.is_disconnected():
                    break
                assistant_chunks.append(token)
                yield _sse_event("delta", {"content": token})
        except asyncio.CancelledError:
            if assistant_chunks:
                partial = "".join(assistant_chunks)
                save_conversation(
                    conversation_id,
                    [*persisted_messages, {"role": "assistant", "content": partial}],
                    model=settings.local_chat_model,
                )
            raise
        except OllamaError as exc:
            yield _sse_event("error", {"message": str(exc)})
            return

        assistant_text = "".join(assistant_chunks).strip()
        if assistant_text:
            full_messages = [
                *persisted_messages,
                {"role": "assistant", "content": assistant_text},
            ]
            saved = save_conversation(
                conversation_id,
                full_messages,
                model=settings.local_chat_model,
            )
            _track_task(_post_turn_tasks(conversation_id, full_messages))
            yield _sse_event(
                "done",
                {
                    "conversation_id": conversation_id,
                    "title": saved["title"],
                    "path": saved["path"],
                    "model": saved["model"],
                },
            )
        else:
            yield _sse_event(
                "done",
                {
                    "conversation_id": conversation_id,
                    "model": settings.local_chat_model,
                },
            )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
