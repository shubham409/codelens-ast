"""Lightweight httpx LLM client supporting OpenAI-compatible (OpenAI/Ollama/Groq/OpenRouter) and Gemini APIs."""
from __future__ import annotations

import httpx
from app.config import settings


def generate_completion(system_prompt: str, user_prompt: str, temperature: float = 0.2) -> tuple[str | None, str]:
    """Return (text, active_mode). Returns (None, 'local') if no external LLM is configured or on error."""
    mode = settings.active_llm_mode()
    if mode == "local":
        return None, "local"

    try:
        if mode == "openai":
            url = settings.openai_base_url.rstrip("/") + "/chat/completions"
            headers = {"Content-Type": "application/json"}
            if settings.openai_api_key:
                headers["Authorization"] = f"Bearer {settings.openai_api_key}"
            payload = {
                "model": settings.openai_model,
                "temperature": temperature,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            with httpx.Client(timeout=60.0) as client:
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                content = resp.json()["choices"][0]["message"]["content"]
                return content.strip(), f"openai:{settings.openai_model}"

        if mode == "gemini":
            model = settings.gemini_model
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={settings.gemini_api_key}"
            payload = {
                "system_instruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {"temperature": temperature},
            }
            with httpx.Client(timeout=60.0) as client:
                resp = client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
                parts = data["candidates"][0]["content"]["parts"]
                text = "\n".join(p.get("text", "") for p in parts).strip()
                return text, f"gemini:{model}"
    except Exception as exc:
        return None, f"local (fallback after {mode} error: {exc})"

    return None, "local"
