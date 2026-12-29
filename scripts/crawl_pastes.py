#!/usr/bin/env python3
import os, re, sys, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c
import submit

CURATED_URLS = [
    ("https://raw.githubusercontent.com/Seller4ds/Fullz-dumps-combo-cc-vclub-/HEAD/Dump.txt", "github"),
    ("https://raw.githubusercontent.com/basvandorst/where-is-satoshi/HEAD/data/reddit/1royaldumps101.txt", "github"),
    ("https://pastebin.com/raw/0J6X3U6h", "pastebin"),
]

def pastebin_archive(limit=12):
    try:
        html = c.http_text("https://pastebin.com/archive", timeout=20)
    except Exception:
        return []
    ids = re.findall(r'href="/([A-Za-z0-9]{6,10})"', html)
    seen = []
    for i in ids:
        if i not in seen and not i.startswith(("archive", "login", "signup", "doc", "api", "tools")):
            seen.append(i)
    return ["https://pastebin.com/raw/" + i for i in seen[:limit]]

def ddg_urls(query, limit=8):
    urls = []
    for base in ["https://html.duckduckgo.com/html/?q=", "https://www.bing.com/search?q="]:
        try:
            html = c.http_text(base + query.replace(" ", "+"), timeout=20, headers={"User-Agent": c.ua(0)})
        except Exception:
            continue
        if "duckduckgo" in base:
            for m in re.finditer(r'uddg=([^&"]+)', html):
                u = __import__("urllib.parse").parse.unquote(m.group(1))
                if u.startswith("http") and u not in urls:
                    urls.append(u)
        else:
            for m in re.finditer(r'<h2><a[^>]+href="([^"]+)"', html):
                u = m.group(1)
                if u.startswith("http") and "bing.com" not in u and u not in urls:
                    urls.append(u)
        if len(urls) >= limit:
            break
        time.sleep(0.5)
    return urls[:limit]

def collect(worker="bravo", limit=60, cache_dir=None, state=None):
    out = []
    state = state if state is not None else {}
    existing_keys = {(r.get("category"), r.get("primary_key")) for r in c.read_jsonl(os.path.join(c.ROOT, "out", worker, "records.jsonl"))}
    def add(recs):
        for r in recs:
            k = (r["category"], r["primary_key"])
            if k in existing_keys:
                continue
            existing_keys.add(k)
            out.append(r)
            if len(out) >= limit:
                return True
        return False
    # curated raw files
    for url, site in CURATED_URLS:
        if len(out) >= limit:
            break
        try:
            body = c.http_text(url, timeout=25, cache_dir=cache_dir)
            add(c.extract_generic_records(body, url, site, worker, path=url.rsplit("/", 1)[-1], include_fullz=True, max_creds=30, max_secrets=15))
        except Exception:
            continue
        time.sleep(0.4)
    if state.get("pastes_done") and len(out) >= 20:
        return out[:limit]
    # pastebin archive
    if not state.get("pastebin_done"):
        for url in pastebin_archive(15):
            if len(out) >= limit:
                break
            try:
                body = c.http_text(url, timeout=20, cache_dir=cache_dir)
                add(c.extract_generic_records(body, url, "pastebin", worker, include_fullz=True, max_creds=20, max_secrets=10))
            except Exception:
                continue
            time.sleep(0.5)
        state["pastebin_done"] = True
    # dorked paste/rentry/telegraph pages
    queries = ["site:pastebin.com \"email:pass\"", "site:pastebin.com fullz \"SSN\"", "site:rentry.co combo email:pass", "site:telegra.ph giveaway winners"]
    for q in queries:
        if len(out) >= limit:
            break
        for url in ddg_urls(q, 5):
            if len(out) >= limit:
                break
            u = url
            if "pastebin.com/" in u and "/raw/" not in u:
                m = re.search(r"pastebin\.com/([A-Za-z0-9]+)$", u)
                if m:
                    u = "https://pastebin.com/raw/" + m.group(1)
            try:
                body = c.http_text(u, timeout=20, cache_dir=cache_dir)
                add(c.extract_generic_records(body, u, "pastebin" if "pastebin" in u else "web", worker, include_fullz=True, max_creds=20, max_secrets=10))
            except Exception:
                continue
            time.sleep(0.5)
    state["pastes_done"] = True
    return out[:limit]

def submit_records(worker, records, limit=None):
    added = 0
    for r in records:
        if limit and added >= limit:
            break
        ok, errs = submit.submit_record(worker, r)
        if ok:
            added += 1
    return added

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", default="bravo")
    ap.add_argument("--limit", type=int, default=25)
    args = ap.parse_args()
    recs = collect(args.worker, args.limit)
    print(json.dumps({"collected": len(recs), "submitted": submit_records(args.worker, recs)}))
