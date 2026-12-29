#!/usr/bin/env python3
"""Connect / rotate / verify the three FastVPN locations inside GitHub Actions."""
import os, sys, json, time, base64, argparse, subprocess, shutil
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c

VPN_DIR = "/tmp/stolen-vpn"

def sh(cmd, timeout=60, check=False):
    p = subprocess.run(cmd, shell=isinstance(cmd, str), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout)[-500:])
    return p

def curl_json(url, timeout=12):
    p = sh(["curl", "-4", "-sS", "--max-time", str(timeout), url], timeout=timeout + 5)
    if p.returncode != 0:
        return None
    try:
        return json.loads(p.stdout)
    except Exception:
        return None

def egress_info():
    for url in ["https://ipinfo.io/json", "https://ipinfo.io/"]:
        info = curl_json(url)
        if info and info.get("ip"):
            return info
    return None

def kill_current():
    pidfile = os.path.join(VPN_DIR, "openvpn.pid")
    if os.path.exists(pidfile):
        try:
            pid = open(pidfile).read().strip()
            if pid:
                sh(["sudo", "kill", pid], timeout=15)
        except Exception:
            pass
    sh("sudo pkill -f '/tmp/stolen-vpn/current.ovpn' || true", timeout=15)
    time.sleep(1.5)
    try:
        os.remove(pidfile)
    except Exception:
        pass

def load_profile(loc):
    secret_name = loc["secret"]
    b64 = os.environ.get(secret_name, "").strip()
    text = ""
    if b64:
        try:
            text = base64.b64decode(b64).decode("utf-8", "replace")
        except Exception:
            text = b64
    if not text:
        # local fallback for preflight
        base = "/home/eman/Documents/fastvpn"
        for key in ("profile", "profile_udp"):
            path = os.path.join(base, loc.get(key, ""))
            if os.path.exists(path):
                text = open(path, encoding="utf-8", errors="replace").read()
                break
    if not text:
        raise RuntimeError("no profile secret %s and no local profile" % secret_name)
    return text

def connect_location(loc, record_path=None, worker="", timeout=45):
    os.makedirs(VPN_DIR, exist_ok=True)
    kill_current()
    user = os.environ.get("FASTVPN_USER", "")
    password = os.environ.get("FASTVPN_PASS", "")
    profile = load_profile(loc)
    lines = profile.splitlines()
    out = []
    has_auth = False
    for line in lines:
        if line.strip().startswith("auth-user-pass"):
            out.append("auth-user-pass %s" % os.path.join(VPN_DIR, "auth.txt"))
            has_auth = True
        elif line.strip().startswith("remote ") and os.environ.get("VPN_FORCE_REMOTE"):
            continue
        else:
            out.append(line)
    if not has_auth:
        out.append("auth-user-pass %s" % os.path.join(VPN_DIR, "auth.txt"))
    if not any(l.strip().startswith("redirect-gateway") for l in out):
        out.append("redirect-gateway def1")
    if not any(l.strip().startswith("ping ") for l in out):
        out.append("ping 10")
        out.append("ping-restart 60")
    if os.environ.get("VPN_FORCE_REMOTE"):
        out.append("remote %s" % os.environ["VPN_FORCE_REMOTE"])
    cfg_path = os.path.join(VPN_DIR, "current.ovpn")
    auth_path = os.path.join(VPN_DIR, "auth.txt")
    with open(cfg_path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    os.chmod(cfg_path, 0o600)
    with open(auth_path, "w", encoding="utf-8") as f:
        f.write((user or "user") + "\n" + (password or "pass") + "\n")
    os.chmod(auth_path, 0o600)
    log_path = os.path.join(VPN_DIR, "openvpn.log")
    pid_path = os.path.join(VPN_DIR, "openvpn.pid")
    cmd = ["sudo", "openvpn", "--config", cfg_path, "--daemon", "--writepid", pid_path, "--log", log_path]
    p = sh(cmd, timeout=30)
    if p.returncode != 0:
        raise RuntimeError("openvpn start failed: " + (p.stderr or p.stdout)[-400:])
    sh(["sudo", "chmod", "644", log_path], timeout=10)
    start = time.time()
    info = None
    candidate_ips = []
    while time.time() - start < timeout:
        time.sleep(3)
        info = egress_info()
        if info and info.get("ip"):
            if info["ip"] not in candidate_ips:
                candidate_ips.append(info["ip"])
            country = str(info.get("country", "")).upper()
            # Wait until the exit is in expected country (tunnel up), or timeout
            if country == loc.get("country", "").upper():
                break
            # If IP changed but country mismatched, keep waiting a little for route settle
    health = "ok"
    fallback = False
    if not info or str(info.get("country", "")).upper() != loc.get("country", "").upper():
        health = "country_mismatch" if info else "failed"
    try:
        log_tail = open(log_path, encoding="utf-8", errors="replace").read()[-1000:] if os.path.exists(log_path) else ""
    except Exception:
        log_tail = ""
    entry = {
        "label": loc["label"], "secret": loc["secret"], "expected_country": loc.get("country"),
        "expected_city": loc.get("city"), "assigned_worker": worker or loc.get("assigned_worker", ""),
        "egress_ip": (info or {}).get("ip"), "geo": info or {}, "health": health,
        "vpn_fallback": fallback, "connected_at": c.now_iso(),
        "log_tail": log_tail,
    }
    if record_path:
        existing = c.read_json(record_path, {"locations": {}, "assignments": [], "vpn_fallback": False}) or {}
        existing.setdefault("locations", {})[loc["label"]] = entry
        existing.setdefault("assignments", []).append({"worker": worker or loc.get("assigned_worker", ""), "location": loc["label"], "egress_ip": entry["egress_ip"], "country": entry["geo"].get("country"), "at": c.now_iso()})
        if health != "ok":
            existing["vpn_fallback"] = True
        c.write_json(record_path, existing)
    return entry

def connect_worker(worker, record_path, allow_fallback=True):
    cfg = c.load_config("vpn.json")
    locs = cfg.get("locations", [])
    by_label = {l["label"]: l for l in locs}
    assignment = cfg.get("assignment", {})
    primary = assignment.get(worker)
    order = []
    if primary and primary in by_label:
        order.append(primary)
    for l in locs:
        if l["label"] not in order:
            order.append(l["label"])
    result = None
    for label in order:
        for attempt in range(2):
            try:
                result = connect_location(by_label[label], record_path, worker)
                if result.get("health") == "ok":
                    return result
            except Exception as e:
                result = {"label": label, "health": "error", "error": str(e)[:300], "vpn_fallback": False}
            time.sleep(2)
    # all failed: runner IP fallback
    kill_current()
    info = egress_info() or {}
    result = {"label": "runner", "health": "fallback_runner_ip", "egress_ip": info.get("ip"), "geo": info, "vpn_fallback": True, "connected_at": c.now_iso()}
    if record_path:
        existing = c.read_json(record_path, {"locations": {}, "assignments": [], "vpn_fallback": False}) or {}
        existing["vpn_fallback"] = True
        existing.setdefault("assignments", []).append({"worker": worker, "location": "runner", "egress_ip": info.get("ip"), "country": info.get("country"), "vpn_fallback": True, "at": c.now_iso()})
        c.write_json(record_path, existing)
    return result

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["connect", "rotate", "verify", "status"])
    ap.add_argument("--location", default="")
    ap.add_argument("--worker", default="")
    ap.add_argument("--record", default="")
    ap.add_argument("--allow-fallback", action="store_true")
    args = ap.parse_args()
    if args.action == "status":
        print(json.dumps(egress_info() or {}))
        return
    if args.action == "verify":
        info = egress_info() or {}
        print(json.dumps(info))
        return
    if args.worker and not args.location:
        res = connect_worker(args.worker, args.record, allow_fallback=args.allow_fallback)
        print(json.dumps(res))
        return 0 if (res.get("health") == "ok" or args.allow_fallback) else 1
    cfg = c.load_config("vpn.json")
    locs = {l["label"]: l for l in cfg.get("locations", [])}
    if args.location not in locs:
        print(json.dumps({"error": "unknown location", "location": args.location}))
        sys.exit(2)
    try:
        entry = connect_location(locs[args.location], args.record, args.worker)
    except Exception as e:
        print(json.dumps({"error": str(e)[:400], "location": args.location}))
        sys.exit(1)
    print(json.dumps(entry))
    sys.exit(0 if entry.get("health") == "ok" else 1)

if __name__ == "__main__":
    main()
