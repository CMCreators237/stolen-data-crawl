#!/usr/bin/env python3
import os, sys, json, time, argparse
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts"))
import common as c
import submit
import worker_base
import crawl_github
import crawl_living
import crawl_telegram

CACHE = "/tmp/raw/alpha"
PHASE = {"first": True}

def collect_cycle(state):
    # 1) GitHub code search for creds/secrets/fullz
    recs = crawl_github.collect("alpha", limit=55, state=state, cache_dir=CACHE)
    crawl_github.submit_records("alpha", recs)
    count, by, val = worker_base.worker_counts("alpha")
    # 2) living fullz fallback (1960s window)
    if by.get("living_fullz", 0) < 45:
        recs = crawl_living.collect_living("alpha", 1960, limit=50)
        crawl_living.submit_records("alpha", recs, limit=50)
    # 3) telegram supplement for creds/secrets if needed
    count, by, val = worker_base.worker_counts("alpha")
    if by.get("credential_log", 0) < 110 or by.get("high_value_secret", 0) < 50:
        recs = crawl_telegram.collect("alpha", limit=30, cache_dir=CACHE)
        crawl_telegram.submit_records("alpha", recs, limit=30)
    time.sleep(1)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=int, default=3600)
    ap.add_argument("--branch", default="w/alpha")
    ap.add_argument("--campaign", default="")
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    worker_base.run_worker("alpha", collect_cycle, duration=args.duration, campaign_id=args.campaign or None, resume=args.resume)

if __name__ == "__main__":
    main()
