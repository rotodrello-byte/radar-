# -*- coding: utf-8 -*-
"""Прогін «як оператор у вбудованому інструменті сайту» (Адмін → поле «Пуск» / швидкі кнопки → POST /sim {text}).
Той самий код, що на сервері: process(text, ch="радар"). Кожен рядок сценарію — повідомлення; «+N» — минуло N секунд.
Запуск: python tools/sim_session.py [файл_сценарію.txt]   (без файлу — вбудований сценарій)"""
import sys, os
sys.argv = [sys.argv[0]] + sys.argv[1:]
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import radar_console as RC          # підтягує server.py з заглушками мережі й керованим годинником
S = RC.S

SCENARIO = """
# швидкі кнопки з адмінки
Шахед на Запоріжжя
+60
Шахед над Шевчиком
+40
курс Зелений
+90
ФПВ над Шугумом
Молнія на Степногірськ
Запорізька область: пуски КАБ на Оріхів
КАБи з Пришиба на Малокатеринівку
Іскандер-М на Запоріжжя
+120
# реактивний, як пише канал
Реактив з Донецька на Любицьке
+90
Далі курсом на Підгірне
+60
Реактив над Вільнянськом
+40
Курс Скворцова
+30
Скворцова курс Ліве
+30
Ліве курс Зелений
+20
Зелений курс Тельмана
+15
На центр
+20
Острів
+20
Мости
+300
# дві цілі в одному рядку
1 Кічкас 1 Привільне
+40
1 на Скворцова 1 Відрадне
+60
# сленг і уточнення
БпЛА на НХ
+30
Уточнення: це реактив
+30
Мопед на малий
+60
Без подальшої фіксації
+60
Відбій
"""

_LAST = {}
def state(only_changed=True):
    rows = []
    for t in S.tracks.values():
        if t.get("ended"):
            if _LAST.pop(t["id"], None) is not None:
                rows.append(f"      #{t['id']} {S.SUB[t['sub']]['name']} — ЗНЯТО ({t.get('status_msg')})")
            continue
        sig = (t["sub"], bool(t.get("holding")), round(t["hdg"] or 0), (t.get("goal") or [None])[0], t.get("status_msg"))
        if only_changed and _LAST.get(t["id"]) == sig:
            continue
        _LAST[t["id"]] = sig
        g = t.get("goal")
        rows.append(f"      #{t['id']} {S.SUB[t['sub']]['name']} v={S.effective_speed(t)} біля {RC.place_of(t['lat'], t['lon'])} "
                    + ("· ЧЕКАЄ" if t.get("holding") else f"· курс {round(t['hdg'] or 0)}° → {g and g[0]}")
                    + (f" · {t['status_msg']}" if t.get("status_msg") else ""))
    return rows or ["      (без змін)"]

def run(text):
    S.tracks.clear()
    RC.CLOCK[0] = RC._rt.time()
    pid = 1
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln or ln.startswith("#"):
            if ln:
                RC.out(f"\n{ln}")
            continue
        if ln.startswith("+") and ln[1:].isdigit():
            RC.advance_to(RC.CLOCK[0] + int(ln[1:]))
            RC.out(f"   ⏱ +{ln[1:]} с")
            for r in state():
                RC.out(r)
            continue
        RC.advance_to(RC.CLOCK[0] + 2)
        import asyncio
        asyncio.run(S.process(None, RC.CLOCK[0], ln, "радар", msg_key=f"sim/{pid}"))
        pid += 1
        RC.out(f"▶ «{ln}»")
        for r in state():
            RC.out(r)
        notes = [n for n in S.log[-2:] if "радар" in n and ln[:20] in n]
        for n in notes[-1:]:
            RC.out(f"         розбір: {n[11:200]}")

if __name__ == "__main__":
    src = open(sys.argv[1], encoding="utf-8").read() if len(sys.argv) > 1 else SCENARIO
    run(src)
    RC.save_log("sim")
