#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ежедневная проверка цен (issue #525, закон оператора 06.12.2026 §2.7 и §5).

Все тикеры config/watchlist.csv (только чтение). Цена — Tiingo adjClose, ~15 торговых дней, один запрос
на тикер с паузой (часовой лимит Tiingo уже срабатывал). Для каждого тикера: последний торговый день D,
изменение D к D-1 и D к D-5. Сигнал: |1д| >= 10 % ИЛИ |5д| >= 15 %.

Инвариант проекта: missing != zero != default. Тикер, который не удалось проверить, ВСЕГДА назван с
причиной и никогда не попадает в «без резких движений». Названий компаний в репозитории без сети нет —
выводится тикер (из памяти названия не подставляются).

Результат — JSON (--out), в репозиторий не коммитится. Идемпотентность: артефакт workflow
price-watch-<дата UTC> считается меткой «сообщение за день отправлено» (tools/schedule_guard.py не тронут).
"""
import csv
import datetime as dt
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import llm_clients as L  # noqa: E402
import investor_channel as IC  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WATCHLIST = os.path.join(ROOT, "config", "watchlist.csv")

# Закон оператора 06.12.2026 §2.7 (mailbox/DECISION_2026-12-06_PRODUCT_REQUIREMENTS.md): пороги резкого движения.
DAY_THRESHOLD_PCT = Decimal("10")      # |D к D-1| >= 10 %
WEEK_THRESHOLD_PCT = Decimal("15")     # |D к D-5| >= 15 %
WEEK_DAYS = 5
MIN_ROWS = WEEK_DAYS + 1               # D, D-1 ... D-5
LOOKBACK_CALENDAR_DAYS = 25            # ~17 торговых дней: запас на праздники, ~15 нужно
PAUSE_SECONDS = 1.5                    # между запросами к Tiingo
SOURCE = "Tiingo adjClose"

# Именованные отказы (по тикеру)
NO_TOKEN, NO_RESPONSE, LIMIT = "NO_TOKEN", "NO_RESPONSE", "TIINGO_HOURLY_QUOTA"
STALE, SHORT_HISTORY, NO_PRICE = "STALE_PRICE", "SHORT_HISTORY", "NO_PRICE"
REASON_RU = {
    NO_TOKEN: "не задан ключ источника цен",
    NO_RESPONSE: "источник цен не ответил",
    LIMIT: "лимит запросов источника",
    STALE: "последняя цена старше, чем у остальных",
    SHORT_HISTORY: "мало дней истории",
    NO_PRICE: "в источнике нет цены на нужный день",
}


class PriceError(Exception):
    def __init__(self, code, detail=""):
        super().__init__("%s: %s" % (code, detail))
        self.code, self.detail = code, detail


def load_tickers(path=WATCHLIST):
    with open(path, encoding="utf-8", newline="") as f:
        return [r["ticker"].strip() for r in csv.DictReader(f) if r.get("ticker", "").strip()]


def fetch_tiingo_raw(ticker, token, start, end=None):
    """Общий сетевой код Tiingo: -> список строк JSON как есть. PriceError с именованным кодом.
    Токен и URL с токеном в исключения не попадают (общий код для price_watch и price_history)."""
    url = "https://api.tiingo.com/tiingo/daily/%s/prices?startDate=%s" % (ticker, start)
    if end:
        url += "&endDate=%s" % end
    url += "&token=%s" % token
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Consilium price_watch"})
        with urllib.request.urlopen(req, timeout=45) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        code = LIMIT if e.code == 429 else NO_RESPONSE
        raise PriceError(code, "HTTP %s" % e.code)
    except Exception as e:
        raise PriceError(NO_RESPONSE, L._scrub(repr(e), token)[:120])


def fetch_tiingo(ticker, token, today):
    """-> [(date_str, adjClose float|None)] по возрастанию дат. PriceError с именованным кодом."""
    start = (today - dt.timedelta(days=LOOKBACK_CALENDAR_DAYS)).isoformat()
    try:
        rows = fetch_tiingo_raw(ticker, token, start)
        return sorted((x["date"][:10], None if x.get("adjClose") is None else float(x["adjClose"])) for x in rows)
    except PriceError:
        raise
    except Exception as e:
        raise PriceError(NO_RESPONSE, L._scrub(repr(e), token)[:120])


def _chg(p, q):
    """Изменение в % точной десятичной арифметикой: граница 10,00 не зависит от float."""
    return (Decimal(str(p)) / Decimal(str(q)) - 1) * 100


def analyze(rows):
    """rows -> dict(last_date, prices, change_1d_pct, change_5d_pct, signals) или PriceError."""
    if len(rows) < MIN_ROWS:
        raise PriceError(SHORT_HISTORY, "%d дн. вместо %d" % (len(rows), MIN_ROWS))
    d, d1, d5 = rows[-1], rows[-2], rows[-1 - WEEK_DAYS]
    if d[1] is None or d1[1] is None or d5[1] is None:
        raise PriceError(NO_PRICE, "adjClose пуст на %s/%s/%s" % (d[0], d1[0], d5[0]))
    c1, c5 = _chg(d[1], d1[1]), _chg(d[1], d5[1])
    signals = []
    if abs(c1) >= DAY_THRESHOLD_PCT:
        signals.append("1d")
    if abs(c5) >= WEEK_THRESHOLD_PCT:
        signals.append("5d")
    return {"last_date": d[0], "date_d1": d1[0], "date_d5": d5[0],
            "price_d": d[1], "price_d1": d1[1], "price_d5": d5[1],
            "change_1d_pct": float(c1), "change_5d_pct": float(c5), "signals": signals}


def collect(tickers, token, today, fetch=fetch_tiingo, sleep=time.sleep):
    """-> (results{ticker: dict}, refusals{ticker: (code, detail)}). Каждый тикер ровно в одном из двух."""
    results, refusals = {}, {}
    quota_hit = False
    for i, t in enumerate(tickers):
        if not token:
            refusals[t] = (NO_TOKEN, "TIINGO_TOKEN не задан")
            continue
        if quota_hit:
            refusals[t] = (LIMIT, "не запрашивали: лимит уже сработал")
            continue
        if i:
            sleep(PAUSE_SECONDS)
        try:
            results[t] = analyze(fetch(t, token, today))
        except PriceError as e:
            refusals[t] = (e.code, e.detail)
            quota_hit = quota_hit or e.code == LIMIT
    if results:   # свежесть: у кого последняя дата старше максимальной среди проверенных — отказ
        newest = max(r["last_date"] for r in results.values())
        for t in [t for t, r in results.items() if r["last_date"] < newest]:
            refusals[t] = (STALE, "последняя цена %s, у остальных %s" % (results.pop(t)["last_date"], newest))
    return results, refusals


# ---------------------------------------------------------------- текст -----------------------
def _dmy(iso):
    y, m, d = iso.split("-")
    return "%s.%s.%s" % (d, m, y)


def _num(x, nd):
    return ("%.*f" % (nd, x)).replace(".", ",")


def _pct(x):
    s = _num(abs(x), 1) + " %"
    return ("+" if x > 0 else "−" if x < 0 else "") + s


def _plural(n, one, few, many):
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def signal_lines(t, r):
    out = []
    if "1d" in r["signals"]:
        out.append("• %s: %s за день (%s → %s $)" % (t, _pct(r["change_1d_pct"]), _num(r["price_d1"], 2), _num(r["price_d"], 2)))
    if "5d" in r["signals"]:
        out.append("• %s: %s за 5 торговых дней (%s → %s $)" % (t, _pct(r["change_5d_pct"]), _num(r["price_d5"], 2), _num(r["price_d"], 2)))
    return out


def build_message(results, refusals):
    """-> (text, silent, day_iso|None). Все тикеры из results+refusals учтены в тексте."""
    total = len(results) + len(refusals)
    day = max((r["last_date"] for r in results.values()), default=None)
    flagged = sorted(t for t, r in results.items() if r["signals"])
    if not refusals and not flagged:
        return ("Цены на %s: проверено %d из %d, резких движений нет." % (_dmy(day), total, total), True, day)
    head = "Цены на %s (закрытие торгов США)" % _dmy(day) if day else "Цены: проверить не удалось ни одну компанию"
    lines = [head, ""]
    if flagged:
        lines.append("Резкие движения:")
        for t in flagged:
            lines += signal_lines(t, results[t])
    else:
        lines.append("Резких движений среди проверенных нет.")
    if refusals:
        lines.append("")
        lines.append("Не удалось проверить: " + "; ".join(
            "%s — %s%s" % (t, REASON_RU[c], " (%s)" % d if c in (STALE, SHORT_HISTORY) else "")
            for t, (c, d) in sorted(refusals.items())) + ".")
    calm = len(results) - len(flagged)
    if calm:
        lines.append("Остальные %d %s: без резких движений." % (calm, _plural(calm, "компания", "компании", "компаний")))
    return "\n".join(lines), False, day


def alarm_text(results, refusals):
    return "проверка цен: проверено %d из %d, не проверено %d: %s" % (
        len(results), len(results) + len(refusals), len(refusals),
        "; ".join("%s %s (%s)" % (t, c, d) for t, (c, d) in sorted(refusals.items())))


# ---------------------------------------------------------------- идемпотентность -------------
def _gh_artifacts(name):
    repo = os.environ.get("GITHUB_REPOSITORY") or ""
    if not repo:
        raise RuntimeError("GITHUB_REPOSITORY не задан")
    p = subprocess.run(["gh", "api", "repos/%s/actions/artifacts?name=%s&per_page=5" % (repo, name)],
                       capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(p.stderr.strip()[:160])
    return json.loads(p.stdout).get("artifacts", [])


def already_sent(day_utc, lister=_gh_artifacts):
    """True, если артефакт-метка за этот день UTC уже есть. Не удалось проверить — False с WARN (слот работает)."""
    try:
        return any(not a.get("expired") for a in lister("price-watch-%s" % day_utc))
    except Exception as e:
        print("WARN price_watch: метку дня проверить не удалось, слот работает: %s" % e)
        return False


# ---------------------------------------------------------------- main ------------------------
def main(argv=None, now=None, fetch=fetch_tiingo, sleep=time.sleep, send=IC.send_investor,
         lister=_gh_artifacts, tickers=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    out = argv[argv.index("--out") + 1] if "--out" in argv else "price_watch_result.json"
    now = now or dt.datetime.now(dt.timezone.utc)
    day_utc = now.date().isoformat()
    if already_sent(day_utc, lister):
        print("price_watch: за %s сообщение уже отправлено — выход, второго не будет" % day_utc)
        return 0
    tickers = tickers if tickers is not None else load_tickers()
    results, refusals = collect(tickers, os.environ.get("TIINGO_TOKEN") or "", now.date(), fetch, sleep)
    text, silent, day = build_message(results, refusals)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"run_utc": now.isoformat(), "source": SOURCE, "day": day, "total": len(tickers),
                   "results": results, "refusals": {t: {"code": c, "detail": d} for t, (c, d) in refusals.items()}},
                  f, ensure_ascii=False, indent=1)
    if refusals:
        L.notify(alarm_text(results, refusals), L.ALARM)
    ok = send(text, silent=silent)
    print("price_watch: проверено %d из %d, отказов %d, сообщение %s" % (
        len(results), len(tickers), len(refusals), "отправлено" if ok else "НЕ отправлено"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
