# -*- coding: utf-8 -*-
"""Покроковий слід однієї цілі на реальній стрічці: що прийшло, що радар вирішив, де опинилась ціль.
python tools/trace_track.py <id цілі> [з_часу_HH:MM] [до_HH:MM] [кеш стрічки]"""
import sys, os, json, asyncio
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
KIND = sys.argv[1] if not sys.argv[1].isdigit() else None        # «kab» / «missile» / «drone» — усі цілі цього виду
tid = int(sys.argv[1]) if sys.argv[1].isdigit() else -1; t_from = sys.argv[2] if len(sys.argv) > 2 else "00:00"; t_to = sys.argv[3] if len(sys.argv) > 3 else "23:59"
feed = sys.argv[4] if len(sys.argv) > 4 else os.path.join(os.path.dirname(HERE), "log", "feed_eyes_everywhere_ua.json")
sys.argv = [sys.argv[0]]
import radar_console as RC
S = RC.S
posts = json.load(open(feed, encoding="utf-8"))
by_id = {p[0]: p[3] for p in posts}
S.tracks.clear(); RC.CLOCK[0] = posts[0][1]
ch = "eyes_everywhere_ua"
for pid, ts, rid, text in posts:
    if not text.strip():
        continue
    RC.advance_to(ts + 4.0)
    rc = None
    if rid:
        pt = by_id.get(rid, ""); r_ = S.clean_post(pt).lower() if pt else ""
        rc = {"subs": S.detect(r_) if r_ else [], "routes": S.extract_routes(r_) if r_ else [], "text": pt, "pid": f"{ch}/{rid}"}
    ids = [tid] if KIND is None else [i for i, x in S.tracks.items() if x["kind"] == KIND]
    before = {i: (S.tracks[i]["lat"], S.tracks[i]["lon"], S.tracks[i].get("ended")) for i in ids if i in S.tracks}
    n0 = len(S.log)
    asyncio.run(S.process(None, ts, text, ch, msg_key=f"{ch}/{pid}", reply_ctx=rc))
    hm = RC.kyiv(ts)
    if not (t_from <= hm[:5] <= t_to):
        continue
    ids = [tid] if KIND is None else [i for i, x in S.tracks.items() if x["kind"] == KIND]
    shown = False
    for i in ids:
        t = S.tracks.get(i)
        if not t or (t.get("ended") and before.get(i, (0, 0, True))[2]):
            continue
        touched = any(k.startswith(f"{ch}/{pid}") for k in t.get("msg_keys", ()))
        b = before.get(i)
        if not touched and b and S.hav(b[0], b[1], t["lat"], t["lon"]) < 0.5 and bool(t.get("ended")) == bool(b[2]):
            continue
        if not shown:
            print(f"{hm} #{pid}{' ↩' + str(rid) if rid else ''} «{text.replace(chr(10), ' ')[:70]}»")
            shown = True
        g = t.get("goal")
        st = "ЗНЯТО (" + str(t.get("status_msg")) + ")" if t.get("ended") else ("ЧЕКАЄ" if t.get("holding") else "курс " + str(round(t["hdg"] or 0)) + "° → " + str(g and g[0]))
        print(f"      {'●' if touched else '○'} #{i} {t['sub']} біля {RC.place_of(t['lat'], t['lon'])} · {st} · v={S.effective_speed(t)}"
              + (f" · {t.get('status_msg')}" if t.get("status_msg") and not t.get("ended") else "")
              + (f" · pend {RC.place_of(t['pend'][0], t['pend'][1])}" if t.get("pend") else ""))
    if shown:
        for n in S.log[n0:]:
            if "->" in n:
                print("        log:", n[11:200])
