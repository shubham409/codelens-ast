"""Benchmark Lab: compares Naive fixed-size chunking vs. AST Hybrid (RRF) vs. AST + Code Graph."""
from __future__ import annotations

from typing import Any

from app.db import get_conn
from app.retrieval.hybrid_search import search_naive_chunks, search_symbols


SAMPLE_REPO_EVAL_CASES: list[dict[str, Any]] = [
    {
        "question": "Where is regional sales tax or VAT calculated for checkout?",
        "expected_file": "billing/tax.py",
        "expected_symbol": "calculate_tax",
    },
    {
        "question": "How does payment gateway retry logic work on timeout errors?",
        "expected_file": "billing/checkout.py",
        "expected_symbol": "process_payment_with_retry",
    },
    {
        "question": "What function throws ERR_TOKEN_EXPIRED when a bearer token expires?",
        "expected_file": "auth/tokens.py",
        "expected_symbol": "verify_jwt_token",
    },
    {
        "question": "Where is a new user registered and sent a welcome email?",
        "expected_file": "auth/service.py",
        "expected_symbol": "signup",
    },
    {
        "question": "How are subscription tier discounts applied before tax?",
        "expected_file": "billing/tax.py",
        "expected_symbol": "apply_tier_discount",
    },
    {
        "question": "Where are security alerts emailed for failed logins or high-value orders?",
        "expected_file": "notifications/mailer.py",
        "expected_symbol": "send_security_alert",
    },
    {
        "question": "How does the frontend submit checkout orders and retry on 503 responses?",
        "expected_file": "client/checkoutClient.ts",
        "expected_symbol": "submitCheckoutOrder",
    },
    {
        "question": "Which method authenticates a bearer token and checks the user is active?",
        "expected_file": "auth/service.py",
        "expected_symbol": "require_user",
    },
]


def _auto_generate_cases(repo_id: int, limit: int = 8) -> list[dict[str, Any]]:
    """Generate evaluation cases automatically from documented AST symbols in any user repo."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT file_path, name, qualified_name, docstring, symbol_type
            FROM symbols
            WHERE repo_id = ? AND chunk_part = 0 AND symbol_type IN ('function', 'method')
              AND LENGTH(docstring) > 15
            ORDER BY LENGTH(docstring) DESC
            LIMIT ?
            """,
            (repo_id, limit),
        ).fetchall()
        if not rows:
            rows = conn.execute(
                """
                SELECT file_path, name, qualified_name, docstring, symbol_type
                FROM symbols
                WHERE repo_id = ? AND chunk_part = 0 AND symbol_type IN ('function', 'method')
                LIMIT ?
                """,
                (repo_id, limit),
            ).fetchall()

    cases: list[dict[str, Any]] = []
    for r in rows:
        q = (
            f"Where is the code that does: {r['docstring'][:120]}?"
            if r["docstring"]
            else f"Where is `{r['name']}` defined and implemented?"
        )
        cases.append(
            {
                "question": q,
                "expected_file": r["file_path"],
                "expected_symbol": r["name"],
            }
        )
    return cases


def _score_results(results: list[dict], expected_file: str, expected_symbol: str, is_naive: bool = False) -> dict:
    """Compute file recall, symbol recall, MRR, and approximate token footprint."""
    file_hit_rank: int | None = None
    sym_hit_rank: int | None = None
    total_chars = 0

    for rank, r in enumerate(results, start=1):
        code_text = r.get("code", "")
        total_chars += len(code_text)
        if file_hit_rank is None and r["file_path"] == expected_file:
            file_hit_rank = rank
        if sym_hit_rank is None:
            if is_naive:
                if r["file_path"] == expected_file and expected_symbol in code_text:
                    sym_hit_rank = rank
            else:
                if r["file_path"] == expected_file and (
                    r["name"] == expected_symbol or expected_symbol in r.get("qualified_name", "")
                ):
                    sym_hit_rank = rank

    # Strict symbol-level hit check (boundary-aware!)
    return {
        "file_hit": file_hit_rank is not None,
        "symbol_hit": sym_hit_rank is not None,
        "file_mrr": (1.0 / file_hit_rank) if file_hit_rank else 0.0,
        "symbol_mrr": (1.0 / sym_hit_rank) if sym_hit_rank else 0.0,
        "hit_rank": sym_hit_rank,
        "approx_tokens": max(1, total_chars // 4),
    }


def run_benchmark(repo_id: int, top_k: int = 5, custom_cases: list[dict] | None = None) -> dict[str, Any]:
    """Compare Naive Fixed-Size Chunking vs. AST Hybrid (RRF) vs. AST + Code Graph."""
    with get_conn() as conn:
        repo_files = {
            r["path"] for r in conn.execute("SELECT path FROM files WHERE repo_id = ?", (repo_id,)).fetchall()
        }

    if custom_cases:
        cases = custom_cases
        source = "custom"
    elif {"billing/tax.py", "auth/tokens.py", "billing/checkout.py"}.issubset(repo_files):
        cases = SAMPLE_REPO_EVAL_CASES
        source = "sample_repo_golden"
    else:
        cases = _auto_generate_cases(repo_id, limit=8)
        source = "auto_generated_from_docstrings"

    if not cases:
        return {"error": "No symbols found to benchmark. Index a repository first.", "cases": []}

    totals = {
        "naive": {"file_hits": 0, "sym_hits": 0, "sym_mrr": 0.0, "tokens": 0, "latency_ms": 0.0},
        "ast_hybrid": {"file_hits": 0, "sym_hits": 0, "sym_mrr": 0.0, "tokens": 0, "latency_ms": 0.0},
        "ast_graph": {"file_hits": 0, "sym_hits": 0, "sym_mrr": 0.0, "tokens": 0, "latency_ms": 0.0},
    }
    details: list[dict] = []

    for case in cases:
        q = case["question"]
        exp_file = case["expected_file"]
        exp_sym = case["expected_symbol"]

        naive_res, naive_ms = search_naive_chunks(repo_id, q, top_k=top_k)
        ast_search = search_symbols(repo_id, q, mode="hybrid", top_k=top_k, include_graph=False)
        graph_search = search_symbols(repo_id, q, mode="hybrid", top_k=top_k, include_graph=True)

        ast_items = ast_search["results"]
        graph_items = graph_search["results"] + graph_search.get("graph_expanded", [])

        s_naive = _score_results(naive_res, exp_file, exp_sym, is_naive=True)
        s_ast = _score_results(ast_items, exp_file, exp_sym, is_naive=False)
        s_graph = _score_results(graph_items, exp_file, exp_sym, is_naive=False)

        for key, s, ms in (
            ("naive", s_naive, naive_ms),
            ("ast_hybrid", s_ast, ast_search["latency_ms"]),
            ("ast_graph", s_graph, graph_search["latency_ms"]),
        ):
            totals[key]["file_hits"] += int(s["file_hit"])
            totals[key]["sym_hits"] += int(s["symbol_hit"])
            totals[key]["sym_mrr"] += s["symbol_mrr"]
            totals[key]["tokens"] += s["approx_tokens"]
            totals[key]["latency_ms"] += ms

        details.append(
            {
                "question": q,
                "expected": f"{exp_file}::{exp_sym}",
                "naive": {
                    "hit": s_naive["symbol_hit"],
                    "rank": s_naive["hit_rank"],
                    "top_match": naive_res[0]["file_path"] if naive_res else None,
                    "tokens": s_naive["approx_tokens"],
                    "latency_ms": naive_ms,
                },
                "ast_hybrid": {
                    "hit": s_ast["symbol_hit"],
                    "rank": s_ast["hit_rank"],
                    "top_match": f"{ast_items[0]['file_path']}::{ast_items[0]['name']}" if ast_items else None,
                    "tokens": s_ast["approx_tokens"],
                    "latency_ms": ast_search["latency_ms"],
                },
                "ast_graph": {
                    "hit": s_graph["symbol_hit"],
                    "rank": s_graph["hit_rank"],
                    "top_match": f"{graph_items[0]['file_path']}::{graph_items[0]['name']}" if graph_items else None,
                    "tokens": s_graph["approx_tokens"],
                    "latency_ms": graph_search["latency_ms"],
                },
            }
        )

    n = len(cases)
    summary = []
    label_map = {
        "naive": "Naive Fixed-Size (500ch BM25)",
        "ast_hybrid": "AST Hybrid (BM25 + Vec + RRF)",
        "ast_graph": "AST Hybrid + Code Graph",
    }
    for key in ("naive", "ast_hybrid", "ast_graph"):
        t = totals[key]
        summary.append(
            {
                "strategy": key,
                "label": label_map[key],
                f"file_recall_at_{top_k}": round(t["file_hits"] / n * 100, 1),
                f"symbol_recall_at_{top_k}": round(t["sym_hits"] / n * 100, 1),
                "symbol_mrr": round(t["sym_mrr"] / n, 3),
                "avg_tokens": round(t["tokens"] / n),
                "avg_latency_ms": round(t["latency_ms"] / n, 2),
            }
        )

    # Whole-repo token baseline for comparison against RAG context budget
    with get_conn() as conn:
        full_chars = conn.execute(
            "SELECT COALESCE(SUM(LENGTH(code)), 0) FROM symbols WHERE repo_id = ? AND chunk_part = 0",
            (repo_id,),
        ).fetchone()[0]

    return {
        "repo_id": repo_id,
        "case_source": source,
        "case_count": n,
        "top_k": top_k,
        "full_repo_approx_tokens": max(1, full_chars // 4),
        "summary": summary,
        "details": details,
    }
