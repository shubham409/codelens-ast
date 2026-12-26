"""Runtime configuration for CodeLens AST."""
from __future__ import annotations

import os
from pathlib import Path
from pydantic import BaseModel
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BASE_DIR.parent
DEFAULT_SAMPLE_REPO = PROJECT_ROOT / "sample_repo"

load_dotenv(BASE_DIR / ".env")


class Settings(BaseModel):
    """Mutable runtime settings (can be updated via API without restart)."""

    llm_provider: str = os.getenv("LLM_PROVIDER", "local")  # local | openai | gemini
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    openai_base_url: str = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")

    embedding_provider: str = os.getenv("EMBEDDING_PROVIDER", "local")  # local | openai | gemini
    openai_embedding_model: str = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
    gemini_embedding_model: str = os.getenv("GEMINI_EMBEDDING_MODEL", "text-embedding-004")

    db_path: str = os.getenv("DB_PATH", str(BASE_DIR / "data" / "codelens.db"))
    public_demo_mode: bool = os.getenv("PUBLIC_DEMO_MODE", "false").lower() in ("1", "true", "yes")
    cors_origins: str = os.getenv("CORS_ORIGINS", "*")

    def active_llm_mode(self) -> str:
        """Return effective LLM provider based on configured keys."""
        if self.llm_provider == "openai" and (
            self.openai_api_key or "localhost" in self.openai_base_url or "127.0.0.1" in self.openai_base_url
        ):
            return "openai"
        if self.llm_provider == "gemini" and self.gemini_api_key:
            return "gemini"
        return "local"

    def active_embedding_mode(self) -> str:
        """Return effective embedding provider based on configured keys."""
        if self.embedding_provider == "openai" and self.openai_api_key:
            return "openai"
        if self.embedding_provider == "gemini" and self.gemini_api_key:
            return "gemini"
        return "local"

    def public_dict(self) -> dict:
        """Return settings safe to expose to the frontend (masks API keys)."""
        return {
            "llm_provider": self.llm_provider,
            "active_llm_mode": self.active_llm_mode(),
            "openai_base_url": self.openai_base_url,
            "openai_model": self.openai_model,
            "openai_key_set": bool(self.openai_api_key),
            "gemini_model": self.gemini_model,
            "gemini_key_set": bool(self.gemini_api_key),
            "embedding_provider": self.embedding_provider,
            "active_embedding_mode": self.active_embedding_mode(),
            "openai_embedding_model": self.openai_embedding_model,
            "gemini_embedding_model": self.gemini_embedding_model,
            "public_demo_mode": self.public_demo_mode,
        }


settings = Settings()
