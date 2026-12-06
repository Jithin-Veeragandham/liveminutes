# LiveMinutes bridge image. Built and run by compose.local.yaml next to Attendee (README section 1.4).
# Built from the repo root (for the shared requirements.txt); Dockerfile.dockerignore picks the files.
FROM python:3.12-slim

# Print logs straight away; listen on all interfaces so other containers can reach us.
ENV PYTHONUNBUFFERED=1 \
    BIND_HOST=0.0.0.0

WORKDIR /app
COPY requirements.txt .
# Install section 1 (ingestion) of the shared file; torch (CPU build) is added further down, for the knowledge base.
# Plus summa (TextRank) for the baseline notes engine, pinned as in section 2 (numpy + scipy, no torch),
# and the knowledge base's BM25 + Porter stemmer (rank-bm25, nltk and its dependencies) and its Postgres client
# (psycopg, pgvector: the cloud stores the knowledge base on Cloud SQL).
RUN sed -n '/^# ---- 1\. Ingestion/,/^# ---- 2\./p' requirements.txt > ingestion.txt \
 && grep -E '^(summa|scipy|numpy|rank-bm25|nltk|click|joblib|regex|tqdm|psycopg|psycopg-binary|pgvector)==' requirements.txt >> ingestion.txt \
 && pip install --no-cache-dir -r ingestion.txt && rm ingestion.txt
COPY 1_ingestion/*.py ./
COPY 1_ingestion/ui ./ui
# Live notes (notes.py) use the LLM summarizer. The Gemini provider needs only the standard library;
# the Anthropic one would also need `anthropic` (requirements section 5), which this image doesn't install.
COPY 2_summarization/chunks.py 2_summarization/settings.py ./summarization/
COPY 2_summarization/llm/__init__.py 2_summarization/llm/providers.py 2_summarization/llm/summarizer.py ./summarization/llm/
# The baseline notes engine (notes_baseline.py, the rollback): tuned TextRank + the action-item rules.
COPY 2_summarization/baselines/__init__.py 2_summarization/baselines/textrank.py ./summarization/baselines/
COPY 3_action_items/settings.py ./action_items/
COPY 3_action_items/baselines/__init__.py 3_action_items/baselines/rules.py ./action_items/baselines/
COPY 3_action_items/common/__init__.py 3_action_items/common/due.py ./action_items/common/

# The knowledge base (Feature 3, ui/knowledge.py): 4_qa/ as qa/.
COPY 4_qa/qa_settings.py 4_qa/service.py ./qa/
COPY 4_qa/knowledge/*.py ./qa/knowledge/
COPY 4_qa/retrieval/retrieval_common.py ./qa/retrieval/
COPY 4_qa/retrieval/bm25/bm25.py ./qa/retrieval/bm25/
COPY 4_qa/retrieval/two_stage/*.py ./qa/retrieval/two_stage/
COPY 4_qa/answer/*.py 4_qa/answer/confidence_weights.json ./qa/answer/
COPY 4_qa/demo/synthetic_demo.json ./qa/demo/

# Its embedding model, so approved meetings are searched by meaning as well as keywords: PyTorch's CPU-only build
# (~200 MB; the default build bundles ~2 GB of GPU libraries this VM can't use; torch alone from its CPU index,
# its dependencies from PyPI) and transformers, pinned as in requirements.txt (-c), plus the pinned bge-small-en-v1.5 revision baked into the image (~130 MB), so the bridge
# never downloads at start-up (HF_HUB_OFFLINE). Build with --build-arg KB_EMBEDDINGS=0 for a keyword-only image.
ARG KB_EMBEDDINGS=1
ENV HF_HOME=/opt/hf
RUN if [ "$KB_EMBEDDINGS" = "1" ]; then \
      pip install --no-cache-dir --no-deps --index-url https://download.pytorch.org/whl/cpu -c requirements.txt torch \
   && pip install --no-cache-dir -c requirements.txt transformers filelock typing-extensions setuptools sympy \
        networkx jinja2 fsspec \
   && pip check \
   && python -c "import sys; sys.path.insert(0, 'qa'); import qa_settings as S; from huggingface_hub import snapshot_download; \
snapshot_download(S.EMBEDDING['model'], revision=S.EMBEDDING['revision'], allow_patterns=['*.json', '*.txt', 'model.safetensors'])" \
   && python -c "import sys; sys.path[:0] = ['qa', 'qa/knowledge']; import qa_settings as S; from embed import Embedder; \
assert Embedder(S.EMBEDDING).passages(['check']).shape == (1, S.EMBEDDING['dim'])" \
   ; fi
ENV HF_HUB_OFFLINE=1

# Run as a normal user, not root. certs/ and sessions/ are mounted in by compose.
RUN useradd --uid 10001 bridge && mkdir sessions && chown bridge sessions && mkdir -p /opt/hf && chown -R bridge /opt/hf
USER bridge

EXPOSE 8775 8776
HEALTHCHECK --interval=30s --timeout=3s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8776/health')"
CMD ["python", "bridge.py"]
