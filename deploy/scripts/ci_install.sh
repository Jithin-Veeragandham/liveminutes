#!/usr/bin/env bash
# The packages the bridge's tests and the deploy gate need, pinned as in requirements.txt: section 1 (bridge),
# summa + numpy + scipy (the baseline notes engine), the knowledge base's BM25, stemmer and Postgres client
# (rank-bm25, nltk and its dependencies, psycopg, pgvector: the same list as 1_ingestion/Dockerfile), and pytest
# (section 4). No torch, no browsers.
set -euo pipefail
cd "$(dirname "$0")/../.."
{
  sed -n '/^# ---- 1\. Ingestion/,/^# ---- 2\./p' requirements.txt
  grep -E '^(summa|scipy|numpy|rank-bm25|nltk|click|joblib|regex|tqdm|psycopg|psycopg-binary|pgvector|pytest|pytest-aiohttp|pytest-asyncio|iniconfig|pluggy)==' requirements.txt
} > /tmp/ci-requirements.txt
python -m pip install -q -r /tmp/ci-requirements.txt
