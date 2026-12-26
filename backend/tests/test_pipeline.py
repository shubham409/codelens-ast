"""End-to-end tests for AST chunking, code graph resolution, incremental sync, diff blast radius, and API."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.agent.pr_reviewer import review_diff
from app.agent.qa_agent import answer_question
from app.config import DEFAULT_SAMPLE_REPO, settings
from app.db import init_db
from app.eval.benchmark import run_benchmark
from app.ingest.ast_chunker import parse_source_file
from app.ingest.indexer import index_repository
from app.ingest.redactor import redact_secrets
from app.main import app
from app.tools.code_tools import find_callers, read_file_lines


def _use_tmp_db(tmp_path: Path) -> None:
    settings.db_path = str(tmp_path / "test_codelens.db")
    init_db()


def test_secret_redaction():
    sample = 'OPENAI_KEY = "sk-1234567890abcdefghijklmnop"\napi_key = "supersecretvalue12345"'
    redacted, findings = redact_secrets(sample)
    assert "sk-1234567890" not in redacted
    assert "supersecretvalue12345" not in redacted
    assert len(findings) >= 2


def test_ast_chunker_python_and_ts():
    py_code = '''"""Module doc."""\nfrom billing.tax import calculate_tax\n\ndef compute(x):\n    """Compute total."""\n    return calculate_tax(x)\n'''
    parsed = parse_source_file("app/demo.py", py_code, "python")
    assert len(parsed.imports) == 1
    assert parsed.imports[0].imported_name == "calculate_tax"
    assert parsed.symbols[0].name == "compute"
    assert parsed.symbols[0].docstring == "Compute total."
    assert any(c.callee_name == "calculate_tax" for c in parsed.symbols[0].calls)

    ts_code = '''/** Format price */\nexport function formatPrice(n: number): string {\n  return `$${n}`;\n}\n'''
    parsed_ts = parse_source_file("src/price.ts", ts_code, "typescript")
    assert any(s.name == "formatPrice" for s in parsed_ts.symbols)


def test_index_graph_incremental_sync_and_qa(tmp_path: Path):
    _use_tmp_db(tmp_path)
    res1 = index_repository(str(DEFAULT_SAMPLE_REPO), name="sample")
    repo_id = res1["repo_id"]
    assert res1["sync"]["added"] >= 6
    assert res1["stats"]["ast_symbols"] >= 15
    assert res1["stats"]["calls_exact"] >= 5

    # Incremental sync should report zero added/modified and all unchanged
    res2 = index_repository(str(DEFAULT_SAMPLE_REPO), name="sample")
    assert res2["sync"]["added"] == 0
    assert res2["sync"]["modified"] == 0
    assert res2["sync"]["unchanged"] == res1["stats"]["files"]

    # Call graph should trace calculate_tax -> calculate_invoice_total & estimate_refund_tax
    callers = find_callers(repo_id, "calculate_tax", max_depth=2)
    caller_names = {c["caller_name"] for c in callers["direct_callers"]}
    assert "calculate_invoice_total" in caller_names
    assert "CheckoutService.estimate_refund_tax" in caller_names

    # Live read_file_lines blocks path traversal
    try:
        read_file_lines(repo_id, "../../etc/passwd", 1, 10)
        assert False, "Expected PermissionError"
    except PermissionError:
        pass

    # Q&A agent returns verified citations and tool trace
    ans = answer_question(repo_id, "What breaks if I change calculate_tax()?")
    assert len(ans["citations"]) >= 1
    assert len(ans["tool_trace"]) >= 3
    assert "calculate_invoice_total" in ans["answer"]


def test_diff_blast_radius_and_benchmark(tmp_path: Path):
    _use_tmp_db(tmp_path)
    res = index_repository(str(DEFAULT_SAMPLE_REPO), name="sample")
    repo_id = res["repo_id"]

    sample_diff = """diff --git a/billing/tax.py b/billing/tax.py
--- a/billing/tax.py
+++ b/billing/tax.py
@@ -34,6 +34,6 @@
-def calculate_tax(amount: float, country_code: str = "US") -> float:
+def calculate_tax(amount: float, country_code: str, include_surcharge: bool = False) -> float:
     \"\"\"Calculate regional sales tax or VAT for a discounted order amount.\"\"\"
     if amount < 0:
         raise ValueError("Taxable amount cannot be negative")
"""
    rev = review_diff(repo_id, mode="custom", custom_diff=sample_diff)
    assert any(s["name"] == "calculate_tax" for s in rev["impacted_symbols"])
    assert len(rev["blast_radius"]) >= 2
    assert any(r["category"] == "signature_change" for r in rev["risks"])

    bench = run_benchmark(repo_id, top_k=5)
    assert bench["case_count"] == 8
    assert len(bench["summary"]) == 3


def test_fastapi_routes(tmp_path: Path):
    _use_tmp_db(tmp_path)
    client = TestClient(app)
    assert client.get("/api/health").status_code == 200
    idx = client.post("/api/repos/index", json={"root_path": str(DEFAULT_SAMPLE_REPO), "name": "api_sample"})
    assert idx.status_code == 200
    rid = idx.json()["repo_id"]

    assert client.get("/api/repos").status_code == 200
    assert client.get(f"/api/repos/{rid}/graph").status_code == 200
    assert client.get(f"/api/repos/{rid}/chunks", params={"file_path": "billing/tax.py"}).status_code == 200
    assert client.post("/api/ask", json={"repo_id": rid, "question": "Where is verify_jwt_token?"}).status_code == 200
    assert client.post("/api/benchmark", json={"repo_id": rid, "top_k": 5}).status_code == 200


def test_public_demo_mode_blocks_mutating_endpoints(tmp_path: Path):
    _use_tmp_db(tmp_path)
    prev = settings.public_demo_mode
    settings.public_demo_mode = True
    try:
        client = TestClient(app)
        assert client.get("/api/health").json()["public_demo_mode"] is True
        assert client.post("/api/repos/index", json={"root_path": str(DEFAULT_SAMPLE_REPO)}).status_code == 403
        assert client.put("/api/settings", json={"llm_provider": "openai"}).status_code == 403
        assert client.delete("/api/repos/1").status_code == 403
        assert client.post("/api/repos/1/sync").status_code == 403
    finally:
        settings.public_demo_mode = prev
