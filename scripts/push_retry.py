#!/usr/bin/env python3
import os, sys, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", required=True)
    ap.add_argument("--message", default="")
    ap.add_argument("--paths", nargs="+", default=None)
    ap.add_argument("--branch", default="")
    ap.add_argument("--retries", type=int, default=5)
    args = ap.parse_args()
    worker = args.worker
    branch = args.branch or ("main" if worker == "delta" else "w/" + worker)
    paths = args.paths
    if not paths:
        if worker == "delta":
            paths = ["monitor", "data", "reports", "out/delta", "scripts", "config", "assets", "workers", "schema", "README.md", ".gitignore", ".github"]
        else:
            paths = ["out/" + worker]
    msg = args.message or ("%s: periodic checkpoint %s" % (worker, c.now_iso()))
    ok = c.git_push(worker, msg, paths, branch=branch, retries=args.retries)
    print("push_ok" if ok else "push_failed")
    sys.exit(0 if ok else 1)

if __name__ == "__main__":
    main()
