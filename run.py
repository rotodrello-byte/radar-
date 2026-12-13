# -*- coding: utf-8 -*-
"""python run.py <src_dir> <label> [K=V ...]  — 10 днів паралельно, зведення по категоріях"""
import sys, os, json, subprocess, statistics, concurrent.futures as cf
HERE = os.path.dirname(os.path.abspath(__file__))
src, label = sys.argv[1], sys.argv[2]
env = dict(os.environ)
for kv in sys.argv[3:]:
    k, v = kv.split("=", 1)
    env[k] = v
env["PYTHONIOENCODING"] = "utf-8"
LOG = os.path.join(r"C:\Users\Oleg\Desktop\radar\radar\log")
days = [os.path.join(LOG, f"feed_day{i}.json") for i in range(1, 11)]
import glob
if env.get("FEEDS") == "recent":     # свіжі пости 03–05.12 (tools/fetch_web.py), порізані на сесії
    days = sorted(glob.glob(os.path.join(LOG, "recent", "feed_r*.json")))
elif env.get("FEEDS") == "all":      # 10 днів + свіжі
    days += sorted(glob.glob(os.path.join(LOG, "recent", "feed_r*.json")))
if env.get("FEEDS", "").startswith("dir:"):   # 11.12: будь-яка тека з *.json (напр. свіжа стрічка, порізана на сесії)
    days = sorted(glob.glob(os.path.join(env["FEEDS"][4:], "*.json")))
if env.get("FEEDS") == "hist":       # 3 місяці з експорту каналу (tools/tg_export.py)
    days = sorted(glob.glob(os.path.join(LOG, "hist", "feed_h*.json")))
    if env.get("HSPLIT") in ("even", "odd"):      # навчання на парних, перевірка на непарних (і навпаки)
        days = days[0 if env["HSPLIT"] == "even" else 1::2]
    if env.get("HFROM"):                # лише рейди від цього часу (unix) — напр. період, де є допоміжні канали
        days = [p for p in days if (json.load(open(p, encoding="utf-8")) or [[0, 0]])[0][1] >= float(env["HFROM"])]
    if env.get("HSUB"):                 # кожен N-й файл — для швидких перевірок
        days = days[::int(env["HSUB"])]
    days.sort(key=os.path.getsize, reverse=True)      # великі першими — рівніше завантаження ядер

def one(p, tries=2):
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, "ev.py"), src, p], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=HERE, timeout=3600)
    except subprocess.TimeoutExpired:
        if tries > 1:
            return one(p, tries - 1)
        raise
    for ln in r.stdout.splitlines():
        if ln.startswith("EV "):
            return json.loads(ln[3:])
    raise RuntimeError(p + "\n" + r.stdout[-2000:] + r.stderr[-3000:])

with cf.ThreadPoolExecutor(int(env.get("EV_JOBS", "11"))) as ex:
    res = list(ex.map(one, days))
pool = {}
tot = {"jumps25": 0, "born": 0, "unreal20": 0, "rev": 0, "born_kab": 0, "j25_kab": 0}
for r in res:
    for k in tot:
        tot[k] += r.get(k, 0)
    for k, v in (r.get("notes") or {}).items():
        tot["n_" + k] = tot.get("n_" + k, 0) + v
    for c, d in r["raw"].items():
        for k, v in d.items():
            pool.setdefault(c, {}).setdefault(k, []).extend(v)
def p90(v):
    v = sorted(v); return v[int(0.9 * (len(v) - 1))]
summ = {"label": label, **tot}
lines = [f"== {label}  jumps25={tot['jumps25']} born={tot['born']} unreal20={tot['unreal20']} rev={tot['rev']} born_kab={tot['born_kab']} j25_kab={tot['j25_kab']} assist={tot.get('n_assist', 0)} unreach={tot.get('n_unreach', 0)}"]
for c in ("all", "drone", "jet", "jet_city", "dr_city", "kab", "d_shahed", "d_jet", "d_kab", "d_missile",
          "jc_hold", "jc_pull", "jc_nkeptC", "jc_nkeptO", "jc_nnewC", "jc_nnewO", "jc_inferC", "jc_inferO", "jc_course"):
    d = pool.get(c) or {}
    seg = []
    for k in ("miss", "amiss", "still", "terr", "dterr", "dlag", "rush", "wdir", "kalong", "kcross", "klag3", "krush3",
              "crab", "fast", "spin", "skew", "wmove", "stand"):
        v = d.get(k) or []
        if v:
            seg.append(f"{k} n={len(v)} med={statistics.median(v):.2f} mean={statistics.mean(v):.2f} p90={p90(v):.1f}")
            summ[f"{c}.{k}.med"] = round(statistics.median(v), 3)
            summ[f"{c}.{k}.mean"] = round(statistics.mean(v), 3)
    lines.append(f"  {c:9s} " + " | ".join(seg))
print("\n".join(lines))
with open(os.path.join(HERE, "results.jsonl"), "a", encoding="utf-8") as fh:
    fh.write(json.dumps(summ, ensure_ascii=False) + "\n")
