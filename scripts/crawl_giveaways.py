#!/usr/bin/env python3
import os, re, sys, json, time, html as htmlmod
from datetime import datetime, timezone
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c
import submit

GIVEAWAY_WORDS = re.compile(r"giveaway|give-away|winner|congrat|sweepstake|contest|prize|won\b|freebie|gift\s*card", re.I)

def _date_from_ts(ts):
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return c.now_iso()[:10]

def _prize_from_text(title):
    t = re.sub(r"\s+", " ", title or "").strip()
    m = re.search(r"(?:win|won|giveaway(?:ing)?|prize|contest)\s*[:\-]?\s*(.{3,80})", t, re.I)
    if m:
        return m.group(1).strip(" .!-")[:80]
    return (t[:80] or "giveaway prize")

def pullpush_posts(subreddit, size=100, query="", before=None, sort_type="created_utc"):
    params = ["subreddit=" + subreddit, "size=" + str(size), "sort=desc", "sort_type=" + sort_type]
    if query:
        params.append("q=" + query.replace(" ", "+"))
    if before:
        params.append("before=" + str(before))
    url = "https://api.pullpush.io/reddit/search/submission/?" + "&".join(params)
    try:
        data = c.http_json(url, timeout=25, retries=2, headers={"User-Agent": "stolen-data-crawl/1.0"})
        return data.get("data", []) or []
    except Exception:
        return []

def records_from_pullpush(posts, worker, max_records=50):
    out = []
    for p in posts:
        if len(out) >= max_records:
            break
        author = str(p.get("author") or "").strip()
        title = str(p.get("title") or "").strip()
        if not author or author.lower() in ("[deleted]", "automoderator", "none", "null") or len(author) < 3:
            continue
        if not title or not GIVEAWAY_WORDS.search(title):
            continue
        ts = p.get("created_utc") or p.get("created")
        date_s = _date_from_ts(ts) if ts else c.now_iso()[:10]
        sub = p.get("subreddit") or "giveaways"
        permalink = p.get("permalink") or ""
        url = "https://www.reddit.com" + permalink if permalink.startswith("/") else (p.get("url") or ("https://www.reddit.com/r/%s/" % sub))
        rec_fields = {
            "name": author, "handle": "u/" + author, "email": "", "phone": "",
            "city": "", "prize": _prize_from_text(title), "event": title[:150], "date": date_s,
            "subreddit": sub,
        }
        ev = "%s | %s | r/%s | u/%s" % (title[:150], date_s, sub, author)
        rec = c.build_record("giveaway_contact", rec_fields, {"site": "social", "url": url}, ev, "medium", worker, primary_key=("u/" + author).lower() + "|" + title.lower()[:120])
        out.append(rec)
    return out

def telegram_giveaways(channels, worker, max_records=30, cache_dir=None):
    out = []
    for ch in channels:
        if len(out) >= max_records:
            break
        try:
            html = c.http_text("https://t.me/s/" + ch, timeout=25, cache_dir=cache_dir)
        except Exception:
            continue
        for block in re.split(r'<div class="tgme_widget_message\b', html)[1:]:
            if len(out) >= max_records:
                break
            tm = re.search(r'<time[^>]*datetime="([^"]+)"', block)
            date_s = (tm.group(1)[:10] if tm else c.now_iso()[:10])
            txtm = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', block, re.S)
            if not txtm:
                continue
            text = htmlmod.unescape(re.sub(r"<br\s*/?>", "\n", txtm.group(1)))
            text = re.sub(r"<[^>]+>", " ", text)
            text = re.sub(r"\s+", " ", text).strip()
            if len(text) < 15 or not GIVEAWAY_WORDS.search(text):
                continue
            emails = c.EMAIL_RE.findall(text)
            handles = re.findall(r"@([A-Za-z0-9_]{3,32})", text)
            contact_email = next((e for e in emails if c.valid_email(e)), "")
            handle = handles[0] if handles else ""
            if not contact_email and not handle:
                continue
            pm = re.search(r'(?:data-post|data-post-id)="([^"]+)"', block)
            post_id = pm.group(1) if pm else ch
            url = "https://t.me/%s" % (post_id if "/" in post_id else ch + "/" + post_id)
            event = re.sub(r"\s+", " ", text)[:150]
            rec_fields = {"name": handle or contact_email, "handle": handle, "email": contact_email, "phone": "", "city": "", "prize": _prize_from_text(text), "event": event, "date": date_s, "channel": ch}
            ev = "%s: %s" % ("@" + ch, event[:120])
            rec = c.build_record("giveaway_contact", rec_fields, {"site": "telegram", "url": url}, ev, "medium", worker, primary_key=(contact_email or handle).lower() + "|" + event.lower()[:120])
            out.append(rec)
    return out

def collect_giveaways(worker, kind="default", limit=40, state=None, cache_dir=None):
    out = []
    if kind == "default":
        specs = [("giveaways", "", 100), ("randomactsofgaming", "", 60), ("Sweepstakes", "", 60), ("contest", "", 60), ("freebies", "", 60)]
    elif kind == "bravo":
        specs = [("giveaways", "", 100), ("randomactsofgaming", "", 60)]
    elif kind == "charlie":
        specs = [("Sweepstakes", "", 60), ("contest", "", 60), ("Freebies", "", 60), ("RandomActsOfGaming", "", 40)]
    elif kind == "social":
        specs = [("giveaways", "winner", 100), ("giveaways", "congratulations", 100), ("RandomActsOfGaming", "winner", 60), ("Sweepstakes", "winner", 60), ("giveaway", "", 60)]
    else:
        specs = [("giveaways", "", 100)]
    seen = set()
    for sub, q, size in specs:
        if len(out) >= limit:
            break
        posts = pullpush_posts(sub, size=size, query=q)
        recs = records_from_pullpush(posts, worker, max_records=limit - len(out))
        for r in recs:
            if r["primary_key"] in seen:
                continue
            seen.add(r["primary_key"])
            out.append(r)
        time.sleep(0.5)
    if len(out) < limit:
        channels = ["giveaways", "winners", "giveaway", "contestgirl", "sweepstakes"]
        out.extend(telegram_giveaways(channels, worker, max_records=limit - len(out), cache_dir=cache_dir))
    return out[:limit]

def submit_giveaways(worker, records, limit=None):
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
    ap.add_argument("--kind", default="default")
    ap.add_argument("--limit", type=int, default=20)
    args = ap.parse_args()
    recs = collect_giveaways(args.worker, args.kind, args.limit)
    print(json.dumps({"collected": len(recs), "submitted": submit_giveaways(args.worker, recs)}))
