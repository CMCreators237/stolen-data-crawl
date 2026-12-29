#!/usr/bin/env python3
import os, sys, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c
import submit

YEARS = [2026, 2025, 2024, 2023, 2022, 2021, 2020]

def collect_deceased(worker="charlie", limit=160):
    out = []
    existing_keys = {(r.get("category"), r.get("primary_key")) for r in c.read_jsonl(os.path.join(c.ROOT, "out", worker, "records.jsonl"))}
    people = []
    for year in YEARS:
        if len(people) >= limit + 30:
            break
        try:
            ps = c.wiki_people(year, "deaths", limit=limit + 40)
        except Exception:
            ps = []
        for p in ps:
            if p["qid"] not in {x["qid"] for x in people}:
                people.append(p)
        time.sleep(0.4)
    for r in c.wiki_people_to_records(people, "deceased_identity", worker):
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
    ap.add_argument("--worker", default="charlie")
    ap.add_argument("--limit", type=int, default=120)
    args = ap.parse_args()
    recs = collect_deceased(args.worker, args.limit)
    print(json.dumps({"collected": len(recs), "submitted": submit_records(args.worker, recs)}))
