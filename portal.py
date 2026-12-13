# -*- coding: utf-8 -*-
"""Техпідтримка (баги зі скриншотами) і шар «Мапа фронту».

* /api/support — тестер надсилає звернення: тип, текст, до 3 скриншотів, технічні дані браузера.
  Звернення зберігаються у файл і (якщо є Telethon-сесія) у «Збережені повідомлення» Telegram — як коди й новини,
  бо диск Render очищується при перезапуску. Скриншоти теж ідуть у «Збережені», тож власник бачить їх і в Telegram.
* /admin/api/support — власник бачить усі звернення, відповідає, закриває. Відповідь тестер бачить у радарі.
* /api/front — мапа фронту з Google My Maps (KML) у вигляді JSON для шару на карті радара. Кеш 10 хв.
"""
import asyncio
import base64
import io
import json
import os
import re
import time
import xml.etree.ElementTree as ET

from aiohttp import web

import access

HERE = os.path.dirname(os.path.abspath(__file__))
SUP_FILE = os.path.join(HERE, "support.json")
SUP_DIR = os.path.join(HERE, "support_files")
SUP_TAG = "ZPRADARSUPPORT"
SUP_MAX = 500
SUP_IMG_MAX = 3
SUP_IMG_BYTES = 2_500_000
SUP_KINDS = {"bug": "Баг", "idea": "Пропозиція", "question": "Питання", "data": "Неточна ціль"}

FRONT_MID = os.getenv("FRONT_MAP_MID", "1zy-IpCKx-JMGJab9pcvfzXHExCHXCws").strip()
FRONT_TTL = 600

sup = {"items": [], "tg_msg": None, "tg_loaded": False}
_get_client = [lambda: None]
_sup_lock = asyncio.Lock()
_rate = {}
_front = {"ts": 0, "data": None, "err": None}


def _json(d, status=200):
    return web.json_response(d, status=status, headers={"Cache-Control": "no-store"},
                             dumps=lambda o: json.dumps(o, ensure_ascii=False))


def _clean(v, n, keep_lines=False):
    s = str(v or "")
    if keep_lines:
        s = "\n".join(" ".join(x.split()) for x in s.replace("\r", "").split("\n")).strip()
    else:
        s = " ".join(s.split())
    return s[:n]


# ───────── сховище звернень ─────────
def _load_file():
    try:
        with open(SUP_FILE, encoding="utf-8") as fh:
            sup["items"] = (json.load(fh) or {}).get("items", [])[:SUP_MAX]
    except FileNotFoundError:
        pass
    except Exception as e:
        print("підтримка: файл:", repr(e)[:120])


async def _save():
    data = json.dumps({"items": sup["items"][:SUP_MAX]}, ensure_ascii=False)
    try:
        tmp = SUP_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(data)
        os.replace(tmp, SUP_FILE)
    except Exception as e:
        print("підтримка: запис файлу:", repr(e)[:120])
    client = _get_client[0]()
    if client and sup["tg_loaded"]:
        try:
            buf = io.BytesIO(data.encode("utf-8"))
            buf.name = "zp_radar_support.json"
            msg = await asyncio.wait_for(client.send_file("me", buf, caption=SUP_TAG + " — звернення тестерів, не видаляйте",
                                                          force_document=True, silent=True), 20)
            old, sup["tg_msg"] = sup["tg_msg"], msg.id
            if old:
                try:
                    await client.delete_messages("me", [old])
                except Exception:
                    pass
        except Exception as e:
            print("підтримка: Telegram:", repr(e)[:120])


async def store_loop(get_client):
    _get_client[0] = get_client
    _load_file()
    for _ in range(120):
        client = get_client()
        if client:
            try:
                found = []
                async for m in client.iter_messages("me", search=SUP_TAG, limit=10):
                    if getattr(m, "file", None) and str(getattr(m.file, "name", "") or "").endswith(".json"):
                        found.append(m)
                if found:
                    newest = max(found, key=lambda m: m.id)
                    raw = await client.download_media(newest, bytes)
                    items = (json.loads(raw.decode("utf-8")) or {}).get("items", [])
                    have = {it["id"]: it for it in sup["items"]}
                    for it in items:
                        if it.get("id") not in have:
                            sup["items"].append(it)
                    sup["items"] = sorted(sup["items"], key=lambda it: -it.get("ts", 0))[:SUP_MAX]
                    sup["tg_msg"] = newest.id
                sup["tg_loaded"] = True
                return
            except Exception as e:
                print("підтримка: читання з Telegram:", repr(e)[:120])
        await asyncio.sleep(5)


def _sid(req):
    s = req.get("sess")
    return s[1] if s else None


def _label_of(sid):
    if sid == "owner":
        return "Власник"
    meta = access.state["issued"].get(sid) or {}
    return meta.get("label") or f"#{sid}"


def _public(it, admin=False):
    out = {k: it.get(k) for k in ("id", "ts", "kind", "text", "status", "reply", "reply_ts", "contact")}
    out["kind_name"] = SUP_KINDS.get(it.get("kind"), "Інше")
    out["imgs"] = len(it.get("imgs") or [])
    if admin:
        out.update(sid=it.get("sid"), who=_label_of(it.get("sid")), diag=it.get("diag") or {})
    return out


_DATA_URL = re.compile(r"^data:image/(jpeg|jpg|png|webp);base64,([A-Za-z0-9+/=\s]+)$")


def _limited(sid):
    now = time.time()
    lst = [t for t in _rate.get(sid, []) if now - t < 3600]
    _rate[sid] = lst
    return len(lst) >= 15


# ───────── обробники ─────────
async def support_new(req):
    sid = _sid(req)
    if not sid:
        return _json({"ok": False, "error": "потрібен вхід"}, 401)
    if _limited(sid):
        return _json({"ok": False, "error": "Забагато звернень за годину. Спробуйте пізніше."}, 429)
    try:
        d = await req.json()
    except Exception:
        return _json({"ok": False, "error": "Завеликий або некоректний запит (скриншоти до 2.5 МБ)."}, 400)
    kind = d.get("kind") if d.get("kind") in SUP_KINDS else "bug"
    text = _clean(d.get("text"), 4000, keep_lines=True)
    if len(text) < 5:
        return _json({"ok": False, "error": "Опишіть проблему хоча б кількома словами."}, 400)
    diag = d.get("diag") if isinstance(d.get("diag"), dict) else {}
    diag = {str(k)[:40]: _clean(v, 300) for k, v in list(diag.items())[:20]}
    imgs_raw = [x for x in (d.get("images") or []) if isinstance(x, str)][:SUP_IMG_MAX]
    tid = f"s{int(time.time() * 1000)}"
    os.makedirs(SUP_DIR, exist_ok=True)
    files = []
    for i, du in enumerate(imgs_raw):
        m = _DATA_URL.match(du)
        if not m:
            continue
        try:
            raw = base64.b64decode(m.group(2), validate=False)
        except Exception:
            continue
        if not raw or len(raw) > SUP_IMG_BYTES:
            continue
        ext = "png" if m.group(1) == "png" else ("webp" if m.group(1) == "webp" else "jpg")
        fn = f"{tid}_{i}.{ext}"
        with open(os.path.join(SUP_DIR, fn), "wb") as fh:
            fh.write(raw)
        files.append({"f": fn, "tg": None})
    it = {"id": tid, "ts": int(time.time()), "sid": sid, "kind": kind, "text": text,
          "contact": _clean(d.get("contact"), 80), "diag": diag, "imgs": files, "status": "new"}
    # скриншоти — у «Збережені повідомлення» (переживуть перезапуск Render), підпис = текст звернення
    client = _get_client[0]()
    if client:
        try:
            cap = f"{SUP_TAG} {tid} · {SUP_KINDS[kind]} · {_label_of(sid)}\n{text}"[:1000]
            if files:
                msgs = await asyncio.wait_for(client.send_file(
                    "me", [os.path.join(SUP_DIR, f["f"]) for f in files], caption=cap, silent=True), 40)
                msgs = msgs if isinstance(msgs, list) else [msgs]
                for f, mm in zip(files, msgs):
                    f["tg"] = mm.id
            else:
                await asyncio.wait_for(client.send_message("me", cap, silent=True), 20)
        except Exception as e:
            print("підтримка: скриншоти в Telegram:", repr(e)[:150])
    async with _sup_lock:
        sup["items"].insert(0, it)
        sup["items"] = sup["items"][:SUP_MAX]
        await _save()
    _rate.setdefault(sid, []).append(time.time())
    return _json({"ok": True, "item": _public(it)})


async def support_mine(req):
    sid = _sid(req)
    items = [_public(it) for it in sup["items"] if it.get("sid") == sid][:50]
    unread = sum(1 for it in sup["items"] if it.get("sid") == sid and it.get("reply") and not it.get("reply_seen"))
    return _json({"ok": True, "items": items, "unread": unread})


async def support_seen(req):
    sid = _sid(req)
    changed = False
    for it in sup["items"]:
        if it.get("sid") == sid and it.get("reply") and not it.get("reply_seen"):
            it["reply_seen"] = int(time.time())
            changed = True
    if changed:
        async with _sup_lock:
            await _save()
    return _json({"ok": True})


async def _img_bytes(it, i):
    imgs = it.get("imgs") or []
    if not (0 <= i < len(imgs)):
        return None, None
    f = imgs[i]
    p = os.path.join(SUP_DIR, os.path.basename(f["f"]))
    ctype = "image/png" if p.endswith(".png") else ("image/webp" if p.endswith(".webp") else "image/jpeg")
    if os.path.exists(p):
        with open(p, "rb") as fh:
            return fh.read(), ctype
    client = _get_client[0]()
    if client and f.get("tg"):
        try:
            m = await client.get_messages("me", ids=f["tg"])
            if m:
                raw = await asyncio.wait_for(client.download_media(m, bytes), 30)
                os.makedirs(SUP_DIR, exist_ok=True)
                with open(p, "wb") as fh:
                    fh.write(raw)
                return raw, ctype
        except Exception as e:
            print("підтримка: скриншот з Telegram:", repr(e)[:120])
    return None, None


async def support_img(req):
    """Скриншот звернення: власнику — будь-який, тестеру — лише свій."""
    sid = _sid(req)
    tid = req.query.get("t", "")
    try:
        i = int(req.query.get("i", "0"))
    except ValueError:
        i = 0
    it = next((x for x in sup["items"] if x.get("id") == tid), None)
    if not it or (sid != "owner" and it.get("sid") != sid):
        return web.Response(status=404)
    raw, ctype = await _img_bytes(it, i)
    if raw is None:
        return web.Response(status=404, text="скриншот недоступний")
    return web.Response(body=raw, content_type=ctype, headers={"Cache-Control": "private, max-age=3600"})


async def admin_support(req):
    items = [_public(it, admin=True) for it in sup["items"]]
    return _json({"ok": True, "items": items, "open": sum(1 for it in sup["items"] if it.get("status") != "done")})


async def admin_support_update(req):
    try:
        d = await req.json()
    except Exception:
        return _json({"ok": False, "error": "Некоректний запит."}, 400)
    it = next((x for x in sup["items"] if x.get("id") == d.get("id")), None)
    if not it:
        return _json({"ok": False, "error": "Немає такого звернення."}, 404)
    async with _sup_lock:
        if d.get("delete"):
            sup["items"].remove(it)
            for f in it.get("imgs") or []:
                try:
                    os.remove(os.path.join(SUP_DIR, os.path.basename(f["f"])))
                except Exception:
                    pass
        else:
            if d.get("status") in ("new", "work", "done"):
                it["status"] = d["status"]
            if "reply" in d:
                rep = _clean(d.get("reply"), 2000, keep_lines=True)
                if rep and rep != it.get("reply"):
                    it["reply"], it["reply_ts"] = rep, int(time.time())
                    it.pop("reply_seen", None)
        await _save()
    return _json({"ok": True})


# ───────── мапа фронту (Google My Maps → JSON) ─────────
_NS = "{http://www.opengis.net/kml/2.2}"


def _kml_color(s, default="#ff0000", default_op=1.0):
    """KML: aabbggrr → (#rrggbb, прозорість)."""
    s = (s or "").strip()
    if len(s) != 8:
        return default, default_op
    a, b, g, r = s[0:2], s[2:4], s[4:6], s[6:8]
    return f"#{r}{g}{b}", round(int(a, 16) / 255, 3)


def _coords(text):
    out = []
    for part in (text or "").split():
        p = part.split(",")
        if len(p) >= 2:
            try:
                out.append([round(float(p[1]), 6), round(float(p[0]), 6)])
            except ValueError:
                pass
    return out


def parse_kml(raw):
    root = ET.fromstring(raw)
    styles = {}
    for st in root.iter(_NS + "Style"):
        sid = st.get("id") or ""
        line = st.find(_NS + "LineStyle")
        poly = st.find(_NS + "PolyStyle")
        icon = st.find(_NS + "IconStyle")
        d = {}
        if line is not None:
            d["stroke"], d["stroke_op"] = _kml_color(line.findtext(_NS + "color"))
            try:
                d["weight"] = float(line.findtext(_NS + "width") or 2)
            except ValueError:
                d["weight"] = 2
        if poly is not None:
            d["fill"], d["fill_op"] = _kml_color(poly.findtext(_NS + "color"), default_op=0.3)
            if (poly.findtext(_NS + "fill") or "1").strip() == "0":
                d["fill_op"] = 0
        if icon is not None:
            d["icon"], _ = _kml_color(icon.findtext(_NS + "color"))
        styles[sid] = d
    for sm in root.iter(_NS + "StyleMap"):
        for pair in sm.findall(_NS + "Pair"):
            if (pair.findtext(_NS + "key") or "") == "normal":
                styles[sm.get("id") or ""] = styles.get((pair.findtext(_NS + "styleUrl") or "").lstrip("#"), {})
    polys, lines, points = [], [], []
    for pm in root.iter(_NS + "Placemark"):
        name = (pm.findtext(_NS + "name") or "").strip()
        desc = re.sub(r"<[^>]+>", " ", pm.findtext(_NS + "description") or "").strip()[:300]
        st = styles.get((pm.findtext(_NS + "styleUrl") or "").lstrip("#"), {})
        for pg in pm.iter(_NS + "Polygon"):
            outer = pg.find(f"{_NS}outerBoundaryIs/{_NS}LinearRing/{_NS}coordinates")
            holes = [_coords(h.text) for h in pg.findall(f"{_NS}innerBoundaryIs/{_NS}LinearRing/{_NS}coordinates")]
            if outer is not None:
                polys.append({"name": name, "desc": desc, "rings": [_coords(outer.text)] + holes,
                              "stroke": st.get("stroke", "#ff3b30"), "weight": st.get("weight", 2),
                              "stroke_op": st.get("stroke_op", 1), "fill": st.get("fill", st.get("stroke", "#ff3b30")),
                              "fill_op": st.get("fill_op", 0.25)})
        for ls in pm.iter(_NS + "LineString"):
            lines.append({"name": name, "desc": desc, "pts": _coords(ls.findtext(_NS + "coordinates")),
                          "stroke": st.get("stroke", "#ff3b30"), "weight": st.get("weight", 2)})
        for pt in pm.iter(_NS + "Point"):
            c = _coords(pt.findtext(_NS + "coordinates"))
            if c:
                points.append({"name": name, "desc": desc, "lat": c[0][0], "lon": c[0][1], "color": st.get("icon", "#ff3b30")})
    title = (root.findtext(f"{_NS}Document/{_NS}name") or "").strip()
    return {"title": title, "polys": polys, "lines": lines, "points": points}


async def front_endpoint(req):
    now = time.time()
    if not FRONT_MID:
        return _json({"ok": False, "error": "мапу фронту не налаштовано"}, 404)
    if _front["data"] is None or now - _front["ts"] > FRONT_TTL:
        try:
            s = req.app["session"]
            url = f"https://www.google.com/maps/d/kml?mid={FRONT_MID}&forcekml=1"
            async with s.get(url, timeout=25) as r:
                if r.status != 200:
                    raise RuntimeError(f"HTTP {r.status}")
                raw = await r.read()
            _front.update(data=parse_kml(raw), ts=now, err=None)
        except Exception as e:
            _front["err"] = repr(e)[:150]
            _front["ts"] = now - FRONT_TTL + 60        # повтор через хвилину, а поки віддаємо старе (якщо є)
            if _front["data"] is None:
                return _json({"ok": False, "error": "не вдалося завантажити мапу фронту"}, 502)
    return _json({"ok": True, "mid": FRONT_MID, "updated": int(_front["ts"]), **_front["data"]})


def setup(app, get_client):
    _get_client[0] = get_client
    app.add_routes([
        web.post("/api/support", support_new),
        web.get("/api/support/mine", support_mine),
        web.post("/api/support/seen", support_seen),
        web.get("/api/support/img", support_img),
        web.get("/admin/api/support", admin_support),
        web.post("/admin/api/support/update", admin_support_update),
        web.get("/api/front", front_endpoint),
    ])
