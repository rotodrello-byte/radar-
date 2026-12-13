# -*- coding: utf-8 -*-
"""Перевірка затримки пересилки на справжньому relay_worker (відправку в Telegram підмінено записом у список)."""
import sys, os, asyncio, time as real_time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.argv = [sys.argv[0]]
import radar_console as RC
S = RC.S
S.time = real_time                           # тут потрібен справжній годинник: worker реально чекає
S.RELAY_DELAY_MIN, S.RELAY_DELAY_MAX, S.RELAY_GAP = 2.0, 5.0, 1.0   # коротко для тесту (на сервері 5–15 с)
S.RELAY_VIA = "user"
sent = []
async def fake_send(base, out, reply_to, ts, is_edit):
    sent.append((real_time.time(), base, reply_to, out))
    S.relay_map[base] = len(sent)            # «id» нашого повідомлення
S.relay_send_user = fake_send

async def main():
    S.relay_q = asyncio.Queue()
    S.relay_state["paused"] = False
    w = asyncio.create_task(S.relay_worker(None))
    t0 = real_time.time()
    S.relay_parent.clear(); S.relay_map.clear()
    # 4 пости, що прийшли майже одночасно; 2-й і 3-й — відповіді на 1-й
    items = [("ch/1", "Реактив над Кічкасом", None), ("ch/2", "Курс Зелений", "ch/1"),
             ("ch/3", "ДД", "ch/2"), ("ch/4", "Шахед на Оріхів", None)]
    for base, out, parent in items:
        if parent:
            S.relay_parent[base] = parent
        await S.relay_q.put((base, out, parent, t0, False))
    while len(sent) < 4 and real_time.time() - t0 < 60:
        await asyncio.sleep(0.2)
    w.cancel()
    prev = t0
    for t, base, reply_to, out in sent:
        print(f"{base}: через {t - t0:5.1f} с від приходу (+{t - prev:4.1f} с після попереднього), відповідь на наше #{reply_to} — «{out}»")
        prev = t
    order_ok = [b for _, b, _, _ in sent] == [b for b, _, _ in items]
    replies_ok = sent[1][2] == 1 and sent[2][2] == 2 and sent[3][2] is None
    gaps_ok = all(b[0] - a[0] >= S.RELAY_GAP - 0.05 for a, b in zip(sent, sent[1:]))
    first_ok = S.RELAY_DELAY_MIN - 0.1 <= sent[0][0] - t0 <= S.RELAY_DELAY_MAX + 0.5
    print(f"\nпорядок збережено: {order_ok} · відповіді на правильні повідомлення: {replies_ok} · "
          f"проміжок ≥{S.RELAY_GAP} с: {gaps_ok} · перше в межах затримки: {first_ok}")

asyncio.run(main())
