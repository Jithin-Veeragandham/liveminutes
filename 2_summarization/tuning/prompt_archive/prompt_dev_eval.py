"""Small paired comparison (dev split only) of LLM prompt variants on a fixed set of dev meetings, reusing each variant's call cache.

    .venv/bin/python 2_summarization/tuning/prompt_archive/prompt_dev_eval.py ami 4 v0 cap band detail ledger        # first 4 AMI dev meetings
    .venv/bin/python 2_summarization/tuning/prompt_archive/prompt_dev_eval.py synthetic pick v0 band detail ledger   # 10 synthetic dev meetings (a, c of each series)
    .venv/bin/python 2_summarization/tuning/prompt_archive/prompt_dev_eval.py ami pick v0 band cap_p75               # 8 AMI dev meetings (a, c of the other 4 teams)

Each variant's prompt comes from variants.py (archived); "ledger" also needs the Notes.key_facts field and its
schema, which were removed from the pipeline: rerun it at commit 967345d.
Writes <variant dir>/small_<dataset>.json: per meeting summary, ROUGE, BERTScore. Stops a variant on an LLM error
(e.g. quota) without losing the calls already cached.
"""
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.chdir(REPO)
for f in ["2_summarization", "5_data/ami", "6_evaluation/summarization"]:
    sys.path.insert(0, os.path.join(REPO, f))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run  # noqa: E402
import variants  # noqa: E402
import settings  # noqa: E402
from datasets import DATASETS  # noqa: E402
from llm.providers import LLMError  # noqa: E402
from metrics import bertscore, rouge_all  # noqa: E402

ROOT = os.path.join(REPO, "2_summarization/tuning/results/prompt_dev")


def pick_meetings(ds, which):
    if which == "pick" and ds.name == "ami":   # meetings a and c of every dev team except the first (ES2003)
        dev = ds.meetings("dev")
        return [m for m in dev if not m.id.startswith("ES2003") and m.id[-1] in "ac"]
    if which == "pick":
        series = json.load(open(ds.split_file))["series"]
        ids = [s["meetings"][i] for s in series.values() if s["split"] == "dev" for i in (0, 2)]
        return [ds.load(m) for m in ids]
    return ds.meetings("dev")[:int(which)]


# The summarizer with an archived prompt: the pipeline's model, then that variant's system prompt swapped in.
# Length: "length_stat" from the params file (median, p75; v0 used the mean), range = 25th-75th percentile.
def make_model(ds, v):
    params = run.load_params(f"2_summarization/tuning/prompt_archive/params/{v}.json", "recursive")
    model, cfg = run.make_model("llm", ds, "recursive", no_wait=True, params=params)
    stats = ds.train_summary_stats()
    cfg["summary_words"] = stats[params["length_stat"]] if "length_stat" in params else ds.train_summary_words()
    model.system = variants.system_prompt(params["prompt"], cfg)
    return model, cfg


def main():
    name, which, variants = sys.argv[1], sys.argv[2], sys.argv[3:]
    ds = DATASETS[name]()
    meetings = pick_meetings(ds, which)
    for v in variants:
        out_path = os.path.join(ROOT, v, f"small_{name}.json")
        done = json.load(open(out_path)) if os.path.exists(out_path) else {}
        if v == "ledger":
            sys.exit("ledger needs the key_facts field removed from the pipeline: rerun it at commit 967345d")
        model, cfg = make_model(ds, v)
        run.add_llm_cache(model, os.path.join(ROOT, v, "llm_cache.jsonl"))
        for m in meetings:
            if m.id in done:
                continue
            try:
                summary = model.summarize(m.lines)
            except LLMError as e:
                print(f"{v} {m.id}: LLM error, stopping this variant: {e}")
                break
            done[m.id] = {"summary": summary, "words": len(summary.split()), **rouge_all(m.reference, summary)}
            json.dump(done, open(out_path, "w"), indent=1)
        print(f"{v}: {len(done)}/{len(meetings)} meetings, calls {model.provider.usage['calls']} new, "
              f"{model.provider.usage['cache_hits']} cached", flush=True)
    # BERTScore for every finished meeting that lacks it
    refs = {m.id: m.reference for m in meetings}
    for v in variants:
        out_path = os.path.join(ROOT, v, f"small_{name}.json")
        if not os.path.exists(out_path):
            continue
        done = json.load(open(out_path))
        todo = [m for m in done if "bertscore_f1" not in done[m] and m in refs]
        if todo:
            f1 = bertscore([refs[m] for m in todo], [done[m]["summary"] for m in todo], settings.BERTSCORE)
            for m, f in zip(todo, f1):
                done[m]["bertscore_f1"] = float(f)
            json.dump(done, open(out_path, "w"), indent=1)


if __name__ == "__main__":
    main()
