#!/usr/bin/env python3
import os, re, sys, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c
import submit
from crawl_pastes import ddg_urls

SEARCH_QUERIES = [
    "site:pastebin.com \"email:pass\"",
    "\"giveaway winners\" \"congratulations\"",
    "\"winner announcement\" giveaway",
    "fullz \"SSN\" \"DOB\" pastebin",
    "site:breachforums.st leak combo",
    "site:nulled.to leaks email:pass",
    "site:telegra.ph giveaway winners",
    "sweepstakes winners list email",
]

def collect(worker="bravo", limit=40, cache_dir=None):
    out = []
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
    urls = []
    for q in SEARCH_QUERIES:
        if len(out) >= limit:
            break
        try:
            found = ddg_urls(q, 6)
        except Exception:
            found = []
        urls.extend(found)
        for url in found:
            if len(out) >= limit:
                break
            try:
                body = c.http_text(url, timeout=20, cache_dir=cache_dir)
            except Exception:
                continue
            body = body[:300000]
            text = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", body)
            text = re.sub(r"<[^>]+>", "\n", text)
            text = re.sub(r"\n{2,}", "\n", text)
            recs = c.extract_generic_records(text, url, "forum" if any(s in url for s in ("breach", "nulled", "cracked", "blackhat", "leakbase")) else "web", worker, include_fullz=True, max_creds=15, max_secrets=8)
            add(recs)
            # giveaway-like contacts on page
            if re.search(r"giveaway|winner|congrat|sweepstake", text, re.I):
                emails = [e for e in c.EMAIL_RE.findall(text) if c.valid_email(e)][:5]
                handles = re.findall(r"@([A-Za-z0-9_]{3,32})", text)[:5]
                for contact in emails + handles:
                    if len(out) >= limit:
                        break
                    is_email = "@" in contact and "." in contact
                    fields = {"name": contact, "handle": ("" if is_email else "@" + contact), "email": (contact if is_email else ""), "phone": "", "city": "", "prize": "giveaway prize", "event": "giveaway winner announcement", "date": c.now_iso()[:10]}
                    rec = c.build_record("giveaway_contact", fields, {"site": "forum" if "breach" in url else "web", "url": url}, "page mentions giveaway/winner: " + c.clean(text[:180], 180), "medium", worker, primary_key=contact.lower() + "|" + url)
                    add([rec])
            time.sleep(0.5)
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
    ap.add_argument("--limit", type=int, default=20)
    args = ap.parse_args()
    recs = collect(args.worker, args.limit)
    print(json.dumps({"collected": len(recs), "submitted": submit_records(args.worker, recs)}))
