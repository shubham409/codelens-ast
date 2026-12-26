"""Full and SHA-256 incremental repository indexing pipeline."""
from __future__ import annotations

import subprocess
from datetime import datetime, timezone
from pathlib import Path

from app.config import settings
from app.db import get_conn
from app.ingest.ast_chunker import parse_source_file
from app.ingest.graph_builder import rebuild_repo_edges
from app.ingest.scanner import build_naive_chunks, scan_repo_files
from app.retrieval.embeddings import embed_texts, pack_vector


def _get_git_head(root_path: Path) -> str | None:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(root_path),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    return None


def index_repository(root_path_str: str, name: str | None = None, force_full: bool = False) -> dict:
    """Index a repository incrementally using SHA-256 file hashes."""
    root = Path(root_path_str).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Directory not found: {root}")

    repo_name = name or root.name
    now = datetime.now(timezone.utc).isoformat()
    commit = _get_git_head(root)
    scanned = scan_repo_files(root)
    scanned_map = {sf.rel_path: sf for sf in scanned}

    added = 0
    modified = 0
    unchanged = 0
    deleted = 0

    with get_conn() as conn:
        row = conn.execute("SELECT id FROM repos WHERE root_path = ?", (str(root),)).fetchone()
        if row:
            repo_id = int(row["id"])
            if name:
                conn.execute("UPDATE repos SET name = ? WHERE id = ?", (repo_name, repo_id))
        else:
            cur = conn.execute(
                "INSERT INTO repos (name, root_path, created_at, last_indexed_at, last_commit) VALUES (?, ?, ?, ?, ?)",
                (repo_name, str(root), now, now, commit),
            )
            repo_id = int(cur.lastrowid)

        existing_rows = conn.execute(
            "SELECT path, sha256 FROM files WHERE repo_id = ?", (repo_id,)
        ).fetchall()
        existing_hashes = {r["path"]: r["sha256"] for r in existing_rows}

        if force_full:
            conn.execute("DELETE FROM files WHERE repo_id = ?", (repo_id,))
            conn.execute("DELETE FROM symbols WHERE repo_id = ?", (repo_id,))
            conn.execute("DELETE FROM imports WHERE repo_id = ?", (repo_id,))
            conn.execute("DELETE FROM calls WHERE repo_id = ?", (repo_id,))
            conn.execute("DELETE FROM naive_chunks WHERE repo_id = ?", (repo_id,))
            existing_hashes = {}

        # Remove deleted files
        for old_path in set(existing_hashes) - set(scanned_map):
            conn.execute("DELETE FROM files WHERE repo_id = ? AND path = ?", (repo_id, old_path))
            conn.execute("DELETE FROM symbols WHERE repo_id = ? AND file_path = ?", (repo_id, old_path))
            conn.execute("DELETE FROM imports WHERE repo_id = ? AND source_file = ?", (repo_id, old_path))
            conn.execute("DELETE FROM naive_chunks WHERE repo_id = ? AND file_path = ?", (repo_id, old_path))
            deleted += 1

        new_symbol_ids_texts: list[tuple[int, str]] = []

        for rel_path, sf in scanned_map.items():
            old_hash = existing_hashes.get(rel_path)
            if old_hash == sf.sha256:
                unchanged += 1
                continue

            if old_hash is None:
                added += 1
            else:
                modified += 1
                conn.execute("DELETE FROM symbols WHERE repo_id = ? AND file_path = ?", (repo_id, rel_path))
                conn.execute("DELETE FROM imports WHERE repo_id = ? AND source_file = ?", (repo_id, rel_path))
                conn.execute("DELETE FROM naive_chunks WHERE repo_id = ? AND file_path = ?", (repo_id, rel_path))

            parsed = parse_source_file(rel_path, sf.content, sf.language)

            conn.execute(
                """
                INSERT INTO files (repo_id, path, language, sha256, line_count, module_summary, indexed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(repo_id, path) DO UPDATE SET
                    language=excluded.language,
                    sha256=excluded.sha256,
                    line_count=excluded.line_count,
                    module_summary=excluded.module_summary,
                    indexed_at=excluded.indexed_at
                """,
                (repo_id, rel_path, sf.language, sf.sha256, sf.line_count, parsed.module_summary, now),
            )

            for sym in parsed.symbols:
                cur = conn.execute(
                    """
                    INSERT INTO symbols (
                        repo_id, file_path, name, qualified_name, symbol_type,
                        parent_class, signature, docstring, start_line, end_line,
                        code, enriched_text, chunk_part, total_parts, language
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        repo_id,
                        sym.file_path,
                        sym.name,
                        sym.qualified_name,
                        sym.symbol_type,
                        sym.parent_class,
                        sym.signature,
                        sym.docstring,
                        sym.start_line,
                        sym.end_line,
                        sym.code,
                        sym.enriched_text,
                        sym.chunk_part,
                        sym.total_parts,
                        sym.language,
                    ),
                )
                sym_id = int(cur.lastrowid)
                new_symbol_ids_texts.append((sym_id, sym.enriched_text))

            for imp in parsed.imports:
                conn.execute(
                    """
                    INSERT INTO imports (
                        repo_id, source_file, raw_import, imported_module,
                        imported_name, alias, target_file, line_number
                    ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?)
                    """,
                    (
                        repo_id,
                        imp.source_file,
                        imp.raw_import,
                        imp.imported_module,
                        imp.imported_name,
                        imp.alias,
                        imp.line_number,
                    ),
                )

            # Store naive fixed-size baseline chunks for side-by-side comparison & benchmark
            for nc in build_naive_chunks(sf.content):
                conn.execute(
                    """
                    INSERT INTO naive_chunks (repo_id, file_path, chunk_index, start_line, end_line, text)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (repo_id, rel_path, nc["chunk_index"], nc["start_line"], nc["end_line"], nc["text"]),
                )

        # Compute embeddings for newly indexed/modified symbols
        embed_mode = settings.active_embedding_mode()
        if new_symbol_ids_texts:
            texts = [t for _, t in new_symbol_ids_texts]
            vectors = embed_texts(texts, provider=embed_mode)
            for (sym_id, _), vec in zip(new_symbol_ids_texts, vectors):
                blob, dim = pack_vector(vec)
                conn.execute(
                    """
                    INSERT INTO symbol_vectors (symbol_id, repo_id, provider, dim, vector_blob)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(symbol_id) DO UPDATE SET
                        provider=excluded.provider,
                        dim=excluded.dim,
                        vector_blob=excluded.vector_blob
                    """,
                    (sym_id, repo_id, embed_mode, dim, blob),
                )

        # Re-extract call sites across all current files so cross-file edges stay accurate
        # (fast tree-sitter pass on local disk)
        pending_calls: list[dict] = []
        if added or modified or deleted or force_full:
            for rel_path, sf in scanned_map.items():
                parsed = parse_source_file(rel_path, sf.content, sf.language)
                for sym in parsed.symbols:
                    if sym.chunk_part != 0:
                        continue
                    for c in sym.calls:
                        pending_calls.append(
                            {
                                "caller_file": rel_path,
                                "caller_qname": c.caller_qualified_name,
                                "callee_expr": c.callee_expr,
                                "callee_name": c.callee_name,
                                "line_number": c.line_number,
                            }
                        )
            edge_stats = rebuild_repo_edges(conn, repo_id, pending_calls)
        else:
            edge_stats = {
                "imports_total": conn.execute("SELECT COUNT(*) FROM imports WHERE repo_id=?", (repo_id,)).fetchone()[0],
                "imports_resolved": conn.execute("SELECT COUNT(*) FROM imports WHERE repo_id=? AND target_file IS NOT NULL", (repo_id,)).fetchone()[0],
                "calls_exact": conn.execute("SELECT COUNT(*) FROM calls WHERE repo_id=? AND confidence='exact'", (repo_id,)).fetchone()[0],
                "calls_inferred": conn.execute("SELECT COUNT(*) FROM calls WHERE repo_id=? AND confidence='inferred'", (repo_id,)).fetchone()[0],
                "calls_unresolved": conn.execute("SELECT COUNT(*) FROM calls WHERE repo_id=? AND confidence='dynamic_unresolved'", (repo_id,)).fetchone()[0],
            }

        conn.execute(
            "UPDATE repos SET last_indexed_at = ?, last_commit = ? WHERE id = ?",
            (now, commit, repo_id),
        )

        sym_count = conn.execute("SELECT COUNT(*) FROM symbols WHERE repo_id = ?", (repo_id,)).fetchone()[0]
        naive_count = conn.execute("SELECT COUNT(*) FROM naive_chunks WHERE repo_id = ?", (repo_id,)).fetchone()[0]

    return {
        "repo_id": repo_id,
        "name": repo_name,
        "root_path": str(root),
        "commit": commit,
        "embedding_provider": embed_mode,
        "sync": {
            "added": added,
            "modified": modified,
            "unchanged": unchanged,
            "deleted": deleted,
        },
        "stats": {
            "files": len(scanned_map),
            "ast_symbols": sym_count,
            "naive_chunks": naive_count,
            **edge_stats,
        },
    }
