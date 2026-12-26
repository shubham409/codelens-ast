"""Embedding provider abstraction with deterministic offline local vectors + optional OpenAI/Gemini."""
from __future__ import annotations

import hashlib
import math
import re
from typing import Sequence

import httpx
import numpy as np

from app.config import settings
from app.ingest.ast_chunker import split_identifier_tokens

LOCAL_DIM = 384


def _hash_feature(token: str, dim: int = LOCAL_DIM) -> tuple[int, float]:
    h = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    val = int.from_bytes(h, "little")
    idx = val % dim
    sign = 1.0 if ((val >> 17) & 1) == 0 else -1.0
    return idx, sign


def local_embed(text: str, dim: int = LOCAL_DIM) -> np.ndarray:
    """Fast local dense vector using signed feature hashing over identifier tokens & char 3-grams."""
    vec = np.zeros(dim, dtype=np.float32)
    expanded = split_identifier_tokens(text)
    words = re.findall(r"[a-z0-9]+", expanded)
    if not words:
        return vec

    # Word unigrams (higher weight) + bigrams
    for i, w in enumerate(words):
        if len(w) <= 1:
            continue
        idx, sign = _hash_feature(f"w:{w}", dim)
        vec[idx] += sign * (1.5 if len(w) >= 4 else 0.9)
        if i + 1 < len(words):
            idx2, sign2 = _hash_feature(f"bg:{w}_{words[i+1]}", dim)
            vec[idx2] += sign2 * 0.7
        # Character 3-grams capture partial identifier matches (e.g., "auth" <-> "authenticate")
        if len(w) >= 5:
            for j in range(len(w) - 2):
                idx3, sign3 = _hash_feature(f"c3:{w[j:j+3]}", dim)
                vec[idx3] += sign3 * 0.25

    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec /= norm
    return vec


def _embed_openai(texts: Sequence[str]) -> list[np.ndarray]:
    headers = {"Authorization": f"Bearer {settings.openai_api_key}", "Content-Type": "application/json"}
    url = settings.openai_base_url.rstrip("/") + "/embeddings"
    vectors: list[np.ndarray] = []
    batch_size = 64
    with httpx.Client(timeout=45.0) as client:
        for i in range(0, len(texts), batch_size):
            batch = [t[:8000] for t in texts[i : i + batch_size]]
            resp = client.post(url, headers=headers, json={"model": settings.openai_embedding_model, "input": batch})
            resp.raise_for_status()
            data = resp.json()["data"]
            for item in data:
                v = np.asarray(item["embedding"], dtype=np.float32)
                n = float(np.linalg.norm(v))
                vectors.append(v / n if n > 0 else v)
    return vectors


def _embed_gemini(texts: Sequence[str]) -> list[np.ndarray]:
    model = settings.gemini_embedding_model
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent?key={settings.gemini_api_key}"
    vectors: list[np.ndarray] = []
    with httpx.Client(timeout=45.0) as client:
        for t in texts:
            resp = client.post(
                url,
                json={"model": f"models/{model}", "content": {"parts": [{"text": t[:8000]}]}},
            )
            resp.raise_for_status()
            values = resp.json()["embedding"]["values"]
            v = np.asarray(values, dtype=np.float32)
            n = float(np.linalg.norm(v))
            vectors.append(v / n if n > 0 else v)
    return vectors


def embed_texts(texts: Sequence[str], provider: str | None = None) -> list[np.ndarray]:
    """Embed texts using configured provider with safe fallback to local dense vectors."""
    mode = provider or settings.active_embedding_mode()
    if not texts:
        return []
    try:
        if mode == "openai" and settings.openai_api_key:
            return _embed_openai(texts)
        if mode == "gemini" and settings.gemini_api_key:
            return _embed_gemini(texts)
    except Exception:
        pass
    return [local_embed(t) for t in texts]


def pack_vector(vec: np.ndarray) -> tuple[bytes, int]:
    arr = np.asarray(vec, dtype=np.float32)
    return arr.tobytes(), int(arr.shape[0])


def unpack_vector(blob: bytes, dim: int) -> np.ndarray:
    arr = np.frombuffer(blob, dtype=np.float32)
    if arr.shape[0] != dim:
        return np.zeros(dim, dtype=np.float32)
    return arr


def cosine_sim(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape or a.size == 0:
        return 0.0
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom == 0.0:
        return 0.0
    val = float(np.dot(a, b) / denom)
    return 0.0 if math.isnan(val) else val
