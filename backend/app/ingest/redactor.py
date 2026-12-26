"""Regex-based secret redaction before sending code snippets to external LLMs."""
from __future__ import annotations

import re

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("OPENAI_KEY", re.compile(r"sk-[A-Za-z0-9_-]{20,}")),
    ("GEMINI_KEY", re.compile(r"AIza[0-9A-Za-z_-]{30,}")),
    ("GITHUB_TOKEN", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),
    ("AWS_ACCESS_KEY", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("PRIVATE_KEY_BLOCK", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----")),
    (
        "HARDCODED_SECRET",
        re.compile(
            r"""(?i)\b(api[_-]?key|secret[_-]?key|password|access[_-]?token|private[_-]?key)\b\s*[:=]\s*["']([^"'\n]{8,})["']"""
        ),
    ),
]


def redact_secrets(text: str) -> tuple[str, list[dict]]:
    """Replace likely secrets with placeholders and return findings metadata."""
    redacted = text
    findings: list[dict] = []

    for label, pattern in SECRET_PATTERNS:
        if label == "HARDCODED_SECRET":
            def _repl(match: re.Match[str]) -> str:
                key_name = match.group(1)
                value = match.group(2)
                if "change-in-production" in value.lower() or "example" in value.lower() or value.startswith("<"):
                    findings.append({"type": "PLACEHOLDER_SECRET", "key": key_name})
                    return match.group(0)
                findings.append({"type": label, "key": key_name})
                return f'{key_name} = "<REDACTED:{label}>"'

            redacted = pattern.sub(_repl, redacted)
        else:
            matches = pattern.findall(redacted)
            if matches:
                findings.append({"type": label, "count": len(matches)})
                redacted = pattern.sub(f"<REDACTED:{label}>", redacted)

    return redacted, findings


def scan_secrets(text: str) -> list[dict]:
    """Detect potential secrets without mutating text."""
    _, findings = redact_secrets(text)
    return findings
