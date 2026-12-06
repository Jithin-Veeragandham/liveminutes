"""pytest setup for 1_ingestion's tests: import the bridge's modules (bridge, ui, ...) from 1_ingestion/."""

import os
import sys
from pathlib import Path

# Tests never call a real LLM, whatever the repo's .env says: with this provider the live notes are off
# (notes.LiveNotes reason "unknown LLM provider"), so pages show the sample data. Tests that need the notes pass
# their own fake provider (tests/test_notes.py, test_llm_ui.py).
os.environ["LIVEMINUTES_LLM_PROVIDER"] = "none"
# Same for the knowledge base: off, so the Ask panel shows the sample answers the existing tests expect.
# tests/test_knowledge.py turns it on for its own tests.
os.environ["LIVEMINUTES_KB"] = "0"
os.environ["LIVEMINUTES_KB_DEMO"] = "0"   # no demo meetings unless a test asks (test_knowledge.py)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
