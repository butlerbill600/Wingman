import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

from app.config import Settings
from app.memory_manager import MemoryManager
from app.style_analyzer import analyze_and_update_style, strip_non_prose


def test_strip_non_prose_removes_code_urls_and_logs() -> None:
    raw = """I prefer short, direct explanations without filler.
Check https://fastapi.tiangolo.com/tutorial/ and run `uvicorn app.main:app` locally.
```python
def broken():
    raise RuntimeError("boom")
```
~~~bash
echo "tilde fence"
~~~
Traceback (most recent call last):
  File "server.py", line 42, in <module>
    broken()
RuntimeError: boom

2026-12-26T16:00:00Z INFO Listening on 127.0.0.1:8000
[ERROR] Connection refused
$ pytest -q
Also, please skip emojis."""

    cleaned = strip_non_prose(raw)

    assert "I prefer short, direct explanations without filler." in cleaned
    assert "Also, please skip emojis." in cleaned
    assert "def broken" not in cleaned
    assert "tilde fence" not in cleaned
    assert "uvicorn" not in cleaned
    assert "https://fastapi.tiangolo.com" not in cleaned
    assert "Traceback" not in cleaned
    assert "RuntimeError" not in cleaned
    assert "Listening on" not in cleaned
    assert "[ERROR]" not in cleaned
    assert "pytest -q" not in cleaned


def test_strip_non_prose_handles_unclosed_fence() -> None:
    raw = "Keep answers brief.\n```ts\nconst x = 1;\nconsole.log(x);"
    cleaned = strip_non_prose(raw)

    assert cleaned == "Keep answers brief."


def test_analyze_and_update_style_uses_stripped_prose_and_creates_backup(
    tmp_path: Path,
) -> None:
    cfg = Settings(data_dir=tmp_path)
    mm = MemoryManager(cfg)
    mm.ensure_initialized()

    mock_ollama = AsyncMock()
    mock_ollama.chat_complete.return_value = (
        "# Writing Style Profile\n\n- Prefers concise, direct sentences.\n"
    )

    messages = [
        {
            "role": "user",
            "content": (
                "Keep your answers concise and technical.\n"
                "```python\nsecret_code_sample = 123\n```\n"
                "Avoid fluff when explaining Python bugs."
            ),
        },
        {"role": "assistant", "content": "Understood."},
    ]

    result = asyncio.run(analyze_and_update_style(messages, mm, mock_ollama))

    assert result is not None
    assert "Prefers concise, direct sentences." in cfg.style_profile_file.read_text(
        encoding="utf-8"
    )
    backups = list(cfg.backups_dir.glob("style_profile-*.md"))
    assert len(backups) == 1

    sent_prompt = mock_ollama.chat_complete.call_args.args[0][0]["content"]
    assert "secret_code_sample" not in sent_prompt
    assert "Keep your answers concise and technical." in sent_prompt


def test_analyze_and_update_style_skips_code_only_messages(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path)
    mm = MemoryManager(cfg)
    mm.ensure_initialized()

    mock_ollama = AsyncMock()
    messages = [
        {
            "role": "user",
            "content": "```python\nprint('only code here')\n```\nhttps://example.com",
        }
    ]

    result = asyncio.run(analyze_and_update_style(messages, mm, mock_ollama))

    assert result is None
    mock_ollama.chat_complete.assert_not_called()
