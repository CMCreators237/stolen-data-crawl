#!/usr/bin/env python3
import os, sys, json, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c

def load_records(paths):
    recs = []
    for p in paths:
        recs.extend(c.read_jsonl(p))
    return recs

def validate_all(recs):
    errors = []
    seen_ids = {}
    seen_keys = {}
    dups = []
    for i, r in enumerate(recs):
        errs = c.validate_record(r)
        if errs:
            errors.append({"index": i, "id": r.get("id"), "errors": errs})
        rid = r.get("id")
        if rid in seen_ids:
            dups.append({"id": rid, "kind": "id", "first": seen_ids[rid], "second": i})
        seen_ids[rid] = i
        k = (r.get("category"), r.get("primary_key"))
        if k in seen_keys:
            dups.append({"key": str(k), "kind": "primary_key", "first": seen_keys[k], "second": i})
        seen_keys[k] = i
    return {"total": len(recs), "valid": len(recs) - len(errors), "invalid": len(errors), "duplicates": dups, "errors": errors[:100]}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    recs = load_records(args.paths)
    rep = validate_all(recs)
    print(json.dumps(rep, indent=2))

if __name__ == "__main__":
    main()
