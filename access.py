# -*- coding: utf-8 -*-
"""Доступ до радара за ОДНОРАЗОВИМИ кодами.

* Увесь радар (сторінки, дані, push) відкривається лише з дійсною сесією. Перевірка — тільки на сервері.
* Кожен код унікальний і активується ОДИН раз: пристрій отримує підписану cookie, а код «згорає».
* Власник заходить на /admin з паролем ADMIN_CODE (Render → Environment) і там створює/відкликає коди.
* Список використаних кодів зберігається у «Збережених повідомленнях» Telegram-акаунта з TG_SESSION,
  бо безкоштовний Render стирає файли при кожному перезапуску (інакше код можна було б ввести вдруге).
  Якщо сховище недоступне — нові коди НЕ активуються (краще відмовити, ніж пустити двічі).
"""
import asyncio
import base64
import hashlib
import hmac
import io
import json
import os
import secrets
import time

from aiohttp import web

HERE = os.path.dirname(os.path.abspath(__file__))
ADMIN_PASSWORD = os.getenv("ADMIN_CODE", "").strip()
_LEAKED_DEFAULT = "KDLEPL1@D"            # старий пароль був видимий у коді сторінки — більше не приймається
ADMIN_MIN_LEN = 10
ADMIN_OK = len(ADMIN_PASSWORD) >= ADMIN_MIN_LEN and ADMIN_PASSWORD != _LEAKED_DEFAULT

ON_RENDER = bool(os.getenv("RENDER") or os.getenv("RENDER_EXTERNAL_URL"))
TG_CONFIGURED = bool(os.getenv("TG_API_ID") and os.getenv("TG_API_HASH") and os.getenv("TG_SESSION"))
ALLOW_LOCAL_STORE = os.getenv("AUTH_ALLOW_LOCAL", "0") == "1" or not ON_RENDER
STATE_FILE = os.getenv("AUTH_FILE", os.path.join(HERE, "access_state.json"))
TG_TAG = "ZPRADARACCESS"

COOKIE = "zp_sess"
USER_TTL = 365 * 86400
ADMIN_TTL = 30 * 86400
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"        # без 0/O та 1/I — щоб не плутати при введенні

if ADMIN_OK:
    _seed = os.getenv("AUTH_SECRET", "").strip() or ADMIN_PASSWORD
    SECRET = hashlib.pbkdf2_hmac("sha256", _seed.encode(), b"zp-radar-access-v1", 200_000)
else:
    SECRET = secrets.token_bytes(32)                 # без пароля власника ніхто не увійде

PUBLIC_PATHS = {"/health", "/login", "/activate", "/admin", "/admin/login", "/manifest.json",
                "/sw.js", "/icon-192.png", "/icon-512.png", "/favicon.ico", "/request-access", "/request-status"}
HTML_PATHS = {"/"}
ADMIN_PATHS = ("/sim", "/debug", "/admin/api/")

# requests: заявки на доступ зі сторінки входу (власник схвалює/відхиляє в /admin)
state = {"issued": {}, "used": {}, "revoked": {}, "requests": {}, "cfg": {}}
seen = {}                                            # sid -> останній запит (лише в пам'яті: «онлайн» / «був»)
REQ_MAX_PENDING = 300
info = {"ready": False, "store": None, "err": None}
_lock = asyncio.Lock()
_fails = {}                                          # ключ -> [час невдалих спроб]
_tg = {"get": lambda: None, "msg_id": None, "loaded": False}


# ───────── підписи, коди, сесії ─────────
def _sig(kind, data, n=32):
    return hmac.new(SECRET, f"{kind}:{data}".encode(), hashlib.sha256).digest()[:n]


def _code_check(cid):
    return "".join(ALPHABET[b % 32] for b in _sig("code", cid, 8))


def format_code(cid):
    raw = cid + _code_check(cid)
    return "ZP-" + "-".join(raw[i:i + 4] for i in range(0, 16, 4))


def parse_code(text):
    """Повертає id коду, якщо код справжній (підпис збігається), інакше None."""
    s = "".join(ch for ch in str(text or "").upper() if ch.isalnum())
    if s.startswith("ZP") and len(s) == 18:
        s = s[2:]
    if len(s) != 16 or any(ch not in ALPHABET for ch in s):
        return None
    cid, check = s[:8], s[8:]
    return cid if hmac.compare_digest(check, _code_check(cid)) else None


def new_code_id():
    return "".join(secrets.choice(ALPHABET) for _ in range(8))


def make_token(sid, role, ttl):
    body = f"{role}|{sid}|{int(time.time() + ttl)}"
    mac = base64.urlsafe_b64encode(_sig("sess", body)).decode().rstrip("=")
    return base64.urlsafe_b64encode(body.encode()).decode().rstrip("=") + "." + mac


def read_token(token):
    """-> (role, sid) або None. Відкликані сесії недійсні."""
    if not ADMIN_OK:
        return None
    try:
        b64, mac = str(token).split(".", 1)
        body = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)).decode()
        good = base64.urlsafe_b64encode(_sig("sess", body)).decode().rstrip("=")
        if not hmac.compare_digest(mac.encode(), good.encode()):
            return None
        role, sid, exp = body.split("|")
        if int(exp) < time.time() or sid in state["revoked"]:
            return None
        return role, sid
    except Exception:
        return None


def session_of(req):
    return read_token(req.cookies.get(COOKIE, ""))


# 15.12: ПЕРЕГЛЯД БЕЗ КОДУ. Вимкнено, доки власник сам не поставить PUBLIC_VIEW=1 у Render → Environment.
# Гість бачить лише карту; адмінка, керування цілями, журнал і техпідтримка — як і раніше, тільки із сесією.
# 17.12: перемикач у /admin («Для всіх» / «Тільки за ключем») — діє одразу й переживає перезапуск (зберігається разом із кодами).
# PUBLIC_VIEW з Render — лише початкове значення, доки власник жодного разу не натиснув перемикач.
PUBLIC_VIEW = os.getenv("PUBLIC_VIEW", "0").strip() == "1"


def is_public():
    v = state["cfg"].get("public")
    if v is None:
        return PUBLIC_VIEW and (info["ready"] or not TG_CONFIGURED)     # стан ще не завантажено — краще зачекати, ніж відкрити закрите
    return bool(v)


GUEST_GET = {"/", "/events", "/state", "/api/me", "/api/oblasts", "/api/front", "/api/news", "/api/push/key", "/logo.jpg", "/logo-96.png"}
GUEST_POST = {"/api/push/subscribe", "/api/push/unsubscribe", "/api/push/test"}


def can_view(req):
    return is_public() or bool(session_of(req))


def is_admin(req):
    s = session_of(req)
    return bool(s and s[0] == "admin")


def _guest_ok(req):
    return is_public() and ((req.method in ("GET", "HEAD") and req.path in GUEST_GET)
                            or (req.method == "POST" and req.path in GUEST_POST))


def is_revoked(sid):
    return sid in state["revoked"]


# ───────── сховище стану ─────────
def _merge(data):
    for key in ("issued", "used", "revoked", "requests", "cfg"):
        state[key].update(data.get(key) or {})


def _load_file():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            _merge(json.load(f))
    except FileNotFoundError:
        pass
    except Exception as e:
        info["err"] = f"файл стану: {e!r}"


def _save_file():
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(tmp, STATE_FILE)


async def _tg_load(client):
    found = []
    async for m in client.iter_messages("me", search=TG_TAG, limit=20):
        if getattr(m, "file", None):
            found.append(m)
    if found:
        newest = max(found, key=lambda m: m.id)
        raw = await client.download_media(newest, bytes)
        _merge(json.loads(raw.decode("utf-8")))
        _tg["msg_id"] = newest.id
    _tg["loaded"] = True


async def _tg_save(client):
    buf = io.BytesIO(json.dumps(state, ensure_ascii=False).encode("utf-8"))
    buf.name = "zp_radar_access.json"
    msg = await client.send_file("me", buf, caption=TG_TAG + " — службовий файл радара, не видаляйте",
                                 force_document=True, silent=True)
    old, _tg["msg_id"] = _tg["msg_id"], msg.id
    if old:
        try:
            await client.delete_messages("me", [old])
        except Exception:
            pass


async def save():
    """Надійно зберігає стан. Кидає виняток, якщо стійке сховище недоступне."""
    if TG_CONFIGURED:
        client = _tg["get"]()
        if not (client and _tg["loaded"]):
            raise RuntimeError("Telegram ще не підключений")
        await asyncio.wait_for(_tg_save(client), 20)
        try:
            _save_file()
        except Exception:
            pass
    elif ALLOW_LOCAL_STORE:
        _save_file()
    else:
        raise RuntimeError("немає стійкого сховища")


async def store_loop(get_client):
    _tg["get"] = get_client
    _load_file()
    if not TG_CONFIGURED:
        info.update(ready=ALLOW_LOCAL_STORE, store="файл" if ALLOW_LOCAL_STORE else None)
        if not ALLOW_LOCAL_STORE:
            info["err"] = "на Render потрібні TG_API_ID / TG_API_HASH / TG_SESSION, інакше коди не зберігаються"
        return
    while not _tg["loaded"]:
        client = get_client()
        if client:
            try:
                await asyncio.wait_for(_tg_load(client), 30)
                info.update(ready=True, store="Telegram (Збережені повідомлення)", err=None)
                print("Доступ: стан кодів завантажено з Telegram")
                return
            except Exception as e:
                info["err"] = f"не вдалося прочитати стан з Telegram: {e!r}"[:200]
                print("Доступ:", info["err"])
                await asyncio.sleep(10)
        await asyncio.sleep(1)


# ───────── захист від перебору ─────────
def _client_ip(req):
    # 15.12: перший запис X-Forwarded-For підставляє сам клієнт — ним можна було обійти ліміт спроб.
    # CF-Connecting-IP ставить проксі перед Render і клієнтське значення перезаписує.
    return (req.headers.get("CF-Connecting-IP", "").strip()
            or req.headers.get("X-Forwarded-For", "").split(",")[0].strip() or req.remote or "?")


def _limited(req, kind, per_ip=8, total=100):
    now = time.time()
    for key, limit in ((f"{kind}:{_client_ip(req)}", per_ip), (f"{kind}:*", total)):
        recent = [t for t in _fails.get(key, []) if now - t < 600]
        _fails[key] = recent
        if len(recent) >= limit:
            return True
    return False


def _fail(req, kind):
    for key in (f"{kind}:{_client_ip(req)}", f"{kind}:*"):
        _fails.setdefault(key, []).append(time.time())
    if len(_fails) > 5000:                           # лише застарілі: повне очищення скидало б і лічильник перебору
        now = time.time()
        for k in [k for k, v in _fails.items() if not v or now - v[-1] >= 600]:
            _fails.pop(k, None)


def _set_cookie(req, resp, token, ttl):
    secure = ON_RENDER or req.headers.get("X-Forwarded-Proto") == "https" or req.secure
    resp.set_cookie(COOKIE, token, max_age=ttl, httponly=True, samesite="Lax", secure=secure, path="/")


def _json(data, status=200):
    return web.json_response(data, status=status, headers={"Cache-Control": "no-store"})


def _err(msg, status):
    return _json({"ok": False, "error": msg}, status)


# ───────── middleware ─────────
async def _sec_headers(req, resp):
    h = resp.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")          # сайт не можна вбудувати в чужу сторінку
    h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if ON_RENDER:
        h.setdefault("Strict-Transport-Security", "max-age=31536000")


@web.middleware
async def guard(req, handler):
    path = req.path
    if path in PUBLIC_PATHS:
        return await handler(req)
    sess = session_of(req)
    if not sess and _guest_ok(req):
        if req.method == "POST":                     # гостям — не більше 30 дій із push за 10 хв з адреси
            if _limited(req, "gpush", 30, 3000):
                return _err("Забагато запитів. Спробуйте через 10 хвилин.", 429)
            _fail(req, "gpush")
        return await handler(req)
    if not sess:
        if path in HTML_PATHS and req.method == "GET":
            return web.Response(status=302, headers={"Location": "/login", "Cache-Control": "no-store"})
        return _err("потрібен код доступу", 401)
    if path.startswith(ADMIN_PATHS) and sess[0] != "admin":
        return _err("лише для власника", 403)
    seen[sess[1]] = int(time.time())
    req["sess"] = sess
    return await handler(req)


# ───────── обробники ─────────
async def login_page(req):
    if session_of(req) or (is_public() and "key" not in req.query):      # відкритий радар — код не потрібен (?key — увійти з ключем)
        return web.Response(status=302, headers={"Location": "/"})
    return _page("login.html")


async def admin_page(req):
    return _page("admin.html")


def _page(name):
    with open(os.path.join(HERE, name), "rb") as f:
        body = f.read()
    return web.Response(body=body, content_type="text/html", headers={
        "Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"})


async def activate(req):
    if not ADMIN_OK:
        return _err("Власник ще не налаштував доступ (ADMIN_CODE на сервері).", 503)
    if _limited(req, "code"):
        return _err("Забагато спроб. Спробуйте через 10 хвилин.", 429)
    try:
        code = (await req.json()).get("code")
    except Exception:
        return _err("Некоректний запит.", 400)
    cid = parse_code(code)
    if not cid:
        _fail(req, "code")
        return _err("Невірний код.", 403)
    if not info["ready"]:
        return _err("Сервер ще запускається. Спробуйте за хвилину — код не витрачено.", 503)
    async with _lock:
        if cid in state["used"]:
            _fail(req, "code")
            return _err("Цей код уже використаний. Попросіть новий.", 403)
        if cid in state["revoked"]:
            _fail(req, "code")
            return _err("Цей код відкликано.", 403)
        state["used"][cid] = int(time.time())
        try:
            await save()
        except Exception as e:
            state["used"].pop(cid, None)              # не вдалося записати — код лишається невикористаним
            print("Доступ: не вдалося зберегти активацію:", repr(e)[:200])
            return _err("Тимчасова помилка збереження. Код не витрачено — спробуйте ще раз.", 503)
    resp = _json({"ok": True})
    _set_cookie(req, resp, make_token(cid, "user", USER_TTL), USER_TTL)
    return resp


async def admin_login(req):
    if not ADMIN_OK:
        return _err(f"Задайте на сервері ADMIN_CODE: щонайменше {ADMIN_MIN_LEN} символів і не старий пароль.", 503)
    if _limited(req, "admin"):
        return _err("Забагато спроб. Спробуйте через 10 хвилин.", 429)
    try:
        pwd = str((await req.json()).get("password") or "")
    except Exception:
        return _err("Некоректний запит.", 400)
    if not hmac.compare_digest(pwd.strip().encode(), ADMIN_PASSWORD.encode()):
        _fail(req, "admin")
        return _err("Невірний пароль.", 403)
    resp = _json({"ok": True})
    _set_cookie(req, resp, make_token("owner", "admin", ADMIN_TTL), ADMIN_TTL)
    return resp


async def logout(req):
    resp = _json({"ok": True})
    resp.del_cookie(COOKIE, path="/")
    return resp


async def me(req):
    sess = req.get("sess")
    return _json({"ok": True, "admin": bool(sess and sess[0] == "admin"), "guest": not sess})


ONLINE_SEC = 150                                     # браузер радара пінгує /api/me щохвилини


async def admin_list(req):
    rows = []
    now = time.time()
    for cid, meta in state["issued"].items():
        status = "revoked" if cid in state["revoked"] else ("used" if cid in state["used"] else "new")
        rq = state["requests"].get(meta.get("request") or "") or {}
        last = seen.get(cid)
        rows.append({"id": cid, "code": format_code(cid) if status == "new" else None, "label": meta.get("label", ""),
                     "created": meta.get("ts"), "used": state["used"].get(cid), "status": status,
                     "contact": rq.get("contact", ""), "from_request": bool(rq),
                     "last_seen": last, "online": bool(last and now - last <= ONLINE_SEC and status == "used")})
    rows.sort(key=lambda r: -(r["created"] or 0))
    pending = sum(1 for r in state["requests"].values() if r.get("status") == "pending")
    online = sum(1 for r in rows if r["online"])
    return _json({"ok": True, "codes": rows, "store": info, "pending_requests": pending, "online": online})


async def admin_access(req):
    """GET — хто зараз може зайти; POST {"public": true|false} — відкрити для всіх / лише за ключем."""
    if req.method == "POST":
        try:
            want = (await req.json()).get("public")
        except Exception:
            return _err("Некоректний запит.", 400)
        if not isinstance(want, bool):
            return _err("Некоректний запит.", 400)
        if not info["ready"]:
            return _err("Сервер ще запускається, спробуйте за хвилину.", 503)
        async with _lock:
            state["cfg"].update(public=want, public_ts=int(time.time()))   # діє одразу, навіть якщо запис нижче не вдасться
            try:
                await save()
            except Exception as e:
                return _json({"ok": True, "public": is_public(), "ts": state["cfg"].get("public_ts"), "saved": False, "why": str(e)[:120]})
    return _json({"ok": True, "public": is_public(), "ts": state["cfg"].get("public_ts"), "saved": True})


async def admin_label(req):
    """Перейменувати тестера (підпис коду)."""
    try:
        data = await req.json()
        cid = str(data.get("id") or "")
        label = str(data.get("label") or "").strip()[:40]
    except Exception:
        return _err("Некоректний запит.", 400)
    if cid not in state["issued"]:
        return _err("Такого коду немає.", 404)
    async with _lock:
        state["issued"][cid]["label"] = label
        try:
            await save()
        except Exception as e:
            return _err(f"Не збережено: {e}", 503)
    return _json({"ok": True})


# ───────── заявки на доступ ─────────
# Людина без коду натискає «Запросити доступ» на /login: ім'я, як зв'язатися, навіщо. Браузер отримує
# секретний «квиток» і час від часу питає статус. Власник у /admin схвалює — створюється код, і браузер
# заявника входить САМ (код активується на ньому); або відхиляє.
def _ticket_hash(ticket):
    return hashlib.sha256(("zp-req:" + str(ticket)).encode()).hexdigest()


def _clean(v, n):
    return " ".join(str(v or "").split())[:n]


async def request_access(req):
    if not ADMIN_OK:
        return _err("Власник ще не налаштував доступ.", 503)
    if _limited(req, "req"):
        return _err("Забагато заявок з цього пристрою. Спробуйте пізніше.", 429)
    try:
        data = await req.json()
    except Exception:
        return _err("Некоректний запит.", 400)
    name, contact, note = _clean(data.get("name"), 60), _clean(data.get("contact"), 80), _clean(data.get("note"), 400)
    if len(name) < 2 or len(contact) < 3:
        return _err("Вкажіть ім'я та як з вами зв'язатися (Telegram або телефон).", 400)
    if not info["ready"]:
        return _err("Сервер ще запускається. Спробуйте за хвилину.", 503)
    pending = [r for r in state["requests"].values() if r.get("status") == "pending"]
    if len(pending) >= REQ_MAX_PENDING:
        return _err("Зараз забагато заявок у черзі. Спробуйте пізніше.", 503)
    _fail(req, "req")                                 # рахуємо кожну заявку: не більше 8 за 10 хв з одного IP
    ticket = secrets.token_urlsafe(24)
    rid = "r" + new_code_id()
    async with _lock:
        state["requests"][rid] = {"ts": int(time.time()), "name": name, "contact": contact, "note": note,
                                  "status": "pending", "th": _ticket_hash(ticket),
                                  "ua": _clean(req.headers.get("User-Agent"), 120)}
        try:
            await save()
        except Exception as e:
            state["requests"].pop(rid, None)
            print("Доступ: заявку не збережено:", repr(e)[:200])
            return _err("Тимчасова помилка збереження. Спробуйте ще раз.", 503)
    return _json({"ok": True, "ticket": ticket})


async def request_status(req):
    try:
        ticket = str((await req.json()).get("ticket") or "")
    except Exception:
        return _err("Некоректний запит.", 400)
    if _limited(req, "rstat"):
        return _err("Забагато запитів.", 429)
    th = _ticket_hash(ticket)
    rid, r = next(((k, v) for k, v in state["requests"].items() if v.get("th") == th), (None, None))
    if not r:
        _fail(req, "rstat")
        return _json({"ok": True, "status": "unknown"})
    st = r.get("status")
    if st == "rejected":
        return _json({"ok": True, "status": "rejected", "reason": r.get("reason", "")})
    if st != "approved":
        return _json({"ok": True, "status": "pending", "since": r.get("ts")})
    cid = r.get("code")
    if r.get("claimed") or not cid or cid in state["revoked"]:
        return _json({"ok": True, "status": "claimed"})
    async with _lock:
        state["used"][cid] = int(time.time())
        r["claimed"] = int(time.time())
        try:
            await save()
        except Exception as e:
            state["used"].pop(cid, None)
            r.pop("claimed", None)
            print("Доступ: вхід за заявкою не збережено:", repr(e)[:200])
            return _json({"ok": True, "status": "approved", "retry": True})
    resp = _json({"ok": True, "status": "approved", "entered": True})
    _set_cookie(req, resp, make_token(cid, "user", USER_TTL), USER_TTL)
    return resp


async def admin_requests(req):
    rows = [{"id": k, "ts": v.get("ts"), "name": v.get("name"), "contact": v.get("contact"), "note": v.get("note"),
             "status": v.get("status"), "decided": v.get("decided"), "reason": v.get("reason", ""),
             "claimed": v.get("claimed"), "code_id": v.get("code"), "ua": v.get("ua", "")}
            for k, v in state["requests"].items()]
    rows.sort(key=lambda r: (r["status"] != "pending", -(r["ts"] or 0)))
    return _json({"ok": True, "requests": rows[:500]})


async def admin_decide(req):
    try:
        data = await req.json()
        rid = str(data.get("id") or "")
        action = str(data.get("action") or "")
        reason = _clean(data.get("reason"), 200)
    except Exception:
        return _err("Некоректний запит.", 400)
    r = state["requests"].get(rid)
    if not r:
        return _err("Такої заявки немає.", 404)
    if not info["ready"]:
        return _err("Сховище ще не готове: " + str(info["err"] or "підключаюся до Telegram"), 503)
    async with _lock:
        backup = dict(r)
        made = None
        if action == "approve":
            if r.get("status") == "approved" and r.get("code"):
                return _json({"ok": True, "code": format_code(r["code"]) if not r.get("claimed") else None})
            made = new_code_id()
            state["issued"][made] = {"ts": int(time.time()), "label": r.get("name", "")[:40], "request": rid}
            r.update(status="approved", code=made, decided=int(time.time()))
        elif action == "reject":
            r.update(status="rejected", reason=reason, decided=int(time.time()))
        elif action == "delete":
            state["requests"].pop(rid, None)
        else:
            return _err("Невідома дія.", 400)
        try:
            await save()
        except Exception as e:
            if made:
                state["issued"].pop(made, None)
            state["requests"][rid] = backup
            return _err(f"Не вдалося зберегти: {e}", 503)
    return _json({"ok": True, "code": format_code(made) if made else None})


async def admin_create(req):
    try:
        data = await req.json()
        count = max(1, min(50, int(data.get("count", 1))))
        label = str(data.get("label") or "").strip()[:40]
    except Exception:
        return _err("Некоректний запит.", 400)
    if not info["ready"]:
        return _err("Сховище кодів ще не готове: " + str(info["err"] or "підключаюся до Telegram"), 503)
    async with _lock:
        made = []
        for _ in range(count):
            cid = new_code_id()
            state["issued"][cid] = {"ts": int(time.time()), "label": label}
            made.append(cid)
        try:
            await save()
        except Exception as e:
            for cid in made:
                state["issued"].pop(cid, None)
            return _err(f"Не вдалося зберегти: {e}", 503)
    return _json({"ok": True, "codes": [format_code(c) for c in made]})


async def admin_revoke(req):
    try:
        cid = str((await req.json()).get("id") or "")
    except Exception:
        return _err("Некоректний запит.", 400)
    if cid not in state["issued"] and cid not in state["used"]:
        return _err("Такого коду немає.", 404)
    async with _lock:
        state["revoked"][cid] = int(time.time())     # діє одразу, навіть якщо запис нижче не вдасться
        try:
            await save()
        except Exception as e:
            return _err(f"Відкликано, але не збережено (повторіть): {e}", 503)
    return _json({"ok": True})


def setup(app):
    app.middlewares.append(guard)
    app.on_response_prepare.append(_sec_headers)
    app.add_routes([
        web.get("/login", login_page),
        web.post("/activate", activate),
        web.get("/admin", admin_page),
        web.post("/admin/login", admin_login),
        web.post("/api/logout", logout),
        web.get("/api/me", me),
        web.get("/admin/api/codes", admin_list),
        web.post("/admin/api/create", admin_create),
        web.post("/admin/api/revoke", admin_revoke),
        web.post("/admin/api/label", admin_label),
        web.get("/admin/api/access", admin_access),
        web.post("/admin/api/access", admin_access),
        web.post("/request-access", request_access),
        web.post("/request-status", request_status),
        web.get("/admin/api/requests", admin_requests),
        web.post("/admin/api/requests/decide", admin_decide),
    ])
    if not ADMIN_OK:
        print(f"!!! Доступ ЗАКРИТО: задайте ADMIN_CODE (від {ADMIN_MIN_LEN} символів, новий) у Render → Environment")
