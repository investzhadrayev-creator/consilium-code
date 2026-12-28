#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Клиенты OpenAI/Gemini для ролей аудитора и рецензента.
Протокол раунда 7: пин модели через repo Variables (OPENAI_MODEL/GEMINI_MODEL),
температура 0, повторы с backoff, при недоступности — исключение Unavailable
(вызывающий пишет REVIEW_UNAVAILABLE, никакого фиктивного согласия)."""
import io, json, os, re, time, hashlib, urllib.request, urllib.error

class Unavailable(Exception):
    pass

def _post(url, headers, body, timeout=120):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())

def _retry(fn, tries=3):
    last = None
    for i in range(tries):
        try:
            return fn()
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")[:500]
            last = f"HTTP {e.code}: {body}"
            if e.code in (400, 401, 403, 404):  # не лечится повтором
                raise Unavailable(last)
        except Exception as e:  # сеть/таймаут
            last = repr(e)
        time.sleep(5 * (2 ** i))
    raise Unavailable(last or "unknown")

# --- полнота ответа ---------------------------------------------------------------------------
# Ответ без текста или оборванный по лимиту — не ответ (Missing != zero). Пустая строка не должна
# дойти до вызывающего: иначе «нет слова РАСХОЖДЕНИЕ» читается как «чисто» (аудит 2026-12-27).
# Лимит: Gemini считает «размышления» внутри maxOutputTokens. В опубликованных метках размышления
# доходили до 6000 (потолок тогдашнего лимита: 2026-12-23 проход 1 = 5167+833 ответа, проход 2 и
# 2026-12-27 = 6000 и ноль ответа), самый длинный ответ — 3964 токена (OpenAI 2026-12-18), у Gemini 3778.
# 16000 = 6000 (наблюдённые размышления, сверху они обрезаны потолком) + 4000 (самый длинный ответ)
# с запасом ~1.6x; повтор — вдвое больше, но не выше RETRY_LIMIT_CAP.
DEFAULT_MAX_TOKENS = 16000
RETRY_LIMIT_CAP = 32000

class Incomplete(Unavailable):
    """Ответ получен, но он пуст или оборван. Подкласс Unavailable: все существующие
    `except Unavailable` ловят его и пишут REVIEW_UNAVAILABLE с названной причиной."""

def _num(v):
    """Число из метки ответа. Нет в метке -> «нет» (не 0): отсутствие не равно нулю."""
    return str(v) if isinstance(v, int) and not isinstance(v, bool) else "нет"

def _tag(v):
    """finishReason/finish_reason — только безопасные символы и короткая длина (в сообщение/лог)."""
    return re.sub(r"[^A-Za-z_]", "", str(v))[:30] if v is not None else "нет"

def _judge(text, finish, ok_finish, limit_finish, reasoning, cand, limit):
    """-> None если ответ полный, иначе (retry: bool, причина). Только числа и теги, без секретов."""
    nums = (f"лимит {limit}, размышления {_num(reasoning)}, ответ {_num(cand)}, "
            f"finish={_tag(finish)}")
    empty = not (text or "").strip()
    if empty:
        if finish == limit_finish and isinstance(reasoning, int) and reasoning > 0:
            return True, f"ответ пуст: лимит ушёл на размышления ({nums})"
        return True, f"ответ пуст ({nums})"
    if finish == limit_finish:
        return True, f"ответ обрезан по лимиту ({nums})"
    if finish != ok_finish:
        return False, (f"ответ не подтверждён как полный: finish={_tag(finish)} ({nums})"
                       if finish is None else f"ответ оборван ({nums})")
    return None

def _with_one_retry(provider, attempt, max_tokens):
    """attempt(limit) -> (result_dict_or_None, verdict). Один повтор с увеличенным лимитом
    для пустого/обрезанного ответа; затем Incomplete с обеими попытками."""
    log, limit = [], max_tokens
    for n in (1, 2):
        res, verdict = attempt(limit)
        if verdict is None:
            res.update({"complete": True, "attempts": n, "max_tokens_used": limit})
            return res
        retry, why = verdict
        log.append(f"попытка {n}: {why}")
        if not retry:
            break
        nxt = min(limit * 2, RETRY_LIMIT_CAP)
        if n == 2 or nxt <= limit:
            break
        limit = nxt
    raise Incomplete(f"{provider}: " + "; ".join(log))

def call_openai(prompt, system=None, max_tokens=DEFAULT_MAX_TOKENS):
    key = os.environ.get("OPENAI_API_KEY") or ""
    model = os.environ.get("OPENAI_MODEL") or ""
    if not key or not model:
        raise Unavailable("OPENAI_API_KEY/OPENAI_MODEL not set (run list_models workflow, set repo variable)")
    msgs = ([{"role": "system", "content": system}] if system else []) + \
           [{"role": "user", "content": prompt}]
    def once(limit):
        body = {"model": model, "messages": msgs,
                "max_completion_tokens": limit, "temperature": 0}
        try:
            return _post("https://api.openai.com/v1/chat/completions",
                         {"Authorization": f"Bearer {key}"}, body)
        except urllib.error.HTTPError as e:
            txt = e.read().decode(errors="replace")
            # reasoning-модели не принимают temperature / старые — max_completion_tokens
            if e.code == 400:
                body2 = {"model": model, "messages": msgs}
                if "temperature" in txt:
                    body2["max_completion_tokens"] = limit
                else:
                    body2["temperature"] = 0
                    body2["max_tokens"] = limit
                return _post("https://api.openai.com/v1/chat/completions",
                             {"Authorization": f"Bearer {key}"}, body2)
            raise
    def attempt(limit):
        j = _retry(lambda: once(limit))
        try:
            ch = j["choices"][0]
            content = ch["message"].get("content")
        except Exception:
            raise Unavailable(f"openai: unexpected response shape: {str(j)[:300]}")
        txt = content if isinstance(content, str) else ""
        usage = j.get("usage") or {}
        reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
        finish = ch.get("finish_reason")
        verdict = _judge(txt, finish, "stop", "length", reasoning, usage.get("completion_tokens"), limit)
        return ({"text": txt, "model": j.get("model", model), "usage": usage,
                 "provider": "openai", "finish": finish}, verdict)
    return _with_one_retry("openai", attempt, max_tokens)

def call_gemini(prompt, system=None, max_tokens=DEFAULT_MAX_TOKENS, model=None):
    key = os.environ.get("GEMINI_API_KEY") or ""
    model = model or os.environ.get("GEMINI_MODEL") or ""
    if not key or not model:
        raise Unavailable("GEMINI_API_KEY/GEMINI_MODEL not set (run list_models workflow, set repo variable)")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": max_tokens}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    temp = "0"

    def once():
        nonlocal temp
        try:
            return _post(url, {}, body)
        except urllib.error.HTTPError as e:
            txt = e.read().decode(errors="replace")
            # модель не принимает temperature -> один повтор без неё, факт фиксируется в meta_block
            if e.code == 400 and "temperature" in txt.lower() and "temperature" in body["generationConfig"]:
                del body["generationConfig"]["temperature"]
                temp = "not_applied"
                return _post(url, {}, body)
            raise urllib.error.HTTPError(e.url, e.code, e.msg, e.hdrs, io.BytesIO(txt.encode()))
    def attempt(limit):
        body["generationConfig"]["maxOutputTokens"] = limit
        j = _retry(once)
        try:
            cand = j["candidates"][0]
            content = cand.get("content") or {}
            parts = content.get("parts") or []
        except Exception:
            raise Unavailable(f"gemini: unexpected response shape: {str(j)[:300]}")
        # все части ответа, кроме размышлений (part.thought == true)
        txt = "".join(p["text"] for p in parts
                      if isinstance(p, dict) and not p.get("thought") and isinstance(p.get("text"), str))
        usage = j.get("usageMetadata") or {}
        finish = cand.get("finishReason")
        verdict = _judge(txt, finish, "STOP", "MAX_TOKENS", usage.get("thoughtsTokenCount"),
                         usage.get("candidatesTokenCount"), limit)
        return ({"text": txt, "model": model, "temp": temp, "usage": usage,
                 "provider": "gemini", "finish": finish}, verdict)
    return _with_one_retry("gemini", attempt, max_tokens)

def call(provider, prompt, system=None, max_tokens=DEFAULT_MAX_TOKENS):
    f = call_openai if provider == "openai" else call_gemini
    return f(prompt, system=system, max_tokens=max_tokens)

def meta_block(resp, input_text):
    h = hashlib.sha256(input_text.encode()).hexdigest()[:16]
    return (f"<!-- provider={resp['provider']} model={resp['model']} "
            f"input_sha256_16={h} usage={json.dumps(resp['usage'])} "
            f"temp={resp.get('temp', '0')} "
            + (f"finish={resp['finish']} attempts={resp['attempts']} max_tokens={resp['max_tokens_used']} "
               if "attempts" in resp else "") +
            f"ts={time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} -->")

AUDITOR_PERSONA = ("Ты — Senior Equity Research Analyst с 20-летним опытом в value-хедж-фонде "
                   "(школа Грэма-Додда) и внешний аудитор проекта Consilium. Стиль: скептический, "
                   "доказательный, краткий. Несогласие ценнее вежливости. Числа — только из "
                   "переданных артефактов, никогда из памяти.")

def send_mail(subject, body_text):
    """Письмо оператору через Gmail SMTP. Секреты: GMAIL_ADDRESS, GMAIL_APP_PASSWORD."""
    import smtplib
    from email.mime.text import MIMEText
    addr = os.environ.get("GMAIL_ADDRESS") or ""
    pwd = os.environ.get("GMAIL_APP_PASSWORD") or ""
    to = os.environ.get("OPERATOR_EMAIL") or addr
    if not addr or not pwd:
        print("WARN: mail secrets not set; skip email:", subject)
        return False
    msg = MIMEText(body_text, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = addr
    msg["To"] = to
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(addr, pwd)
        s.sendmail(addr, [to], msg.as_string())
    return True

def _scrub(text, token):
    """Токен никогда не попадает в лог: ни сам, ни в составе URL бота."""
    text = str(text)
    if token:
        text = text.replace(token, "***")
    return re.sub(r"bot\d+:[A-Za-z0-9_-]+", "bot***", text)

# Уровни важности Telegram (issue #92). Оператор одобряет с телефона: важное не должно тонуть
# среди ежедневных строк. ACTION/ALARM — жирный заголовок + звук; INFO — без звука.
ACTION = "ACTION"   # нужно решение оператора (PR на одобрение, отказ моста в merge)
ALARM = "ALARM"     # реальный сбой / подтверждённое нарушение правил
INFO = "INFO"       # ежедневная строка, чистый аудит, прочие сведения
LEVEL_HEADERS = {ACTION: "🔴 НУЖНО ВАШЕ РЕШЕНИЕ", ALARM: "🟠 ТРЕВОГА"}
TG_LIMIT = 4000
TRUNC_MARK = "\n…(усечено)"

def _fit_html(msg, head):
    """Экранированный текст, влезающий в лимит Telegram. Режем СЫРОЙ текст до экранирования:
    обрезка уже экранированной строки может разорвать сущность (&amp;) и Telegram отклонит всё."""
    import html
    budget = TG_LIMIT - len(head) - 1
    esc = html.escape(msg, quote=False)
    if len(esc) <= budget:
        return esc
    n = len(msg)
    while n > 0:
        esc = html.escape(msg[:n], quote=False) + TRUNC_MARK
        if len(esc) <= budget:
            return esc
        n = n - max(1, (len(esc) - budget) // 6)
    return TRUNC_MARK.strip()

def notify(text, level=INFO):
    """Telegram-уведомление оператору. Секреты: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID.
    level: ACTION | ALARM (HTML, жирный заголовок, со звуком) | INFO (без звука, по умолчанию).
    Неизвестный уровень — ValueError (не молчаливая подстановка INFO: missing != default).
    Нет секретов -> WARN и False (не падает). Ошибка отправки -> WARN без токена и False.
    True только если Telegram ответил ok."""
    if level not in (ACTION, ALARM, INFO):
        raise ValueError(f"notify: неизвестный уровень {level!r}; допустимо ACTION|ALARM|INFO")
    token = os.environ.get("TELEGRAM_BOT_TOKEN") or ""
    chat = os.environ.get("TELEGRAM_CHAT_ID") or ""
    if not token or not chat:
        print("WARN: TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID not set; notify skipped")
        return False
    msg = text if text.startswith("[Консилиум] ") else "[Консилиум] " + text
    if level == INFO:
        payload = {"chat_id": chat, "text": msg[:TG_LIMIT], "disable_notification": True}
    else:
        head = f"<b>{LEVEL_HEADERS[level]}</b>"
        payload = {"chat_id": chat, "text": head + "\n" + _fit_html(msg, head),
                   "parse_mode": "HTML", "disable_notification": False}
    try:
        j = _post(f"https://api.telegram.org/bot{token}/sendMessage", {}, payload, timeout=30)
        if not j.get("ok"):
            print("WARN: telegram not ok:", _scrub(str(j)[:200], token))
            return False
        return True
    except Exception as e:
        print("WARN: telegram notify failed:", _scrub(repr(e), token))
        return False
