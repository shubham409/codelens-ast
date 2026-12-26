FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace
COPY backend/requirements.txt /workspace/backend/requirements.txt
RUN pip install --no-cache-dir -r /workspace/backend/requirements.txt

COPY backend /workspace/backend
COPY sample_repo /workspace/sample_repo

WORKDIR /workspace/backend
ENV PUBLIC_DEMO_MODE=true
ENV LLM_PROVIDER=local
ENV EMBEDDING_PROVIDER=local
ENV DB_PATH=/workspace/backend/data/codelens.db

EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
