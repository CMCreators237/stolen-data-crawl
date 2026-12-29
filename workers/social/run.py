#!/usr/bin/env python3
import os, sys, json, time, subprocess, traceback, threading, signal
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts"))
import common as c
import submit
import vpn
import crawl_giveaways
import crawl_living
import crawl_telegram

CACHE = "/tmp/raw/social"
OUTDIR = os.path.join(c.ROOT, "out", "social")

def counts():
    recs = c.read_jsonl(os.path.join(OUTDIR, "records.jsonl"))
    by = {}
    val = 0.0
    for r in recs:
        by[r["category"]] = by.get(r["category"], 0) + 1
        val += float(r.get("estimated_value_usd", 0))
    return len(recs), by, round(val, 2)

class _CollectTimeout(Exception):
    pass

def _alarm_handler(signum, frame):
    raise _CollectTimeout("collector timeout")

def with_timeout(sec, fn, *a, **kw):
    old = signal.signal(signal.SIGALRM, _alarm_handler)
    signal.alarm(int(sec))
    try:
        return fn(*a, **kw)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)

def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=int, default=3600)
    ap.add_argument("--branch", default="w/social")
    ap.add_argument("--campaign", default="")
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    os.makedirs(os.path.join(OUTDIR, "evidence"), exist_ok=True)
    os.makedirs(os.path.join(OUTDIR, "social-out", "sessions"), exist_ok=True)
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
    state.update({"worker": "social", "campaign_id": args.campaign or c.campaign().get("campaign_id"), "started_at": started_at, "end_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(end_epoch)), "resume": args.resume, "role": "social_accounts+scrape"})
    try:
        v = vpn.connect_worker("social", os.path.join(OUTDIR, "ip-locations.json"), allow_fallback=True)
    except Exception as e:
        v = {"label": "runner", "health": "vpn_error", "error": str(e)[:300], "vpn_fallback": True}
    state["initial_vpn"] = {"label": v.get("label"), "egress_ip": v.get("egress_ip"), "country": (v.get("geo") or {}).get("country"), "health": v.get("health"), "vpn_fallback": v.get("vpn_fallback", False)}
    c.write_json(state_path, state)
    stop_push = threading.Event()
    def bg_push():
        first = True
        while not stop_push.wait(25 if first else 180):
            first = False
            try:
                count, by, val = counts()
                elapsed = int(time.time() - start_epoch)
                c.write_json(os.path.join(OUTDIR, "heartbeat.json"), {"worker": "social", "updated_at": c.now_iso(), "elapsed_sec": elapsed, "records": count, "by_category": by, "value_usd": val, "phase": "social", "vpn": state.get("initial_vpn")})
                c.git_push("social", "social: heartbeat %d records $%s at T+%ds" % (count, val, elapsed), ["out/social"], branch="w/social", retries=2)
            except Exception:
                pass
    threading.Thread(target=bg_push, daemon=True).start()
    # Start Playwright social accounts in background
    env = dict(os.environ)
    env["SOCIAL_DURATION_SEC"] = str(max(300, int(end_epoch - time.time() - 240)))
    node_log = open(os.path.join(OUTDIR, "evidence", "social_accounts.log"), "w", encoding="utf-8")
    node = subprocess.Popen(["node", "scripts/social_accounts.mjs"], cwd=c.ROOT, env=env, stdout=node_log, stderr=subprocess.STDOUT)
    state["node_pid"] = node.pid
    c.write_json(state_path, state)

    last_push = time.time(); last_dir = 0; freeze = False; errors = []; phase_done = {"give": False, "living": False}; iteration = 0
    while time.time() < end_epoch and not freeze:
        iteration += 1
        count, by, val = counts()
        elapsed = int(time.time() - start_epoch)
        node_alive = (node.poll() is None)
        state.update({"last_tick_at": c.now_iso(), "elapsed_sec": elapsed, "records": count, "by_category": by, "value_usd": val, "node_alive": node_alive, "node_exit": node.poll(), "errors": errors, "iterations": iteration})
        c.write_json(state_path, state)
        c.write_json(os.path.join(OUTDIR, "heartbeat.json"), {"worker": "social", "updated_at": c.now_iso(), "elapsed_sec": elapsed, "records": count, "by_category": by, "value_usd": val, "phase": "social", "node_alive": node_alive, "vpn": state.get("initial_vpn")})
        # living fullz first (fast QLever/Wikidata), bounded timeout
        if by.get("living_fullz", 0) < 40 and not phase_done["living"]:
            try:
                recs = with_timeout(150, crawl_living.collect_living, "social", 1990, limit=45)
                added = crawl_living.submit_records("social", recs, limit=45)
                if added == 0:
                    phase_done["living"] = True
            except Exception as e:
                errors.append({"at": c.now_iso(), "error": "living: " + (str(e) + " " + traceback.format_exc()[:150])[:300]})
                errors = errors[-10:]
                phase_done["living"] = True
        count, by, val = counts()
        if by.get("giveaway_contact", 0) < 42 and not phase_done["give"]:
            try:
                recs = with_timeout(220, crawl_giveaways.collect_giveaways, "social", "social", limit=50, cache_dir=CACHE)
                added = crawl_giveaways.submit_giveaways("social", recs, limit=50)
                if added == 0:
                    phase_done["give"] = True
            except Exception as e:
                errors.append({"at": c.now_iso(), "error": "give: " + (str(e) + " " + traceback.format_exc()[:150])[:300]})
                errors = errors[-10:]
                phase_done["give"] = True
        count, by, val = counts()
        if count < 130:
            try:
                recs = with_timeout(120, crawl_telegram.collect, "social", limit=40, cache_dir=CACHE)
                crawl_telegram.submit_records("social", recs, limit=40)
            except Exception as e:
                errors.append({"at": c.now_iso(), "error": "telegram: " + (str(e) + " " + traceback.format_exc()[:150])[:300]})
                errors = errors[-10:]
        count, by, val = counts()
        elapsed = int(time.time() - start_epoch)
        node_alive = (node.poll() is None)
        state.update({"last_tick_at": c.now_iso(), "elapsed_sec": elapsed, "records": count, "by_category": by, "value_usd": val, "node_alive": node_alive, "node_exit": node.poll(), "errors": errors, "iterations": iteration})
        c.write_json(state_path, state)
        c.write_json(os.path.join(OUTDIR, "heartbeat.json"), {"worker": "social", "updated_at": c.now_iso(), "elapsed_sec": elapsed, "records": count, "by_category": by, "value_usd": val, "phase": "social", "node_alive": node_alive, "vpn": state.get("initial_vpn")})
        if time.time() - last_dir > 150:
            last_dir = time.time()
            try:
                d = c.read_directive("social")
                if d:
                    state["directive"] = d
                    if d.get("freeze") or d.get("mode") == "freeze":
                        freeze = True
                        break
            except Exception:
                pass
        if time.time() - last_push >= 180:
            last_push = time.time()
            try:
                ok = c.git_push("social", "social: checkpoint %d records $%s at T+%ds (accounts node_alive=%s)" % (count, val, elapsed, node_alive), ["out/social"], branch="w/social", retries=3)
                state["last_push_ok"] = ok; state["last_push_at"] = c.now_iso(); c.write_json(state_path, state)
            except Exception:
                pass
        time.sleep(5)
    # stop node if still running near deadline
    if node.poll() is None:
        try:
            node.wait(timeout=150)
        except Exception:
            try: node.terminate()
            except Exception: pass
            try: node.wait(timeout=15)
            except Exception: node.kill()
    try: node_log.close()
    except Exception: pass
    stop_push.set()
    count, by, val = counts()
    state.update({"finished_at": c.now_iso(), "final_records": count, "final_by_category": by, "final_value_usd": val, "node_exit": node.poll()})
    c.write_json(state_path, state)
    c.write_json(os.path.join(OUTDIR, "heartbeat.json"), {"worker": "social", "updated_at": c.now_iso(), "records": count, "by_category": by, "value_usd": val, "phase": "finished", "finished_at": c.now_iso(), "vpn": state.get("initial_vpn")})
    for _ in range(4):
        if c.git_push("social", "social: final flush %d records $%s" % (count, val), ["out/social"], branch="w/social", retries=3):
            break
        time.sleep(3)
    print(json.dumps({"worker": "social", "records": count, "value_usd": val, "by_category": by, "finished_at": state["finished_at"]}))

if __name__ == "__main__":
    main()
