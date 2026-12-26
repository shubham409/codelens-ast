# CodeLens AST

**AST-Aware Codebase Q&A, Code Graph Explorer, PR Blast-Radius Reviewer & RAG Benchmark Lab** built with **FastAPI**, **`tree-sitter`**, **SQLite**, **hybrid BM25 + vector retrieval (RRF)**, and **Vue 3 (Vite)**.

Works **100% locally out of the box** (no API key required) using deterministic extractive synthesis + local 384-dim dense semantic vectors, and seamlessly upgrades to **Google Gemini**, **OpenAI**, or **Ollama** (OpenAI-compatible) from the Settings modal or `backend/.env`.

---

## Screenshots

### 1. Ask Codebase (Agent Tool Trace & Verified `file:line` Citations)
![Ask Codebase](docs/screenshots/ask-codebase.png)

### 2. Live Code Drawer (Click Any Citation Pill to Verify Lines on Disk)
![Live Code Drawer](docs/screenshots/code-drawer.png)

### 3. Interactive Code Graph Explorer (`exact` vs. `inferred` edges)
![Code Graph](docs/screenshots/code-graph.png)

### 4. AST vs. Naive Chunk Comparison (`tree-sitter` vs. 500-char Splits)
![AST vs Naive](docs/screenshots/ast-vs-naive.png)

### 5. PR / Diff Blast-Radius Reviewer (1-hop/2-hop Callers & Risk Checks)
![PR / Diff Review](docs/screenshots/pr-review.png)

### 6. Benchmark Lab (Naive vs. AST Hybrid vs. AST + Code Graph)
![Benchmark Lab](docs/screenshots/benchmark-lab.png)

---

## Benchmark Results (`sample_repo`, 8 Golden Queries, Top-K = 5)

| Strategy | File Recall@5 | Symbol Recall@5 | Symbol MRR | Avg Tokens | Avg Latency |
|---|---:|---:|---:|---:|---:|
| Naive Fixed-Size (500ch BM25) | 100.0% | 100.0% | 0.900 | 575 | 18.0 ms |
| **AST Hybrid (BM25 + Vec + RRF)** | **100.0%** | **100.0%** | **1.000** | **725** | 32.4 ms |
| **AST Hybrid + Code Graph** | **100.0%** | **100.0%** | **1.000** | **1,039** | 32.3 ms |

- **Full-repo prompt baseline:** ≈ **4,334 tokens** — AST Hybrid uses **~83% fewer tokens** per query.
- On exact error-code lookup (`ERR_TOKEN_EXPIRED`), Naive BM25 dropped `verify_jwt_token` to rank **#5**, while AST Hybrid ranked it **#1**.
- Catching and fixing an identifier-boosting bug (preventing ordinary prose words like `"user"` or `"checkout"` from triggering exact-symbol boosts) improved **Symbol MRR from `0.688` → `1.000`**.

---

## Architecture

```text
Git Repo (Python / JS / TS / TSX)
        │
        ▼
  tree-sitter AST Parser + SHA-256 Incremental Hasher + Secret Redactor
        ├──► AST Symbols & Enriched Chunks (SQLite)
        ├──► Naive 500-char Baseline Chunks (SQLite, for Benchmark Lab)
        ├──► Code Graph: imports & calls with exact/inferred/unresolved tags (SQLite)
        └──► Dense Vectors (Local 384-dim hashed OR OpenAI / Gemini embeddings)
        │
        ▼
  Hybrid Retrieval (BM25 + Cosine Vector + RRF + Code Reranker)
        │
        ▼
  Read-Only Live Repo Tools (path-sandboxed)
    read_file_lines() · find_definition() · find_callers() · find_callees() · git diff
        │
        ▼
  FastAPI REST API  ◄──►  Vue 3 Frontend Workbench
```

## Key Features

1. **Ask Codebase (Q&A Agent):** Multi-step tool trace (`search_code`, `find_definition`, `find_callers`, `find_callees`, `read_file_lines`), hybrid BM25 vs. vector rank breakdown, and clickable `file.py:line-range` citations opening a live code viewer drawer.
2. **Code Graph Explorer:** Interactive SVG call graph and file import graph with click-to-highlight callers/callees and honest edge confidence tags (`exact`, `inferred`, `dynamic_unresolved`).
3. **AST vs. Naive Chunk Comparison:** Side-by-side viewer for any indexed file showing `tree-sitter` function/class chunks next to fixed 500-character splits.
4. **PR / Diff Blast-Radius Reviewer:** Runs live `git diff` (unstaged, staged, `HEAD`) or accepts a pasted unified diff, maps changed hunks to AST symbols, computes 1-hop & 2-hop downstream callers, and flags signature changes, hardcoded secrets, bare `except:`, and `eval`/`exec`.
5. **Benchmark Lab:** Compares **Naive Fixed-Size (500ch)** vs. **AST Hybrid (RRF)** vs. **AST Hybrid + Code Graph** on Recall@5, MRR, average context tokens, and latency (ms) — plus full-repo token baseline.
6. **Incremental Indexing & Safety:** SHA-256 content hashing re-parses only added/modified/deleted files on sync; regex secret redaction masks keys before external LLM calls; path-traversal sandboxing blocks reads outside the repo root.

## Quick Start

### 1. Backend (FastAPI)

```powershell
cd backend
uv venv .venv --python 3.11
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

> On first boot, FastAPI automatically indexes the bundled `sample_repo/` (`sample_billing_auth`) so all 5 tabs work immediately. You can also index any local repository folder from the sidebar!

### 2. Frontend (Vue 3 + Vite)

```powershell
cd frontend
npm install
npm run dev
```

Open **http://localhost:5173** (API Swagger docs: **http://127.0.0.1:8000/docs**).

### 3. Optional: Connect Gemini, OpenAI, or Ollama

Click **Model Settings** in the bottom-left sidebar (or copy `backend/.env.example` to `backend/.env`):
- **Gemini:** `LLM_PROVIDER=gemini`, `GEMINI_API_KEY=...`, `GEMINI_MODEL=gemini-2.0-flash`
- **OpenAI:** `LLM_PROVIDER=openai`, `OPENAI_API_KEY=...`, `OPENAI_MODEL=gpt-4o-mini`
- **Ollama (local LLM):** `LLM_PROVIDER=openai`, `OPENAI_BASE_URL=http://localhost:11434/v1`, `OPENAI_MODEL=qwen2.5-coder:7b`

## Public Read-Only Demo Deployment (Render + Vercel)

Included deployment files lock down mutating endpoints (`POST /api/repos/index`, `POST /api/repos/{id}/sync`, `DELETE /api/repos/{id}`, `PUT /api/settings`) automatically via `PUBLIC_DEMO_MODE=true`:

1. **Backend (Render):** Create a Web Service from this repo using [render.yaml](render.yaml) (uses [backend/Dockerfile](backend/Dockerfile), pre-indexes `sample_repo/` in `local` mode with zero API key cost). Set `CORS_ORIGINS` to your Vercel URL.
2. **Frontend (Vercel):** Import this repo with root directory `frontend` (uses [frontend/vercel.json](frontend/vercel.json)) and set env var `VITE_API_BASE=https://<your-render-service>.onrender.com/api`.

## Run Tests

```powershell
$env:PYTHONPATH="backend"
backend\.venv\Scripts\python.exe -m pytest backend\tests\test_pipeline.py -v
```
