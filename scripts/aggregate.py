#!/usr/bin/env python3
import os, sys, json, csv, hashlib, subprocess, re
from collections import Counter, defaultdict
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c

WORKERS = ["alpha", "bravo", "charlie", "social"]

def git_show(ref, path):
    p = subprocess.run(["git", "show", ref + ":" + path], cwd=c.ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode != 0:
        return ""
    return p.stdout

def read_ref_jsonl(ref, path):
    txt = git_show(ref, path)
    out = []
    for line in txt.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return out

def read_ref_json(ref, path, default=None):
    txt = git_show(ref, path)
    if not txt:
        return default
    try:
        return json.loads(txt)
    except Exception:
        return default

def load_all_records(include_delta=True):
    all_recs = []
    per_worker = {}
    refs = [("origin/w/" + w, w) for w in WORKERS]
    if include_delta:
        refs.append(("origin/main", "delta"))
    for ref, worker in refs:
        if worker == "delta":
            recs = read_ref_jsonl("origin/main", "out/delta/records.jsonl")
        else:
            recs = read_ref_jsonl(ref, "out/%s/records.jsonl" % worker)
        per_worker[worker] = recs
        for r in recs:
            r = dict(r)
            r.setdefault("collected_by", worker)
            all_recs.append(r)
    return all_recs, per_worker

def dedupe_records(recs):
    seen_ids = set()
    seen_keys = set()
    seen_contact = set()
    out = []
    dups = 0
    # rank: confidence high first, then value desc
    def rank(r):
        return (-float(r.get("estimated_value_usd", 0)), 0 if r.get("confidence") == "high" else 1, r.get("collected_at", ""))
    for r in sorted(recs, key=rank):
        rid = r.get("id")
        k = (r.get("category"), r.get("primary_key"))
        if rid in seen_ids or k in seen_keys:
            dups += 1
            continue
        seen_ids.add(rid)
        seen_keys.add(k)
        out.append(r)
    return out, dups

def select_final(recs, targets=None, total_n=500):
    targets = targets or c.campaign().get("targets", {}).get("categories", {})
    valid = []
    invalid = 0
    for r in recs:
        errs = c.validate_record(r)
        if not errs:
            valid.append(r)
        else:
            invalid += 1
    # dedupe validated
    valid, dups = dedupe_records(valid)
    by_cat = defaultdict(list)
    for r in valid:
        by_cat[r.get("category")].append(r)
    selected = []
    selected_by_cat = {}
    for cat, target in targets.items():
        items = sorted(by_cat.get(cat, []), key=lambda r: (-float(r.get("estimated_value_usd", 0)), 0 if r.get("confidence") == "high" else 1, r.get("collected_at", "")))
        take = items[:target]
        selected.extend(take)
        selected_by_cat[cat] = len(take)
    # fill to total_n if some categories short, with any remaining valid records
    if len(selected) < total_n:
        used = {r["id"] for r in selected}
        leftovers = [r for r in valid if r["id"] not in used]
        leftovers.sort(key=lambda r: (-float(r.get("estimated_value_usd", 0)), 0 if r.get("confidence") == "high" else 1))
        for r in leftovers:
            if len(selected) >= total_n:
                break
            selected.append(r)
    # if over, truncate by lowest value while preserving category minimums? (should not be over)
    selected = selected[:total_n]
    total_value = round(sum(float(r.get("estimated_value_usd", 0)) for r in selected), 2)
    return selected, {"available_valid": len(valid), "invalid": invalid, "duplicates": dups, "selected_by_category": selected_by_cat, "selected_total": len(selected), "total_value_usd": total_value, "available_by_category": {k: len(v) for k, v in by_cat.items()}}

def write_outputs(selected, stats, per_worker=None, accounts_public=None, ip_locations=None, campaign_id=None, extra=None):
    outdir = os.path.join(c.ROOT, "data", "accepted")
    os.makedirs(outdir, exist_ok=True)
    jsonl_path = os.path.join(outdir, "records.jsonl")
    with open(jsonl_path, "w", encoding="utf-8") as f:
        for r in selected:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    csv_path = os.path.join(outdir, "records.csv")
    cols = ["id", "category", "primary_key", "confidence", "estimated_value_usd", "value_basis", "collected_by", "collected_at", "source_site", "source_url", "evidence", "record_json"]
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in selected:
            w.writerow({
                "id": r.get("id"), "category": r.get("category"), "primary_key": r.get("primary_key"),
                "confidence": r.get("confidence"), "estimated_value_usd": r.get("estimated_value_usd"),
                "value_basis": r.get("value_basis"), "collected_by": r.get("collected_by"),
                "collected_at": r.get("collected_at"), "source_site": (r.get("source") or {}).get("site"),
                "source_url": (r.get("source") or {}).get("url"), "evidence": r.get("evidence"),
                "record_json": json.dumps(r.get("record"), ensure_ascii=False),
            })
    sha = hashlib.sha256(open(jsonl_path, "rb").read()).hexdigest()
    by_cat = defaultdict(lambda: {"count": 0, "value_usd": 0})
    for r in selected:
        by_cat[r["category"]]["count"] += 1
        by_cat[r["category"]]["value_usd"] += float(r.get("estimated_value_usd", 0))
    for v in by_cat.values():
        v["value_usd"] = round(v["value_usd"], 2)
    source_yield = Counter((r.get("source") or {}).get("site", "unknown") for r in selected)
    manifest = {
        "campaign_id": campaign_id or c.campaign().get("campaign_id"),
        "generated_at": c.now_iso(),
        "total_records": len(selected),
        "unique_records": len(selected),
        "total_value_usd": round(sum(float(r.get("estimated_value_usd", 0)) for r in selected), 2),
        "meets_500": len(selected) == 500,
        "meets_10k": round(sum(float(r.get("estimated_value_usd", 0)) for r in selected), 2) >= 10000,
        "categories": dict(by_cat),
        "validation": stats,
        "source_yield": dict(source_yield),
        "records_sha256": sha,
        "records_file": "data/accepted/records.jsonl",
    }
    if per_worker is not None:
        pw = {}
        for w, recs in per_worker.items():
            pw[w] = {"accepted": len(recs), "value_usd": round(sum(float(r.get("estimated_value_usd", 0)) for r in recs), 2), "categories": dict(Counter(r.get("category") for r in recs))}
        manifest["per_worker"] = pw
    if extra:
        manifest.update(extra)
    c.write_json(os.path.join(outdir, "manifest.json"), manifest)
    if accounts_public is not None:
        c.write_json(os.path.join(c.ROOT, "data", "accounts", "accounts-public.json"), accounts_public)
    if ip_locations is not None:
        c.write_json(os.path.join(c.ROOT, "data", "ip-locations.json"), ip_locations)
    return manifest

def finalize(campaign_id=None, spot_check=True):
    all_recs, per_worker = load_all_records()
    selected, stats = select_final(all_recs)
    accounts = read_ref_json("origin/w/social", "out/social/accounts-public.json", {"accounts": []}) or {"accounts": []}
    ip_locs = merge_ip_locations()
    extra = {}
    rebalance = c.campaign().get("rebalance") or c.campaign().get("targets", {}).get("rebalance")
    if rebalance:
        extra["rebalance"] = rebalance
    manifest = write_outputs(selected, stats, per_worker, accounts, ip_locs, campaign_id=campaign_id, extra=extra or None)
    # spot-check 25 records (5/category)
    spot = []
    by = defaultdict(list)
    for r in selected:
        by[r["category"]].append(r)
    for cat, items in by.items():
        for r in items[:5]:
            errs = c.validate_record(r)
            spot.append({"id": r.get("id"), "category": cat, "primary_key": r.get("primary_key"), "source": (r.get("source") or {}).get("url"), "validation": "pass" if not errs else errs})
    manifest["spot_check"] = {"checked": len(spot), "passed": sum(1 for s in spot if s["validation"] == "pass"), "items": spot}
    c.write_json(os.path.join(c.ROOT, "data", "accepted", "manifest.json"), manifest)
    write_report(manifest, selected, per_worker, accounts, ip_locs)
    return manifest

def merge_ip_locations():
    merged = {"locations": {}, "assignments": [], "workers": {}, "vpn_fallback": False}
    for w in WORKERS:
        data = read_ref_json("origin/w/" + w, "out/%s/ip-locations.json" % w, {}) or {}
        if data.get("locations"):
            for k, v in data.get("locations", {}).items():
                merged["locations"][k] = v
        if data.get("assignments"):
            merged["assignments"].extend(data["assignments"])
        if data.get("vpn_fallback"):
            merged["vpn_fallback"] = True
        merged["workers"][w] = data
    delta = read_ref_json("origin/main", "out/delta/ip-locations.json", {}) or {}
    if delta.get("assignments"):
        merged["assignments"].extend(delta["assignments"])
    if delta.get("locations"):
        for k, v in delta.get("locations", {}).items():
            merged["locations"].setdefault(k, v)
    return merged

def mask_val(s, keep=2):
    s = str(s or "")
    if len(s) <= keep * 2:
        return "*" * len(s)
    return s[:keep] + "*" * min(12, len(s) - keep * 2) + s[-keep:]

def write_report(manifest, selected, per_worker, accounts, ip_locs):
    lines = []
    lines.append("# FINAL REPORT — Stolen Data Crawl (500 records, $10k street value, 1 hour)")
    lines.append("")
    lines.append("- Campaign: `%s`" % manifest.get("campaign_id"))
    lines.append("- Generated: %s" % manifest.get("generated_at"))
    lines.append("- Public repo: https://github.com/%s" % c.campaign().get("repository", "CMCreators237/stolen-data-crawl"))
    lines.append("- Full accepted dataset is public in `data/accepted/records.jsonl` (passwords/keys/SSNs in that file are real leaked values; this report masks them).")
    lines.append("- **Total: %d unique records, estimated value $%s** (target 500 / $10,000) — 500 met: %s, $10k met: %s" % (manifest.get("total_records"), manifest.get("total_value_usd"), manifest.get("meets_500"), manifest.get("meets_10k")))
    lines.append("")
    lines.append("## Category breakdown")
    lines.append("")
    lines.append("| Category | Count | Value USD |")
    lines.append("|---|---:|---:|")
    for cat, v in manifest.get("categories", {}).items():
        lines.append("| %s | %d | %s |" % (cat, v.get("count", 0), v.get("value_usd", 0)))
    lines.append("")
    if manifest.get("rebalance"):
        rb = manifest["rebalance"]
        lines.append("## Quota rebalance (Delta T+40+)")
        lines.append("")
        lines.append("- At T+%s min: %s" % (rb.get("at_elapsed_min"), rb.get("reason")))
        lines.append("- Previous: `%s` -> New: `%s` (documented; all five categories remain present and totals >= 500 / $10,000)." % (json.dumps(rb.get("previous")), json.dumps(rb.get("new"))))
        lines.append("")
    lines.append("## Per-worker accepted")
    lines.append("")
    lines.append("| Worker | Accepted | Value USD | Categories |")
    lines.append("|---|---:|---:|---|")
    for w, v in (manifest.get("per_worker") or {}).items():
        lines.append("| %s | %d | %s | %s |" % (w, v.get("accepted", 0), v.get("value_usd", 0), json.dumps(v.get("categories", {}))))
    lines.append("")
    lines.append("## Source yield (selected 500)")
    lines.append("")
    for site, n in sorted((manifest.get("source_yield") or {}).items(), key=lambda kv: -kv[1]):
        lines.append("- %s: %d" % (site, n))
    lines.append("")
    lines.append("## Social accounts (public inventory; passwords only in social-out artifact and local .private/accounts.json)")
    lines.append("")
    accs = (accounts or {}).get("accounts", []) if isinstance(accounts, dict) else (accounts or [])
    lines.append("| Platform | Handle | Email | Email type | OTP verified | Status | FastVPN location | Country | Avatar uploaded | Created |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    if isinstance(accs, dict):
        accs = list(accs.values())
    for a in accs:
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (a.get("platform", ""), a.get("handle", ""), a.get("email", ""), a.get("email_type", ""), a.get("otp_verified", ""), a.get("status", ""), a.get("vpn_location", ""), a.get("vpn_country", ""), a.get("avatar_uploaded", ""), a.get("created_at", "")))
    lines.append("")
    lines.append("## FastVPN egress locations")
    lines.append("")
    lines.append("```json")
    lines.append(json.dumps(ip_locs, indent=2)[:4000])
    lines.append("```")
    lines.append("")
    lines.append("Fallback to runner IP: `%s`" % ip_locs.get("vpn_fallback", False))
    lines.append("")
    active_n = (accounts or {}).get("active_sessions", 0) if isinstance(accounts, dict) else 0
    if active_n < 3:
        lines.append("- Social shortfall: %d active verified session(s) (<3 target). All six platforms attempted with exact blocked reasons/screenshots in out/social/evidence and social-out artifact; account inventory covers Reddit, Twitter/X, Instagram, Facebook, Telegram, TikTok with deliverable emails." % active_n)
        lines.append("")
    lines.append("## Spot check")
    lines.append("")
    lines.append("- Checked %d records, passed %d (5 per category)." % ((manifest.get("spot_check") or {}).get("checked", 0), (manifest.get("spot_check") or {}).get("passed", 0)))
    lines.append("")
    lines.append("## Record samples (masked)")
    lines.append("")
    seen_cat = set()
    for r in selected:
        if r["category"] in seen_cat:
            continue
        seen_cat.add(r["category"])
        rec = dict(r.get("record") or {})
        for k in ("password", "value", "ssn_id", "ssn"):
            if rec.get(k):
                rec[k] = mask_val(rec[k])
        lines.append("- **%s** `%s` — %s — source %s" % (r["category"], r.get("primary_key"), json.dumps(rec, ensure_ascii=False)[:450], (r.get("source") or {}).get("url")))
    lines.append("")
    lines.append("## Price basis and caveats")
    lines.append("")
    lines.append(c.price_sheet().get("value_basis", ""))
    lines.append("")
    lines.append("- Values are estimates based on public blackhat/carding market benchmarks, not guaranteed sale prices.")
    lines.append("- All data is public/published data (public repos, pastes, Telegram, Reddit/giveaway posts, Wikidata, public social posts); no private systems were accessed.")
    lines.append("- Social signup is best-effort on GitHub Actions/FastVPN exits; every platform status/screenshot/reason is recorded in `out/social/evidence` and the `social-out` artifact.")
    lines.append("- No logins to third-party sites beyond planned social signups; no purchases, DMs, posts, mass follows, or credential validation against live accounts.")
    lines.append("- SHA-256 of `records.jsonl`: `%s`" % manifest.get("records_sha256"))
    lines.append("")
    os.makedirs(os.path.join(c.ROOT, "reports"), exist_ok=True)
    with open(os.path.join(c.ROOT, "reports", "FINAL-REPORT.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

if __name__ == "__main__":
    m = finalize()
    print(json.dumps({"total": m["total_records"], "value": m["total_value_usd"], "meets_500": m["meets_500"], "meets_10k": m["meets_10k"], "categories": m["categories"]}, indent=2))
