# -*- coding: utf-8 -*-
"""Експорт каналу з Telegram Desktop (HTML) → стрічки для стенду (як log/feed_dayN.json: [pid, ts, reply_pid, text]).
python tools/tg_export.py "<папка ChatExport>" [out_dir=log/hist] [gap_min=60] [min_posts=120]
Ріже на «епізоди» по тиші ≥ gap_min хв (стенд скидає цілі між файлами — тож різати треба там, де неба тихе),
і зливає дрібні епізоди, поки файл не набере min_posts постів."""
import sys, os, re, json, glob, html, datetime

src = sys.argv[1]
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "log", "hist")
gap = float(sys.argv[3]) * 60 if len(sys.argv) > 3 else 3600.0
min_posts = int(sys.argv[4]) if len(sys.argv) > 4 else 120

MSG_RX = re.compile(r'<div class="message default clearfix(?: joined)?" id="message(\d+)">')
DATE_RX = re.compile(r'class="pull_right date details" title="(\d\d)\.(\d\d)\.(\d{4}) (\d\d):(\d\d):(\d\d) GMT([+-]\d\d):(\d\d)"')
REPLY_RX = re.compile(r'GoToMessage\((\d+)\)')
TEXT_RX = re.compile(r'<div class="text">\s*(.*?)\s*</div>', re.S)
MEDIA_RX = re.compile(r'class="media_wrap')

def page_no(p):
    m = re.search(r"messages(\d*)\.html$", p)
    return int(m.group(1) or 1)

def clean(h):
    h = re.sub(r"<br\s*/?>", "\n", h)
    h = re.sub(r"<[^>]+>", "", h)
    return html.unescape(h).strip()

posts = {}
for p in sorted(glob.glob(os.path.join(src, "messages*.html")), key=page_no):
    s = open(p, encoding="utf-8").read()
    ms = list(MSG_RX.finditer(s))
    for i, m in enumerate(ms):
        blk = s[m.end(): ms[i + 1].start() if i + 1 < len(ms) else len(s)]
        d = DATE_RX.search(blk)
        if not d:
            continue
        dd, mo, yy, hh, mi, ss, tzh, tzm = d.groups()
        tz = datetime.timezone(datetime.timedelta(hours=int(tzh), minutes=int(tzm) * (1 if int(tzh) >= 0 else -1)))
        ts = datetime.datetime(int(yy), int(mo), int(dd), int(hh), int(mi), int(ss), tzinfo=tz).timestamp()
        # пересланий пост — текст усередині «forwarded body»; беремо перший .text блоку
        t = TEXT_RX.search(blk)
        text = clean(t.group(1)) if t else ""
        r = REPLY_RX.search(blk.split('<div class="text">')[0]) if '<div class="text">' in blk else REPLY_RX.search(blk)
        rid = int(r.group(1)) if r else None
        pid = int(m.group(1))
        posts[pid] = [pid, ts, rid, text]

P = sorted(posts.values(), key=lambda x: (x[1], x[0]))
print("постів:", len(P), "з текстом:", sum(1 for x in P if x[3]))
print("від", datetime.datetime.fromtimestamp(P[0][1]), "до", datetime.datetime.fromtimestamp(P[-1][1]))

# епізоди
eps, cur = [], [P[0]]
for a, b in zip(P, P[1:]):
    if b[1] - a[1] >= gap:
        eps.append(cur); cur = []
    cur.append(b)
eps.append(cur)
files, buf = [], []
for e in eps:
    buf += e
    if len(buf) >= min_posts:
        files.append(buf); buf = []
if buf:
    files.append(buf)
os.makedirs(out, exist_ok=True)
for f in glob.glob(os.path.join(out, "feed_h*.json")):
    os.remove(f)
for i, f in enumerate(files):
    json.dump(f, open(os.path.join(out, f"feed_h{i:03d}.json"), "w", encoding="utf-8"), ensure_ascii=False)
print("файлів:", len(files), "→", out)
