#!/usr/bin/env bash
# The packages the bridge's tests and the deploy gate need, pinned as in requirements.txt: section 1 (bridge),
# summa + numpy + scipy (the baseline notes engine), and pytest (section 4). No torch, no browsers.
set -euo pipefail
cd "$(dirname "$0")/../.."
{
  sed -n '/^# ---- 1\. Ingestion/,/^# ---- 2\./p' requirements.txt
  grep -E '^(summa|scipy|numpy|pytest|pytest-aiohttp|pytest-asyncio|iniconfig|pluggy)==' requirements.txt
} > /tmp/ci-requirements.txt
python -m pip install -q -r /tmp/ci-requirements.txt
