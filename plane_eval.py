# -*- coding: utf-8 -*-
"""Борти (Су-34 тощо): наскільки значок на мапі там, де канал його називає.
Для кожного рядка про борт із місцем «тут» (вже на пускових/пролітає/над/в районі/під X) — відстань від значка
ДО поста до названого місця, і чи значок спішив (попереду по руху) чи відставав. Плюс: скільки разів борта на мапі
не було зовсім, коли канал про нього писав. python tools/plane_eval.py [кожен N-й файл]"""
import sys, os, json, glob, re, subprocess, collections, statistics, concurrent.futures as cf, math
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if len(sys.argv) > 1 and sys.argv[1] == "--one":
    f = sys.argv[2]
    sys.argv = [sys.argv[0], "say"]
    import importlib.util
    spec = importlib.util.spec_from_file_location("rc", os.path.join(HERE, "radar_console.py"))
    RC = importlib.util.module_from_spec(spec); spec.loader.exec_module(RC)
    S = RC.S; RC.out = lambda s="": None
    R = {"err": [], "along": [], "none": 0, "lines": 0, "made": 0, "ex": []}
    _orig = S.plane_update
    HERE_RX = re.compile(r"вже\s+(?:на|під|біля)|пролітаю?\w*\s|пролетів|в\s+район|над\s|під\s|на\s+пусков|біля\s", re.I)
    def wrapped(line, ch, ts=None):
        now = S.time.time()
        low = line.lower()
        before = {}
        for i, p in S.planes.items():
            S.plane_step(p, now)
            before[i] = (p["lat"], p["lon"], p.get("hdg"))
        R["lines"] += 1
        _orig(line, ch, ts)
        if not S.planes:
            R["none"] += 1
            if len(R["ex"]) < 40:
                R["ex"].append(f"НЕМА: «{line[:80]}»")
            return
        routes = S.extract_routes(low)
        pos = routes[0][0] if routes else None
        if not pos or not HERE_RX.search(low) or not S._air_ok(pos[1], pos[2]) \
                or re.search(r"на\s+пусков|підліта|наближа|напрям|курс|в\s+бік", low):
            return
        cur = max(S.planes.values(), key=lambda p: p["seen"])
        if cur["id"] not in before:
            R["made"] += 1
            return
        la, lo, h = before[cur["id"]]
        e = S.hav(la, lo, pos[1], pos[2])
        R["err"].append(round(e, 2))
        if h is not None and e > 0.3:
            b = S.brg(pos[1], pos[2], la, lo)
            R["along"].append(round(e * math.cos(math.radians(b - h)), 2))     # + значок попереду (спішив), − відставав
        if e > 25 and len(R["ex"]) < 40:
            R["ex"].append(f"{e:.0f} км: «{line[:70]}» (значок був: {cur.get('at')})")
    S.plane_update = wrapped
    _adv = RC.advance_to
    def adv(t_target):           # живий сервер рухає борти при кожній розсилці стану (plane_views) — тут щосекунди
        while RC.CLOCK[0] < t_target:
            _adv(min(t_target, RC.CLOCK[0] + 5.0))
            for p in list(S.planes.values()):
                S.plane_step(p, RC.CLOCK[0])
            for i, p in list(S.planes.items()):
                if RC.CLOCK[0] - p["seen"] > S.AIR_TTL:
                    S.planes.pop(i, None)
    RC.advance_to = adv
    posts = json.load(open(f, encoding="utf-8"))
    by_id = {m[0]: m[3] for m in posts}
    RC.CLOCK[0] = posts[0][1] - 5
    for pid, ts, rid, text in posts:
        if (text or "").strip():
            RC.feed_one(pid, ts, rid, text, "ochi", by_id)
    print("PE " + json.dumps(R, ensure_ascii=False))
    sys.exit(0)

fs = sorted(glob.glob(os.path.join(ROOT, "log", "hist", "feed_h*.json")))
if len(sys.argv) > 1:
    fs = fs[::int(sys.argv[1])]
def one(f):
    r = subprocess.run([sys.executable, __file__, "--one", f], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    for ln in r.stdout.splitlines():
        if ln.startswith("PE "):
            return json.loads(ln[3:])
    return {"err": [], "along": [], "none": 0, "lines": 0, "made": 0, "ex": ["ERR " + r.stderr[-300:]]}
T = {"err": [], "along": [], "none": 0, "lines": 0, "made": 0, "ex": []}
with cf.ThreadPoolExecutor(int(os.environ.get("EV_JOBS", "11"))) as ex:
    for r in ex.map(one, fs):
        for k in T:
            T[k] += r[k]
e, a = T["err"], T["along"]
q = lambda v, p: sorted(v)[int(p * (len(v) - 1))] if v else 0
print(f"файлів {len(fs)}: рядків про борти {T['lines']}, борта на мапі НЕМА після рядка {T['none']}, новий значок на місці {T['made']}")
if e:
    print(f"похибка значка до названого місця: n={len(e)} медіана {statistics.median(e):.1f} км, p75 {q(e,.75):.1f}, p90 {q(e,.9):.1f}, >25 км {sum(x > 25 for x in e)}")
if a:
    print(f"вздовж руху: медіана {statistics.median(a):+.1f} км; спішив >5 км {sum(x > 5 for x in a)}, відставав >5 км {sum(x < -5 for x in a)} (з {len(a)})")
for x in T["ex"][:int(os.environ.get("PE_EX", "15"))]:
    print("   ", x)
