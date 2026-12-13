# -*- coding: utf-8 -*-
"""Публічна веб-стрічка каналу t.me/s/<канал> → [pid, ts, reply_pid, text] (лише читання).
python tools/fetch_web.py <канал> <out.json> [скільки_сторінок=50] [до_ts]"""
import sys, re, html, json, time, datetime, urllib.request

ch, out = sys.argv[1], sys.argv[2]
pages = int(sys.argv[3]) if len(sys.argv) > 3 else 50
stop_ts = float(sys.argv[4]) if len(sys.argv) > 4 else 0

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")

def clean(h):
    h = re.sub(r"<br\s*/?>", "\n", h)
    return html.unescape(re.sub(r"<[^>]+>", "", h)).strip()

posts = {}
before = None
for _ in range(pages):
    s = get(f"https://t.me/s/{ch}" + (f"?before={before}" if before else ""))
    blocks = re.split(r'(?=<div class="tgme_widget_message_wrap)', s)
    got = []
    for b in blocks:
        m = re.search(rf'data-post="{re.escape(ch)}/(\d+)"', b)
        d = re.search(r'<time datetime="([^"]+)"', b)
        if not m or not d:
            continue
        pid = int(m.group(1))
        ts = datetime.datetime.fromisoformat(d.group(1)).timestamp()
        # 06.12: у відповідях перший message_text — це цитата батьківського поста (js-message_reply_text)
        t = re.search(r'<div class="tgme_widget_message_text[^"]*\bjs-message_text\b[^"]*"[^>]*>(.*?)</div>', b, re.S)
        r = re.search(rf'class="tgme_widget_message_reply[^"]*"[^>]*href="https://t.me/{re.escape(ch)}/(\d+)"', b)   # 06.12: додали клас user-color-*
        posts[pid] = [pid, ts, int(r.group(1)) if r else None, clean(t.group(1)) if t else ""]
        got.append(pid)
    if not got:
        break
    before = min(got)
    if stop_ts and posts[before][1] < stop_ts:
        break
    time.sleep(0.7)
P = sorted(posts.values(), key=lambda x: (x[1], x[0]))
json.dump(P, open(out, "w", encoding="utf-8"), ensure_ascii=False)
print(len(P), "постів", datetime.datetime.fromtimestamp(P[0][1]), "→", datetime.datetime.fromtimestamp(P[-1][1]))
