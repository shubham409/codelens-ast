"""Cross-file import and call graph resolver stored in SQLite."""
from __future__ import annotations

import sqlite3
from pathlib import Path


def _resolve_import_target(
    source_file: str,
    imported_module: str,
    all_files: set[str],
) -> str | None:
    """Resolve Python dotted or JS/TS relative module path to a repo-relative file path."""
    if not imported_module:
        return None

    # Python relative import e.g. ".tokens" or "..billing.tax"
    if imported_module.startswith("."):
        dots = len(imported_module) - len(imported_module.lstrip("."))
        remainder = imported_module.lstrip(".")
        src_parts = Path(source_file).parts[:-1]
        up = max(0, dots - 1)
        base_parts = src_parts[: max(0, len(src_parts) - up)]
        if remainder.startswith("/"):
            # JS/TS relative import like ./utils or ../api/client
            rel = (Path(*base_parts) / remainder.lstrip("/")).as_posix()
            for ext in ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", "/index.ts", "/index.js"):
                cand = (rel + ext).replace("\\", "/")
                if cand in all_files:
                    return cand
        else:
            rel_mod = remainder.replace(".", "/")
            base = Path(*base_parts) / rel_mod if rel_mod else Path(*base_parts)
            for suffix in (".py", "/__init__.py", ".ts", ".tsx", ".js", ".jsx"):
                cand = (base.as_posix() + suffix).lstrip("/")
                if cand in all_files:
                    return cand

    # Python absolute import e.g. "billing.tax" -> "billing/tax.py"
    mod_path = imported_module.replace(".", "/")
    candidates = [
        f"{mod_path}.py",
        f"{mod_path}/__init__.py",
        f"{mod_path}.ts",
        f"{mod_path}.tsx",
        f"{mod_path}.js",
        f"{mod_path}.jsx",
        f"{mod_path}/index.ts",
        f"{mod_path}/index.js",
    ]
    for cand in candidates:
        if cand in all_files:
            return cand
    # Support src/ or backend/app/ roots
    for f in all_files:
        if any(f.endswith("/" + cand) for cand in candidates):
            return f
    return None


def rebuild_repo_edges(conn: sqlite3.Connection, repo_id: int, pending_calls: list[dict]) -> dict:
    """Resolve import targets and call edges across the entire repository."""
    all_file_rows = conn.execute("SELECT path FROM files WHERE repo_id = ?", (repo_id,)).fetchall()
    all_files = {r["path"] for r in all_file_rows}

    # Resolve imports
    import_rows = conn.execute(
        "SELECT id, source_file, imported_module, imported_name, alias FROM imports WHERE repo_id = ?",
        (repo_id,),
    ).fetchall()

    # Map: source_file -> { local_name -> (target_file, original_name) }
    import_map: dict[str, dict[str, tuple[str, str]]] = {}
    resolved_imports = 0
    for imp in import_rows:
        target = _resolve_import_target(imp["source_file"], imp["imported_module"], all_files)
        conn.execute("UPDATE imports SET target_file = ? WHERE id = ?", (target, imp["id"]))
        if target:
            resolved_imports += 1
            local_name = imp["alias"] or imp["imported_name"]
            if local_name:
                import_map.setdefault(imp["source_file"], {})[local_name] = (
                    target,
                    imp["imported_name"] or local_name,
                )

    # Index symbols for fast lookup
    sym_rows = conn.execute(
        "SELECT id, file_path, name, qualified_name, parent_class, symbol_type, chunk_part FROM symbols WHERE repo_id = ?",
        (repo_id,),
    ).fetchall()

    by_file_qname: dict[tuple[str, str], int] = {}
    by_file_name: dict[tuple[str, str], list[int]] = {}
    by_name: dict[str, list[tuple[int, str]]] = {}
    sym_id_by_file_and_q: dict[tuple[str, str], tuple[int, str | None]] = {}

    for s in sym_rows:
        if s["chunk_part"] != 0:
            continue  # Point edges to primary definition chunk
        sid = s["id"]
        fp = s["file_path"]
        by_file_qname[(fp, s["qualified_name"])] = sid
        by_file_name.setdefault((fp, s["name"]), []).append(sid)
        by_name.setdefault(s["name"], []).append((sid, fp))
        sym_id_by_file_and_q[(fp, s["qualified_name"])] = (sid, s["parent_class"])

    # Rebuild calls table cleanly for this repo
    conn.execute("DELETE FROM calls WHERE repo_id = ?", (repo_id,))

    # Build lookup of calls from caller_symbol_id
    # If pending_calls is empty (incremental sync), caller supplies all parsed calls for repo
    exact_count = 0
    inferred_count = 0
    unresolved_count = 0

    for c in pending_calls:
        caller_file = c["caller_file"]
        caller_qname = c["caller_qname"]
        caller_info = sym_id_by_file_and_q.get((caller_file, caller_qname))
        if not caller_info:
            continue
        caller_id, parent_class = caller_info
        callee_expr = c["callee_expr"]
        callee_name = c["callee_name"]
        line_no = c["line_number"]

        target_id: int | None = None
        target_file: str | None = None
        confidence = "dynamic_unresolved"

        # 1. self.<method> or this.<method>
        if parent_class and (callee_expr.startswith("self.") or callee_expr.startswith("this.")):
            cand = by_file_qname.get((caller_file, f"{parent_class}.{callee_name}"))
            if cand:
                target_id, target_file, confidence = cand, caller_file, "exact"

        # 2. Direct imported symbol or alias
        if target_id is None:
            file_imports = import_map.get(caller_file, {})
            if callee_name in file_imports:
                imp_file, orig_name = file_imports[callee_name]
                ids = by_file_name.get((imp_file, orig_name), [])
                if ids:
                    target_id, target_file, confidence = ids[0], imp_file, "exact"
            # Handle self.auth.require_user(...) -> match attribute receiver or method name
            elif "." in callee_expr:
                root_obj = callee_expr.split(".")[0]
                if root_obj in file_imports:
                    imp_file, _ = file_imports[root_obj]
                    ids = by_file_name.get((imp_file, callee_name), [])
                    if ids:
                        target_id, target_file, confidence = ids[0], imp_file, "exact"

        # 3. Same-file function/class definition
        if target_id is None:
            local_ids = by_file_name.get((caller_file, callee_name), [])
            if local_ids:
                target_id, target_file, confidence = local_ids[0], caller_file, "exact"

        # 4. Repo-wide unique or small-set name match (honestly marked inferred)
        if target_id is None:
            matches = by_name.get(callee_name, [])
            if len(matches) == 1:
                target_id, target_file = matches[0]
                confidence = "inferred"
            elif 1 < len(matches) <= 3:
                # Prefer a file imported by caller_file
                imported_targets = {
                    imp_file for _, (imp_file, _) in import_map.get(caller_file, {}).items()
                }
                preferred = [m for m in matches if m[1] in imported_targets]
                if preferred:
                    target_id, target_file = preferred[0]
                    confidence = "inferred"

        if confidence == "exact":
            exact_count += 1
        elif confidence == "inferred":
            inferred_count += 1
        else:
            unresolved_count += 1

        conn.execute(
            """
            INSERT INTO calls (
                repo_id, caller_symbol_id, caller_file, caller_name,
                callee_expr, callee_name, target_symbol_id, target_file,
                confidence, line_number
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                repo_id,
                caller_id,
                caller_file,
                caller_qname,
                callee_expr,
                callee_name,
                target_id,
                target_file,
                confidence,
                line_no,
            ),
        )

    return {
        "imports_total": len(import_rows),
        "imports_resolved": resolved_imports,
        "calls_exact": exact_count,
        "calls_inferred": inferred_count,
        "calls_unresolved": unresolved_count,
    }
