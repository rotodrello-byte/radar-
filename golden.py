# -*- coding: utf-8 -*-
"""Золотий набір: реальні ланцюжки відповідей каналу (log/hist) як регресійні тести «мозку».

Кожен ланцюжок (голова + відповіді) проганяється окремо, на чистому радарі. Очікування беруться з самого каналу,
а не з радара:
  ONE  — ланцюжок про одну ціль (у голові немає «група/2х/кілька…») → радар веде ОДНУ ціль;
  AT   — після кожного поста «повз/над/біля X» ціль не далі R км від X (точку прийнято, а не відкинуто як «стрибок»);
  TYPE — тип цілі = тип із голови ланцюжка (БпЛА/реактив/КАБ…).

  python tools/golden.py build [N]   — набрати N ланцюжків (за замовч. 400), зберегти tools/golden.json
                                        (і ті, що зараз проходять, — як базу регресій)
  python tools/golden.py             — перевірка: скільки проходить; які з бази зламались
"""
import sys, os, json, glob, random, re, importlib.util
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
mode = sys.argv[1] if len(sys.argv) > 1 else "check"
N = int(sys.argv[2]) if len(sys.argv) > 2 else 400
sys.argv = [sys.argv[0], "say"]
spec = importlib.util.spec_from_file_location("rc", os.path.join(HERE, "radar_console.py"))
RC = importlib.util.module_from_spec(spec); spec.loader.exec_module(RC)
S = RC.S; RC.out = lambda s="": None
GJ = os.path.join(HERE, "golden.json")
MULTI = re.compile(r"\bгруп\w*|\b\d+\s*(?:х|x|шт|од)\b|\bкільк\w+|\bдекільк\w+|\bпар[аиу]\b|\bдва\b|\bдві\b|\bтри\b|\bщ[еі]\s|\d+\s*(?:бпла|шахед)"
                   r"|станом\s+на|загальн\w+\s+по|наразі\s*:|^\s*по\s+(?:реактив|бпла|шахед)|локаційно\s+по|(?:^|\n)\s*\d\s", re.I)
AT_RX = re.compile(r"^\W*(?:повз|над|біля|в\s+районі|районі)\b", re.I)

def kind_of(text):
    tl = (S.clean_post(text) or "").lower()
    ks = sorted({(sb["kind"], sb.get("id")) for sb, _ in S.detect(tl)})
    return ks

def build():
    fs = sorted(glob.glob(os.path.join(ROOT, "log", "hist", "feed_h*.json")))
    chains = []
    for f in fs:
        d = json.load(open(f, encoding="utf-8"))
        ids = {m[0]: m for m in d}
        kids = {}
        for m in d:
            if m[2] and m[2] in ids:
                kids.setdefault(m[2], []).append(m)
        for m in d:
            if m[2] or m[0] not in kids:
                continue
            ch = [m]; q = list(kids[m[0]])
            while q:
                x = q.pop(0); ch.append(x); q += kids.get(x[0], [])
            ch.sort(key=lambda x: x[1])
            if len(ch) < 3 or len(ch) > 25 or ch[-1][1] - ch[0][1] > 3600:
                continue
            ks = kind_of(m[3] or "")
            if len({k for k, _ in ks}) != 1 or MULTI.search(m[3] or ""):
                continue
            if sum(1 for x in ch[1:] if AT_RX.search(S.clean_post(x[3] or "") or "")) < 1:
                continue
            chains.append({"file": os.path.basename(f), "kind": ks[0][0], "sub": ks[0][1], "posts": ch})
    random.Random(7).shuffle(chains)
    return chains[:N]

def run_chain(c):
    S.tracks.clear()
    for k in list(getattr(S, "_ASSIST_SEEN", {})):
        S._ASSIST_SEEN.pop(k, None)
    RC.CLOCK[0] = c["posts"][0][1] - 5
    by_id = {m[0]: m[3] for m in c["posts"]}
    fails = []
    for pid, ts, rid, text in c["posts"]:
        RC.feed_one(pid, ts, rid, text, "ochi", by_id)
        cl = (S.clean_post(text) or "")
        if AT_RX.search(cl):
            r = S.extract_routes(cl.lower())
            if len(r) == 1 and r[0][0]:
                p = r[0][0]
                live = [t for t in S.tracks.values() if not t.get("ended") and t["kind"] == c["kind"]]
                if live:
                    pts = S.MULTI_PLACES.get(p[0]) or [(p[1], p[2])]      # тезки: до найближчої з них
                    d = min(S.hav(t["lat"], t["lon"], a, b) for t in live for a, b in pts)
                    if d > 4.0:
                        fails.append(f"AT {p[0]} {d:.1f} км: «{cl[:50]}»")
    made = [t for t in S.tracks.values() if t["kind"] == c["kind"]]
    if len(made) != 1:
        fails.append(f"ONE: {len(made)} цілей типу {c['kind']}")
    if made and c["sub"] and c["sub"] not in ("drone", "kab") and not any(t.get("sub") == c["sub"] for t in made):
        fails.append(f"TYPE: {c['sub']} → {[t.get('sub') for t in made]}")
    return fails

if mode == "build":
    cs = build()
    res = []
    for i, c in enumerate(cs):
        f = run_chain(c)
        c["ok"] = not f
        res.append(c)
    json.dump(res, open(GJ, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"набрано {len(res)}, проходять зараз {sum(c['ok'] for c in res)}")
else:
    cs = json.load(open(GJ, encoding="utf-8"))
    ok = broke = fixed = 0
    reasons = {}
    for c in cs:
        f = run_chain(c)
        ok += not f
        if c["ok"] and f:
            broke += 1
            print("ЗЛАМАЛОСЬ:", c["file"], c["posts"][0][3][:60].replace("\n", " "), "|", "; ".join(f))
        if not c["ok"] and not f:
            fixed += 1
        for x in f:
            reasons[x.split()[0]] = reasons.get(x.split()[0], 0) + 1
        if f and "-v" in os.environ.get("GOLD_V", ""):
            print("  ✗", c["posts"][0][3][:60].replace("\n", " "), "|", "; ".join(f))
    print(f"золотий набір: {ok}/{len(cs)} проходять (база {sum(c['ok'] for c in cs)}), зламалось {broke}, виправилось {fixed}; причини {reasons}")
    sys.exit(1 if broke else 0)
