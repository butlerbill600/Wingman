# Wingman

Privacy-first, local-first AI assistant and coding companion built for Apple Silicon.
See [SPEC.md](SPEC.md) for the full architecture and roadmap.

## Prerequisites

- **Python 3.12+** (or [`uv`](https://docs.astral.sh/uv/) to manage Python 3.12 automatically)
- **Node.js 20+** and `npm`
- **[Ollama](https://ollama.com/)** running locally with your configured model pulled (default: `gemma4:12b-mlx`)

## 1. Configure Environment

```bash
cp .env.example .env
```

Edit `.env` if you want to change `LOCAL_CHAT_MODEL` (for example, to any local model currently shown by `ollama list`).

## 2. Start the Backend (FastAPI on `127.0.0.1:8000`)

Using `uv` (recommended):

```bash
cd backend
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Or with standard `python3.12`:

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

## 3. Start the Frontend (Vite on `127.0.0.1:5173`)

In a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open `http://127.0.0.1:5173` in your browser. All API calls proxy locally to `http://127.0.0.1:8000`, and conversations auto-save as readable Markdown under `data/conversations/`.

## 4. Desktop App (Electron)

Install root Electron dependencies once:

```bash
npm install
```

- **Development (hot reload with Vite + managed FastAPI backend):**
  ```bash
  npm run electron:dev
  ```
- **Run built desktop app locally:**
  ```bash
  npm run electron:start
  ```
- **Package macOS `.app` and `.dmg` (output in `release/`):**
  ```bash
  npm run dist:mac
  ```
