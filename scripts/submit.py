#!/usr/bin/env python3
import os, sys, json, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c

def records_path(worker):
    return os.path.join(c.ROOT, "out", worker, "records.jsonl")

def submit_record(worker, rec):
    errs = c.validate_record(rec)
    if errs:
        return False, errs
    path = records_path(worker)
    existing = c.read_jsonl(path)
    ids = {r.get("id") for r in existing}
    keys = {(r.get("category"), r.get("primary_key")) for r in existing}
    if rec.get("id") in ids:
        return False, ["duplicate id"]
    if (rec.get("category"), rec.get("primary_key")) in keys:
        return False, ["duplicate primary_key"]
    c.append_jsonl(path, rec)
    return True, []

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", required=True)
    ap.add_argument("--input-json", default="")
    ap.add_argument("--stdin", action="store_true")
    ap.add_argument("--stats", action="store_true")
    args = ap.parse_args()
    if args.stats:
        recs = c.read_jsonl(records_path(args.worker))
        by = {}
        val = 0
        for r in recs:
            by[r["category"]] = by.get(r["category"], 0) + 1
            val += float(r.get("estimated_value_usd", 0))
        print(json.dumps({"worker": args.worker, "count": len(recs), "by_category": by, "value_usd": round(val, 2)}))
        return
    raw = sys.stdin.read() if args.stdin else open(args.input_json, encoding="utf-8").read()
    data = json.loads(raw)
    recs = data if isinstance(data, list) else [data]
    ok = 0
    errs = []
    for rec in recs:
        good, e = submit_record(args.worker, rec)
        if good:
            ok += 1
        else:
            errs.append({"id": rec.get("id"), "errors": e})
    print(json.dumps({"submitted": ok, "rejected": len(errs), "errors": errs[:10]}))

if __name__ == "__main__":
    main()
