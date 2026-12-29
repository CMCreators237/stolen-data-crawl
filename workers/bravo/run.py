#!/usr/bin/env python3
import os, sys, json, time, argparse
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts"))
import common as c
import submit
import worker_base
import crawl_pastes
import crawl_telegram
import crawl_blackhat
import crawl_giveaways
import crawl_living
import crawl_github

CACHE = "/tmp/raw/bravo"
FLAGS = {}

def collect_cycle(state):
    count, by, val = worker_base.worker_counts("bravo")
    # giveaways first (fast, reliable via PullPush)
    if by.get("giveaway_contact", 0) < 42 and not FLAGS.get("give_done"):
        recs = crawl_giveaways.collect_giveaways("bravo", "bravo", limit=50, cache_dir=CACHE)
        added = crawl_giveaways.submit_giveaways("bravo", recs, limit=50)
        if added == 0:
            FLAGS["give_done"] = True
        time.sleep(1)
    count, by, val = worker_base.worker_counts("bravo")
    if by.get("living_fullz", 0) < 42:
        recs = crawl_pastes.collect("bravo", limit=40, cache_dir=CACHE, state=state)
        crawl_pastes.submit_records("bravo", recs, limit=40)
        recs = crawl_telegram.collect("bravo", limit=30, cache_dir=CACHE)
        crawl_telegram.submit_records("bravo", recs, limit=30)
        count, by, val = worker_base.worker_counts("bravo")
        if by.get("living_fullz", 0) < 42:
            recs = crawl_living.collect_living("bravo", 1970, limit=45)
            crawl_living.submit_records("bravo", recs, limit=45)
    count, by, val = worker_base.worker_counts("bravo")
    if by.get("credential_log", 0) < 22:
        recs = crawl_blackhat.collect("bravo", limit=25, cache_dir=CACHE)
        crawl_blackhat.submit_records("bravo", recs, limit=25)
        count, by, val = worker_base.worker_counts("bravo")
        if by.get("credential_log", 0) < 22:
            qs = ["DB_PASSWORD filename:.env", "MAIL_PASSWORD filename:.env", "password= username= path:.env", "smtp_password filename:.env"]
            recs = crawl_github.collect("bravo", limit=25, state=state, cache_dir=CACHE, query_subset=qs)
            crawl_github.submit_records("bravo", recs, limit=25)
    time.sleep(2)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=int, default=3600)
    ap.add_argument("--branch", default="w/bravo")
    ap.add_argument("--campaign", default="")
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    worker_base.run_worker("bravo", collect_cycle, duration=args.duration, campaign_id=args.campaign or None, resume=args.resume)

if __name__ == "__main__":
    main()
