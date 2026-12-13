# -*- coding: utf-8 -*-
"""Порт клієнтського updateDisplay (index.html) на Python — щоб поміряти, наскільки ЕКРАННА точка відстає від істини,
і як вона ВИГЛЯДАЄ: чи летить носом уперед (а не боком), чи не робить ривків швидкості.
F_NEW=1 — нова логіка (05.12): ніс завжди вздовж руху значка; стояча ціль спершу довертає, потім рухається."""
import math, os
KM = 111.2
GLIDE_S = float(os.getenv("F_GLIDE_S", "20"))      # стрибок > max(2, v·GLIDE_S) → прямий переліт
GLIDE_MIN = float(os.getenv("F_GLIDE_MIN", "2.0"))
MAXK = float(os.getenv("F_MAXK", "1.2"))
JET_TURN = float(os.getenv("F_JET_TURN", "10"))
NEW = os.getenv("F_NEW", "0") == "1"
LEAD_S = 5.0

def hav(a1, o1, a2, o2):
    r = math.radians
    d = math.sin(r(a2 - a1) / 2) ** 2 + math.cos(r(a1)) * math.cos(r(a2)) * math.sin(r(o2 - o1) / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(d)))
def brg(a1, o1, a2, o2):
    r = math.radians
    y = math.sin(r(o2 - o1)) * math.cos(r(a2))
    x = math.cos(r(a1)) * math.sin(r(a2)) - math.sin(r(a1)) * math.cos(r(a2)) * math.cos(r(o2 - o1))
    return (math.degrees(math.atan2(y, x)) + 360) % 360
def fwd(la, lo, h, km):
    return la + km * math.cos(math.radians(h)) / KM, lo + km * math.sin(math.radians(h)) / (KM * math.cos(math.radians(la)))
def angd(a, b):
    return (a - b + 540) % 360 - 180
def toXY(la0, lo0, la, lo):
    return ((lo - lo0) * KM * math.cos(math.radians(la0)), (la - la0) * KM)
def fromXY(la0, lo0, x, y):
    return la0 + y / KM, lo0 + x / (KM * math.cos(math.radians(la0)))
def hv(h):
    r = math.radians(h); return math.sin(r), math.cos(r)

def turn_rate(sub, kind):
    if sub in ("fpv", "molniya", "lancet"): return 30
    if kind == "kab": return 5
    if kind == "missile": return 6
    if sub == "geran3": return JET_TURN
    return 12

class Disp:
    def __init__(self):
        self.lat = None; self.lon = None; self.hdg = None; self.gl = None; self.vd = None
        self.n_mv = 0; self.n_crab = 0; self.n_fast = 0; self.n_spin = 0; self.n_skew = 0; self.n_sk = 0

    def update(self, T, dt):
        pla, plo, ph = self.lat, self.lon, self.hdg
        self._update(T, dt)
        # «косо»: конус біля носа vs пунктир «значок → мета» (обидва малює клієнт) — розходяться > 20°?
        g = T.get("goal")
        if g and T["moving"] and self.hdg is not None and hav(self.lat, self.lon, g[0], g[1]) > 3.0:
            self.n_sk += 1
            if abs(angd(brg(self.lat, self.lon, g[0], g[1]), self.hdg)) > 20:
                self.n_skew += 1
        # як це бачить людина: значок рухається помітно — чи дивиться ніс туди, куди він їде?
        if pla is not None and self.hdg is not None and dt > 0:
            d = hav(pla, plo, self.lat, self.lon)
            v = max(20.0, T["v"] or 185)
            spd = d / dt * 3600
            if spd > 0.25 * v and d > 0.004:
                self.n_mv += 1
                if abs(angd(brg(pla, plo, self.lat, self.lon), self.hdg)) > 25:
                    self.n_crab += 1                       # летить боком / задом
                if spd > 1.35 * v:
                    self.n_fast += 1                       # ривок: значок мчить швидше за ціль
            if ph is not None and abs(angd(self.hdg, ph)) / dt > 45:
                self.n_spin += 1                           # ніс «клацає» швидше 45°/с

    def _update(self, T, dt):
        """T: dict lat lon hdg moving v sub kind"""
        if self.lat is None:
            self.lat, self.lon, self.hdg = T["lat"], T["lon"], T["hdg"]; return
        v = max(20.0, T["v"] or 185); vks = v / 3600
        rate = turn_rate(T["sub"], T["kind"])
        moving = T["moving"]
        gap = hav(self.lat, self.lon, T["lat"], T["lon"])
        def turnTo(want, mul=1):
            if self.hdg is None:
                self.hdg = want; return
            st = rate * mul * dt
            self.hdg = (self.hdg + max(-st, min(st, angd(want, self.hdg))) + 360) % 360
        if not self.gl and gap > max(GLIDE_MIN, vks * GLIDE_S):
            if NEW:
                self.gl = {"el": 0.0, "T": max(2.5, min(6, gap / (vks * 5)))}
            else:
                self.gl = {"el": 0.0, "T": max(2.5, min(4, gap / (vks * 12)))}
        if self.gl:
            g = self.gl
            if g.get("tl") and hav(g["tl"][0], g["tl"][1], T["lat"], T["lon"]) > 0.3:
                g = self.gl = {"el": 0.0, "T": g["T"]}
            g["tl"] = (T["lat"], T["lon"])
            if NEW and self.hdg is not None:
                # спершу ніс на напрямок перельоту, і лише тоді рух: інакше перші кадри значок їде боком
                ch = brg(self.lat, self.lon, T["lat"], T["lon"])
                off = abs(angd(ch, self.hdg))
                turnTo(ch, 10)
                if off > 35 and gap > 0.05:
                    return
            fP = min(1, g["el"] / g["T"]); eP = fP * fP * (3 - 2 * fP)
            g["el"] += dt
            f = min(1, g["el"] / g["T"]); e = f * f * (3 - 2 * f)
            pla, plo = self.lat, self.lon
            r = 0 if eP >= 1 else min(0.25, (e - eP) / (1 - eP))
            self.lat += (T["lat"] - self.lat) * r; self.lon += (T["lon"] - self.lon) * r
            if NEW:
                if hav(pla, plo, self.lat, self.lon) > 1e-5:
                    turnTo(brg(pla, plo, self.lat, self.lon), 10)   # ніс — завжди куди летить; курс цілі — вже після перельоту
            elif f < 0.66 and hav(pla, plo, self.lat, self.lon) > 1e-5:
                turnTo(brg(pla, plo, self.lat, self.lon), 10)
            elif T["hdg"] is not None:
                turnTo(T["hdg"], 4)
            if f >= 1:
                self.gl = None; self.vd = v if moving else 0
            return
        if moving:
            ex, ey = toXY(self.lat, self.lon, T["lat"], T["lon"]); dx, dy = hv(T["hdg"])
            along = ex * dx + ey * dy
            cross = ex * dy - ey * dx
            lead = max(0.6, vks * LEAD_S * 1.6)
            cu = 0 if abs(cross) < 0.06 else cross
            if NEW and cu:
                # м'яке перехоплення: до лінії курсу не крутимо більше ніж на ~15° (було до 60–70° при зсуві 1–2 км);
                # решту бічного зсуву «зносить» дрейфом ≤0.3·v — ніс лишається вздовж пунктиру
                lead = max(lead, abs(cu) * 3.73)
                dr = math.copysign(min(abs(cu) * min(1.0, dt / 4.0), 0.3 * vks * dt), cu)
                self.lat, self.lon = fromXY(self.lat, self.lon, dr * dy, -dr * dx)
                cu -= dr
            gla, glo = fromXY(self.lat, self.lon, cu * dy + lead * dx, -cu * dx + lead * dy)
            vW = v * max(0.35, min(MAXK, 1 + along / (vks * 6)))
        else:
            if gap < 0.03:
                self.lat, self.lon, self.vd = T["lat"], T["lon"], 0
                if self.hdg is None and T["hdg"] is not None: self.hdg = T["hdg"]
                return
            gla, glo = T["lat"], T["lon"]
            vW = min(v, gap / 1.5 * 3600)
        want = brg(self.lat, self.lon, gla, glo)
        off = 0 if self.hdg is None else abs(angd(want, self.hdg))
        if moving and off > 100 and self.hdg is not None and abs(angd(T["hdg"], self.hdg)) < 60:
            want = T["hdg"]; vW = v * 0.35
        elif not moving:
            vW *= max(0.15, math.cos(min(math.pi / 2, math.radians(off))))
        elif off > 25:
            vW = min(vW, v)
        if not moving:
            ch = brg(self.lat, self.lon, gla, glo)
            if NEW:
                if gap < 0.35:
                    # дрібна поправка стоячої цілі: тихо підсуваємо, ніс не чіпаємо (не «розвертається на місці»)
                    stp = min(gap, gap * min(1.0, dt / 2.5))
                    self.lat, self.lon = fwd(self.lat, self.lon, ch, stp)
                    self.vd = 0
                    return
                o2 = 0 if self.hdg is None else abs(angd(ch, self.hdg))
                turnTo(ch, 6)
                k = max(0.0, math.cos(math.radians(min(90.0, o2))))   # їде лише носом уперед
                stp = min(gap, min(v, gap / 1.2 * 3600) * dt / 3600 * k)
            else:
                turnTo(ch, 6)
                stp = min(gap, min(v, gap / 1.2 * 3600) * dt / 3600)
            self.lat, self.lon = fwd(self.lat, self.lon, ch, stp)
            self.vd = stp / max(dt, 1e-3) * 3600
            return
        turnTo(want)
        if self.vd is None: self.vd = v if moving else 0
        self.vd += (vW - self.vd) * min(1, dt * 1.5)
        if self.vd > 0.5 and self.hdg is not None:
            self.lat, self.lon = fwd(self.lat, self.lon, self.hdg, self.vd * dt / 3600)
