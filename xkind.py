# -*- coding: utf-8 -*-
"""Путаниця типів: пост у ланцюжку відповідей (тип названо лише в голові ланцюжка) дістався цілі ІНШОГО виду
(КАБ ↔ реактив/шахед ↔ ракета). python tools/xkind.py [N файлів] — по log/hist, паралельно."""
import sys, os, json, glob, re, subprocess, collections, concurrent.futures as cf
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if len(sys.argv) > 1 and sys.argv[1] == "--one":
    f = sys.argv[2]
    sys.argv = [sys.argv[0], "say"]
    import importlib.util
    spec = importlib.util.spec_from_file_location("rc", os.path.join(HERE, "radar_console.py"))
    RC = importlib.util.module_from_spec(spec); spec.loader.exec_module(RC)
    S = RC.S; RC.out = lambda s="": None
    posts = json.load(open(f, encoding="utf-8"))
    ids = {m[0]: m for m in posts}
    def kinds_of(t):
        tl = (S.clean_post(t or "") or "").lower()
        return {sb["kind"] for sb, _ in S.detect(tl)} if tl else set()
    def head_kinds(m):
        k = 0
        while m and k < 25:
            ks = kinds_of(m[3])
            if ks:
                return ks
            m = ids.get(m[2]); k += 1
        return set()
    res = collections.Counter(); ex = []
    by_id = {m[0]: m[3] for m in posts}
    RC.CLOCK[0] = posts[0][1] - 5
    for pid, ts, rid, text in posts:
        if not (text or "").strip():
            continue
        pre = {t["id"]: (t["lat"], t["lon"], t.get("hdg"), t.get("o")) for t in S.tracks.values() if t["kind"] == "kab" and not t.get("ended")}
        RC.feed_one(pid, ts, rid, text, "ochi", by_id)
        if not rid and not kinds_of(text):
            # не-відповідь без типу, що дісталась КАБу: чи могла це бути КАБ фізично (місце попереду і в межах дальності)?
            key = f"ochi/{pid}"
            r_ = S.extract_routes((S.clean_post(text) or "").lower())
            ref = (r_[0][1] or r_[0][0]) if r_ else None
            for t in S.tracks.values():
                if t["kind"] != "kab" or t["id"] not in pre or not any(k == key or k.startswith(key + ":") for k in t.get("msg_keys", ())):
                    continue
                if not ref:
                    continue
                la, lo, h, o = pre[t["id"]]
                d = S.hav(la, lo, ref[1], ref[2])
                ahead = h is None or d <= 12 or abs(S.ang(S.brg(la, lo, ref[1], ref[2]) - h)) <= 100
                inrange = not o or S.hav(o[0], o[1], ref[1], ref[2]) <= S.KAB_RANGE + 10
                res["nr_kab_ok" if (ahead and inrange) else "nr_kab_IMPLAUS"] += 1
                if not (ahead and inrange) and len(ex) < 16:
                    ex.append(f"КАБ неможливо: «{text[:60]}» ({d:.0f} км, {'позаду' if not ahead else 'за дальністю'})".replace("\n", " "))
        if not rid or kinds_of(text):
            continue
        hk = head_kinds(ids.get(rid))
        if len(hk) != 1:
            continue
        key = f"ochi/{pid}"
        got = {t["kind"] for t in S.tracks.values() if any(k == key or k.startswith(key + ":") for k in t.get("msg_keys", ()))}
        if not got:
            res["none"] += 1
            continue
        h = next(iter(hk))
        if got == {h}:
            res["ok"] += 1
        else:
            res[f"{h}->{'/'.join(sorted(got))}"] += 1
            if len(ex) < 8:
                ex.append(f"{h}→{sorted(got)}: «{(ids[rid][3] or '')[:40]}» ↩ «{text[:50]}»".replace("\n", " "))
    print("XK " + json.dumps({"c": res, "ex": ex}, ensure_ascii=False))
    sys.exit(0)

fs = sorted(glob.glob(os.path.join(ROOT, "log", "hist", "feed_h*.json")))
if len(sys.argv) > 1:
    fs = fs[::max(1, len(fs) // int(sys.argv[1]))]
def one(f):
    r = subprocess.run([sys.executable, __file__, "--one", f], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    for ln in r.stdout.splitlines():
        if ln.startswith("XK "):
            return json.loads(ln[3:])
    return {"c": {"err": 1}, "ex": [r.stderr[-300:]]}
tot = collections.Counter(); exs = []
with cf.ThreadPoolExecutor(int(os.environ.get("EV_JOBS", "11"))) as ex:
    for r in ex.map(one, fs):
        tot.update(r["c"]); exs += r["ex"]
ok = tot.get("ok", 0); bad = sum(v for k, v in tot.items() if "->" in k)
print(f"файлів {len(fs)}: правильний вид {ok}, ЧУЖИЙ вид {bad} ({100 * bad / max(1, ok + bad):.1f}%), не прийнято {tot.get('none', 0)}")
for k, v in tot.most_common():
    if "->" in k:
        print(f"  {k}: {v}")
for e in exs[:30]:
    print("   ", e)
