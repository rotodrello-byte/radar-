# -*- coding: utf-8 -*-
"""Офлайн: який предиктор найкраще вгадує наступну реальну точку реактивного над містом."""
import json, glob, math, os, statistics, itertools
HERE = os.path.dirname(os.path.abspath(__file__))
H = (47.838, 35.139)
K = 111.2
def xy(la, lo):
    return ((lo - H[1]) * K * math.cos(math.radians(H[0])), (la - H[0]) * K)
SEQ = []
for f in sorted(glob.glob(os.path.join(HERE, "fx", "*.json"))):
    d = json.load(open(f, encoding="utf-8"))
    for tid, fx in d.items():
        pts = [(t, *xy(la, lo), sub) for t, la, lo, sub, kind in fx if kind == "drone"]
        SEQ.append((os.path.basename(f), tid, pts))
CASES = []   # (P0, P1, P2, prev-prev or None)
for fn, tid, pts in SEQ:
    for i in range(1, len(pts) - 1):
        p0, p1, p2 = pts[i - 1], pts[i], pts[i + 1]
        if p1[3] != "geran3" and p2[3] != "geran3":
            continue
        d01 = p1[0] - p0[0]; d12 = p2[0] - p1[0]
        if not (10 <= d12 <= 240):
            continue
        if math.hypot(p2[1] - p1[1], p2[2] - p1[2]) < 1.5:
            continue
        if math.hypot(p2[1], p2[2]) > 14.0:
            continue
        pm = pts[i - 2] if i >= 2 else None
        CASES.append((p0, p1, p2, pm))
print("cases", len(CASES))

def interp_err(pred, p1, p2, step=5.0):
    """похибка в часі: pred(τ) → (x,y); істина — лінійно P1→P2"""
    T = p2[0] - p1[0]
    errs = []
    tau = step
    while tau < T:
        f = tau / T
        tx, ty = p1[1] + (p2[1] - p1[1]) * f, p1[2] + (p2[2] - p1[2]) * f
        px, py = pred(tau)
        errs.append(math.hypot(px - tx, py - ty))
        tau += step
    px, py = pred(T)
    return errs, math.hypot(px - p2[1], py - p2[2])

def mk(params):
    k_cv, vmax, home_k, hd_max, dmax = params
    def builder(p0, p1, p2, pm):
        d01 = p1[0] - p0[0]
        vx = vy = 0.0
        if 10 <= d01 <= 600:
            dx, dy = p1[1] - p0[1], p1[2] - p0[2]
            dist = math.hypot(dx, dy)
            if dist >= 1.5:
                sp = min(dist / d01, vmax / 3600)
                vx, vy = dx / dist * sp, dy / dist * sp
        hx, hy = -p1[1], -p1[2]
        hdn = math.hypot(hx, hy)
        def pred(tau):
            x = p1[1] + k_cv * vx * tau
            y = p1[2] + k_cv * vy * tau
            if hdn > 0.5 and home_k > 0:
                m = min(home_k * tau / 3600 * 600, hdn, hd_max)
                x += hx / hdn * m; y += hy / hdn * m
            # обмеження відходу від P1
            r = math.hypot(x - p1[1], y - p1[2])
            if r > dmax:
                x = p1[1] + (x - p1[1]) / r * dmax; y = p1[2] + (y - p1[2]) / r * dmax
            return x, y
        return pred
    return builder

def score(builder):
    allerr, miss = [], []
    for c in CASES:
        e, m = interp_err(builder(*c), c[1], c[2])
        allerr += e; miss.append(m)
    return statistics.mean(allerr), statistics.median(allerr), statistics.mean(miss), statistics.median(miss)

print("stand        ", ["%.2f" % x for x in score(mk((0, 600, 0, 0, 99)))])
best = []
for k_cv in (0, 0.3, 0.5, 0.7, 1.0):
    for vmax in (300, 450, 600):
        for home_k in (0, 0.1, 0.2, 0.35, 0.5):
            for hd_max in (1.5, 3, 6):
                for dmax in (3, 5, 8, 99):
                    s = score(mk((k_cv, vmax, home_k, hd_max, dmax)))
                    best.append((s[0], s, (k_cv, vmax, home_k, hd_max, dmax)))
best.sort()
for b in best[:12]:
    print(b[2], ["%.2f" % x for x in b[1]])
# статистика: швидкість між точками над містом
sp = [math.hypot(c[2][1] - c[1][1], c[2][2] - c[1][2]) / (c[2][0] - c[1][0]) * 3600 for c in CASES]
print("apparent speed P1->P2 km/h median", statistics.median(sp), "mean", statistics.mean(sp))
dts = [c[2][0] - c[1][0] for c in CASES]
print("dt median", statistics.median(dts))
# кут між попереднім рухом і наступним
angs = []
for p0, p1, p2, pm in CASES:
    a1 = math.atan2(p1[1] - p0[1], p1[2] - p0[2]); a2 = math.atan2(p2[1] - p1[1], p2[2] - p1[2])
    if math.hypot(p1[1] - p0[1], p1[2] - p0[2]) >= 1.5:
        angs.append(abs((math.degrees(a2 - a1) + 180) % 360 - 180))
print("turn angle prev->next median", statistics.median(angs), " >90:", sum(a > 90 for a in angs) / len(angs))
