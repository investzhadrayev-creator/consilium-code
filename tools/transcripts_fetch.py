#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Расшифровки звонков с аналитиками (Alpha Vantage EARNINGS_CALL_TRANSCRIPT) -- шаг ночного запуска снимков.

Отдельной командой не запускается: estimates_snapshot.run() вызывает fetch_transcripts() ПОСЛЕ снимков того же дня и
только на остаток запросов (всего за запуск <= --max-requests). Снимки важнее: шаг получает остаток бюджета и не может
его превысить; любой сбой шага ловится и не мешает записи MANIFEST.json со снимками.

ГЛАВНЫЙ ИНВАРИАНТ: Missing != zero != default. Ничего не подставляется: сохраняется ЗАПРОШЕННЫЙ квартал и сырой ответ;
дата звонка берётся только если она есть в ответе (иначе -- именованный отказ "дата звонка не указана"); неизвестный
квартал / пустая расшифровка / дневной лимит / частые запросы / платный раздел / «не различено» -- именованные отказы с текстом поставщика (ключ затёрт).
Не проверено (на демо-ключе проверить нельзя): бесплатность на обычном ключе; квартал в параметре финансовый или
календарный (у Microsoft финансовый год с июля). Поэтому квартал в файле -- ровно тот, что мы запросили, без пересчёта.

Очередь без чтения закрытого хранилища (в шаге снимков токена DATA_REPO_TOKEN нет, workflow не меняется):
очередь детерминирована, номер ночи (дата) выбирает срез из PER_NIGHT пар по кругу. Повторный запрос пары безвреден:
запись append-only (локально режим 'x', в закрытом хранилище публикация не перезаписывает существующий файл).
Цена способа: если за ночь остатка бюджета меньше PER_NIGHT, пары хвоста среза дождутся следующего круга очереди.

Хранение: <out-dir>/transcripts/<TICKER>/<YYYYQM>.json (потом estimates_publish.py кладёт в закрытый consilium-data).
Журнал запуска: только тикер, квартал, "сохранено" / "отказ: причина" -- ни текста расшифровки, ни чисел из неё,
ни текста поставщика (он только в манифесте и файлах закрытого хранилища).
"""
import datetime as dt
import hashlib
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import estimates_snapshot as E      # noqa: E402

TICKERS = ("MSFT", "GOOG")          # эти компании дают прогноз на звонке, а не в пресс-релизе (решение оператора 19.12.2026)
OLDEST = (2019, 3)                  # (год, квартал): от свежих к старым; граница включительно. Свежая граница -- newest_quarter(as_of)
EPOCH = dt.date(2026, 12, 24)       # первая ночь очереди (номер ночи = as_of - EPOCH)
PER_NIGHT = 8                       # срез очереди за ночь (24 запроса - календарь - ~15 снимков = ~8)
DIR = "transcripts"
CALL_DATE_KEYS = ("date", "call_date", "callDate", "reportedDate")   # имён нет в демо-ответе; нет ключа -- отказ, не догадка
# Имена причин отказа поставщика (в журнал запуска идёт ТОЛЬКО имя; текст поставщика -- в манифест). Каждая останавливает шаг.
STOP_DAILY = "дневной лимит"
STOP_FREQ = "слишком частые запросы"
STOP_PAID = "платный раздел"
STOP_UNSURE = "лимит или платный доступ, не различено"
STOP_INFO = "прочее сообщение поставщика"
# Признаки в тексте поставщика (нижний регистр). Лимит проверяется РАНЬШЕ платного: сообщение о дневном лимите само
# приглашает на «premium plans», и по слову premium лимит выглядел платным разделом.
DAILY_SIGNS = ("per day", "a day", "daily", "per 24")
FREQ_SIGNS = ("per minute", "per second", "a minute", "call frequency", "too many requests", "burst")
LIMIT_SIGNS = ("rate limit", "requests per", "api call", "call limit", "request limit")   # лимит есть, период не назван
PAID_SIGNS = ("premium endpoint", "premium feature", "premium-only", "premium only", "this endpoint is premium")


def newest_quarter(as_of):
    """Самый свежий календарный квартал, КОНЧИВШИЙСЯ до даты запуска (as_of -- ISO-дата). Звонок по нему мог состояться,
    а мог и нет: тогда поставщик даст именованный отказ, шаг не остановится. Дата запуска -- не 'сегодня' из системы."""
    d = dt.date.fromisoformat(as_of)
    q = (d.month - 1) // 3 + 1                  # квартал даты запуска -- он ещё не кончился
    return (d.year, q - 1) if q > 1 else (d.year - 1, 4)


def refusal_name(low):
    """Текст поставщика (нижний регистр) -> имя причины. Порядок: дневной лимит, частота, платный раздел (явный признак
    и НИ ОДНОГО признака лимита), иначе если названо слово premium или лимит без периода -- «не различено»."""
    if any(s in low for s in DAILY_SIGNS):
        return STOP_DAILY
    if any(s in low for s in FREQ_SIGNS):
        return STOP_FREQ
    has_limit = any(s in low for s in LIMIT_SIGNS)
    if any(s in low for s in PAID_SIGNS) and not has_limit:
        return STOP_PAID
    if has_limit or "premium" in low:
        return STOP_UNSURE
    return STOP_INFO


def quarters(newest, oldest=OLDEST):
    out, (y, q) = [], newest
    while (y, q) >= oldest:
        out.append("%dQ%d" % (y, q))
        y, q = (y, q - 1) if q > 1 else (y - 1, 4)
    return out


def queue(as_of):
    """Очередь пар (тикер, квартал) на дату запуска: кварталы от свежих (newest_quarter(as_of)) к старым, внутри квартала
    тикеры по порядку TICKERS. Со сменой квартала очередь растёт на 2 пары в голове и позиции сдвигаются; пара не теряется:
    каждую ночь срез -- 8 подряд идущих позиций текущей очереди, а за ночи без смены длины очереди срезы покрывают круг."""
    return [(t, q) for q in quarters(newest_quarter(as_of)) for t in TICKERS]


def night_slice(as_of, per_night=PER_NIGHT):
    """Срез очереди на ночь as_of: PER_NIGHT пар подряд, начало = номер ночи * PER_NIGHT, по кругу."""
    qu = queue(as_of)
    start = ((dt.date.fromisoformat(as_of) - EPOCH).days * per_night) % len(qu)
    return [qu[(start + i) % len(qu)] for i in range(min(per_night, len(qu)))]


def classify(raw, key, ticker):
    """raw-текст ответа -> (ответ-словарь, None) или (None, (причина, текст_поставщика, stop)). Ничего не подставляется."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None, ("ответ не JSON", E.redact(str(raw)[:300], key), None)
    if not isinstance(data, dict):
        return None, ("ответ не объект JSON", E.redact(str(raw)[:300], key), None)
    for f in ("Information", "Note"):
        if f in data:
            text = E.redact(data[f], key)
            name = refusal_name(text.lower())
            return None, ("поставщик: %s" % name, text, name)
    if "Error Message" in data:
        return None, ("поставщик вернул Error Message (неизвестный квартал или неверные параметры)",
                      E.redact(data["Error Message"], key), None)
    tr = data.get("transcript")
    if not isinstance(tr, list) or not tr:
        return None, ("пустая расшифровка (нет списка transcript или он пуст)", E.redact(str(raw)[:200], key), None)
    if data.get("symbol") != ticker:
        return None, ("в ответе другой тикер", None, None)
    return data, None


def call_date(data):
    """Дата звонка -- только из ответа. Нет -- именованный отказ, не дата квартала и не дата запроса."""
    for k in CALL_DATE_KEYS:
        v = data.get(k)
        if E._valid_date(v):
            return v, None
    return None, "дата звонка не указана"


def fetch_transcripts(as_of, out_dir, key, request, budget, log, per_night=PER_NIGHT):
    """request(url) -> (raw, fetched_at, err) -- общий счётчик запросов с паузами. budget -- остаток запросов.
    -> раздел манифеста."""
    sl = night_slice(as_of, per_night)
    sec = {"queue_len": len(queue(as_of)), "newest_quarter": "%dQ%d" % newest_quarter(as_of), "night_index": (dt.date.fromisoformat(as_of) - EPOCH).days, "slice": sl,
           "budget": budget, "saved": [], "refusals": [], "stopped": None, "not_requested": [], "requests_made": 0}
    for i, (t, q) in enumerate(sl):
        if sec["stopped"] or sec["requests_made"] >= budget:
            sec["not_requested"] = ["%s %s" % p for p in sl[i:]]
            break
        url = E.url_for("EARNINGS_CALL_TRANSCRIPT", key, symbol=t, quarter=q)
        raw, fetched, err = request(url)
        sec["requests_made"] += 1
        pub = E.public_url(url, key)

        def refuse(why, text, stop=None):
            sec["refusals"].append({"ticker": t, "quarter": q, "refusal": why, "provider_text": text,
                                    "fetched_at_utc": fetched})
            log("%s %s: отказ: %s" % (t, q, why.split(":")[0] if stop is None else stop))
            if stop:
                sec["stopped"] = stop

        if err is not None:
            refuse("ошибка сети", err)
            continue
        raw_s = E.redact(raw, key)
        data, ref = classify(raw_s, key, t)
        if ref:
            refuse(*ref)
            continue
        cd, cd_ref = call_date(data)
        rec = {"ticker": t, "requested_quarter": q, "fetched_at_utc": fetched, "source_url": pub,
               "sha256": hashlib.sha256(raw_s.encode("utf-8")).hexdigest(), "raw": raw_s, "raw_redacted": raw_s != raw,
               "response_quarter": data.get("quarter"), "call_date": cd, "call_date_refusal": cd_ref}
        name = E.write_new(os.path.join(out_dir, DIR, t), q, "json", E._dump(rec))
        sec["saved"].append({"ticker": t, "quarter": q, "file": "%s/%s/%s" % (DIR, t, name), "sha256": rec["sha256"],
                             "response_quarter": rec["response_quarter"], "call_date": cd})
        log("%s %s: сохранено" % (t, q))
    return sec
