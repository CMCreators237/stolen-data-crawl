#!/usr/bin/env python3
import os, sys, json, subprocess, time
from collections import Counter, defaultdict
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c
import aggregate as agg

def fetch_branches():
    subprocess.run(["git", "fetch", "origin", "+refs/heads/w/*:refs/remotes/origin/w/*", "--depth=1"], cwd=c.ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)
    subprocess.run(["git", "fetch", "origin", "main", "--depth=1"], cwd=c.ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)

def worker_state(worker):
    ref = "origin/main" if worker == "delta" else "origin/w/" + worker
    state = agg.read_ref_json(ref, "out/%s/state.json" % worker, {}) or {}
    hb = agg.read_ref_json(ref, "out/%s/heartbeat.json" % worker, {}) or {}
    return state, hb

def campaign_t0(states):
    starts = []
    for w, s in states.items():
        sa = s.get("started_at")
        if sa:
            try:
                from datetime import datetime
                starts.append(datetime.strptime(sa, "%Y-%m-%dT%H:%M:%SZ").timestamp())
            except Exception:
                pass
    return min(starts) if starts else time.time()

def compute_status():
    fetch_branches()
    all_recs, per_worker = agg.load_all_records()
    selected, stats = agg.select_final(all_recs)
    states = {}
    heartbeats = {}
    for w in ["alpha", "bravo", "charlie", "social", "delta"]:
        s, h = worker_state(w)
        states[w] = s
        heartbeats[w] = h
    t0 = campaign_t0({w: states[w] for w in ("alpha", "bravo", "charlie", "social")}) if any(states.get(w, {}).get("started_at") for w in ("alpha", "bravo", "charlie", "social")) else float(c.read_json(os.path.join(c.ROOT, "out", "delta", "state.json"), {}).get("t0_epoch", time.time()))
    elapsed = int(time.time() - t0)
    by_cat = Counter(r.get("category") for r in all_recs)
    val = sum(float(r.get("estimated_value_usd", 0)) for r in all_recs)
    return {
        "updated_at": c.now_iso(),
        "campaign_id": c.campaign().get("campaign_id"),
        "t0_epoch": t0,
        "elapsed_sec": elapsed,
        "elapsed_min": round(elapsed / 60, 1),
        "total_raw": len(all_recs),
        "total_unique_selected": len(selected),
        "total_value_usd": round(val, 2),
        "selected_value_usd": stats["total_value_usd"],
        "raw_by_category": dict(by_cat),
        "available_by_category": stats["available_by_category"],
        "selected_by_category": stats["selected_by_category"],
        "per_worker": {w: {"raw": len(recs), "value": round(sum(float(r.get("estimated_value_usd", 0)) for r in recs), 2), "categories": dict(Counter(r.get("category") for r in recs))} for w, recs in per_worker.items()},
        "states": states,
        "heartbeats": heartbeats,
        "gap_to_500": max(0, 500 - len(selected)),
        "gap_to_10k": max(0, 10000 - stats["total_value_usd"]),
        "directives": {},
    }

def write_directives(status):
    elapsed = status["elapsed_min"]
    t0 = status["t0_epoch"]
    quotas = c.campaign().get("worker_quotas", {})
    freeze = elapsed >= 55
    for w in ["alpha", "bravo", "charlie", "social"]:
        existing = c.read_json(os.path.join(c.ROOT, "monitor", "directives", "%s.json" % w), {}) or {}
        d = {
            "worker": w,
            "mode": "freeze" if freeze else "normal",
            "freeze": freeze,
            "quota_targets": quotas.get(w, {}),
            "priority_sources": existing.get("priority_sources", []),
            "new_seeds": existing.get("new_seeds", []),
            "notes": existing.get("notes", ""),
            "updated_at": c.now_iso(),
        }
        if elapsed < 10:
            d["notes"] = "Warm-up: confirm FastVPN egress and first accepted records; push every ~3 min."
        elif elapsed < 20:
            d["notes"] = "T+10 checkpoint: keep top-yield sources, drop low-yield after 5 errors; overlay-vpn retry on 403/429."
        elif elapsed < 30:
            d["notes"] = "T+20 checkpoint: push records; prioritize known high-yield seeds (Alpha .env/secrets, Bravo pastes/telegram/giveaways, Charlie Wikidata)."
        elif elapsed < 40:
            d["notes"] = "T+30 checkpoint: prioritize secrets/deceased/fullz if behind; keep giveaway effort bounded."
        elif elapsed < 50:
            d["notes"] = "T+40 checkpoint: Delta gapfill active; workers focus on remaining quota gaps and flush evidence."
        else:
            d["notes"] = "T+50: soft freeze low-yield sources; final flush expected by your 60-min end."
        c.write_json(os.path.join(c.ROOT, "monitor", "directives", "%s.json" % w), d)
        status["directives"][w] = d
    # delta directive / status
    delta_d = {"worker": "delta", "mode": "freeze" if freeze else "normal", "freeze": freeze, "updated_at": c.now_iso(), "notes": "Monitor/finalize: merge w/alpha,w/bravo,w/charlie,w/social + out/delta."}
    c.write_json(os.path.join(c.ROOT, "monitor", "directives", "delta.json"), delta_d)
    status["directives"]["delta"] = delta_d
    c.write_json(os.path.join(c.ROOT, "monitor", "status.json"), status)
    # append monitor log
    logp = os.path.join(c.ROOT, "reports", "monitor-log.md")
    os.makedirs(os.path.dirname(logp), exist_ok=True)
    if not os.path.exists(logp):
        with open(logp, "w", encoding="utf-8") as f:
            f.write("# Monitor log — %s\n\n" % c.campaign().get("campaign_id"))
    with open(logp, "a", encoding="utf-8") as f:
        f.write("## T+%.1f min (%s)\n\n" % (elapsed, status["updated_at"]))
        f.write("- raw=%d selected=%d value=$%s gap500=%d gap10k=$%s\n" % (status["total_raw"], status["total_unique_selected"], status["total_value_usd"], status["gap_to_500"], status["gap_to_10k"]))
        f.write("- per-worker: %s\n" % json.dumps({w: v["raw"] for w, v in status["per_worker"].items()}))
        f.write("- raw categories: %s\n" % json.dumps(status["raw_by_category"]))
        f.write("- heartbeats: %s\n\n" % json.dumps({w: (h.get("updated_at") if isinstance(h, dict) else None) for w, h in status["heartbeats"].items()}))
    return status
