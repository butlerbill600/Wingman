from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .config import settings
from .conversations import (
    create_conversation_id,
    delete_conversation,
    list_conversations,
    load_conversation,
    save_conversation,
    validate_conversation_id,
)
from .ollama_client import OllamaClient, OllamaError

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


def _sse_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings.ensure_data_dirs()
    yield


app = FastAPI(title="Wingman API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

ollama_client = OllamaClient(
    base_url=settings.ollama_base_url,
    default_model=settings.local_chat_model,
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

    deleted = delete_conversation(conversation_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return {"deleted": True, "id": conversation_id}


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
    model_messages = raw_messages
    if not any(m["role"] == "system" for m in raw_messages):
        model_messages = [{"role": "system", "content": DEFAULT_SYSTEM_PROMPT}, *raw_messages]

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
            saved = save_conversation(
                conversation_id,
                [*persisted_messages, {"role": "assistant", "content": assistant_text}],
                model=settings.local_chat_model,
            )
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
