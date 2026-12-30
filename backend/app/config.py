from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ollama_base_url: str = "http://localhost:11434"
    local_chat_model: str = "gemma4:12b-mlx"
    local_embed_model: str = "nomic-embed-text"
    ollama_temperature: float = 0.15
    ollama_top_p: float = 0.9
    ollama_num_ctx: int = 8192

    watch_interval_seconds: int = 15
    watch_idle_timeout_seconds: int = 300
    memory_update_every_n_messages: int = 6

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_max_output_tokens: int = 1024

    data_dir: Path = PROJECT_ROOT / "data"

    @property
    def conversations_dir(self) -> Path:
        return self.data_dir / "conversations"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def attachments_dir(self) -> Path:
        return self.data_dir / "attachments"

    @property
    def memory_file(self) -> Path:
        return self.data_dir / "memory.md"

    @property
    def style_profile_file(self) -> Path:
        return self.data_dir / "style_profile.md"

    @property
    def vector_db_path(self) -> Path:
        return self.data_dir / "wingman.db"

    def ensure_data_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.conversations_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        self.attachments_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()
