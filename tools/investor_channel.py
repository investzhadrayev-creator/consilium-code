#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Канал инвестора в Telegram (issue #525, закон оператора 06.12.2026 §2.5).

Инвестор и руководитель проекта — разные каналы. Технический канал (notify() из llm_clients) остаётся
как есть; сюда пишется только текст инвестору, обычным русским: без «[Консилиум]», без кодов.

Секреты: TELEGRAM_INVESTOR_BOT_TOKEN, TELEGRAM_INVESTOR_CHAT_ID.
Нет любого из них или Telegram ответил ошибкой -> текст инвестору НЕ уходит в технический канал.
Вместо него notify("канал инвестора: <что не так, без токена>", ALARM) и False. Запасного пути нет.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import llm_clients as L  # noqa: E402

TOKEN_ENV, CHAT_ENV = "TELEGRAM_INVESTOR_BOT_TOKEN", "TELEGRAM_INVESTOR_CHAT_ID"
LIMIT = L.TG_LIMIT          # лимит Telegram берём оттуда же, где его знает notify()


def split_text(text, limit=LIMIT):
    """Режет по границе строки; ничего не теряется (''.join(parts) == text). Строка длиннее лимита
    сама по себе режется жёстко — иначе её пришлось бы отбросить."""
    if limit < 1:
        raise ValueError("limit < 1")
    parts, cur = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(line[:limit])
            line = line[limit:]
        if len(cur) + len(line) > limit:
            parts.append(cur)
            cur = ""
        cur += line
    if cur:
        parts.append(cur)
    return parts


def _alarm(reason):
    L.notify("канал инвестора: " + reason, L.ALARM)


def send_investor(text, silent=False):
    """True только если Telegram подтвердил ВСЕ части сообщения. silent=True — без звука."""
    token = os.environ.get(TOKEN_ENV) or ""
    chat = os.environ.get(CHAT_ENV) or ""
    missing = [n for n, v in ((TOKEN_ENV, token), (CHAT_ENV, chat)) if not v]
    if missing:
        _alarm("не задан секрет " + ", ".join(missing) + "; сообщение инвестору не отправлено")
        return False
    if not text or not text.strip():
        _alarm("пустой текст; сообщение инвестору не отправлено")
        return False
    parts = split_text(text)
    for i, part in enumerate(parts, 1):
        payload = {"chat_id": chat, "text": part, "disable_notification": bool(silent)}
        where = "часть %d из %d" % (i, len(parts))
        try:
            j = L._post("https://api.telegram.org/bot%s/sendMessage" % token, {}, payload, timeout=30)
        except Exception as e:
            _alarm("Telegram не принял сообщение (%s): %s" % (where, L._scrub(repr(e), token)[:200]))
            return False
        if not j.get("ok"):
            _alarm("Telegram ответил ошибкой (%s): %s" % (where, L._scrub(str(j), token)[:200]))
            return False
    return True


if __name__ == "__main__":
    # Проверка канала после заведения секретов: python3 tools/investor_channel.py
    ok = send_investor("Канал инвестора работает.")
    print("отправлено" if ok else "НЕ отправлено (см. тревогу в техническом канале)")
    sys.exit(0 if ok else 1)
