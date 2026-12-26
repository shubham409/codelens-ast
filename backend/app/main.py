"""FastAPI entrypoint for CodeLens AST."""
from __future__ import annotations

from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from app.agent.pr_reviewer import review_diff
from app.agent.qa_agent import answer_question
from app.config import DEFAULT_SAMPLE_REPO, settings
from app.db import get_conn, init_db
from app.eval.benchmark import run_benchmark
from app.ingest.indexer import index_repository
from app.models import (
    AskRequest,
    BenchmarkRequest,
    DiffReviewRequest,
    IndexRepoRequest,
    SearchRequest,
    SettingsUpdateRequest,
)
from app.retrieval.hybrid_search import search_symbols
from app.tools.code_tools import (
    find_callees,
    find_callers,
    find_definition,
    get_graph_subgraph,
    list_repo_files,
    read_file_lines,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # Auto-index bundled sample_repo on first boot so UI is ready immediately
    with get_conn() as conn:
        count = conn.execute("SELECT COUNT(*) FROM repos").fetchone()[0]
    if count == 0 and DEFAULT_SAMPLE_REPO.exists():
        try:
            index_repository(str(DEFAULT_SAMPLE_REPO), name="sample_billing_auth")
        except Exception:
            pass
    yield


app = FastAPI(
    title="CodeLens AST API",
    version="1.0.0",
    description="AST-Aware Codebase Q&A, Code Graph Explorer, PR Blast-Radius Reviewer, and RAG Benchmark Lab.",
    lifespan=lifespan,
)

_origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()] or ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=("*" not in _origins),
    allow_methods=["*"],
    allow_headers=["*"],
)


def _require_local_mode() -> None:
    if settings.public_demo_mode:
        raise HTTPException(
            status_code=403,
            detail="Disabled in public read-only demo mode.",
        )


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "llm_mode": settings.active_llm_mode(),
        "embedding_mode": settings.active_embedding_mode(),
        "public_demo_mode": settings.public_demo_mode,
    }


@app.get("/api/settings")
def get_settings() -> dict:
    return settings.public_dict()


@app.put("/api/settings")
def update_settings(payload: SettingsUpdateRequest) -> dict:
    _require_local_mode()
    data = payload.model_dump(exclude_none=True)
    for k, v in data.items():
        if k in ("openai_api_key", "gemini_api_key") and v == "":
            continue
        setattr(settings, k, v)
    return settings.public_dict()


@app.get("/api/repos")
def list_repos() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM repos ORDER BY id").fetchall()
        out = []
        for r in rows:
            rid = r["id"]
            stats = {
                "files": conn.execute("SELECT COUNT(*) FROM files WHERE repo_id = ?", (rid,)).fetchone()[0],
                "ast_symbols": conn.execute("SELECT COUNT(*) FROM symbols WHERE repo_id = ?", (rid,)).fetchone()[0],
                "naive_chunks": conn.execute("SELECT COUNT(*) FROM naive_chunks WHERE repo_id = ?", (rid,)).fetchone()[0],
                "imports_resolved": conn.execute(
                    "SELECT COUNT(*) FROM imports WHERE repo_id = ? AND target_file IS NOT NULL", (rid,)
                ).fetchone()[0],
                "calls_exact": conn.execute(
                    "SELECT COUNT(*) FROM calls WHERE repo_id = ? AND confidence = 'exact'", (rid,)
                ).fetchone()[0],
                "calls_inferred": conn.execute(
                    "SELECT COUNT(*) FROM calls WHERE repo_id = ? AND confidence = 'inferred'", (rid,)
                ).fetchone()[0],
                "calls_unresolved": conn.execute(
                    "SELECT COUNT(*) FROM calls WHERE repo_id = ? AND confidence = 'dynamic_unresolved'", (rid,)
                ).fetchone()[0],
            }
            out.append({**dict(r), "stats": stats})
        return out


@app.post("/api/repos/index")
def index_repo(payload: IndexRepoRequest) -> dict:
    _require_local_mode()
    try:
        return index_repository(payload.root_path, name=payload.name, force_full=payload.force_full)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Indexing failed: {exc}") from exc


@app.post("/api/repos/{repo_id}/sync")
def sync_repo(repo_id: int, force_full: bool = Query(False)) -> dict:
    _require_local_mode()
    with get_conn() as conn:
        row = conn.execute("SELECT root_path, name FROM repos WHERE id = ?", (repo_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Repository not found")
    return index_repository(row["root_path"], name=row["name"], force_full=force_full)


@app.delete("/api/repos/{repo_id}")
def delete_repo(repo_id: int) -> dict:
    _require_local_mode()
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM repos WHERE id = ?", (repo_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Repository not found")
    return {"deleted": True, "repo_id": repo_id}


@app.get("/api/repos/{repo_id}/files")
def repo_files(repo_id: int, pattern: str = Query("*")) -> dict:
    return list_repo_files(repo_id, pattern=pattern)


@app.get("/api/repos/{repo_id}/file")
def repo_file_lines(
    repo_id: int,
    path: str = Query(...),
    start_line: int = Query(1, ge=1),
    end_line: int = Query(200, ge=1),
) -> dict:
    try:
        res = read_file_lines(repo_id, path, start_line=start_line, end_line=end_line, max_lines=500)
        if "error" in res:
            raise HTTPException(status_code=404, detail=res["error"])
        return res
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.get("/api/repos/{repo_id}/chunks")
def repo_chunks_compare(repo_id: int, file_path: str = Query(...)) -> dict:
    """Return AST chunks vs. naive fixed-size chunks side-by-side for a file."""
    with get_conn() as conn:
        ast_rows = conn.execute(
            """
            SELECT id, name, qualified_name, symbol_type, parent_class, signature,
                   docstring, start_line, end_line, code, chunk_part, total_parts
            FROM symbols
            WHERE repo_id = ? AND file_path = ?
            ORDER BY start_line, chunk_part
            """,
            (repo_id, file_path),
        ).fetchall()
        naive_rows = conn.execute(
            """
            SELECT id, chunk_index, start_line, end_line, text
            FROM naive_chunks
            WHERE repo_id = ? AND file_path = ?
            ORDER BY chunk_index
            """,
            (repo_id, file_path),
        ).fetchall()
        imp_rows = conn.execute(
            """
            SELECT raw_import, imported_module, imported_name, alias, target_file, line_number
            FROM imports
            WHERE repo_id = ? AND source_file = ?
            ORDER BY line_number
            """,
            (repo_id, file_path),
        ).fetchall()
    return {
        "file_path": file_path,
        "ast_symbols": [dict(r) for r in ast_rows],
        "naive_chunks": [dict(r) for r in naive_rows],
        "imports": [dict(r) for r in imp_rows],
    }


@app.get("/api/repos/{repo_id}/graph")
def repo_graph(repo_id: int, focus: str | None = Query(None), limit: int = Query(80, ge=10, le=250)) -> dict:
    return get_graph_subgraph(repo_id, focus=focus, limit=limit)


@app.get("/api/repos/{repo_id}/symbol")
def repo_symbol_detail(repo_id: int, name: str = Query(...)) -> dict:
    return {
        "definition": find_definition(repo_id, name),
        "callers": find_callers(repo_id, name, max_depth=2),
        "callees": find_callees(repo_id, name),
    }


@app.post("/api/search")
def search(payload: SearchRequest) -> dict:
    return search_symbols(
        payload.repo_id,
        payload.query,
        mode=payload.mode,
        top_k=payload.top_k,
        include_graph=(payload.mode == "hybrid"),
    )


@app.post("/api/ask")
def ask(payload: AskRequest) -> dict:
    try:
        return answer_question(
            repo_id=payload.repo_id,
            question=payload.question,
            top_k=payload.top_k,
            include_graph=payload.include_graph,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/diff/review")
def diff_review(payload: DiffReviewRequest) -> dict:
    try:
        return review_diff(
            repo_id=payload.repo_id,
            mode=payload.mode,
            custom_diff=payload.custom_diff,
            ref=payload.ref,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/benchmark")
def benchmark(payload: BenchmarkRequest) -> dict:
    return run_benchmark(repo_id=payload.repo_id, top_k=payload.top_k, custom_cases=payload.cases)


@app.get("/api/repos/{repo_id}/queries")
def recent_queries(repo_id: int) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM query_logs WHERE repo_id = ? ORDER BY id DESC LIMIT 15",
            (repo_id,),
        ).fetchall()
    return [dict(r) for r in rows]
