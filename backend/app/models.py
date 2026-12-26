"""Pydantic request and response schemas."""
from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class IndexRepoRequest(BaseModel):
    root_path: str = Field(..., description="Absolute path to a local git repo or folder")
    name: str | None = Field(None, description="Optional display name")
    force_full: bool = Field(False, description="Force full re-index instead of SHA-256 incremental sync")


class AskRequest(BaseModel):
    repo_id: int
    question: str = Field(..., min_length=2)
    top_k: int = Field(6, ge=1, le=15)
    include_graph: bool = True


class SearchRequest(BaseModel):
    repo_id: int
    query: str = Field(..., min_length=1)
    mode: Literal["hybrid", "bm25", "vector", "naive"] = "hybrid"
    top_k: int = Field(8, ge=1, le=30)


class DiffReviewRequest(BaseModel):
    repo_id: int
    mode: Literal["unstaged", "staged", "last_commit", "custom"] = "unstaged"
    custom_diff: str | None = None
    ref: str | None = None


class BenchmarkRequest(BaseModel):
    repo_id: int
    top_k: int = Field(5, ge=1, le=10)
    cases: list[dict[str, Any]] | None = None


class SettingsUpdateRequest(BaseModel):
    llm_provider: Literal["local", "openai", "gemini"] | None = None
    openai_api_key: str | None = None
    openai_base_url: str | None = None
    openai_model: str | None = None
    gemini_api_key: str | None = None
    gemini_model: str | None = None
    embedding_provider: Literal["local", "openai", "gemini"] | None = None
    openai_embedding_model: str | None = None
    gemini_embedding_model: str | None = None
