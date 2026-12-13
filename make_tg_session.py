# -*- coding: utf-8 -*-
"""Запустіть на своєму комп'ютері:  pip install telethon  &&  python make_tg_session.py
Скрипт попросить api_id / api_hash (https://my.telegram.org -> API development tools), номер телефону й код із Telegram
(і пароль двоетапної перевірки, якщо він є). Наприкінці надрукує рядок TG_SESSION — його разом
з TG_API_ID і TG_API_HASH треба вписати в Environment на Render (у файли він НЕ зберігається).

ВАЖЛИВО:
• рядок сесії = повний доступ до акаунта, нікому його не показуйте;
• одну сесію — лише в ОДНОМУ місці (тільки Render). Якщо запустити server.py локально з тим самим TG_SESSION,
  Telegram побачить одне підключення з двох IP і анулює сесію — радар перестане писати в канал;
• акаунт має бути адміном @operativnoradarzp з правом публікувати."""
import asyncio, os
from telethon import TelegramClient
from telethon.sessions import StringSession

RELAY_CHAT = os.getenv("RELAY_CHAT", "@operativnoradarzp")
SOURCE = os.getenv("RELAY_FROM", "eyes_everywhere_ua")

async def main():
    raw = input("api_id (лише цифри): ").strip()
    digits = "".join(c for c in raw if c.isdigit())
    if not digits:
        raise SystemExit(f"api_id має бути числом (на my.telegram.org це «App api_id»), а введено: {raw!r}")
    api_id = int(digits)
    api_hash = input("api_hash (32 символи): ").strip()
    if len(api_hash) != 32:
        print(f"Увага: api_hash зазвичай має 32 символи, а тут {len(api_hash)} — перевірте, що скопіювали повністю")
    async with TelegramClient(StringSession(), api_id, api_hash) as client:
        await client.start()   # спитає телефон, код і (якщо є) пароль
        me = await client.get_me()
        print(f"\nУвійшли як: {me.first_name or ''} (@{me.username or '—'})")
        # перевірка: чи бачимо канал-джерело і чи можемо писати в наш канал
        try:
            src = await client.get_entity(SOURCE)
            print(f"Канал-джерело @{SOURCE}: OK ({src.title})")
        except Exception as e:
            print(f"Канал-джерело @{SOURCE}: НЕ знайдено — {e!r}")
        try:
            ch = await client.get_entity(RELAY_CHAT)
            perms = await client.get_permissions(ch, me)
            can = bool(getattr(perms, "is_admin", False) and (getattr(perms, "post_messages", False) or getattr(perms, "is_creator", False)))
            print(f"Наш канал {RELAY_CHAT}: {'можна публікувати' if can else 'НЕМАЄ права публікувати — зробіть акаунт адміном з правом «Публікувати»'}")
        except Exception as e:
            print(f"Наш канал {RELAY_CHAT}: НЕ знайдено — {e!r}")
        s = client.session.save()
        print("\n===== TG_SESSION (скопіюйте весь рядок) =====\n")
        print(s)
        print("\n==================================================================================")
        print("Далі: Render → ваш сервіс → Environment → TG_SESSION = цей рядок (а також TG_API_ID, TG_API_HASH) → Save.")
        print("Після перезапуску в Адмін → «Публікація в наш канал» має з'явитись «акаунт підключено».")

try:
    asyncio.run(main())
except SystemExit as e:
    print("\nПОМИЛКА:", e)
except BaseException as e:
    print("\nПОМИЛКА:", repr(e))
finally:
    # якщо скрипт відкрито подвійним кліком, вікно не закривається одразу — видно результат або помилку
    try:
        input("\nНатисніть Enter, щоб закрити…")
    except BaseException:
        pass
