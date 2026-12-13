# -*- coding: utf-8 -*-
"""Консоль радара: проганяє повідомлення через СПРАВЖНІЙ server.py і міряє, наскільки він правий.

Режими:
  python tools/radar_console.py feed [канал] [з_якого_часу_UTC]   — реальна стрічка t.me/s/<канал> (лише читання)
  python tools/radar_console.py log  <radar_YYYY-MM-DD.jsonl>      — журнал, завантажений з адмінки сайту
  python tools/radar_console.py say                                — пишете повідомлення самі; «+30» = пройшло 30 с,
                                                                      «>189600 текст» = відповідь на пост 189600, «q» — вихід
Результат: консоль + log/console_<час>.txt. Наприкінці — метрики:
  • курс: кут між курсом радара і тим, куди ціль РЕАЛЬНО полетіла між двома точками з повідомлень;
  • поспіх: наскільки розрахункова позиція ВИПЕРЕДИЛА наступну реальну точку (+) або відстала (−), км;
  • стрибки >25 км, нові цілі, відповіді в пересилці (скільки відповідей джерела стали відповідями в нашому каналі).
Мережу (Telegram, ШІ, push) не чіпає: лише розбір і рух цілей."""
import sys, os, io, json, re, time as _rt, types, asyncio, datetime, html, urllib.request, builtins, math, statistics

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.dirname(HERE)
LOG_DIR = os.path.join(SRC, "log")

# ── запуск server.py без мережевих бібліотек (локально їх може не бути) ──
class _AnyObj:
    def __call__(self, *a, **k):
        if len(a) == 1 and callable(a[0]) and not k:
            return a[0]
        return _AnyObj()
    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return _AnyObj()
    def __iter__(self):
        return iter(())
    def __mro_entries__(self, bases):
        return (object,)
class _Any(types.ModuleType):
    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return _AnyObj()
for _n in ("aiohttp", "aiohttp.web", "bs4", "telethon", "telethon.sessions", "telethon.events", "pywebpush", "py_vapid", "cryptography"):
    try:
        __import__(_n)
    except Exception:
        sys.modules[_n] = _Any(_n)
if isinstance(sys.modules.get("aiohttp"), _Any):
    sys.modules["aiohttp"].web = sys.modules["aiohttp.web"]
for _k in ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "TG_SESSION", "TG_BOT_TOKEN", "RELAY_BOT_TOKEN"):
    os.environ.pop(_k, None)
os.environ["AI"] = "0"
os.environ["RADAR_LOG"] = "0"                      # консоль пише свій лог, серверний журнал не чіпаємо

CLOCK = [_rt.time()]
class _FakeTime(types.ModuleType):
    def time(self):
        return CLOCK[0]
    def __getattr__(self, n):
        return getattr(_rt, n)
_ft = _FakeTime("time")

_open = open
def _guard_open(p, *a, **k):                       # не дописуємо в файли сервера під час прогону
    sp = str(p)
    mode = (a[0] if a else k.get("mode", "r")) or "r"
    if (sp.endswith("unmatched_places.log") or sp.endswith("relay_map.json") or sp.endswith("relay_paused.flag")) \
            and ("a" in mode or "w" in mode):
        return _open(os.devnull, "w", encoding="utf-8")
    return _open(p, *a, **k)
builtins.open = _guard_open

sys.path.insert(0, SRC)
import importlib.util
_spec = importlib.util.spec_from_file_location("server", os.path.join(SRC, "server.py"))
S = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S)
S.time = _ft
# builtins.open лишаємо з захистом на весь прогін: сервер пише unmatched_places.log під час розбору

OUT = []
def out(s=""):
    print(s)
    OUT.append(s)

def kyiv(ts):
    return (datetime.datetime.fromtimestamp(ts, datetime.timezone.utc) + datetime.timedelta(hours=2)).strftime("%H:%M:%S")

def place_of(la, lo):
    d, n = min(((S.hav(la, lo, p[1], p[2]), p[0]) for p in S.PLACES), default=(0, "?"))
    return f"{n} {d:.1f}км"

def expire(now):
    """Як tick() живого сервера: знімає цілі по ttl / «долетів» / «чекає надто довго» (раніше пульт їх не знімав,
    і ціль з «курс 270°» годинами летіла за межі карти)."""
    for i, t in list(S.tracks.items()):
        if t.get("ended"):
            continue
        if (now - t["seen"] > t["ttl"]) or (
                t.get("launch_pending") and t.get("holding") and now - t["launch_pending"] > S.LAUNCH_WAIT_SEC) or (
                t.get("passed_goal") and now - max(t.get("passed_at", 0), t["seen"])
                > (S.KAB_ARRIVED_SEC if t["kind"] == "kab" else S.PASSED_GOAL_SEC)) or (
                t.get("holding") and not t.get("loiter") and not t.get("manual") and now - t["seen"] > S.STALE_HOLD_SEC) or (
                # 11.12: як на сервері — БпЛА без курсу і без нових постів зникає за HOLD_GONE_SEC
                getattr(S, "HOLD_GONE_SEC", 0) > 0 and t["kind"] == "drone" and t.get("holding") and not t.get("loiter")
                and not t.get("manual") and t.get("sub") not in S.TACTICAL_SHORT_DRONES
                and now - max(t["seen"], t.get("passed_at", 0)) > S.HOLD_GONE_SEC):
            t["ended"] = True
            t["auto_ended"] = True
            t["ended_at"] = now - 15
            t["v"] = 0
            t["status_msg"] = "Локаційно втрачено"

EXPIRE = os.environ.get("RC_EXPIRE", "1") == "1"
def advance_to(t_target):
    while CLOCK[0] < t_target:
        CLOCK[0] = min(t_target, CLOCK[0] + 1.0)
        if EXPIRE and int(CLOCK[0]) % 5 == 0:
            expire(CLOCK[0])
        for t in list(S.tracks.values()):
            S.step(t, CLOCK[0])

# ── пересилка: емуляція черги й відповідей (без Telegram) ──
RELAY = {"sent": 0, "src_replies": 0, "threaded": 0, "skipped": 0, "next_id": 1, "neighbor": 0, "pred": 0, "examples": []}
PRED = []          # [track_id, час, [(назва, lat, lon)], статус None/True/False]
_RQ = []
def relay_prepare(ch):
    """Перед process(): сервер сам викличе relay_enqueue після розбору — підставляємо чергу-список."""
    _RQ.clear()
    S.relay_q = types.SimpleNamespace(put_nowait=_RQ.append)
    S.RELAY_ON, S.RELAY_READY, S.START_TS, S.RELAY_MAX_AGE = True, True, 0, 10 ** 9
    S.RELAY_FROM = ch.lower()
    S.relay_state["paused"] = False
    RELAY["_skip0"] = S.relay_state["skipped"]

def relay_collect(text):
    if S.relay_state["skipped"] > RELAY.get("_skip0", 0):
        RELAY["skipped"] += 1
    for base, msg, parent, _ts, is_edit in list(_RQ):
        if "/" in msg and "/" not in text:
            RELAY["neighbor"] += 1
        if "Ймовірно далі" in msg:
            RELAY["pred"] += 1
            t = next((t for t in S.tracks.values() if any(k == base or k.startswith(base + ":") for k in t.get("msg_keys", ()))), None)
            if t and t.get("pred_log"):
                PRED.append([t["id"], CLOCK[0], t["pred_log"][-1][1], None])
        if len(RELAY["examples"]) < 25 and msg != text.strip() and ("/" in msg and "/" not in text or "Ймовірно" in msg):
            RELAY["examples"].append((text.replace("\n", " / ")[:70], msg.replace("\n", " / ")))
        reply_to = S.relay_reply_target(base, parent, is_edit)
        reply_to = S.relay_reply_target(base, parent, is_edit)
        S.relay_map[base] = RELAY["next_id"]
        RELAY["next_id"] += 1
        RELAY["sent"] += 1
        if parent:
            RELAY["src_replies"] += 1
            RELAY["threaded"] += bool(reply_to)

# ── метрики якості ──
M = {"msgs": 0, "born": 0, "jumps25": 0, "hdg_err": [], "along": [], "fix_err": [],
     "miss_man": [], "still_man": [], "miss_str": [], "still_str": []}
FIXHIST = {}       # id -> список останніх реальних точек (lat, lon, t)
MARKS = {}         # id -> (lat, lon, clock) позиція сервера на останній мітці (як мітки на карті сайту)
UNREAL = []        # (км/год, км, с, тип, текст) — те саме, що на сайті підсвічується «⚠️ нереально швидко»
MARK_N = [0]
def maneuvering(tid):
    """Ціль маневрує: серед останніх 3 переміщень між точками є поворот > 60°."""
    h = FIXHIST.get(tid) or []
    if len(h) < 3:
        return False
    brs = [S.brg(a[0], a[1], b[0], b[1]) for a, b in zip(h[-4:], h[-3:]) if S.hav(a[0], a[1], b[0], b[1]) >= 1.0]
    return any(abs(S.ang(b2 - b1)) > 60 for b1, b2 in zip(brs, brs[1:]))
LAST = {}          # id -> (lat, lon, clock)
def feed_one(pid, ts, rid, text, ch, by_id):
    if not text.strip():
        return
    advance_to(ts + 4.0)
    rc = None
    if rid:
        parent_text = by_id.get(rid, "")
        r_ = S.clean_post(parent_text).lower() if parent_text else ""
        rc = {"subs": S.detect(r_) if r_ else [], "routes": S.extract_routes(r_) if r_ else [], "text": parent_text, "pid": f"{ch}/{rid}"}
    pre = {tid: (t["lat"], t["lon"], t.get("hdg"), t.get("last_fix"), bool(t.get("holding"))) for tid, t in S.tracks.items() if not t.get("ended")}
    pre_fix = {tid: t.get("fix_seq", 1) for tid, t in S.tracks.items()}
    relay_prepare(ch)
    asyncio.run(S.process(None, ts, text, ch, msg_key=f"{ch}/{pid}", reply_ctx=rc))
    relay_collect(text)
    M["msgs"] += 1
    lines = []
    # перевірка прогнозів «ймовірно далі»: ціль за 5 хв пройшла ≤3.5 км від названого місця?
    for p in PRED:
        if p[3] is not None:
            continue
        t = S.tracks.get(p[0])
        if CLOCK[0] - p[1] > 300 or t is None:
            p[3] = False if p[3] is None and t is not None and t.get("last_fix") and t["last_fix"][2] > p[1] else "?"
            continue
        lf = t.get("last_fix")
        if lf and lf[2] > p[1] and any(la is not None and S.hav(lf[0], lf[1], la, lo) <= 3.5 for _, la, lo in p[2]):
            p[3] = True
    for tid, t in S.tracks.items():
        # мітка = кожне нове повідомлення по цілі (fix_seq змінився), позиція — як її надіслав сервер
        if tid not in pre_fix or t.get("fix_seq", 1) != pre_fix[tid]:
            mk = MARKS.get(tid)
            if mk:
                km, sec = S.hav(mk[0], mk[1], t["lat"], t["lon"]), max(1.0, CLOCK[0] - mk[2])
                kmh = km / sec * 3600
                nom = (S.SUB.get(t["sub"]) or {}).get("v") or 185
                MARK_N[0] += 1
                if km > 10.0:
                    M["mark_jump10"] = M.get("mark_jump10", 0) + 1
                if km > 1.0 and kmh > 1.6 * nom and sec >= 20:
                    M["unreal20"] = M.get("unreal20", 0) + 1
                if km > 1.0 and kmh > 1.6 * nom:
                    UNREAL.append((round(kmh), round(km, 1), round(sec), t["sub"], text.replace("\n", " ")[:70], kyiv(ts), tid,
                                   mk[3], place_of(mk[0], mk[1]), place_of(t["lat"], t["lon"]), mk[4], rid))
            MARKS[tid] = (t["lat"], t["lon"], CLOCK[0], text.replace("\n", " ")[:60], pid)
        if t.get("ended"):
            continue
        if tid not in pre:
            M["born"] += 1
            M["born_" + t["kind"]] = M.get("born_" + t["kind"], 0) + 1
            lines.append(f"   + НОВА #{tid} {t['sub']} {place_of(t['lat'], t['lon'])}" + (f" → {t['goal'][0]}" if t.get("goal") else " (чекає)"))
            continue
        la0, lo0, h0, lf0, hold0 = pre[tid]
        lf1 = t.get("last_fix")
        d = S.hav(la0, lo0, t["lat"], t["lon"])
        if lf1 and lf1 != lf0:
            FIXHIST.setdefault(tid, []).append(lf1)
            del FIXHIST[tid][:-6]
        if d > 25:
            M["jumps25"] += 1
            M["j25_" + t["kind"]] = M.get("j25_" + t["kind"], 0) + 1
            lines.append(f"   ⚠ #{tid} СТРИБОК {d:.1f} км → {place_of(t['lat'], t['lon'])}")
            if os.environ.get("JUMP_LOG"):      # 12.12: перелік стрибків для порівняння версій (бенч)
                with open(os.environ["JUMP_LOG"], "a", encoding="utf-8") as _jf:
                    _jf.write(f"{ts:.0f}\t{t['kind']}/{t['sub']}\t{d:.1f}\t{place_of(la0, lo0)} → {place_of(t['lat'], t['lon'])}\t{text.replace(chr(10), ' ')[:110]}\n")
        # чесний загальний промах: по КОЖНІЙ новій реальній точці, і для цілей, що стояли («чекає курс»)
        if lf1 and lf0 and lf1 != lf0 and S.hav(lf0[0], lf0[1], lf1[0], lf1[1]) >= 1.5:
            M.setdefault("miss_all", []).append(S.hav(la0, lo0, lf1[0], lf1[1]))
            M.setdefault("miss_all_hold", []).append(hold0)
        # нова РЕАЛЬНА точка → оцінюємо, як радар передбачив її
        if lf1 and lf0 and lf1 != lf0 and not hold0 and h0 is not None:
            real_brg = S.brg(lf0[0], lf0[1], lf1[0], lf1[1])
            moved = S.hav(lf0[0], lf0[1], lf1[0], lf1[1])
            if moved >= 1.5:
                herr = abs(S.ang(real_brg - h0))
                k = math.cos(math.radians(la0))
                ex, ey = (lo0 - lf1[1]) * 111.2 * k, (la0 - lf1[0]) * 111.2      # від реальної точки до розрахункової
                dx, dy = math.sin(math.radians(real_brg)), math.cos(math.radians(real_brg))
                along = ex * dx + ey * dy                                        # + : радар ПОПЕРЕДУ реальності
                M["hdg_err"].append(herr)
                M["along"].append(along)
                M["fix_err"].append(S.hav(la0, lo0, lf1[0], lf1[1]))
                man = maneuvering(tid)
                M["miss_man" if man else "miss_str"].append(M["fix_err"][-1])
                M["still_man" if man else "still_str"].append(moved)      # якби стояла на останній реальній точці
                flag = " ⚠ НЕ ТУДИ" if herr > 90 else ""
                flag += " ⚠ ПОСПІШАВ" if along > 3 else ""
                lines.append(f"   · #{tid} {t['sub']}: курс радара {round(h0)}° / реально {round(real_brg)}° (похибка {round(herr)}°), "
                             f"випередив на {along:+.1f} км, промах {M['fix_err'][-1]:.1f} км{flag}")
    out(f"{kyiv(ts)} #{pid}{' ↩' + str(rid) if rid else ''} «{text.replace(chr(10), ' ')[:90]}»")
    for l in lines:
        out(l)

def summary():
    out("\n══════ ПІДСУМОК ══════")
    out(f"повідомлень: {M['msgs']} · нових цілей: {M['born']} · стрибків >25 км: {M['jumps25']}")
    out(f"«⚠️ нереально швидко» між мітками: {len(UNREAL)} з {MARK_N[0]} ({100 * len(UNREAL) / max(1, MARK_N[0]):.0f}%)")
    for u in sorted([x for x in UNREAL if x[2] >= int(os.environ.get("UNREAL_MINSEC", "0"))], reverse=True)[:int(os.environ.get("UNREAL_TOP", "12"))]:
        out(f"   {u[0]:>6} км/год ({u[1]} км за {u[2]} с) #{u[6]} {u[3]} {u[5]}")
        out(f"          було: #{u[10]} «{u[7]}» → {u[8]}")
        out(f"          стало: ↩{u[11]} «{u[4]}» → {u[9]}")
    if M["hdg_err"]:
        he, al, fe = M["hdg_err"], M["along"], M["fix_err"]
        out(f"курс: перевірок {len(he)}, медіана похибки {statistics.median(he):.0f}°, "
            f"«не туди» (>90°): {sum(1 for x in he if x > 90)} ({100 * sum(1 for x in he if x > 90) / len(he):.0f}%)")
        out(f"поспіх: медіана {statistics.median(al):+.1f} км, випереджав >3 км: {sum(1 for x in al if x > 3)} разів, "
            f"медіанний промах до реальної точки {statistics.median(fe):.1f} км")
        for k, lbl in (("man", "маневрує"), ("str", "летить прямо")):
            if M["miss_" + k]:
                out(f"   {lbl}: випадків {len(M['miss_' + k])}, промах радара медіана {statistics.median(M['miss_' + k]):.1f} км "
                    f"vs якби стояла на останній точці {statistics.median(M['still_' + k]):.1f} км")
    hit = sum(1 for p in PRED if p[3] is True)
    miss = sum(1 for p in PRED if p[3] is False)
    out(f"прогнози «ймовірно далі»: {len(PRED)}, справдились {hit}, ні {miss}, не перевірити (нема нових точок) {len(PRED) - hit - miss}"
        + (f" → точність {100 * hit / max(1, hit + miss):.0f}%" if hit + miss else ""))
    out(f"сусідній район через «/» дописано: {RELAY['neighbor']} разів")
    if S.relay_state.get("last_err"):
        out(f"⚠ помилка пересилки: {S.relay_state['last_err']}")
    for a, b in RELAY["examples"][:int(os.environ.get("RELAY_EX", "0"))]:
        out(f"   «{a}» → «{b}»")
    if RELAY["src_replies"]:
        out(f"пересилка: надіслано {RELAY['sent']}, відповідей у джерелі {RELAY['src_replies']}, "
            f"з них стали відповідями в нашому каналі {RELAY['threaded']} ({100 * RELAY['threaded'] / RELAY['src_replies']:.0f}%), повторів не переслано {RELAY['skipped']}")
    return {"msgs": M["msgs"], "born": M["born"], "jumps25": M["jumps25"], "born_kab": M.get("born_kab", 0), "j25_kab": M.get("j25_kab", 0),
            "UNREAL": len(UNREAL), "marks": MARK_N[0], "unreal_pct": round(100 * len(UNREAL) / max(1, MARK_N[0]), 1),
            "UNREAL20": M.get("unreal20", 0), "JUMP10": M.get("mark_jump10", 0),
            "PRED": len(PRED), "PRED_HIT": sum(1 for p in PRED if p[3] is True), "PRED_MISS": sum(1 for p in PRED if p[3] is False),
            "hdg_med": statistics.median(M["hdg_err"]) if M["hdg_err"] else None,
            "wrong_pct": (100 * sum(1 for x in M["hdg_err"] if x > 90) / len(M["hdg_err"])) if M["hdg_err"] else None,
            "along_med": statistics.median(M["along"]) if M["along"] else None,
            "rush3": sum(1 for x in M["along"] if x > 3),
            "miss_med": statistics.median(M["fix_err"]) if M["fix_err"] else None,
            "MISS_ALL": round(statistics.median(M["miss_all"]), 2) if M.get("miss_all") else None,
            "MISS_ALL_mean": round(statistics.mean(M["miss_all"]), 2) if M.get("miss_all") else None,
            "n_all": len(M.get("miss_all") or []), "held_pct": round(100 * sum(M.get("miss_all_hold") or []) / max(1, len(M.get("miss_all") or [])), 0),
            "miss_man": statistics.median(M["miss_man"]) if M["miss_man"] else None,
            "miss_str": statistics.median(M["miss_str"]) if M["miss_str"] else None,
            "relay_thread_pct": (100 * RELAY["threaded"] / RELAY["src_replies"]) if RELAY["src_replies"] else None}

# ── джерела ──
def fetch_feed(ch, since_iso):
    since_ts = datetime.datetime.fromisoformat(since_iso).replace(tzinfo=datetime.timezone.utc).timestamp()
    def get(url):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        return urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "replace")
    def strip(h):
        return html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n", h))).strip()
    def parse(page):
        res = []
        for blk in re.split(r'(?=<div class="tgme_widget_message_wrap)', page):
            m = re.search(r'data-post="[^/"]+/(\d+)"', blk)
            if not m:
                continue
            tm = re.search(r'<time[^>]*datetime="([^"]+)"', blk)
            rp = (re.search(r'<a[^>]*class="[^"]*tgme_widget_message_reply[^"]*"[^>]*href="[^"]*/(\d+)', blk)
                  or re.search(r'<a[^>]*href="[^"]*/(\d+)"[^>]*class="[^"]*tgme_widget_message_reply', blk))
            tx = re.search(r'<div class="tgme_widget_message_text[^"]*\bjs-message_text\b[^"]*"[^>]*>(.*?)</div>', blk, re.S)   # не цитата відповіді
            ts = datetime.datetime.fromisoformat(tm.group(1)).timestamp() if tm else None
            res.append([int(m.group(1)), ts, int(rp.group(1)) if rp else None, strip(tx.group(1)) if tx else ""])
        return res
    posts = {p[0]: p for p in parse(get(f"https://t.me/s/{ch}"))}
    for _ in range(25):
        mn = min(posts) if posts else None
        if mn is None:
            break
        more = parse(get(f"https://t.me/s/{ch}?before={mn}"))
        if not more:
            break
        for p in more:
            posts[p[0]] = p
        if min((p[1] for p in more if p[1]), default=since_ts) < since_ts:
            break
    return sorted((p for p in posts.values() if p[1] and p[1] >= since_ts), key=lambda p: p[0])

def run_posts(posts, ch):
    by_id = {p[0]: p[3] for p in posts}
    S.tracks.clear()
    if posts:
        CLOCK[0] = posts[0][1]
    for pid, ts, rid, text in posts:
        feed_one(pid, ts, rid, text, ch, by_id)
    advance_to(CLOCK[0] + 120)
    return summary()

def save_log(tag):
    os.makedirs(LOG_DIR, exist_ok=True)
    p = os.path.join(LOG_DIR, f"console_{tag}_{_rt.strftime('%Y-%m-%d_%H-%M-%S')}.txt")
    with _open(p, "w", encoding="utf-8") as fh:
        fh.write("\n".join(OUT))
    print(f"\nлог: {p}")

def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "say"
    if mode == "feed":
        ch = sys.argv[2] if len(sys.argv) > 2 else "eyes_everywhere_ua"
        since = sys.argv[3] if len(sys.argv) > 3 else (datetime.datetime.utcnow() - datetime.timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M")
        posts = fetch_feed(ch, since)
        cache = os.path.join(LOG_DIR, f"feed_{ch}.json")
        os.makedirs(LOG_DIR, exist_ok=True)
        with _open(cache, "w", encoding="utf-8") as fh:
            json.dump(posts, fh, ensure_ascii=False)
        out(f"стрічка @{ch}: {len(posts)} постів (кеш: {cache})")
        res = run_posts(posts, ch)
        save_log("feed")
        print("METRICS " + json.dumps(res, ensure_ascii=False))
    elif mode == "cached":                       # той самий кеш ще раз (порівняння версій без нового завантаження)
        p = sys.argv[2]
        posts = json.load(_open(p, encoding="utf-8"))
        ch = re.sub(r"^feed_|\.json$", "", os.path.basename(p)) or "eyes_everywhere_ua"
        res = run_posts(posts, ch)
        print("METRICS " + json.dumps(res, ensure_ascii=False))
    elif mode == "log":
        recs = [json.loads(l) for l in _open(sys.argv[2], encoding="utf-8") if l.strip()]
        posts, ch = [], (recs[0]["ch"] if recs else "eyes_everywhere_ua")
        for r in recs:
            pid = int(str(r.get("key") or "0").split("/")[-1].split(":")[0] or 0)
            rid = int(str(r["reply"]).split("/")[-1]) if r.get("reply") else None
            posts.append([pid, r["ts"], rid, r["text"]])
        run_posts(posts, ch)
        save_log("log")
    else:
        ch, pid, by_id = "console", 1, {}
        out("Пишіть повідомлення каналу. «+30» — минуло 30 с; «>N текст» — відповідь на пост N; «s» — стан; «q» — вихід.")
        S.tracks.clear()
        while True:
            try:
                ln = input(f"[{kyiv(CLOCK[0])} #{pid}] > ").strip()
            except EOFError:
                break
            if ln in ("q", "exit"):
                break
            if re.fullmatch(r"\+\d+", ln):
                advance_to(CLOCK[0] + int(ln[1:]))
            elif ln != "s":
                rid = None
                mm = re.match(r">(\d+)\s+(.*)", ln)
                if mm:
                    rid, ln = int(mm.group(1)), mm.group(2)
                by_id[pid] = ln
                feed_one(pid, CLOCK[0], rid, ln, ch, by_id)
                pid += 1
            for t in S.tracks.values():
                if not t.get("ended"):
                    g = t.get("goal")
                    out(f"   #{t['id']} {t['sub']} v={S.effective_speed(t)} {place_of(t['lat'], t['lon'])} "
                        + ("ЧЕКАЄ" if t.get("holding") else f"hdg {round(t['hdg'] or 0)}° → {g and g[0]}") + (f" · {t.get('status_msg')}" if t.get("status_msg") else ""))
        summary()
        save_log("say")

if __name__ == "__main__":
    main()
