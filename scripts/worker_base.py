#!/usr/bin/env python3
import os, sys, json, time, traceback, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c
import vpn

def worker_counts(worker):
    recs = c.read_jsonl(os.path.join(c.ROOT, "out", worker, "records.jsonl"))
    by = {}
    val = 0.0
    for r in recs:
        by[r.get("category")] = by.get(r.get("category"), 0) + 1
        val += float(r.get("estimated_value_usd", 0))
    return len(recs), by, round(val, 2)

def run_worker(worker, collect_cycle, duration=3600, campaign_id=None, resume=False, start_delay=0):
    outdir = os.path.join(c.ROOT, "out", worker)
    os.makedirs(os.path.join(outdir, "evidence"), exist_ok=True)
    state_path = os.path.join(outdir, "state.json")
    hb_path = os.path.join(outdir, "heartbeat.json")
    state = c.read_json(state_path, {}) if resume else {}
    now = time.time()
    started_at = state.get("started_at") if state.get("started_at") else c.now_iso()
    try:
        from datetime import datetime
        start_epoch = datetime.strptime(started_at, "%Y-%m-%dT%H:%M:%SZ").timestamp()
    except Exception:
        start_epoch = now
        started_at = c.now_iso()
    end_epoch = start_epoch + duration
    if end_epoch < now + 60:
        end_epoch = now + 420
    if start_delay and not resume:
        time.sleep(min(start_delay, max(0, end_epoch - time.time() - 30)))
    state.update({
        "worker": worker, "campaign_id": campaign_id or c.campaign().get("campaign_id"),
        "started_at": started_at, "end_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(end_epoch)),
        "resume": bool(resume), "pid": os.getpid(), "phase": "starting",
    })
    c.write_json(state_path, state)
    c.write_json(hb_path, {"worker": worker, "updated_at": c.now_iso(), "elapsed_sec": 0, "records": 0, "phase": "starting", "vpn": None})
    stop_push = threading.Event()
    def push_loop():
        first = True
        while not stop_push.wait(30 if first else 180):
            first = False
            try:
                count, by, val = worker_counts(worker)
                elapsed = int(time.time() - start_epoch)
                c.write_json(hb_path, {"worker": worker, "updated_at": c.now_iso(), "elapsed_sec": elapsed, "records": count, "by_category": by, "value_usd": val, "vpn": state.get("vpn"), "phase": state.get("phase", "collect")})
                c.git_push(worker, "%s: heartbeat %d records $%s at T+%ds" % (worker, count, val, elapsed), ["out/" + worker], branch=("main" if worker == "delta" else "w/" + worker), retries=2)
            except Exception:
                pass
    t = threading.Thread(target=push_loop, daemon=True)
    t.start()
    # Connect FastVPN
    try:
        vpn_res = vpn.connect_worker(worker, os.path.join(outdir, "ip-locations.json"), allow_fallback=True)
    except Exception as e:
        vpn_res = {"label": "runner", "health": "vpn_error", "error": str(e)[:300], "vpn_fallback": True}
    state["vpn"] = {"label": vpn_res.get("label"), "egress_ip": vpn_res.get("egress_ip"), "country": (vpn_res.get("geo") or {}).get("country"), "health": vpn_res.get("health"), "vpn_fallback": vpn_res.get("vpn_fallback", False)}
    state["phase"] = "collect"
    c.write_json(state_path, state)
    last_push = time.time()
    last_directive = 0
    last_log = 0
    errors = []
    freeze = False
    iteration = 0
    while True:
        now = time.time()
        if now >= end_epoch or freeze:
            break
        iteration += 1
        try:
            collect_cycle(state)
        except Exception as e:
            errors.append({"at": c.now_iso(), "error": (str(e) + " " + traceback.format_exc()[:300])[:500]})
            errors = errors[-10:]
        count, by, val = worker_counts(worker)
        elapsed = int(now - start_epoch)
        state.update({"last_tick_at": c.now_iso(), "elapsed_sec": elapsed, "records": count, "by_category": by, "value_usd": val, "errors": errors, "iterations": iteration})
        c.write_json(state_path, state)
        c.write_json(hb_path, {"worker": worker, "updated_at": c.now_iso(), "elapsed_sec": elapsed, "records": count, "by_category": by, "value_usd": val, "vpn": state.get("vpn"), "phase": "collect"})
        # read directive every ~2 min
        if now - last_directive > 150:
            last_directive = now
            try:
                d = c.read_directive(worker)
                if d:
                    state["directive"] = d
                    if d.get("freeze") or d.get("mode") == "freeze":
                        # flush and stop new work
                        freeze = True
                        c.write_json(state_path, state)
                        break
            except Exception:
                pass
        # push every ~180s or near end
        if now - last_push >= 180:
            last_push = now
            try:
                ok = c.git_push(worker, "%s: checkpoint %d records $%s at T+%ds" % (worker, count, val, elapsed), ["out/" + worker], branch=("main" if worker == "delta" else "w/" + worker), retries=3)
                state["last_push_ok"] = ok
                state["last_push_at"] = c.now_iso()
                c.write_json(state_path, state)
            except Exception:
                pass
        time.sleep(2)
    stop_push.set()
    # final flush
    count, by, val = worker_counts(worker)
    state.update({"finished_at": c.now_iso(), "final_records": count, "final_by_category": by, "final_value_usd": val, "errors": errors})
    c.write_json(state_path, state)
    c.write_json(hb_path, {"worker": worker, "updated_at": c.now_iso(), "records": count, "by_category": by, "value_usd": val, "vpn": state.get("vpn"), "phase": "finished", "finished_at": c.now_iso()})
    for attempt in range(4):
        ok = c.git_push(worker, "%s: final flush %d records $%s" % (worker, count, val), ["out/" + worker], branch=("main" if worker == "delta" else "w/" + worker), retries=3)
        if ok:
            break
        time.sleep(3)
    print(json.dumps({"worker": worker, "records": count, "value_usd": val, "by_category": by, "vpn": state.get("vpn"), "finished_at": state["finished_at"]}))
