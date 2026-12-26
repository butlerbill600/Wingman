from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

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
from .memory_manager import MemoryManager, MemoryName
from .ollama_client import OllamaClient, OllamaError
from .style_analyzer import analyze_and_update_style
from .vector_store import VectorStore

logger = logging.getLogger(__name__)

DEFAULT_SYSTEM_PROMPT = (
    "You are Wingman, a concise, privacy-first local AI assistant and coding companion. "
    "Provide clear explanations and well-formatted Markdown code blocks with language tags."
)


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(..., min_length=1)


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    messages: list[ChatMessage] = Field(..., min_length=1)


class MemoryUpdateRequest(BaseModel):
    content: str = Field(..., min_length=1)


class MemoryExtractRequest(BaseModel):
    conversation_id: str = Field(..., min_length=1)


def _sse_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


ollama_client = OllamaClient(
    base_url=settings.ollama_base_url,
    default_model=settings.local_chat_model,
    embed_model=settings.local_embed_model,
)
memory_manager = MemoryManager(settings)
vector_store = VectorStore(settings)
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
    for task in list(_background_tasks):
        task.cancel()


app = FastAPI(title="Wingman API", version="0.2.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return await ollama_client.check_health()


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

    if any(m["role"] == "system" for m in raw_messages):
        model_messages = raw_messages
    else:
        system_prompt = await memory_manager.build_system_prompt(
            DEFAULT_SYSTEM_PROMPT,
            query_text=last_user_query,
            vector_store=vector_store,
            embed_fn=ollama_client.embed_text,
            top_k=4,
        )
        model_messages = [{"role": "system", "content": system_prompt}, *raw_messages]

    persisted_messages = [m for m in raw_messages if m["role"] in {"user", "assistant"}]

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
