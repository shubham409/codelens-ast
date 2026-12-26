"""AST-aware Q&A agent with live repo tool trace and verified file:line citations."""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any

from app.agent.llm_client import generate_completion
from app.db import get_conn
from app.ingest.redactor import redact_secrets
from app.retrieval.hybrid_search import search_symbols
from app.tools.code_tools import find_callers, find_callees, find_definition, read_file_lines


def _extract_candidate_symbols(question: str) -> list[str]:
    """Pull identifier-like symbol names mentioned in a user question."""
    # Backticked identifiers first
    bt = re.findall(r"`([A-Za-z_][A-Za-z0-9_.]*)`", question)
    # Functions written with ()
    fn = re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\(\)", question)
    # snake_case or camelCase identifiers
    sc = re.findall(r"\b([a-z]+_[a-z0-9_]+)\b", question)
    cc = re.findall(r"\b([a-z]+[A-Z][A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)\b", question)
    ordered: list[str] = []
    for item in bt + fn + sc + cc:
        clean = item.split(".")[-1]
        if clean and clean not in ordered and len(clean) >= 3:
            ordered.append(clean)
    return ordered[:4]


def _build_local_synthesis(
    question: str,
    hits: list[dict],
    callers_info: list[dict],
    callees_info: list[dict],
    read_blocks: list[dict],
) -> str:
    """Deterministic grounded answer built strictly from tool outputs (used when no LLM API key is configured)."""
    if not hits:
        return "I couldn't find matching AST symbols in this repository for your question. Try indexing the repo or rephrasing with a symbol or module name."

    lines: list[str] = []
    q_l = question.lower()
    is_impact_q = any(k in q_l for k in ("break", "caller", "who calls", "impact", "depend", "used", "change"))

    primary = hits[0]
    lines.append(
        f"**Primary match:** `{primary['qualified_name']}` ({primary['symbol_type']}) in "
        f"`{primary['file_path']}:{primary['start_line']}-{primary['end_line']}`"
    )
    if primary.get("docstring"):
        lines.append(f"> {primary['docstring']}")
    lines.append("")

    if is_impact_q and callers_info:
        lines.append("### Callers & Blast Radius")
        for info in callers_info:
            direct = info.get("direct_callers", [])
            trans = info.get("transitive_callers", [])
            lines.append(
                f"For `{info['symbol']}`: found **{len(direct)} direct (1-hop)** and "
                f"**{len(trans)} transitive (2-hop)** callers in the code graph."
            )
            for c in direct[:8]:
                lines.append(
                    f"- **1-hop** `{c['caller_name']}` at `{c['caller_file']}:{c['line_number']}` "
                    f"calls `{c['callee_expr']}` *({c['confidence']})*"
                )
            for c in trans[:6]:
                lines.append(
                    f"- **2-hop** `{c['caller_name']}` at `{c['caller_file']}:{c['line_number']}` "
                    f"calls `{c['callee_expr']}` *({c['confidence']})*"
                )
        lines.append("")

    lines.append("### Relevant Code Locations")
    for h in hits[:5]:
        doc_note = f" — {h['docstring']}" if h.get("docstring") else ""
        lines.append(
            f"- `{h['file_path']}:{h['start_line']}-{h['end_line']}` · `{h['qualified_name']}` ({h['symbol_type']}){doc_note}"
        )

    if callees_info:
        out_edges = [e for ci in callees_info for e in ci.get("callees", []) if e.get("target_file")]
        if out_edges:
            lines.append("")
            lines.append("### Outgoing Call Flow")
            seen = set()
            for e in out_edges[:8]:
                key = (e["caller_name"], e["callee_name"], e["target_file"])
                if key in seen:
                    continue
                seen.add(key)
                t_loc = f"{e['target_file']}:{e['target_start_line']}" if e.get("target_start_line") else e["target_file"]
                lines.append(
                    f"- `{e['caller_name']}` → `{e['callee_name']}` (`{t_loc}`, *{e['confidence']}*)"
                )

    lines.append("")
    lines.append(
        "*Running in **Local Extractive Mode** (no LLM API key configured). "
        "All citations above were verified directly via `tree-sitter`, SQLite code graph, and live `read_file_lines()`. "
        "Add an OpenAI, Gemini, or Ollama endpoint in Settings for natural-language synthesis.*"
    )
    return "\n".join(lines)


def answer_question(repo_id: int, question: str, top_k: int = 6, include_graph: bool = True) -> dict[str, Any]:
    """Run the multi-step AST + graph + live-read Q&A pipeline and return verified citations."""
    t0 = time.perf_counter()
    tool_trace: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    seen_cites: set[tuple[str, int, int]] = set()
    redaction_count = 0

    def record_tool(name: str, args: dict, summary: str, duration_ms: float) -> None:
        tool_trace.append(
            {
                "tool": name,
                "args": args,
                "summary": summary,
                "duration_ms": round(duration_ms, 2),
            }
        )

    # Step 1: Hybrid AST search (BM25 + Dense Vector + RRF)
    s_t0 = time.perf_counter()
    search_res = search_symbols(repo_id, question, mode="hybrid", top_k=top_k, include_graph=include_graph)
    hits = search_res["results"]
    graph_extras = search_res.get("graph_expanded", [])
    record_tool(
        "search_code",
        {"query": question, "mode": "hybrid", "top_k": top_k},
        f"Returned {len(hits)} AST symbols + {len(graph_extras)} graph-expanded neighbors",
        (time.perf_counter() - s_t0) * 1000,
    )

    # Step 2: Check exact symbol definitions if user named any identifiers
    cand_symbols = _extract_candidate_symbols(question)
    for sym_name in cand_symbols[:2]:
        d_t0 = time.perf_counter()
        defn = find_definition(repo_id, sym_name)
        record_tool(
            "find_definition",
            {"symbol_name": sym_name},
            f"Found {len(defn['definitions'])} exact definition(s)",
            (time.perf_counter() - d_t0) * 1000,
        )
        # Promote exact definition to top if found and not already first
        for d in defn["definitions"][:1]:
            if not any(h["id"] == d["id"] for h in hits):
                hits.insert(0, {**d, "code": "", "score": 0.99, "bm25_rank": 1, "vector_rank": 1, "graph_relation": "exact_definition"})

    # Step 3: Call graph traversal (callers & callees for top symbols)
    callers_info: list[dict] = []
    callees_info: list[dict] = []
    if include_graph and hits:
        graph_targets = cand_symbols[:2] if cand_symbols else [hits[0]["name"]]
        for gsym in graph_targets:
            c_t0 = time.perf_counter()
            c_info = find_callers(repo_id, gsym, max_depth=2)
            record_tool(
                "find_callers",
                {"symbol_name": gsym, "max_depth": 2},
                f"{len(c_info['direct_callers'])} direct, {len(c_info['transitive_callers'])} transitive callers",
                (time.perf_counter() - c_t0) * 1000,
            )
            if c_info["total_callers"] > 0 or c_info["targets"]:
                callers_info.append(c_info)

        cal_t0 = time.perf_counter()
        primary_qname = hits[0]["qualified_name"]
        cal_info = find_callees(repo_id, primary_qname)
        record_tool(
            "find_callees",
            {"symbol_name": primary_qname},
            f"{len(cal_info['callees'])} outgoing calls",
            (time.perf_counter() - cal_t0) * 1000,
        )
        if cal_info["callees"]:
            callees_info.append(cal_info)

    # Step 4: Live read_file_lines() verification on top hits & callers
    read_blocks: list[dict] = []
    to_read: list[tuple[str, int, int, str]] = []
    for h in hits[:4]:
        to_read.append((h["file_path"], h["start_line"], min(h["end_line"], h["start_line"] + 60), h["qualified_name"]))
    for c_info in callers_info[:1]:
        for c in c_info["direct_callers"][:2]:
            s_ln = max(1, c["line_number"] - 4)
            e_ln = c["line_number"] + 6
            to_read.append((c["caller_file"], s_ln, e_ln, f"caller {c['caller_name']}"))

    for fp, s_ln, e_ln, label in to_read:
        key = (fp, s_ln, e_ln)
        if key in seen_cites:
            continue
        seen_cites.add(key)
        r_t0 = time.perf_counter()
        rd = read_file_lines(repo_id, fp, s_ln, e_ln)
        if "error" not in rd:
            redacted_fmt, findings = redact_secrets(rd["formatted"])
            redaction_count += len([f for f in findings if f["type"] != "PLACEHOLDER_SECRET"])
            rd["redacted_formatted"] = redacted_fmt
            rd["label"] = label
            read_blocks.append(rd)
            citations.append(
                {
                    "file_path": rd["file_path"],
                    "start_line": rd["start_line"],
                    "end_line": rd["end_line"],
                    "label": label,
                    "citation": rd["citation"],
                }
            )
            record_tool(
                "read_file_lines",
                {"file_path": fp, "start_line": s_ln, "end_line": e_ln},
                f"Verified live lines {rd['start_line']}-{rd['end_line']} ({label})",
                (time.perf_counter() - r_t0) * 1000,
            )

    # Step 5: Build grounded context and synthesize answer
    ctx_parts: list[str] = []
    for rb in read_blocks:
        ctx_parts.append(f"### {rb['citation']} ({rb['label']})\n```\n{rb['redacted_formatted']}\n```")
    if callers_info:
        ctx_parts.append("### Call Graph (Callers)")
        for ci in callers_info:
            for c in ci["direct_callers"][:10]:
                ctx_parts.append(
                    f"- 1-hop: {c['caller_name']} ({c['caller_file']}:{c['line_number']}) calls {c['callee_expr']} [{c['confidence']}]"
                )
            for c in ci["transitive_callers"][:8]:
                ctx_parts.append(
                    f"- 2-hop: {c['caller_name']} ({c['caller_file']}:{c['line_number']}) calls {c['callee_expr']} [{c['confidence']}]"
                )
    if callees_info:
        ctx_parts.append("### Call Graph (Outgoing Calls)")
        for ci in callees_info:
            for e in ci["callees"][:10]:
                ctx_parts.append(
                    f"- {e['caller_name']} -> {e['callee_expr']} ({e.get('target_file') or 'unresolved'}) [{e['confidence']}]"
                )

    context_text = "\n\n".join(ctx_parts)
    approx_tokens = max(1, len(context_text) // 4)

    system_prompt = (
        "You are an expert senior software engineer answering questions about a codebase. "
        "ONLY use the verified source code snippets and call graph provided below. "
        "Cite exact locations using `path/to/file.py:start-end`. "
        "Never invent functions or line numbers. Be clear, concise, and structured with markdown."
    )
    user_prompt = f"Question: {question}\n\nVerified Repository Context:\n{context_text}"

    llm_answer, llm_mode = generate_completion(system_prompt, user_prompt, temperature=0.15)
    final_answer = llm_answer if llm_answer else _build_local_synthesis(
        question, hits, callers_info, callees_info, read_blocks
    )

    latency_ms = round((time.perf_counter() - t0) * 1000, 2)

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO query_logs (repo_id, question, llm_mode, latency_ms, citation_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (repo_id, question, llm_mode, latency_ms, len(citations), datetime.now(timezone.utc).isoformat()),
        )

    return {
        "question": question,
        "answer": final_answer,
        "llm_mode": llm_mode,
        "latency_ms": latency_ms,
        "approx_context_tokens": approx_tokens,
        "secrets_redacted": redaction_count,
        "citations": citations,
        "tool_trace": tool_trace,
        "callers_summary": callers_info,
        "matched_symbols": [
            {
                "id": h["id"],
                "file_path": h["file_path"],
                "name": h["name"],
                "qualified_name": h["qualified_name"],
                "symbol_type": h["symbol_type"],
                "start_line": h["start_line"],
                "end_line": h["end_line"],
                "score": h.get("score", 0.0),
                "bm25_rank": h.get("bm25_rank"),
                "vector_rank": h.get("vector_rank"),
                "graph_relation": h.get("graph_relation"),
            }
            for h in hits[:8]
        ],
    }
