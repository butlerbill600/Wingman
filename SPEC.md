# Project Specification: Wingman

## 1. Overview
**Wingman** is a privacy-first, local-first AI assistant and coding companion running on Apple Silicon. It provides multi-turn chat, coding assistance, persistent local Markdown memory with automatic writing-style adaptation, permission-gated timed screen watching, and a strictly gated human-in-the-loop escalation path to the Gemini API.

## 2. Target Environment & Constraints
- **OS:** macOS Golden Gate 27.3.1
- **Hardware:** Apple M5, 24 GB Unified Memory (Apple Silicon GPU)
- **Local Memory Budget:** Keep active local model weights within **12–14 GB** to preserve headroom for macOS, VS Code, browser, and KV cache growth.
- **Root Directory:** All paths below are relative to the project root opened in VS Code.

## 3. Architecture & Tech Stack
- **Backend:** Python 3.12+ with **FastAPI** (async + SSE/WebSocket streaming)
- **Frontend:** **React + TypeScript + Vite** (dark, coding-focused UI with syntax-highlighted code blocks and a file/memory sidebar)
- **Local Inference Runner:** **Ollama** (MLX-native on Apple Silicon, default endpoint `http://localhost:11434`)
  - **Chat / Vision Model:** Configurable via `.env` (`LOCAL_CHAT_MODEL`), targeting a 4-bit MLX vision-language model (e.g., `gemma4:12b-mlx` or equivalent local VLM installed in Ollama).
  - **Embedding Model:** `nomic-embed-text` (~274 MB) via Ollama's `/api/embeddings` endpoint.
- **Vector Search:** **`sqlite-vec`** inside a local SQLite database (`data/wingman.db`). Markdown files remain the single source of truth; the vector DB is a rebuildable search index.
- **External Escalation:** Official Google GenAI SDK (`google-genai`), defaulting to **`gemini-3.5-flash-lite`** (free-tier safe) via `GEMINI_API_KEY` in `.env`.

## 4. Directory Structure
```text
Wingman/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI app, routes, CORS, lifespan
│   │   ├── config.py            # .env loader and runtime settings
│   │   ├── ollama_client.py     # Streaming chat, vision, and embedding calls
│   │   ├── memory_manager.py    # Read/write/backup Markdown files
│   │   ├── vector_store.py      # sqlite-vec indexing and semantic search
│   │   ├── style_analyzer.py    # Background style extraction (strips code/logs)
│   │   ├── screen_watcher.py    # Timed Watch Mode, macOS screencapture, hash diff
│   │   ├── privacy_gate.py      # Local secret/PII redaction + image blocking
│   │   └── gemini_client.py     # Human-approved Gemini API escalation
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   │   ├── ChatWindow.tsx
│   │   │   ├── WatchModeBar.tsx # Red "Watching" indicator, Start/Stop, Resume
│   │   │   ├── MemorySidebar.tsx# View/edit memory.md, style_profile.md, chats
│   │   │   └── ApprovalModal.tsx# Editable prompt + explicit image opt-in
│   │   └── App.tsx
│   └── package.json
├── data/
│   ├── memory.md                # Learned facts & user preferences
│   ├── style_profile.md         # Learned grammar, punctuation & vocabulary
│   ├── conversations/           # Saved Markdown chat transcripts
│   ├── backups/                 # Auto-backups before memory/style overwrites
│   └── wingman.db               # sqlite-vec index (rebuildable)
├── .env.example
└── SPEC.md


5. Core Features & Functional Requirements

5.1 Standard Chat & Coding Assistant

⚬ Multi-turn streaming responses via FastAPI SSE.
⚬ Markdown rendering with syntax highlighting and one-click copy for code blocks.
⚬ Conversations automatically save as readable Markdown files in data/conversations/.

5.2 Persistent Memory & Writing Style Adaptation

⚬ Automatic Background Updates: After every N user messages (configurable, default 6) or on session close, trigger a background task that:
  1. Backs up the existing memory.md or style_profile.md to data/backups/.
  2. Extracts new facts/preferences into data/memory.md.
  3. Extracts grammar, punctuation, sentence rhythm, and vocabulary tendencies into data/style_profile.md.
⚬ Code-Stripping Guardrail: Before running style analysis, strip all fenced code blocks (```...```), inline code, URLs, and pasted stack traces/error logs so Wingman learns the user's voice, not syntax.
⚬ System Prompt Injection: Inject relevant excerpts from style_profile.md, memory.md, and top-K semantic search results from sqlite-vec into the local model's system prompt.

5.3 Local Semantic Search (sqlite-vec)

⚬ Automatically chunk, embed (via nomic-embed-text), and index .md/.txt files in data/ whenever they are created or modified.
⚬ If a file is deleted, remove its chunks from data/wingman.db.
⚬ Provide a backend endpoint/command to rebuild the entire vector index from data/.

5.4 Timed Watch Mode (Screen Viewing)

⚬ Strict Permission: Off by default. Uses macOS native screencapture -R x,y,w,h (or region selector) only when the user explicitly toggles Watch Mode ON.
⚬ Polling Interval: Every 15 seconds while active.
⚬ Screen-Hash Diffing: Compute a fast perceptual/SHA-256 hash of each captured frame. If unchanged from the previous frame, skip calling the local vision model.
⚬ 5-Minute Idle Check-in: If the screen hash has not changed for 5 consecutive minutes (300 seconds), send a single "Are you still there?" message in chat and pause active polling until the user replies or clicks Resume.
⚬ UI Indicator: Display a persistent red "Watching" badge and a one-click Stop button whenever Watch Mode is active.
⚬ Local-Only Images: Captured frames stay in memory or temporary local storage and are deleted/overwritten immediately after inference.

5.5 Gemini Escalation & Privacy Gate (Human-in-the-Loop)

⚬ Off by Default: Wingman never contacts Gemini automatically. Escalation only triggers when the local model explicitly flags a knowledge gap or the user clicks "Ask Gemini".
⚬ Local Redaction Filter (privacy_gate.py): Before showing the prompt to the user, scan and redact patterns matching:
  ⚬ API keys / tokens (e.g., AIza..., sk-..., bearer tokens)
  ⚬ Passwords / .env key-value secrets
  ⚬ Email addresses, phone numbers, and obvious personal identifiers
⚬ Image/Screenshot Policy: Images and screenshots are strictly blocked by default. If the bot requests to attach an image/screenshot, the UI must render a thumbnail preview inside the Approval Modal with an unchecked-by-default opt-in checkbox ("I explicitly approve sending this image to Gemini").
⚬ Approval Modal: Displays the exact, editable prompt text, any redactions made, and optional image approval. Nothing leaves the laptop until the user clicks Approve & Send.
⚬ Cost Safety: Enforce GEMINI_MAX_OUTPUT_TOKENS=1024 (configurable in .env). On HTTP 429 (free-tier rate limit), display a clear friendly message without retrying endlessly.

6. Configuration (.env.example)

OLLAMA_BASE_URL=http://localhost:11434
LOCAL_CHAT_MODEL=gemma4:12b-mlx
LOCAL_EMBED_MODEL=nomic-embed-text
WATCH_INTERVAL_SECONDS=15
WATCH_IDLE_TIMEOUT_SECONDS=300
MEMORY_UPDATE_EVERY_N_MESSAGES=6

GEMINI_API_KEY=
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_MAX_OUTPUT_TOKENS=1024


7. Non-Functional Requirements & Guardrails

⚬ Bind FastAPI to 127.0.0.1 only (never expose on 0.0.0.0).
⚬ Handle missing Ollama models or ungranted macOS Screen Recording permissions with clear, actionable UI error messages.
⚬ Keep zero external telemetry; all network calls outside localhost must pass through gemini_client.py after user approval.

8. Suggested Build & Verification Milestones for Antigravity

1. Milestone 1 (Core Chat): Scaffold backend/frontend, verify Ollama streaming chat + code highlighting.
2. Milestone 2 (Memory & sqlite-vec): Implement memory.md / style_profile.md auto-updates (with code stripping and backups) + semantic search indexing.
3. Milestone 3 (Timed Watch Mode): Implement 15s region capture, hash diffing, 5-minute idle check-in, and red "Watching" indicator.
4. Milestone 4 (Gemini Privacy Gate): Implement regex redaction, Approval Modal with editable prompt + unchecked image opt-in, and capped gemini-3.5-flash-lite call.
5. End-to-End Tests: Unit tests for privacy_gate.py (secrets & image blocking), style_analyzer.py (code stripping), and screen_watcher.py (hash diffing & 300s idle timeout).

