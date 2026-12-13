# -*- coding: utf-8 -*-
"""Перевірка: перефразування для нашого каналу НЕ міняє змісту.
Для кожного реального поста з log/feed_*.json (або з файлу в аргументі) робимо кілька варіантів relay.paraphrase і
пропускаємо оригінал та кожен варіант через ПАРСЕР РАДАРА: набір розпізнаних місць (звідки/куди) мусить збігтися.
Запуск: python tools/relay_meaning_test.py [log/feed_eyes_everywhere_ua.json]"""
import sys, os, json, re
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
feed = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(HERE), "log", "feed_eyes_everywhere_ua.json")
sys.argv = [sys.argv[0]]
import radar_console as RC
S = RC.S
import relay

def places(text):
    tl = S.clean_post(text).lower()
    out = []
    for r in S.extract_routes(tl):
        out.append(((r[0] or [None])[0], (r[1] or [None])[0]))
    return sorted(set(out), key=str)

posts = json.load(open(feed, encoding="utf-8"))
OWN = ("eyes_everywhere_ua", "@operativnoradarzp")
checked = changed = bad = emoji = 0
real = 0           # переписано ПО-СПРАВЖНЬОМУ: відрізняється не лише регістром/крапкою/пробілами
def _norm(s):
    return re.sub(r"[\W_]+", " ", s.lower()).strip()
examples, badlist = [], []
for pid, ts, rid, text in posts:
    if not text.strip():
        continue
    ok, why, lines = relay.decide(text, False, OWN)
    if not ok:
        continue
    base = places("\n".join(lines))
    for seed in range(5):
        out = relay.paraphrase(lines, f"eyes_everywhere_ua/{pid}/{seed}")
        checked += 1
        if out != "\n".join(lines):
            changed += 1
        if _norm(out) != _norm("\n".join(lines)):
            real += 1
            if len(examples) < 14 and seed == 0:
                examples.append(("\n".join(lines), out))
        if relay._EMOJI_RX.search(out) and not relay._EMOJI_RX.search(text):
            emoji += 1
        if places(out) != base:
            bad += 1
            if len(badlist) < 15:
                badlist.append(("\n".join(lines), out, base, places(out)))
print(f"ПЕРЕПИСАНО СЛОВАМИ (не лише регістр/крапка): {real} ({100 * real / max(1, checked):.0f}%)")
print(f"перевірено варіантів: {checked}, змінено: {changed} ({100 * changed / max(1, checked):.0f}%), "
      f"ЗМІНИВСЯ ЗМІСТ (інші місця/напрямок): {bad}, смайликів додано: {emoji}")
print("\nприклади:")
for a, b in examples:
    print(f"  «{a.replace(chr(10), ' / ')}»\n   → «{b.replace(chr(10), ' / ')}»")
if badlist:
    print("\n⚠ змінився зміст:")
    for a, b, p1, p2 in badlist:
        print(f"  «{a.replace(chr(10), ' / ')}» → «{b.replace(chr(10), ' / ')}»\n     було {p1}\n     стало {p2}")
