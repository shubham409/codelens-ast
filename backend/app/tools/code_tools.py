"""Sandboxed read-only live repository tools used by the Q&A agent and API."""
from __future__ import annotations

import fnmatch
import subprocess
from pathlib import Path
from typing import Any

from app.db import get_conn
from app.retrieval.hybrid_search import search_symbols


def _get_repo_root(repo_id: int) -> Path:
    with get_conn() as conn:
        row = conn.execute("SELECT root_path FROM repos WHERE id = ?", (repo_id,)).fetchone()
    if not row:
        raise ValueError(f"Repository id={repo_id} not found")
    return Path(row["root_path"]).resolve()


def _safe_resolve(root: Path, rel_path: str) -> Path:
    """Prevent path traversal outside the indexed repository root."""
    candidate = (root / rel_path.replace("\\", "/")).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise PermissionError(f"Path outside repository root is blocked: {rel_path}") from exc
    return candidate


def read_file_lines(
    repo_id: int,
    file_path: str,
    start_line: int = 1,
    end_line: int = 120,
    max_lines: int = 200,
) -> dict[str, Any]:
    """Read an exact line range directly from the live repository on disk."""
    root = _get_repo_root(repo_id)
    target = _safe_resolve(root, file_path)
    if not target.exists() or not target.is_file():
        return {"error": f"File not found: {file_path}", "file_path": file_path}

    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    total = len(lines)
    s = max(1, int(start_line))
    e = min(total, max(s, int(end_line)))
    if e - s + 1 > max_lines:
        e = s + max_lines - 1

    numbered = [f"{ln:>4}: {lines[ln - 1]}" for ln in range(s, e + 1)]
    return {
        "file_path": file_path.replace("\\", "/"),
        "start_line": s,
        "end_line": e,
        "total_lines": total,
        "lines": lines[s - 1 : e],
        "formatted": "\n".join(numbered),
        "citation": f"{file_path.replace(chr(92), '/')}:{s}-{e}",
    }


def list_repo_files(repo_id: int, pattern: str = "*") -> dict[str, Any]:
    """List indexed files matching a glob pattern."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT path, language, line_count, module_summary FROM files WHERE repo_id = ? ORDER BY path",
            (repo_id,),
        ).fetchall()
    matched = [dict(r) for r in rows if fnmatch.fnmatch(r["path"], pattern) or pattern in r["path"]]
    return {"pattern": pattern, "count": len(matched), "files": matched}


def find_definition(repo_id: int, symbol_name: str) -> dict[str, Any]:
    """Look up exact symbol definitions in the AST symbol table."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, file_path, name, qualified_name, symbol_type, parent_class,
                   signature, docstring, start_line, end_line, language
            FROM symbols
            WHERE repo_id = ? AND chunk_part = 0
              AND (LOWER(name) = LOWER(?) OR LOWER(qualified_name) = LOWER(?) OR LOWER(qualified_name) LIKE LOWER(?))
            ORDER BY (LOWER(name) = LOWER(?)) DESC, file_path, start_line
            LIMIT 12
            """,
            (repo_id, symbol_name, symbol_name, f"%{symbol_name}%", symbol_name),
        ).fetchall()
    return {"symbol": symbol_name, "definitions": [dict(r) for r in rows]}


def find_callers(repo_id: int, symbol_name: str, max_depth: int = 2) -> dict[str, Any]:
    """Find direct (1-hop) and transitive (2-hop) callers of a symbol via the code graph."""
    with get_conn() as conn:
        targets = conn.execute(
            """
            SELECT id, file_path, name, qualified_name, start_line, end_line
            FROM symbols
            WHERE repo_id = ? AND chunk_part = 0
              AND (LOWER(name) = LOWER(?) OR LOWER(qualified_name) = LOWER(?))
            """,
            (repo_id, symbol_name, symbol_name),
        ).fetchall()
        target_ids = [t["id"] for t in targets]

        direct = []
        if target_ids:
            ph = ",".join("?" * len(target_ids))
            direct_rows = conn.execute(
                f"""
                SELECT c.caller_symbol_id, c.caller_file, c.caller_name, c.callee_expr,
                       c.callee_name, c.confidence, c.line_number,
                       s.start_line, s.end_line, s.signature
                FROM calls c
                JOIN symbols s ON s.id = c.caller_symbol_id
                WHERE c.repo_id = ? AND c.target_symbol_id IN ({ph})
                ORDER BY c.caller_file, c.line_number
                """,
                (repo_id, *target_ids),
            ).fetchall()
            direct = [dict(r, hop=1) for r in direct_rows]
        else:
            # Fallback to name match for unresolved/dynamic calls
            name_rows = conn.execute(
                """
                SELECT c.caller_symbol_id, c.caller_file, c.caller_name, c.callee_expr,
                       c.callee_name, c.confidence, c.line_number,
                       s.start_line, s.end_line, s.signature
                FROM calls c
                JOIN symbols s ON s.id = c.caller_symbol_id
                WHERE c.repo_id = ? AND LOWER(c.callee_name) = LOWER(?)
                ORDER BY c.caller_file, c.line_number
                """,
                (repo_id, symbol_name),
            ).fetchall()
            direct = [dict(r, hop=1) for r in name_rows]

        transitive: list[dict] = []
        if max_depth >= 2 and direct:
            seen = set(target_ids) | {d["caller_symbol_id"] for d in direct}
            hop1_ids = list({d["caller_symbol_id"] for d in direct})
            ph = ",".join("?" * len(hop1_ids))
            hop2_rows = conn.execute(
                f"""
                SELECT c.caller_symbol_id, c.caller_file, c.caller_name, c.callee_expr,
                       c.callee_name, c.confidence, c.line_number,
                       s.start_line, s.end_line, s.signature
                FROM calls c
                JOIN symbols s ON s.id = c.caller_symbol_id
                WHERE c.repo_id = ? AND c.target_symbol_id IN ({ph})
                ORDER BY c.caller_file, c.line_number
                """,
                (repo_id, *hop1_ids),
            ).fetchall()
            for r in hop2_rows:
                if r["caller_symbol_id"] not in seen:
                    seen.add(r["caller_symbol_id"])
                    transitive.append(dict(r, hop=2))

    return {
        "symbol": symbol_name,
        "targets": [dict(t) for t in targets],
        "direct_callers": direct,
        "transitive_callers": transitive,
        "total_callers": len(direct) + len(transitive),
    }


def find_callees(repo_id: int, symbol_name: str) -> dict[str, Any]:
    """Find outgoing calls made by a symbol."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT c.caller_file, c.caller_name, c.callee_expr, c.callee_name,
                   c.target_file, c.confidence, c.line_number,
                   ts.start_line AS target_start_line, ts.end_line AS target_end_line,
                   ts.qualified_name AS target_qualified_name
            FROM calls c
            JOIN symbols cs ON cs.id = c.caller_symbol_id
            LEFT JOIN symbols ts ON ts.id = c.target_symbol_id
            WHERE c.repo_id = ? AND (LOWER(cs.name) = LOWER(?) OR LOWER(cs.qualified_name) = LOWER(?))
            ORDER BY c.line_number
            """,
            (repo_id, symbol_name, symbol_name),
        ).fetchall()
    return {"symbol": symbol_name, "callees": [dict(r) for r in rows]}


def search_code(repo_id: int, query: str, mode: str = "hybrid", top_k: int = 6) -> dict[str, Any]:
    return search_symbols(repo_id, query, mode=mode, top_k=top_k, include_graph=False)


def get_git_diff(repo_id: int, mode: str = "unstaged", ref: str | None = None) -> dict[str, Any]:
    """Run git diff safely inside the indexed repository root."""
    root = _get_repo_root(repo_id)
    if mode == "staged":
        cmd = ["git", "diff", "--cached", "-U3"]
    elif mode == "last_commit":
        cmd = ["git", "show", "--format=", "-U3", ref or "HEAD"]
    else:
        cmd = ["git", "diff", "-U3"]
    try:
        res = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, timeout=15)
        if res.returncode != 0:
            return {"diff": "", "error": res.stderr.strip() or "git diff failed", "mode": mode}
        return {"diff": res.stdout, "error": None, "mode": mode}
    except Exception as exc:
        return {"diff": "", "error": str(exc), "mode": mode}


def get_graph_subgraph(repo_id: int, focus: str | None = None, limit: int = 80) -> dict[str, Any]:
    """Return nodes and edges (calls + imports) for interactive visualization in Vue."""
    with get_conn() as conn:
        files = conn.execute(
            "SELECT path, language, line_count, module_summary FROM files WHERE repo_id = ? ORDER BY path",
            (repo_id,),
        ).fetchall()
        symbols = conn.execute(
            """
            SELECT id, file_path, name, qualified_name, symbol_type, parent_class,
                   signature, docstring, start_line, end_line, language
            FROM symbols
            WHERE repo_id = ? AND chunk_part = 0
            ORDER BY file_path, start_line
            LIMIT ?
            """,
            (repo_id, limit),
        ).fetchall()
        sym_ids = {s["id"] for s in symbols}

        call_edges = conn.execute(
            """
            SELECT caller_symbol_id, target_symbol_id, caller_file, target_file,
                   caller_name, callee_name, confidence, line_number
            FROM calls
            WHERE repo_id = ? AND target_symbol_id IS NOT NULL
            """,
            (repo_id,),
        ).fetchall()

        import_edges = conn.execute(
            """
            SELECT source_file, target_file, imported_module, imported_name, line_number
            FROM imports
            WHERE repo_id = ? AND target_file IS NOT NULL
            """,
            (repo_id,),
        ).fetchall()

    # Keep only edges inside the returned node subset
    filtered_calls = [
        dict(e) for e in call_edges
        if e["caller_symbol_id"] in sym_ids and e["target_symbol_id"] in sym_ids
    ]
    if focus:
        fl = focus.lower()
        keep_ids = {
            s["id"] for s in symbols
            if fl in s["name"].lower() or fl in s["qualified_name"].lower() or fl in s["file_path"].lower()
        }
        for e in filtered_calls:
            if e["caller_symbol_id"] in keep_ids or e["target_symbol_id"] in keep_ids:
                keep_ids.add(e["caller_symbol_id"])
                keep_ids.add(e["target_symbol_id"])
        symbols = [s for s in symbols if s["id"] in keep_ids]
        filtered_calls = [
            e for e in filtered_calls
            if e["caller_symbol_id"] in keep_ids and e["target_symbol_id"] in keep_ids
        ]

    # Deduplicate file import edges
    imp_seen = set()
    unique_imports = []
    for e in import_edges:
        key = (e["source_file"], e["target_file"])
        if key not in imp_seen and e["source_file"] != e["target_file"]:
            imp_seen.add(key)
            unique_imports.append(dict(e))

    return {
        "files": [dict(f) for f in files],
        "symbols": [dict(s) for s in symbols],
        "call_edges": filtered_calls,
        "import_edges": unique_imports,
    }
