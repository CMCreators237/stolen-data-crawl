#!/usr/bin/env python3
import os, sys, json, time, argparse
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts"))
import common as c
import submit
import worker_base
import crawl_dead
import crawl_giveaways
import crawl_living

CACHE = "/tmp/raw/charlie"
FLAGS = {}

def collect_cycle(state):
    count, by, val = worker_base.worker_counts("charlie")
    if by.get("deceased_identity", 0) < 122 and not FLAGS.get("dead_done"):
        recs = crawl_dead.collect_deceased("charlie", limit=135)
        added = crawl_dead.submit_records("charlie", recs, limit=135)
        if added == 0 and recs:
            FLAGS["dead_done"] = True
        time.sleep(1)
    count, by, val = worker_base.worker_counts("charlie")
    if by.get("giveaway_contact", 0) < 22 and not FLAGS.get("give_done"):
        recs = crawl_giveaways.collect_giveaways("charlie", "charlie", limit=25, cache_dir=CACHE)
        added = crawl_giveaways.submit_giveaways("charlie", recs, limit=25)
        if added == 0 and recs:
            FLAGS["give_done"] = True
    count, by, val = worker_base.worker_counts("charlie")
    if by.get("living_fullz", 0) < 22 and not FLAGS.get("living_done"):
        recs = crawl_living.collect_living("charlie", 1980, limit=25)
        added = crawl_living.submit_records("charlie", recs, limit=25)
        if added == 0 and recs:
            FLAGS["living_done"] = True
    time.sleep(5)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=int, default=3600)
    ap.add_argument("--branch", default="w/charlie")
    ap.add_argument("--campaign", default="")
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    worker_base.run_worker("charlie", collect_cycle, duration=args.duration, campaign_id=args.campaign or None, resume=args.resume)

if __name__ == "__main__":
    main()
