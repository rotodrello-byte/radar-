# -*- coding: utf-8 -*-
"""Оцінка одного дня стрічки: python ev.py <radar_src_dir> <feed.json>  → рядок EV {json}
Метрики по категоріях (jet_city = реактивний, нова точка ≤14 км від центру ЗП):
  miss  — відстань від позиції радара (перед постом) до нової реальної точки
  still — якби стояв на попередній реальній точці
  terr  — середня похибка в ЧАСІ: позиція радара кожні 5 с vs лінійна інтерполяція між двома реальними точками"""
import sys, os, json, statistics, math, importlib.util
SRC = sys.argv[1]
sys.argv = [sys.argv[0]] + sys.argv[2:]
spec = importlib.util.spec_from_file_location("rc", os.path.join(SRC, "tools", "radar_console.py"))
RC = importlib.util.module_from_spec(spec)
spec.loader.exec_module(RC)
S = RC.S
RC.out = lambda s="": None
HOME = S.HOME

NOTES = {"assist": 0, "unreach": 0}      # скільки разів спрацювали допоміжні канали / «недосяжне → інша ціль»
_note0 = S.note
def _note(m, *a, **k):
    if "(допоміжний)" in m:
        NOTES["assist"] += 1
    elif "місце недосяжне" in m:
        NOTES["unreach"] += 1
    return _note0(m, *a, **k)
S.note = _note
D = {}          # cat -> {"miss":[], "still":[], "terr":[]}
KAGE = []       # (вік КАБа с, вздовж км, вбік км, швидкість між двома точками каналу км/год)
def add(cat, k, v):
    D.setdefault(cat, {}).setdefault(k, []).append(v)

def cats(t, la, lo):
    c = ["all"]
    sub = t.get("sub")
    city = S.hav(la, lo, HOME[1], HOME[2]) <= 14.0
    if t["kind"] == "drone":
        c.append("drone")
        if sub == "geran3":
            c.append("jet")
            if city:
                c.append("jet_city")
        elif city:
            c.append("dr_city")
    elif t["kind"] == "kab":
        c.append("kab")
    return c

TRUTH1 = {}
DISP_ALL = os.environ.get("EV_DISP_ALL", "0") == "1"     # екранна поведінка для ВСІХ цілей (шахеди, КАБи), не лише реактивних
SAMPLES = {}    # tid -> [(clock, lat, lon)]
FIXES = {}      # tid -> [(clock, lat, lon)]
REV = [0]
_orig_adv = RC.advance_to
def advance_to(t_target):
    while RC.CLOCK[0] < t_target:
        RC.CLOCK[0] = min(t_target, RC.CLOCK[0] + 1.0)
        if getattr(RC, "EXPIRE", False) and int(RC.CLOCK[0]) % 5 == 0:
            RC.expire(RC.CLOCK[0])
        for t in list(S.tracks.values()):
            S.step(t, RC.CLOCK[0])
        for tid, t in S.tracks.items():
            if (DISP_ALL or t.get("sub") == "geran3") and not t.get("ended") and t["kind"] in ("drone", "kab", "missile"):
                mv = bool(not t.get("holding") and not t.get("loiter") and t.get("hdg") is not None and t.get("goal") and S.effective_speed(t))
                TRUTH1.setdefault(tid, []).append((RC.CLOCK[0], t["lat"], t["lon"], t.get("hdg"), mv, S.effective_speed(t) or t["v"], t["sub"], t["kind"], (t["goal"][1], t["goal"][2]) if t.get("goal") else None))
        if int(RC.CLOCK[0]) % 5 == 0:
            for tid, t in S.tracks.items():
                if not t.get("ended"):
                    SAMPLES.setdefault(tid, []).append((RC.CLOCK[0], t["lat"], t["lon"], t.get("hdg"), bool(t.get("holding") or t.get("loiter") or not S.effective_speed(t)), (t.get("goal") or ("-",))[0]))
RC.advance_to = advance_to

def label(t, pr=None):
    g = t.get("goal")
    if t.get("holding") or not g:
        return "hold"
    if t.get("city_pull"):
        return "pull"
    city1 = S.hav(t["lat"], t["lon"], HOME[1], HOME[2]) <= 14.0
    if not str(g[0]).startswith("курс"):
        pg = (pr or {}).get("goal")
        kept = bool(pg and pg[0] == g[0])
        return ("nkept" if kept else "nnew") + ("C" if city1 else "O")
    if t.get("coast"):
        return "infer" + ("C" if city1 else "O")
    return "course"

_ZPD = {"Шевчик": 3.0, "Правий берег": 3.0, "Острів Хортиця": 3.0, "Промзона": 2.5, "Центр (ЗП)": 2.0, "Аеропорт": 2.0,
        "Піски / Південний": 2.0, "Зелений Яр": 1.8, "Малий ринок / Анголенко": 1.5}
def AREA_R(nm):
    """Фіксований (не з сервера) радіус району — щоб метрика була однакова для обох версій."""
    if not nm or nm.startswith(("край ", "між ", "курс", "підліт")) or "ніше " in nm or nm == S.HOME[0]:
        return 0.0
    if nm in _ZPD:
        return _ZPD[nm]
    return 1.6 if nm in S.ZP_DISTRICTS else 1.2
_orig_feed = RC.feed_one
# допоміжний канал (ASSIST_FEED=шлях до json, ASSIST_CHANNELS=ohlep): його пости вплітаються за часом
ASSIST = [list(m) + ["ohlep"] for m in json.load(open(os.environ["ASSIST_FEED"], encoding="utf-8"))] if os.environ.get("ASSIST_FEED") else []
# кілька допоміжних каналів: ASSIST_FEEDS=cheresh,ohlep,kazhan → log/assist/<канал>/*.json (tools/tg_export.py)
for _ac in [c.strip() for c in os.environ.get("ASSIST_FEEDS", "").split(",") if c.strip()]:
    import glob as _g
    for _f in sorted(_g.glob(os.path.join(SRC, "log", "assist", _ac, "*.json"))):
        ASSIST += [list(m) + [_ac] for m in json.load(open(_f, encoding="utf-8"))]
ASSIST.sort(key=lambda m: m[1])
ASSIST_I = [0]
ASSIST_TXT = {}
def feed_assist(upto):
    import asyncio
    while ASSIST_I[0] < len(ASSIST) and ASSIST[ASSIST_I[0]][1] + 4.0 < upto:
        apid, ats, arid, atext, ach = ASSIST[ASSIST_I[0]]
        ASSIST_I[0] += 1
        if not atext.strip():
            continue
        ASSIST_TXT[f"{ach}/{apid}"] = atext
        if ats + 4.0 < RC.CLOCK[0] - 1:
            continue
        rc = None
        if arid and f"{ach}/{arid}" in ASSIST_TXT:     # як живий сервер: контекст відповіді (post_memory)
            _pt = ASSIST_TXT[f"{ach}/{arid}"]
            _cl = S.clean_post(_pt).lower()
            rc = {"subs": S.detect(_cl), "routes": [], "text": _pt, "pid": f"{ach}/{arid}"}
        advance_to(ats + 4.0)
        asyncio.run(S.process(None, ats, atext, ach, msg_key=f"{ach}/{apid}", reply_ctx=rc))
def feed_one(pid, ts, rid, text, ch, by_id):
    if not text.strip():
        return
    if ASSIST:
        feed_assist(ts + 4.0)
    advance_to(ts + 4.0)
    pre = {tid: (t["lat"], t["lon"], t.get("last_fix"), dict(t)) for tid, t in S.tracks.items() if not t.get("ended")}
    kpre = {tid: (t["lat"], t["lon"], t.get("kfix")) for tid, t in S.tracks.items() if t["kind"] == "kab" and not t.get("ended")}
    _orig_feed(pid, ts, rid, text, ch, by_id)
    for tid, (la0, lo0, kf0) in kpre.items():
        t = S.tracks.get(tid)
        kf1 = t.get("kfix") if t else None
        if kf1 and kf0 and kf1 != kf0 and S.hav(kf0[0], kf0[1], kf1[0], kf1[1]) >= 1.5:
            add("kab", "miss", S.hav(la0, lo0, kf1[0], kf1[1]))
            add("kab", "still", S.hav(kf0[0], kf0[1], kf1[0], kf1[1]))
            # як бачить людина: КАБ попереду (+, «спішить») чи позаду (−, «відстає») справжньої точки вздовж її руху,
            # і наскільки збоку від лінії польоту («веде кудись не туди»)
            _u = S.brg(kf0[0], kf0[1], kf1[0], kf1[1])
            _e = S.hav(kf1[0], kf1[1], la0, lo0)
            _b = S.brg(kf1[0], kf1[1], la0, lo0) if _e > 0.05 else _u
            _al = _e * math.cos(math.radians(_b - _u))
            _cr = abs(_e * math.sin(math.radians(_b - _u)))
            add("kab", "kalong", _al)
            add("kab", "kcross", _cr)
            add("kab", "klag3", 1.0 if _al < -3.0 else 0.0)
            add("kab", "krush3", 1.0 if _al > 3.0 else 0.0)
            _age = kf1[2] - (t.get("born") or kf1[2])
            KAGE.append((round(_age), round(_al, 2), round(_cr, 2), round(S.hav(kf0[0], kf0[1], kf1[0], kf1[1]) / max(1.0, kf1[2] - kf0[2]) * 3600)))
    for tid, t in S.tracks.items():
        lf1 = t.get("last_fix")
        if not lf1 or t.get("ended"):
            continue
        fl = FIXES.setdefault(tid, [])
        if not fl or fl[-1][0] != lf1[2]:
            fl.append((lf1[2], lf1[0], lf1[1], t["sub"], t["kind"], label(t, pre[tid][3] if tid in pre else None), t.get("frm"), (t.get("text") or "")[:70]))
        if tid not in pre:
            continue
        la0, lo0, lf0, _ = pre[tid]
        if lf1 != lf0:
            if lf0 and S.hav(lf0[0], lf0[1], lf1[0], lf1[1]) >= 1.5:
                # промах до РАЙОНУ: «Центр» = будь-де в колі району, а не рівно в мітці (однаково для старої й нової версії)
                _nm = t.get("frm") or ""
                _R = AREA_R(_nm)
                for c in cats(t, lf1[0], lf1[1]):
                    add(c, "miss", S.hav(la0, lo0, lf1[0], lf1[1]))
                    add(c, "amiss", max(0.0, S.hav(la0, lo0, lf1[0], lf1[1]) - _R))
                    add(c, "still", S.hav(lf0[0], lf0[1], lf1[0], lf1[1]))
RC.feed_one = feed_one

posts = json.load(open(sys.argv[1], encoding="utf-8"))
ch = "day"
res = RC.run_posts(posts, ch)

# похибка в часі між реальними точками
AGE = {}
for tid, fx in FIXES.items():
    sm = SAMPLES.get(tid) or []
    for (t0, a0, b0, sub, kind, lab, frm0, txt0), (t1, a1, b1, _s1, _k1, _l1, frm1, txt1) in zip(fx, fx[1:]):
        if not (10 <= t1 - t0 <= 240) or S.hav(a0, b0, a1, b1) < 1.5:
            continue
        tt = {"sub": sub, "kind": kind}
        cc = cats(tt, a1, b1)
        _pv = None
        _wm = []
        _st = []
        for (c, la, lo, h, hold, gname) in sm:
            if t0 < c < t1:
                f = (c - t0) / (t1 - t0)
                ila, ilo = a0 + (a1 - a0) * f, b0 + (b1 - b0) * f
                e = S.hav(la, lo, ila, ilo)
                # «поспішає»: радар попереду справжньої точки вздовж її руху більш ніж на 2 км;
                # «не той курс»: ніс радара >90° від справжнього напрямку (fix0→fix1)
                _tb = S.brg(a0, b0, a1, b1)
                _al = e * math.cos(math.radians(S.brg(ila, ilo, la, lo) - _tb)) if e > 0.05 else 0.0
                for k in cc:
                    add(k, "terr", e)
                    add(k, "rush", 1.0 if _al > 2.0 else 0.0)
                    if h is not None:
                        add(k, "wdir", 1.0 if abs(S.ang(h - _tb)) > 90 else 0.0)
                    _ag = c - t0
                    add(k, "age", _ag)
                    AGE.setdefault(k, []).append((_ag, e))
                # «летить не туди» як бачить людина: значок РУХАЄТЬСЯ (не стоїть) у бік >90° від справжнього fix0→fix1
                if _pv is not None and not hold and S.hav(_pv[0], _pv[1], la, lo) > 0.05:
                    _bad = abs(S.ang(S.brg(_pv[0], _pv[1], la, lo) - _tb)) > 90
                    _wm.append(_bad)
                    for k in cc:
                        add(k, "wmove", 1.0 if _bad else 0.0)
                    if "jet_city" in cc:
                        add("jc_" + lab, "wmove", 1.0 if _bad else 0.0)
                _st.append(hold)
                for k in cc:
                    add(k, "stand", 1.0 if hold else 0.0)
                _pv = (la, lo, gname)
                if "jet_city" in cc:
                    add("jc_" + lab, "terr", e)
                    add("jc_" + lab, "still", S.hav(a0, b0, ila, ilo))
                    add("jc_" + lab, "stand", 1.0 if hold else 0.0)
                    if h is not None:
                        add("jc_" + lab, "wdir", 1.0 if abs(S.ang(h - _tb)) > 90 else 0.0)
        if os.environ.get("EV_WDUMP") and "jet_city" in cc and len(_wm) >= 2 and sum(_wm) * 2 >= len(_wm):
            with open(os.environ["EV_WDUMP"], "a", encoding="utf-8") as _fh:
                _fh.write(json.dumps({"feed": os.path.basename(sys.argv[1]), "tid": tid, "t0": round(t0), "dt": round(t1 - t0),
                                      "km": round(S.hav(a0, b0, a1, b1), 1), "lab": lab, "fix0": frm0, "fix1": frm1,
                                      "goal": _pv[2] if _pv else None, "bad": sum(_wm), "n": len(_wm),
                                      "txt0": txt0, "txt1": txt1}, ensure_ascii=False) + "\n")
# екранна точка (порт клієнта)
if os.environ.get("EV_DISP", "1") == "1":
    import follow
    for tid, tr in TRUTH1.items():
        d = follow.Disp()
        dpos = {}
        prev_c = None
        dk = None
        def _flush(dd, kk):
            if dd and kk and dd.n_mv:
                add("d_" + kk, "crab", dd.n_crab / dd.n_mv)
                add("d_" + kk, "fast", dd.n_fast / dd.n_mv)
                add("d_" + kk, "spin", dd.n_spin / max(1, dd.n_mv))
                add("d_" + kk, "mvn", dd.n_mv)
            if dd and kk and dd.n_sk:
                add("d_" + kk, "skew", dd.n_skew / dd.n_sk)
        for (c, la, lo, h, mv, v, sub, kind, gl) in tr:
            if prev_c is not None and c - prev_c > 1.5:
                _flush(d, dk)
                d = follow.Disp()          # трек зникав
            dk = "kab" if kind == "kab" else ("jet" if sub == "geran3" else ("missile" if kind == "missile" else "shahed"))
            T = {"lat": la, "lon": lo, "hdg": h, "moving": mv, "v": v, "sub": sub, "kind": kind, "goal": gl}
            for _ in range(4):
                d.update(T, 0.25)
            prev_c = c
            dpos[int(c)] = (d.lat, d.lon)
            if sub == "geran3" and S.hav(la, lo, HOME[1], HOME[2]) <= 14.0:
                add("jet_city", "dlag", S.hav(d.lat, d.lon, la, lo))
        _flush(d, dk)
        fx = FIXES.get(tid) or []
        if not tr or tr[0][6] != "geran3":
            continue
        for (t0, a0, b0, *_a), (t1, a1, b1, *_b) in zip(fx, fx[1:]):
            if not (10 <= t1 - t0 <= 240) or S.hav(a0, b0, a1, b1) < 1.5 or S.hav(a1, b1, HOME[1], HOME[2]) > 14.0:
                continue
            for c in range(int(t0) + 5, int(t1), 5):
                if c in dpos:
                    f = (c - t0) / (t1 - t0)
                    add("jet_city", "dterr", S.hav(dpos[c][0], dpos[c][1], a0 + (a1 - a0) * f, b0 + (b1 - b0) * f))
# розвороти >120° між послідовними семплами без нової точки (самовільні)
for tid, sm in SAMPLES.items():
    fxt = {round(f[0]) for f in FIXES.get(tid, [])}
    for (c0, _a0, _b0, h0, *_r0), (c1, _a1, _b1, h1, *_r1) in zip(sm, sm[1:]):
        if h0 is not None and h1 is not None and c1 - c0 <= 6 and abs(S.ang(h1 - h0)) > 120 \
                and not any(c0 - 5 <= x <= c1 for x in fxt):
            REV[0] += 1

RAW = {c: d for c, d in D.items()}
if os.environ.get("EV_DUMP"):
    json.dump({str(k): v for k, v in FIXES.items()}, open(os.environ["EV_DUMP"] + os.path.basename(sys.argv[1]), "w", encoding="utf-8"))
if os.environ.get("EV_AGE"):
    json.dump(AGE, open(os.environ["EV_AGE"] + os.path.basename(sys.argv[1]), "w"))
if os.environ.get("EV_KAGE"):
    json.dump(KAGE, open(os.environ["EV_KAGE"] + os.path.basename(sys.argv[1]), "w"))
for _k in list(RAW):
    RAW[_k].pop("age", None)
out = {"raw": RAW, "jumps25": res["jumps25"], "born": res["born"], "unreal20": res["UNREAL20"], "rev": REV[0], "born_kab": res.get("born_kab", 0), "j25_kab": res.get("j25_kab", 0)}
for c, d in D.items():
    for k, v in d.items():
        out[f"{c}.{k}.n"] = len(v)
        out[f"{c}.{k}.med"] = round(statistics.median(v), 3)
        out[f"{c}.{k}.mean"] = round(statistics.mean(v), 3)
out["notes"] = NOTES
print("EV " + json.dumps(out, ensure_ascii=False))
