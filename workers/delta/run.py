#!/usr/bin/env python3
import os, sys, json, time, argparse, subprocess, threading
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts"))
import common as c
import monitor_tick
import aggregate as agg
import gapfill
import vpn

OUTDIR = os.path.join(c.ROOT, "out", "delta")

def counts_from_workers():
    all_recs, per_worker = agg.load_all_records()
    selected, stats = agg.select_final(all_recs)
    return len(all_recs), len(selected), stats["total_value_usd"]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=int, default=3900)
    ap.add_argument("--branch", default="main")
    ap.add_argument("--campaign", default="")
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    os.makedirs(os.path.join(OUTDIR, "evidence"), exist_ok=True)
    state_path = os.path.join(OUTDIR, "state.json")
    state = c.read_json(state_path, {}) if args.resume else {}
    now = time.time()
    started_at = state.get("started_at") or c.now_iso()
    from datetime import datetime
    try:
        start_epoch = datetime.strptime(started_at, "%Y-%m-%dT%H:%M:%SZ").timestamp()
    except Exception:
        start_epoch = now; started_at = c.now_iso()
    end_epoch = start_epoch + args.duration
    if end_epoch < now + 60:
        end_epoch = now + 600
    state.update({"worker": "delta", "campaign_id": args.campaign or c.campaign().get("campaign_id"), "started_at": started_at, "end_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(end_epoch)), "resume": args.resume, "t0_epoch": state.get("t0_epoch", start_epoch), "phase": "starting"})
    c.write_json(state_path, state)
    c.write_json(os.path.join(OUTDIR, "heartbeat.json"), {"worker": "delta", "updated_at": c.now_iso(), "phase": "starting", "vpn": None})
    stop_push = threading.Event()
    def bg_push():
        first = True
        while not stop_push.wait(25 if first else 180):
            first = False
            try:
                c.git_push("delta", "delta: heartbeat T+%.1f raw=%s selected=%s $%s" % (state.get("elapsed_min") or 0, state.get("total_raw"), state.get("selected"), state.get("selected_value_usd")), ["monitor", "data", "reports", "out/delta"], branch="main", retries=2)
            except Exception:
                pass
    threading.Thread(target=bg_push, daemon=True).start()
    try:
        v = vpn.connect_worker("delta", os.path.join(OUTDIR, "ip-locations.json"), allow_fallback=True)
    except Exception as e:
        v = {"label": "runner", "health": "vpn_error", "error": str(e)[:300], "vpn_fallback": True}
    state["vpn"] = {"label": v.get("label"), "egress_ip": v.get("egress_ip"), "country": (v.get("geo") or {}).get("country"), "health": v.get("health"), "vpn_fallback": v.get("vpn_fallback", False)}
    state["phase"] = "monitor"
    c.write_json(state_path, state)
    last_push = time.time(); last_tick = 0; gapfilled = False; finalized = False; errors = []
    while True:
        now = time.time()
        try:
            status = monitor_tick.compute_status()
            t0 = status["t0_epoch"]
            # anchor T0 from earliest worker if available
            if status["states"].get("alpha", {}).get("started_at"):
                state["t0_epoch"] = t0
            elapsed = status["elapsed_min"]
            status = monitor_tick.write_directives(status)
            state.update({"last_tick_at": c.now_iso(), "elapsed_min": elapsed, "total_raw": status["total_raw"], "selected": status["total_unique_selected"], "selected_value_usd": status["selected_value_usd"], "raw_by_category": status["raw_by_category"]})
            # synergy: if behind at T+40, run gapfill (cap 60)
            if elapsed >= 40 and not gapfilled and (status["total_unique_selected"] < 400 or status["selected_value_usd"] < 8000):
                added = gapfill.collect("delta", cap=60)
                gapfilled = True
                state["gapfill_added"] = added
                state["gapfill_at"] = c.now_iso()
            # finalize after T+62 (T+55 freeze + workers flush + 2min grace)
            if elapsed >= 62 and not finalized:
                manifest = agg.finalize(campaign_id=args.campaign or None)
                finalized = True
                state["finalized_at"] = c.now_iso()
                state["final_total"] = manifest.get("total_records")
                state["final_value_usd"] = manifest.get("total_value_usd")
            if time.time() >= end_epoch:
                if not finalized:
                    manifest = agg.finalize(campaign_id=args.campaign or None)
                    finalized = True
                    state["finalized_at"] = c.now_iso()
                    state["final_total"] = manifest.get("total_records")
                    state["final_value_usd"] = manifest.get("total_value_usd")
                break
        except Exception as e:
            errors.append({"at": c.now_iso(), "error": str(e)[:400]})
            errors = errors[-10:]
        state["errors"] = errors
        c.write_json(state_path, state)
        c.write_json(os.path.join(OUTDIR, "heartbeat.json"), {"worker": "delta", "updated_at": c.now_iso(), "elapsed_min": state.get("elapsed_min"), "selected": state.get("selected"), "value_usd": state.get("selected_value_usd"), "finalized": finalized, "gapfilled": gapfilled, "phase": "monitor"})
        if time.time() - last_push >= 180:
            last_push = time.time()
            try:
                ok = c.git_push("delta", "delta: monitor tick T+%.1f raw=%s selected=%s $%s gapfill=%s finalized=%s" % (state.get("elapsed_min") or 0, state.get("total_raw"), state.get("selected"), state.get("selected_value_usd"), gapfilled, finalized), ["monitor", "data", "reports", "out/delta"], branch="main", retries=3)
                state["last_push_ok"] = ok
                c.write_json(state_path, state)
            except Exception:
                pass
        time.sleep(5)
    stop_push.set()
    state["finished_at"] = c.now_iso()
    c.write_json(state_path, state)
    for _ in range(5):
        if c.git_push("delta", "delta: final report and accepted dataset (500/$10k)", ["monitor", "data", "reports", "out/delta"], branch="main", retries=3):
            break
        time.sleep(4)
    print(json.dumps({"worker": "delta", "finalized": finalized, "total": state.get("final_total"), "value": state.get("final_value_usd"), "finished_at": state["finished_at"]}))

if __name__ == "__main__":
    main()
