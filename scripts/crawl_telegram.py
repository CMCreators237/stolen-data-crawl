#!/usr/bin/env python3
import os, re, sys, json, time, html as htmlmod
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c
import submit

CHANNELS = [
    "telegram", "giveaways", "winners", "contestgirl", "leakcheck", "combolist", "combos",
    "vxunderground", "falconfeedsio", "darkwebinformer", "cybersecuritynews", "dailydarkweb",
    "freeleaks", "leakeddatabases", "leakbase", "ddosecrets", "dehazelabs", "logsmarket",
    "breachdetector", "redhotcyber_official", "threatmonitor", "daily_leak", "db_leaks",
]

def fetch_channel(channel, cache_dir=None, before=None):
    url = "https://t.me/s/" + channel
    if before:
        url += "?before=" + str(before)
    try:
        return c.http_text(url, timeout=25, cache_dir=cache_dir)
    except Exception:
        return ""

def parse_messages(html):
    msgs = []
    for block in re.split(r'<div class="tgme_widget_message\b', html)[1:]:
        m = re.search(r'data-post="([^"]+)"', block)
        post = m.group(1) if m else ""
        tm = re.search(r'<time[^>]*datetime="([^"]+)"', block)
        date_s = tm.group(1) if tm else c.now_iso()
        txtm = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>\s*</div>', block, re.S) or re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', block, re.S)
        if not txtm:
            continue
        raw = txtm.group(1)
        text = htmlmod.unescape(re.sub(r"<br\s*/?>", "\n", raw))
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"[ \t]+", " ", text).strip()
        if len(text) < 10:
            continue
        msgs.append({"post": post, "datetime": date_s, "text": text, "url": "https://t.me/" + post if post else "https://t.me/s/"})
    return msgs

def collect(worker, channels=None, limit=80, cache_dir=None, include_giveaway=False):
    channels = channels or CHANNELS
    out = []
    existing_keys = {(r.get("category"), r.get("primary_key")) for r in c.read_jsonl(os.path.join(c.ROOT, "out", worker, "records.jsonl"))}
    for ch in channels:
        if len(out) >= limit:
            break
        html = fetch_channel(ch, cache_dir=cache_dir)
        if not html:
            continue
        for msg in parse_messages(html):
            if len(out) >= limit:
                break
            text = msg["text"]
            src = {"site": "telegram", "url": msg["url"]}
            recs = c.extract_generic_records(text, msg["url"], "telegram", worker, repo="", path="t.me/" + ch, include_fullz=True, max_creds=8, max_secrets=6)
            if include_giveaway:
                from crawl_giveaways import telegram_giveaways
            for r in recs:
                key = (r["category"], r["primary_key"])
                if key in existing_keys:
                    continue
                existing_keys.add(key)
                out.append(r)
                if len(out) >= limit:
                    break
        time.sleep(0.6)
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
    ap = __import__("argparse").ArgumentParser()
    ap.add_argument("--worker", default="bravo")
    ap.add_argument("--limit", type=int, default=30)
    args = ap.parse_args()
    recs = collect(args.worker, limit=args.limit)
    print(json.dumps({"collected": len(recs), "submitted": submit_records(args.worker, recs)}))
