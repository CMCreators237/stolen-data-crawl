#!/usr/bin/env python3
import os, sys, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c
import submit

DECADES = {"alpha": 1960, "bravo": 1970, "charlie": 1980, "social": 1990, "delta": 1950}

def collect_living(worker="bravo", decade=None, limit=40):
    decade = decade if decade is not None else DECADES.get(worker, 1970)
    out = []
    existing_keys = {(r.get("category"), r.get("primary_key")) for r in c.read_jsonl(os.path.join(c.ROOT, "out", worker, "records.jsonl"))}
    people = []
    for year in range(decade, decade + 10):
        if len(people) >= limit + 30:
            break
        try:
            ps = c.wiki_people(year, "births", limit=limit + 30)
        except Exception:
            ps = []
        qs = {p["qid"] for p in people}
        for p in ps:
            if p["qid"] not in qs:
                people.append(p)
        time.sleep(0.3)
    for r in c.wiki_people_to_records(people, "living_fullz", worker):
        k = (r["category"], r["primary_key"])
        if k in existing_keys:
            continue
        existing_keys.add(k)
        out.append(r)
        if len(out) >= limit:
            return out[:limit]
    return out[:limit]

def submit_records(worker, records, limit=None):
    added = 0
    for r in records:
        if limit and added >= limit:
            break
        ok, errs = submit.submit_record(worker, r)
        if ok:
            added += 1
    return added

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", default="bravo")
    ap.add_argument("--decade", type=int, default=None)
    ap.add_argument("--limit", type=int, default=40)
    args = ap.parse_args()
    recs = collect_living(args.worker, args.decade, args.limit)
    print(json.dumps({"collected": len(recs), "submitted": submit_records(args.worker, recs)}))
