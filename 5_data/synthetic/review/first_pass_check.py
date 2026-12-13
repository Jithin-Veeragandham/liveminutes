"""Automatic first pass over the synthetic gold: flags candidate problems for a person to decide."""
import json, re, sys, collections
SYN = sys.argv[1]
STOP = set("the a an and or to of for in on at by with from it its this that these those be is are was were will would can could "
           "should shall may might do does did done have has had i you he she we they them his her their our your my me us "
           "next meeting team about into up out as so if then than also just all any each some more most other own same "
           "before after over under again by get make take send ask check look work".split())


def words(t):
    return {w for w in re.findall(r"[a-z0-9]+", t.lower()) if w not in STOP and len(w) > 2}


def stem(w):
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) > len(suf) + 3:
            return w[: -len(suf)]
    return w


sp = json.load(open(f"{SYN}/data/splits/synthetic_splits.json"))["series"]
order = {"test": 0, "dev": 1, "train": 2}
idx = sorted(json.load(open(f"{SYN}/data/raw/index.json")), key=lambda x: (order[sp[x["series_id"]]["split"]], x["meeting_id"]))
out = {}
for x in idx:
    m = json.load(open(f"{SYN}/data/raw/{x['file']}"))
    mid = m["meeting_id"]
    seg = {s["id"]: s for s in m["segments"]}
    order_ids = [s["id"] for s in m["segments"]]
    who = {p["label"]: p for p in m["participants"]}
    absent = {p["label"] for p in m["participants"] if p["status"] != "present"}
    flags = []
    for a in m["action_items"]:
        aid = a["id"].split(".")[-1]
        hist = a["history"]
        owners = [h["owner"] for h in hist if h.get("owner")]
        if a["status"] != "dropped" and owners and owners[-1] != a["owner"]:
            flags.append((aid, "owner", f"gold owner {a['owner']} but last history owner {owners[-1]}"))
        if a["status"] == "dropped" and not any(h["event"] == "dropped" for h in hist):
            flags.append((aid, "status", "status dropped but no drop event"))
        if any(h["event"] == "dropped" for h in hist) and a["status"] != "dropped":
            flags.append((aid, "status", f"has a drop event but status {a['status']}"))
        for h in hist:
            s = seg.get(h["segment"])
            if s is None:
                flags.append((aid, "evidence", f"segment {h['segment']} missing")); continue
            if h.get("by") and s["speaker"] != h["by"]:
                flags.append((aid, "speaker", f"{h['event']} by {h['by']} but {h['segment'].split('.')[-1]} is said by {s['speaker']}"))
            if h["event"] == "accepted" and h.get("by") in absent:
                flags.append((aid, "absent", f"absent {h['by']} 'accepts' at {h['segment'].split('.')[-1]}"))
        if a["owner"] in absent and a["status"] == "active" and not a.get("owner_unclear"):
            pass  # expected for absent-owner cases; reported separately below
        # does the evidence (plus one line either side) support the description?
        ctx = ""
        for sid in a["evidence_segments"]:
            if sid in seg:
                i = order_ids.index(sid)
                ctx += " " + " ".join(seg[j]["text"] for j in order_ids[max(0, i - 1): i + 2])
        dw = {stem(w) for w in words(a["description"])}
        cw = {stem(w) for w in words(ctx)}
        cov = len(dw & cw) / len(dw) if dw else 1.0
        if cov < 0.25:
            flags.append((aid, "support", f"only {cov:.0%} of the task's words appear near its evidence lines"))
    # absent people: does the abstract say so?
    abstract = " ".join(m["summary"]["abstract"]) if isinstance(m["summary"]["abstract"], list) else m["summary"]["abstract"]
    tags = [e["scenario_id"] for e in m["edge_cases"]]
    if absent and not re.search(r"absent|not (at|in|present)|missing|away|out sick|wasn't|was not there|couldn't make|unable to attend|off sick|on leave|isn't here|not here", abstract.lower()):
        flags.append(("abstract", "absent", f"{', '.join(who[l]['name'] for l in absent)} absent, but the abstract never says so"))
    if any("ABSENT" in t for t in tags) and not absent:
        flags.append(("tags", "absent", "tagged with an absent case but every participant is present"))
    for e in m["edge_cases"]:
        missing = [s for s in e["segments"] if s not in seg]
        if missing:
            flags.append(("tags", "segments", f"{e['scenario_id']}: tagged segments missing {missing}"))
    out[mid] = {"split": sp[x["series_id"]]["split"], "tags": tags, "n_items": len(m["action_items"]),
                "absent": [who[l]["name"] for l in absent], "flags": flags}
json.dump(out, open("flags.json", "w"), indent=1)
c = collections.Counter(f[1] for v in out.values() for f in v["flags"])
print("meetings with flags:", sum(1 for v in out.values() if v["flags"]), "of", len(out), dict(c))
