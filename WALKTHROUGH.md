# Week 8 walkthrough: fixes

*Status (Dec 2026): at the Week 8 walkthrough the instructor found everything working as expected and asked for no fixes, so there were no fix commits and no walkthrough-v1 tag was needed. Later tags: week11-release and week13-demo.*

Fill this in **within 24 hours after the meeting** with the instructor. Commit each agreed fix on its own, then add a row with that commit's hash (`git log --oneline -1`). When every fix is in, tag the final commit and send the repo link + tag:

```bash
git tag walkthrough-v1
git push origin walkthrough-v1
```

## Fixes agreed in the meeting

| # | Fix | Commit |
|---|---|---|
| – | None: the instructor asked for no fixes; everything ran as expected | – |

## Submission checklist (from the assignment)

- [x] Instructor has read access to the repo: it was made public to give the professor access ([GOVERNANCE.md](docs/course/GOVERNANCE.md))
- [x] README states one command that runs the baseline on the smoke test ([README section 4](README.md#4-quick-start-fresh-clone-to-the-smoke-test-number))
- [x] Environment is a committed file: `.python-version` + pinned `requirements.txt`
- [x] Seeds are set in code that runs every time (top of `2_summarization/run.py`)
- [x] Data version recorded: `5_data/ami/MANIFEST.json` (source, retrieval date, hashes)
- [x] Split definition committed: `5_data/ami/ami_scenario_split.json` (AMI's official split)
- [x] Baseline result logged with commit hash, config and data hash: `6_evaluation/summarization/results/results_log.jsonl`
- [x] Smoke test runs in under 5 minutes, no GPU, no credentials (30 to 40 s the first time, mostly the data download; about 5 s after)
- [x] No secrets, credentials or restricted data in the repo or its history
- [x] Dataset licence in the repo: `5_data/ami/LICENSE_AMI.txt`
- [x] A teammate who didn't write the pipeline has cloned fresh and run the README command: Aatmaj Amol Salunke cloned fresh on Dec 13, 2026 at commit `3724949` and ran the README command: 18 s (first run, with the 23 MB data download; 5 s the second time), output matched the README.
