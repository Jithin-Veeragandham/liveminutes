# Prompt archive (Gemini prompt tuning, 2026-12-02/03)

The pipeline has **one** prompt: `SYSTEM` in [`2_summarization/llm/summarizer.py`](../../llm/summarizer.py). It is
the `band` variant below, chosen on dev and scored once on test. This folder keeps the prompts that lost, so the
experiment can be read and rerun. Nothing here is imported by the pipeline.

Results and reasoning: [`../README.md`, "Prompt tuning"](../README.md#prompt-tuning-gemini-live-mode).

| File | What |
|---|---|
| `variants.py` | Every prompt variant (`v0` = the Week 11 release prompt, `cap`, `band`, `keep`, `detail`, `caplight`, `capkeep`, `ledger`, `rolelist`) and `system_prompt(name, cfg)`, which builds each one |
| `params/*.json` | One params file per variant: live mode, 120 s updates, which prompt, which train-split length statistic |
| `prompt_dev_eval.py` | Small paired dev eval: the pipeline's summarizer with an archived prompt swapped in, on fixed dev meetings, each variant with its own call cache |
| `prompt_dev_table.py` | The comparison table from those results (meeting-by-meeting wins against `v0`, B slice) |

Results are in `2_summarization/tuning/results/prompt_dev/<variant>/small_{ami,synthetic}.json`.

```
.venv/bin/python 2_summarization/tuning/prompt_archive/prompt_dev_eval.py ami 4 v0 cap band       # first 4 AMI dev meetings
.venv/bin/python 2_summarization/tuning/prompt_archive/prompt_dev_eval.py ami pick v0 band cap_p75 # 8 more AMI dev meetings
.venv/bin/python 2_summarization/tuning/prompt_archive/prompt_dev_eval.py synthetic pick v0 band   # 10 synthetic dev meetings
.venv/bin/python 2_summarization/tuning/prompt_archive/prompt_dev_table.py v0 cap band caplight cap_p75 capkeep detail ledger
```

- The call caches (`llm_cache.jsonl`) are gitignored, so a rerun on a fresh clone calls Gemini: about 64 calls per
  variant for 4 AMI meetings, 105 for the 8 more, 46 for the 10 synthetic ones.
- Checked after archiving: every variant rebuilt here gives exactly the prompt text that was scored (its cached
  calls are all reused, 0 new calls).
- `ledger` also needs a `key_facts` field in the notes and the reply schema, which were removed from the pipeline.
  Rerun it at commit `967345d`, where all variants are still in `2_summarization/llm_summarizer.py` (its path then).

**`rolelist` (December 2026, not kept).** `band` plus one instruction: tasks are also handed out as a short list of
people near the end ("The Industrial Designer," then "the components design"), and each entry is a task for the
person it names. Tested on the whole dev split, 3 runs per prompt (seeds 42-44, `run.py --split dev`), at commits
`25553cd` (`band`) and `6527064` (`rolelist`); runs in `../results/dev_actions/<prompt>/seed<N>/`. Action-item F1 on
AMI dev (LLM judge matching) went down, 0.215 to 0.207, and Gemini listed fewer items (27.0 per run against 30.3), so
the pipeline keeps `band`. Synthetic dev F1 0.866 to 0.873; ROUGE-1 AMI 0.414 to 0.410, synthetic 0.482 to 0.490.
Details: [`docs/ACTION_ITEMS.md`](../../../docs/ACTION_ITEMS.md) section 9.
