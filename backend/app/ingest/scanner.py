"""Repository scanner with SHA-256 content hashing and naive fixed-size chunker for benchmarking."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_EXTENSIONS: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
}

IGNORED_DIRS: set[str] = {
    ".git",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".pytest_cache",
    ".mypy_cache",
    "coverage",
    "target",
    ".idea",
    ".vscode",
    "data",
}

MAX_FILE_BYTES = 1_000_000  # 1 MB


@dataclass
class ScannedFile:
    rel_path: str
    abs_path: Path
    language: str
    sha256: str
    content: str
    line_count: int


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def scan_repo_files(root_path: Path) -> list[ScannedFile]:
    """Walk a repository directory, skipping ignored dirs and unsupported/binary files."""
    files: list[ScannedFile] = []
    root = root_path.resolve()

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS and not d.startswith(".git"))
        for fname in sorted(filenames):
            ext = Path(fname).suffix.lower()
            lang = SUPPORTED_EXTENSIONS.get(ext)
            if not lang:
                continue
            abs_path = Path(dirpath) / fname
            try:
                if abs_path.stat().st_size > MAX_FILE_BYTES:
                    continue
                raw = abs_path.read_bytes()
                if b"\x00" in raw[:4096]:
                    continue
                content = raw.decode("utf-8", errors="replace")
            except OSError:
                continue

            rel_path = abs_path.relative_to(root).as_posix()
            line_count = max(1, len(content.splitlines()))
            files.append(
                ScannedFile(
                    rel_path=rel_path,
                    abs_path=abs_path,
                    language=lang,
                    sha256=sha256_text(content),
                    content=content,
                    line_count=line_count,
                )
            )
    return files


def build_naive_chunks(content: str, chunk_chars: int = 500, overlap_chars: int = 80) -> list[dict]:
    """Fixed-size character chunker used strictly as a benchmark baseline against AST chunking."""
    if not content:
        return []
    chunks: list[dict] = []
    n = len(content)
    step = max(1, chunk_chars - overlap_chars)
    idx = 0
    chunk_num = 0
    while idx < n:
        end = min(n, idx + chunk_chars)
        snippet = content[idx:end]
        start_line = content.count("\n", 0, idx) + 1
        end_line = content.count("\n", 0, end) + 1
        chunks.append(
            {
                "chunk_index": chunk_num,
                "start_line": start_line,
                "end_line": max(start_line, end_line),
                "text": snippet,
            }
        )
        chunk_num += 1
        if end >= n:
            break
        idx += step
    return chunks
