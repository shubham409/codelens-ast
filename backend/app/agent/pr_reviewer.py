"""PR / git diff impact reviewer mapping changed hunks to AST symbols and downstream callers."""
from __future__ import annotations

import re
import time
from typing import Any

from app.agent.llm_client import generate_completion
from app.db import get_conn
from app.ingest.redactor import redact_secrets, scan_secrets
from app.tools.code_tools import find_callers, get_git_diff
from app.tools.diff_parser import parse_unified_diff


def _find_impacted_symbols(repo_id: int, file_path: str, ranges: list[tuple[int, int]]) -> list[dict]:
    """Find AST symbols overlapping modified line ranges inside a file."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, file_path, name, qualified_name, symbol_type, parent_class,
                   signature, start_line, end_line
            FROM symbols
            WHERE repo_id = ? AND file_path = ? AND chunk_part = 0
            ORDER BY start_line
            """,
            (repo_id, file_path),
        ).fetchall()

    matched: list[dict] = []
    for r in rows:
        for s_ln, e_ln in ranges:
            if r["start_line"] <= e_ln and r["end_line"] >= s_ln:
                matched.append(dict(r))
                break
    # Prefer most specific symbols (methods/functions over outer class) if both overlap
    return matched


def _run_diff_heuristics(diff_files) -> list[dict[str, Any]]:
    """Lightweight static risk checks on newly added diff lines."""
    risks: list[dict[str, Any]] = []
    for df in diff_files:
        added_text = "\n".join(txt for _, txt in df.added_lines)
        removed_text = "\n".join(txt for _, txt in df.removed_lines)

        # Secret check
        secret_hits = scan_secrets(added_text)
        for sh in secret_hits:
            if sh["type"] != "PLACEHOLDER_SECRET":
                risks.append(
                    {
                        "severity": "high",
                        "file_path": df.file_path,
                        "category": "secret_leak",
                        "message": f"Possible hardcoded secret detected ({sh['type']}). Move to environment variables.",
                    }
                )

        # Signature change detection
        removed_defs = re.findall(r"^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)", removed_text, re.M)
        added_defs = re.findall(r"^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)", added_text, re.M)
        added_map = {name: args for name, args in added_defs}
        for name, old_args in removed_defs:
            if name in added_map and added_map[name].strip() != old_args.strip():
                risks.append(
                    {
                        "severity": "high",
                        "file_path": df.file_path,
                        "category": "signature_change",
                        "message": f"Function `{name}` signature changed from `({old_args.strip()})` to `({added_map[name].strip()})`. Verify all callers!",
                    }
                )

        # Bare except / debug prints / TODOs
        for ln, txt in df.added_lines:
            if re.match(r"^\s*except\s*:", txt):
                risks.append(
                    {
                        "severity": "medium",
                        "file_path": df.file_path,
                        "line": ln,
                        "category": "error_handling",
                        "message": f"Bare `except:` at `{df.file_path}:{ln}` can swallow critical errors.",
                    }
                )
            if re.search(r"\b(eval|exec)\s*\(", txt):
                risks.append(
                    {
                        "severity": "high",
                        "file_path": df.file_path,
                        "line": ln,
                        "category": "security",
                        "message": f"Dynamic code execution (`eval`/`exec`) introduced at `{df.file_path}:{ln}`.",
                    }
                )
            if re.search(r"\b(TODO|FIXME|HACK)\b", txt):
                risks.append(
                    {
                        "severity": "low",
                        "file_path": df.file_path,
                        "line": ln,
                        "category": "tech_debt",
                        "message": f"New marker `{txt.strip()[:80]}` at `{df.file_path}:{ln}`.",
                    }
                )
    return risks


def review_diff(
    repo_id: int,
    mode: str = "unstaged",
    custom_diff: str | None = None,
    ref: str | None = None,
) -> dict[str, Any]:
    """Analyze a git diff or pasted unified diff, compute AST blast radius, and produce review notes."""
    t0 = time.perf_counter()
    if mode == "custom":
        raw_diff = custom_diff or ""
        diff_error = None
    else:
        g = get_git_diff(repo_id, mode=mode, ref=ref)
        raw_diff = g["diff"]
        diff_error = g["error"]

    if not raw_diff.strip():
        return {
            "mode": mode,
            "error": diff_error,
            "raw_diff": "",
            "files_changed": 0,
            "impacted_symbols": [],
            "blast_radius": [],
            "risks": [],
            "review_markdown": (
                "No diff changes found for this mode. "
                "Try **Last Commit**, edit a file in the repo, or switch to **Paste Unified Diff** to test blast-radius analysis."
            ),
            "llm_mode": "local",
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
        }

    diff_files = parse_unified_diff(raw_diff)
    impacted_symbols: list[dict] = []
    blast_radius: list[dict] = []
    seen_caller_keys: set[tuple[str, int, str]] = set()

    for df in diff_files:
        syms = _find_impacted_symbols(repo_id, df.file_path, df.changed_ranges)
        for s in syms:
            impacted_symbols.append(s)
            if s["symbol_type"] == "class":
                continue  # Check methods/functions directly to avoid noisy class-wide fanout
            c_info = find_callers(repo_id, s["name"], max_depth=2)
            for c in c_info["direct_callers"] + c_info["transitive_callers"]:
                key = (c["caller_file"], c["line_number"], s["qualified_name"])
                if key not in seen_caller_keys:
                    seen_caller_keys.add(key)
                    blast_radius.append(
                        {
                            "changed_symbol": s["qualified_name"],
                            "changed_file": s["file_path"],
                            "caller_name": c["caller_name"],
                            "caller_file": c["caller_file"],
                            "line_number": c["line_number"],
                            "hop": c["hop"],
                            "confidence": c["confidence"],
                        }
                    )

    risks = _run_diff_heuristics(diff_files)

    # Local structured summary
    local_lines = [
        f"### Diff Summary ({len(diff_files)} file{'s' if len(diff_files) != 1 else ''} changed)",
        f"- **Impacted AST symbols:** {len(impacted_symbols)}",
        f"- **Downstream callers (blast radius):** {len(blast_radius)}",
        f"- **Static risk checks triggered:** {len(risks)}",
        "",
    ]
    if impacted_symbols:
        local_lines.append("#### Modified Symbols")
        for s in impacted_symbols[:12]:
            local_lines.append(
                f"- `{s['file_path']}:{s['start_line']}-{s['end_line']}` · `{s['qualified_name']}` ({s['symbol_type']})"
            )
        local_lines.append("")
    if blast_radius:
        local_lines.append("#### Potentially Affected Callers")
        for b in blast_radius[:12]:
            local_lines.append(
                f"- **Hop {b['hop']}** `{b['caller_name']}` at `{b['caller_file']}:{b['line_number']}` "
                f"depends on `{b['changed_symbol']}` *({b['confidence']})*"
            )
        local_lines.append("")
    if risks:
        local_lines.append("#### Review Findings")
        for r in risks:
            loc = f"`{r['file_path']}:{r['line']}`" if r.get("line") else f"`{r['file_path']}`"
            local_lines.append(f"- **[{r['severity'].upper()}]** {loc} — {r['message']}")

    # Optional LLM review strictly scoped to diff + AST blast radius
    redacted_diff, _ = redact_secrets(raw_diff[:10000])
    prompt_context = (
        f"Unified Diff:\n```diff\n{redacted_diff}\n```\n\n"
        f"Impacted AST Symbols: {[s['qualified_name'] + ' @ ' + s['file_path'] for s in impacted_symbols]}\n"
        f"Blast Radius Callers: {[b['caller_name'] + ' @ ' + b['caller_file'] + ':' + str(b['line_number']) for b in blast_radius[:15]]}\n"
        f"Static Risk Hints: {[r['message'] for r in risks]}"
    )
    sys_prompt = (
        "You are a pragmatic senior engineer performing a focused PR review. "
        "ONLY comment on real issues introduced by the diff and downstream caller impact. "
        "Cite exact `file:line` references. Avoid style nitpicks."
    )
    llm_review, llm_mode = generate_completion(sys_prompt, prompt_context, temperature=0.15)

    return {
        "mode": mode,
        "error": diff_error,
        "raw_diff": raw_diff[:20000],
        "files_changed": len(diff_files),
        "file_summaries": [
            {
                "file_path": df.file_path,
                "additions": len(df.added_lines),
                "deletions": len(df.removed_lines),
                "changed_ranges": df.changed_ranges,
            }
            for df in diff_files
        ],
        "impacted_symbols": impacted_symbols,
        "blast_radius": blast_radius,
        "risks": risks,
        "review_markdown": llm_review if llm_review else "\n".join(local_lines),
        "llm_mode": llm_mode,
        "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
    }
