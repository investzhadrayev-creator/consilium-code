#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Дневные цены за много лет из Tiingo с происхождением (issue #1212).

Только читает Tiingo и пишет файлы в Reports/prices_long/. В оценки, вердикты и уведомления не подключён.
Сетевой код и коды отказов — из tools/price_watch.py (fetch_tiingo_raw, PriceError); поведение price_watch не менять.

Инвариант: missing != zero != default. Пропущенное поле — пустая ячейка CSV, не 0. Тикер, который не удалось
взять, назван в манифесте с кодом отказа. Цены не правятся и не выбрасываются: скачок adjClose > 40 % за день —
только флаг для человека. Токен — только из env TIINGO_TOKEN; ни в файлы, ни в вывод, ни в исключения не попадает.
"""
import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import sys
import time
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import price_watch as PW  # noqa: E402
import llm_clients as L   # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "Reports", "prices_long")
SOURCE = "Tiingo /tiingo/daily/<ticker>/prices (close, adjClose, splitFactor, divCash)"
FIELDS = ["date", "close", "adjClose", "splitFactor", "divCash"]
JUMP_PCT = Decimal("40")      # |adjClose D / adjClose D-1 - 1| > 40 % -> флаг для человека
RESUME_DAYS = 7
PAUSE_SECONDS = PW.PAUSE_SECONDS

# Именованные отказы (поверх кодов price_watch)
NO_TOKEN, NO_RESPONSE, LIMIT = PW.NO_TOKEN, PW.NO_RESPONSE, PW.LIMIT
EMPTY, UNKNOWN = "EMPTY_RESPONSE", "UNKNOWN_TICKER"
BAD_FORMAT = "BAD_RESPONSE_FORMAT"


def _cell(v):
    """None -> пустая ячейка (не 0). Число — как пришло из ответа."""
    return "" if v is None else str(v)


def to_csv_rows(raw):
    """JSON-строки Tiingo -> [dict по FIELDS], по возрастанию дат. Поля нет в ответе -> None, не выдумывается."""
    out = []
    for x in raw:
        if not isinstance(x, dict) or not isinstance(x.get("date"), str):
            raise PW.PriceError(BAD_FORMAT, "строка без даты")
        out.append({"date": x["date"][:10], **{k: x.get(k) for k in FIELDS[1:]}})
    return sorted(out, key=lambda r: r["date"])


def fetch_history(ticker, token, start, end, fetch_raw=PW.fetch_tiingo_raw):
    """-> строки CSV. PriceError с именованным кодом (EMPTY_RESPONSE, UNKNOWN_TICKER, LIMIT, NO_RESPONSE...)."""
    try:
        raw = fetch_raw(ticker, token, start, end)
    except PW.PriceError as e:
        if e.code == NO_RESPONSE and e.detail == "HTTP 404":
            raise PW.PriceError(UNKNOWN, e.detail)
        raise
    except Exception as e:
        raise PW.PriceError(NO_RESPONSE, L._scrub(repr(e), token)[:120])
    if not isinstance(raw, list):
        raise PW.PriceError(BAD_FORMAT, "ответ не список")
    if not raw:
        raise PW.PriceError(EMPTY, "пустой ответ")
    return to_csv_rows(raw)


def jump_dates(rows):
    """Даты, где adjClose изменился больше чем на JUMP_PCT % к предыдущей строке с adjClose. Данные не правятся."""
    out, prev = [], None
    for r in rows:
        v = r["adjClose"]
        if v is None or v == "":
            continue
        cur = Decimal(str(v))
        if prev is not None and prev != 0 and abs(cur / prev - 1) * 100 > JUMP_PCT:
            out.append(r["date"])
        prev = cur
    return out


def write_csv(path, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(FIELDS)
        for r in rows:
            w.writerow([r["date"]] + [_cell(r[k]) for k in FIELDS[1:]])


def read_csv(path):
    with open(path, encoding="utf-8", newline="") as f:
        return [{k: (None if row[k] == "" else row[k]) for k in FIELDS} for row in csv.DictReader(f)]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def stats(path):
    rows = read_csv(path)
    return {"rows": len(rows), "first_date": rows[0]["date"] if rows else None,
            "last_date": rows[-1]["date"] if rows else None,
            "empty_adjclose_days": sum(1 for r in rows if r["adjClose"] is None),
            "adjclose_jump_gt_40pct_dates": jump_dates(rows), "sha256": sha256_file(path)}


def resumable(path, as_of):
    """Файл есть и последняя дата не раньше чем за RESUME_DAYS календарных дней до as_of."""
    if not os.path.exists(path):
        return False
    try:
        rows = read_csv(path)
        last = rows[-1]["date"] if rows else None
        return last is not None and dt.date.fromisoformat(last) >= as_of - dt.timedelta(days=RESUME_DAYS)
    except Exception:
        return False


def collect(tickers, token, start, as_of, out_dir, resume=False, fetch_raw=PW.fetch_tiingo_raw, sleep=time.sleep):
    """-> (entries{ticker: dict}, quota_hit). Каждый тикер ровно в одном состоянии: данные или отказ."""
    entries, quota_hit, asked = {}, False, 0
    for t in tickers:
        path = os.path.join(out_dir, "%s.csv" % t)
        if resume and resumable(path, as_of):
            entries[t] = dict(stats(path), origin="existing_file")
            continue
        if not token:
            entries[t] = {"refusal": NO_TOKEN, "detail": "TIINGO_TOKEN не задан"}
            continue
        if quota_hit:
            entries[t] = {"refusal": LIMIT, "detail": "не запрашивали: лимит уже сработал"}
            continue
        if asked:
            sleep(PAUSE_SECONDS)
        asked += 1
        try:
            rows = fetch_history(t, token, start.isoformat(), as_of.isoformat(), fetch_raw)
        except PW.PriceError as e:
            entries[t] = {"refusal": e.code, "detail": L._scrub(e.detail, token)[:120]}
            quota_hit = quota_hit or e.code == LIMIT
            continue
        write_csv(path, rows)
        entries[t] = dict(stats(path), origin="fetched")
    return entries, quota_hit


def write_manifest(out_dir, as_of, start, entries, now):
    man = {"source": SOURCE, "fetched_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "as_of": as_of.isoformat(),
           "start": start.isoformat(), "tickers": entries}
    p = os.path.join(out_dir, "MANIFEST_%s.json" % as_of.isoformat())
    with open(p, "w", encoding="utf-8") as f:
        json.dump(man, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    lines = ["# Покрытие цен %s" % as_of.isoformat(), "",
             "Источник: %s. Выгрузка UTC: %s." % (SOURCE, man["fetched_utc"]), "",
             "| тикер | первая дата | последняя дата | строк | отказ |", "|---|---|---|---|---|"]
    for t in sorted(entries):
        e = entries[t]
        if "refusal" in e:
            lines.append("| %s | | | | %s: %s |" % (t, e["refusal"], e["detail"]))
        else:
            lines.append("| %s | %s | %s | %d | |" % (t, e["first_date"], e["last_date"], e["rows"]))
    c = os.path.join(out_dir, "COVERAGE_%s.md" % as_of.isoformat())
    with open(c, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return p, c


def main(argv=None, now=None, fetch_raw=PW.fetch_tiingo_raw, sleep=time.sleep, out_dir=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("tickers", nargs="+")
    ap.add_argument("--start", default="2016-01-01")
    ap.add_argument("--as-of", dest="as_of", required=True)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--out-dir", default=None)
    a = ap.parse_args(sys.argv[1:] if argv is None else argv)
    start, as_of = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.as_of)
    out_dir = out_dir or a.out_dir or OUT_DIR
    os.makedirs(out_dir, exist_ok=True)
    now = now or dt.datetime.now(dt.timezone.utc)
    token = os.environ.get("TIINGO_TOKEN") or ""
    tickers = list(dict.fromkeys(a.tickers))
    entries, quota_hit = collect(tickers, token, start, as_of, out_dir, a.resume, fetch_raw, sleep)
    write_manifest(out_dir, as_of, start, entries, now)
    refused = {t: e for t, e in entries.items() if "refusal" in e}
    print("price_history: получено/есть %d из %d, отказов %d" % (len(entries) - len(refused), len(tickers), len(refused)))
    if quota_hit:
        left = sum(1 for e in refused.values() if e["refusal"] == LIMIT)
        print("price_history: сработал лимит запросов Tiingo; манифест дописан тем, что получено; "
              "осталось тикеров: %d (повторить с --resume позже)" % left)
    for t, e in sorted(refused.items()):
        print("  отказ %s: %s (%s)" % (t, e["refusal"], e["detail"]))
    return 0 if not refused else 2


if __name__ == "__main__":
    sys.exit(main())
