"""Hybrid retrieval: BM25 + dense cosine vectors + RRF + symbol reranker + graph expansion."""
from __future__ import annotations

import re
import time
from typing import Any

from rank_bm25 import BM25Okapi

from app.db import get_conn
from app.ingest.ast_chunker import split_identifier_tokens
from app.retrieval.embeddings import cosine_sim, embed_texts, local_embed, unpack_vector


STOPWORDS = {
    "the", "and", "for", "that", "with", "this", "from", "are", "was", "were",
    "how", "does", "what", "where", "which", "when", "who", "why", "can", "into",
    "about", "have", "has", "been", "being", "will", "would", "could", "should",
    "code", "file", "function", "method", "class", "module", "def", "return", "self",
}


def _tokenize(text: str, drop_stop: bool = False) -> list[str]:
    expanded = split_identifier_tokens(text)
    toks = [t for t in re.findall(r"[a-z0-9]+", expanded) if len(t) > 1]
    if drop_stop:
        toks = [t for t in toks if t not in STOPWORDS]
    return toks


def search_naive_chunks(repo_id: int, query: str, top_k: int = 6) -> tuple[list[dict], float]:
    """Baseline BM25 search over naive fixed-size character chunks (for Benchmark Lab)."""
    t0 = time.perf_counter()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, file_path, chunk_index, start_line, end_line, text FROM naive_chunks WHERE repo_id = ?",
            (repo_id,),
        ).fetchall()
    if not rows:
        return [], (time.perf_counter() - t0) * 1000

    corpus = [_tokenize(r["text"]) for r in rows]
    bm25 = BM25Okapi(corpus)
    q_tokens = _tokenize(query)
    scores = bm25.get_scores(q_tokens) if q_tokens else [0.0] * len(rows)

    ranked = sorted(enumerate(scores), key=lambda x: x[1], reverse=True)[:top_k]
    results = []
    for rank, (idx, score) in enumerate(ranked, start=1):
        r = rows[idx]
        results.append(
            {
                "rank": rank,
                "id": r["id"],
                "file_path": r["file_path"],
                "name": f"chunk_{r['chunk_index']}",
                "qualified_name": f"{r['file_path']}#chunk_{r['chunk_index']}",
                "symbol_type": "naive_chunk",
                "start_line": r["start_line"],
                "end_line": r["end_line"],
                "signature": f"Fixed 500-char chunk #{r['chunk_index']}",
                "docstring": "",
                "code": r["text"],
                "score": round(float(score), 4),
                "mode": "naive",
            }
        )
    return results, round((time.perf_counter() - t0) * 1000, 2)


def _expand_with_graph(conn, repo_id: int, seed_results: list[dict], max_extra: int = 3) -> list[dict]:
    """Pull direct callers and callees for top retrieved AST symbols."""
    seen_ids = {r["id"] for r in seed_results}
    extras: list[dict] = []

    for seed in seed_results[:3]:
        sid = seed["id"]
        # Direct callees
        callees = conn.execute(
            """
            SELECT s.id, s.file_path, s.name, s.qualified_name, s.symbol_type, s.parent_class,
                   s.signature, s.docstring, s.start_line, s.end_line, s.code, s.language, c.confidence
            FROM calls c
            JOIN symbols s ON s.id = c.target_symbol_id
            WHERE c.repo_id = ? AND c.caller_symbol_id = ? AND c.target_symbol_id IS NOT NULL
            LIMIT 4
            """,
            (repo_id, sid),
        ).fetchall()
        # Direct callers
        callers = conn.execute(
            """
            SELECT s.id, s.file_path, s.name, s.qualified_name, s.symbol_type, s.parent_class,
                   s.signature, s.docstring, s.start_line, s.end_line, s.code, s.language, c.confidence
            FROM calls c
            JOIN symbols s ON s.id = c.caller_symbol_id
            WHERE c.repo_id = ? AND c.target_symbol_id = ?
            LIMIT 4
            """,
            (repo_id, sid),
        ).fetchall()

        for rel_label, grp in (("callee", callees), ("caller", callers)):
            for row in grp:
                if row["id"] in seen_ids:
                    continue
                seen_ids.add(row["id"])
                extras.append(
                    {
                        "id": row["id"],
                        "file_path": row["file_path"],
                        "name": row["name"],
                        "qualified_name": row["qualified_name"],
                        "symbol_type": row["symbol_type"],
                        "parent_class": row["parent_class"],
                        "signature": row["signature"],
                        "docstring": row["docstring"],
                        "start_line": row["start_line"],
                        "end_line": row["end_line"],
                        "code": row["code"],
                        "language": row["language"],
                        "score": round(seed["score"] * 0.65, 4),
                        "bm25_rank": None,
                        "vector_rank": None,
                        "graph_relation": f"{rel_label} of {seed['qualified_name']} ({row['confidence']})",
                        "mode": "graph_expanded",
                    }
                )
                if len(extras) >= max_extra:
                    return extras
    return extras


def search_symbols(
    repo_id: int,
    query: str,
    mode: str = "hybrid",
    top_k: int = 8,
    include_graph: bool = False,
) -> dict[str, Any]:
    """Search AST symbols using BM25, dense vector cosine, or RRF hybrid + optional graph expansion."""
    t0 = time.perf_counter()
    if mode == "naive":
        items, latency = search_naive_chunks(repo_id, query, top_k=top_k)
        return {"query": query, "mode": "naive", "latency_ms": latency, "results": items}

    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT s.id, s.file_path, s.name, s.qualified_name, s.symbol_type, s.parent_class,
                   s.signature, s.docstring, s.start_line, s.end_line, s.code, s.enriched_text,
                   s.language, v.provider, v.dim, v.vector_blob
            FROM symbols s
            LEFT JOIN symbol_vectors v ON v.symbol_id = s.id
            WHERE s.repo_id = ?
            """,
            (repo_id,),
        ).fetchall()

        if not rows:
            return {"query": query, "mode": mode, "latency_ms": 0.0, "results": []}

        # BM25 ranking over structured symbol document (no duplicated filler headers)
        corpus = [
            _tokenize(f"{r['name']} {r['name']} {r['docstring']} {r['docstring']} {r['signature']} {r['file_path']} {r['code']}", drop_stop=True)
            for r in rows
        ]
        bm25 = BM25Okapi(corpus)
        q_tokens = _tokenize(query, drop_stop=True)
        q_token_set = set(q_tokens)
        bm25_scores = bm25.get_scores(q_tokens) if q_tokens else [0.0] * len(rows)
        bm25_order = sorted(range(len(rows)), key=lambda i: bm25_scores[i], reverse=True)
        bm25_ranks = {idx: rank + 1 for rank, idx in enumerate(bm25_order)}

        # Dense vector ranking
        providers = {r["provider"] for r in rows if r["provider"]}
        q_provider = next(iter(providers)) if len(providers) == 1 else "local"
        q_vec = embed_texts([query], provider=q_provider)[0] if q_provider != "local" else local_embed(query)
        vec_scores: list[float] = []
        for r in rows:
            if r["vector_blob"] and r["dim"] == q_vec.shape[0]:
                sv = unpack_vector(r["vector_blob"], int(r["dim"]))
                vec_scores.append(cosine_sim(q_vec, sv))
            else:
                vec_scores.append(0.0)
        vec_order = sorted(range(len(rows)), key=lambda i: vec_scores[i], reverse=True)
        vec_ranks = {idx: rank + 1 for rank, idx in enumerate(vec_order)}

        # Combine with Reciprocal Rank Fusion + cross-signal code reranker
        rrf_k = 60.0
        # Only treat tokens as explicit symbol references when formatted like code identifiers
        # (snake_case, camelCase, backticked, or followed by ()), not generic prose words like "user" or "checkout"
        explicit_idents = set(re.findall(r"`([A-Za-z_][A-Za-z0-9_.]*)`", query))
        explicit_idents |= set(re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\(\)", query))
        explicit_idents |= set(re.findall(r"\b([A-Za-z0-9]+_[A-Za-z0-9_]+)\b", query))
        explicit_idents |= set(re.findall(r"\b([a-z]+[A-Z][A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)\b", query))
        explicit_ident_lower = {x.split(".")[-1].lower() for x in explicit_idents}

        scored: list[tuple[float, int]] = []
        for idx, r in enumerate(rows):
            if mode == "bm25":
                score = float(bm25_scores[idx])
            elif mode == "vector":
                score = float(vec_scores[idx])
            else:
                rrf = (1.25 / (rrf_k + bm25_ranks[idx])) + (0.75 / (rrf_k + vec_ranks[idx]))
                boost = 0.0
                sym_name_l = r["name"].lower()
                qname_l = r["qualified_name"].lower()
                if sym_name_l in explicit_ident_lower:
                    boost += 0.035
                if qname_l in explicit_ident_lower:
                    boost += 0.015
                # Reward query-term coverage in symbol name & docstring (definition beats caller!)
                if q_token_set:
                    name_toks = set(_tokenize(r["name"], drop_stop=True))
                    doc_toks = set(_tokenize(r["docstring"], drop_stop=True))
                    name_cov = len(q_token_set & name_toks) / len(q_token_set)
                    doc_cov = len(q_token_set & doc_toks) / len(q_token_set)
                    boost += name_cov * 0.016 + doc_cov * 0.020
                # Prefer executable functions/methods over passive data classes/wrappers
                if r["symbol_type"] in ("function", "method"):
                    boost += 0.004
                elif r["symbol_type"] == "class":
                    boost -= 0.003
                # Match error code / ALL_CAPS constant literal inside code body
                for ident in explicit_idents:
                    if "_" in ident and ident in r["code"]:
                        boost += 0.025
                score = rrf + boost
            scored.append((score, idx))

        scored.sort(key=lambda x: x[0], reverse=True)
        results: list[dict] = []
        for rank, (score, idx) in enumerate(scored[:top_k], start=1):
            r = rows[idx]
            results.append(
                {
                    "rank": rank,
                    "id": r["id"],
                    "file_path": r["file_path"],
                    "name": r["name"],
                    "qualified_name": r["qualified_name"],
                    "symbol_type": r["symbol_type"],
                    "parent_class": r["parent_class"],
                    "signature": r["signature"],
                    "docstring": r["docstring"],
                    "start_line": r["start_line"],
                    "end_line": r["end_line"],
                    "code": r["code"],
                    "language": r["language"],
                    "score": round(float(score), 5),
                    "bm25_score": round(float(bm25_scores[idx]), 4),
                    "vector_score": round(float(vec_scores[idx]), 4),
                    "bm25_rank": bm25_ranks[idx],
                    "vector_rank": vec_ranks[idx],
                    "graph_relation": None,
                    "mode": mode,
                }
            )

        graph_extras: list[dict] = []
        if include_graph and results:
            graph_extras = _expand_with_graph(conn, repo_id, results, max_extra=min(4, top_k))

    latency = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "query": query,
        "mode": mode,
        "latency_ms": latency,
        "results": results,
        "graph_expanded": graph_extras,
    }
