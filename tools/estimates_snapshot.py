#!/usr/bin/env python3
"""Снимки ожиданий аналитиков (Alpha Vantage EARNINGS_ESTIMATES) + функции для потребителя.

    python3 tools/estimates_snapshot.py --as-of YYYY-MM-DD --out-dir <каталог> [--tickers A,B] [--plan] [--max-requests 24]

Инструмент только запрашивает Alpha Vantage и пишет файлы. Нигде не запускается сам, в движок не подключён.
Ключ -- ТОЛЬКО из env ALPHAVANTAGE_KEY; нет ключа -- отказ с причиной без сети. Ключ не пишется в файлы, логи
и тексты ошибок (в адресе -- apikey=REDACTED; если поставщик вернул ключ в тексте -- он затирается до записи).

ГЛАВНЫЙ ИНВАРИАНТ: Missing != zero != default. null остаётся null; ответ-лимит / неверный ключ / платная функция --
именованный отказ с текстом поставщика, прошлое значение не подставляется; функции потребителя возвращают
{"refusal": причина, "status": "не проверено"}, а не число.

Файлы (append-only, существующие не перезаписываются -- повтор в тот же день даёт <имя>__2.<расш>):
  <out-dir>/<as-of>/<TICKER>.json   снимок: raw (сырой текст ответа), fetched_at_utc, as_of, source_url, sha256, estimates
  <out-dir>/<as-of>/CALENDAR.json   календарь отчётов (сырой CSV-текст + разобранные строки)
  <out-dir>/<as-of>/MANIFEST.json   план, что снято, отказы, число запросов, «не снято сегодня: лимит»

План дня: 1 запрос календаря; затем компании с отчётом сегодня/завтра; затем ротация (список наблюдения делится на
3 группы по порядку, группа = номер дня года mod 3); всё <= --max-requests. Отчёт важнее ротации.
Список наблюдения -- config/watchlist.csv (читается, не меняется); берутся строки role == watch (VOO -- бенчмарк-ETF,
оценок аналитиков по EPS у него нет). Пауза между запросами >= 15 с (лимит поставщика).
Код возврата: 0 -- снят хотя бы один тикер (или --plan); 2 -- неверные аргументы / нет ключа; 4 -- ни одного.
"""
import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import os
import sys
import time
import urllib.request

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
WATCHLIST = os.path.join(os.path.dirname(HERE), "config", "watchlist.csv")
BASE = "https://www.alphavantage.co/query"
KEY_ENV = "ALPHAVANTAGE_KEY"
MIN_PAUSE_S = 15           # пауза между запросами
MIN_ANALYSTS = 3           # меньше аналитиков -- ревизия не проверена
GROUPS = 3
DEFAULT_MAX_REQUESTS = 24
PROVIDER_ERR_FIELDS = ("Information", "Note", "Error Message")
HORIZON = {"year": "fiscal year", "quarter": "fiscal quarter"}
NUM_FIELDS = [
    "eps_estimate_average", "eps_estimate_high", "eps_estimate_low", "eps_estimate_analyst_count",
    "eps_estimate_average_7_days_ago", "eps_estimate_average_30_days_ago",
    "eps_estimate_average_60_days_ago", "eps_estimate_average_90_days_ago",
    "eps_estimate_revision_up_trailing_7_days", "eps_estimate_revision_up_trailing_30_days",
    "eps_estimate_revision_down_trailing_7_days", "eps_estimate_revision_down_trailing_30_days",
    "revenue_estimate_average", "revenue_estimate_high", "revenue_estimate_low",
    "revenue_estimate_analyst_count",
]
NULLS = {"", "null", "none", "n/a", "-"}


def refusal(why, **extra):
    d = {"refusal": why, "status": "не проверено"}
    d.update(extra)
    return d


def redact(text, key):
    """Ключ не должен попасть никуда: ни в адрес, ни в текст поставщика, ни в текст ошибки."""
    if text is None:
        return text
    text = str(text)
    if key:
        text = text.replace(key, "REDACTED")
    return text


def url_for(function, key, **params):
    q = "function=%s" % function
    for k, v in params.items():
        q += "&%s=%s" % (k, v)
    return "%s?%s&apikey=%s" % (BASE, q, key)


def public_url(url, key):
    """Адрес для файлов и логов: всё после apikey= заменяется на REDACTED (адрес строим мы, ключ -- последний параметр)."""
    return redact(url, key).split("apikey=")[0] + "apikey=REDACTED"


def _num(v):
    """str -> число; null/пусто -> None (не 0). Нераспознанное -> (None, True)."""
    if v is None:
        return None, False
    if isinstance(v, bool):
        return None, True
    if isinstance(v, (int, float)):
        return v, False
    s = str(v).strip()
    if s.lower() in NULLS:
        return None, False
    try:
        f = float(s)
    except ValueError:
        return None, True
    if f != f or f in (float("inf"), float("-inf")):
        return None, True
    return (int(f) if f == int(f) and "." not in s and "e" not in s.lower() else f), False


def normalize(estimates):
    out = []
    for rec in estimates:
        if not isinstance(rec, dict):
            out.append({"unparsed_record": rec})
            continue
        n = {"date": rec.get("date"), "horizon": rec.get("horizon")}
        bad = {}
        for f in NUM_FIELDS:
            v, unparsed = _num(rec.get(f))
            n[f] = v
            if unparsed:
                bad[f] = rec.get(f)
        if bad:
            n["unparsed"] = bad
        out.append(n)
    return out


def parse_estimates(raw, key):
    """raw-текст ответа -> (records, None) или (None, отказ-словарь). Ничего не подставляется."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None, {"refusal": "ответ не JSON", "provider_text": redact(str(raw)[:300], key)}
    if not isinstance(data, dict):
        return None, {"refusal": "ответ не объект JSON", "provider_text": redact(str(raw)[:300], key)}
    for f in PROVIDER_ERR_FIELDS:
        if f in data:
            return None, {"refusal": "поставщик вернул %s (лимит, неверный ключ или платная функция)" % f,
                          "provider_text": redact(data[f], key)}
    ests = data.get("estimates")
    if not isinstance(ests, list):
        return None, {"refusal": "в ответе нет списка estimates", "provider_text": redact(str(raw)[:300], key)}
    return normalize(ests), None


def parse_calendar(text, key):
    """CSV календаря -> (rows, None) или (None, отказ). Формат -- CSV с заголовком; JSON-ответ = ошибка поставщика."""
    t = (text or "").lstrip()
    if t.startswith("{"):
        try:
            data = json.loads(t)
            for f in PROVIDER_ERR_FIELDS:
                if f in data:
                    return None, {"refusal": "поставщик вернул %s при запросе календаря" % f,
                                  "provider_text": redact(data[f], key)}
        except ValueError:
            pass
        return None, {"refusal": "календарь: ответ не CSV", "provider_text": redact(t[:300], key)}
    rows = list(csv.DictReader(io.StringIO(t)))
    if not rows or "symbol" not in (rows[0] or {}) or "reportDate" not in rows[0]:
        return None, {"refusal": "календарь: нет колонок symbol/reportDate", "provider_text": redact(t[:300], key)}
    return rows, None


# ---------------------------------------------------------------- план
def load_watchlist(path=None):
    with open(path or WATCHLIST, encoding="utf-8") as f:
        return [r["ticker"].strip() for r in csv.DictReader(f) if r.get("role", "").strip() == "watch"]


def rotation_group(tickers, day_of_year):
    """3 группы по порядку (соседние куски, размер ceil(n/3)); группа = день года mod 3."""
    n = len(tickers)
    size = -(-n // GROUPS)
    g = day_of_year % GROUPS
    return tickers[g * size:(g + 1) * size], g


def make_plan(as_of, universe, calendar_rows, max_requests, explicit=False):
    """calendar_rows=None -- календарь ещё неизвестен (--plan): компании с отчётом определятся после запроса."""
    d = dt.date.fromisoformat(as_of)
    window = {as_of, (d + dt.timedelta(days=1)).isoformat()}
    if calendar_rows is None:
        reporters = []
    else:
        uset = set(universe)
        reporters = []
        for r in calendar_rows:
            s = (r.get("symbol") or "").strip()
            if s in uset and r.get("reportDate") in window and s not in reporters:
                reporters.append(s)
    if explicit:
        rot, g = list(universe), None
    else:
        rot, g = rotation_group(universe, d.timetuple().tm_yday)
    budget = max(max_requests - 1, 0)       # 1 запрос -- календарь
    wanted = reporters + [t for t in rot if t not in reporters]     # отчёт важнее ротации
    chosen = wanted[:budget]
    return {"as_of": as_of, "max_requests": max_requests, "calendar_known": calendar_rows is not None,
            "reporters": reporters, "rotation_group": g, "rotation": rot,
            "tickers": chosen, "not_taken_limit": [t for t in wanted if t not in chosen],
            "requests_planned": 1 + len(chosen)}


# ---------------------------------------------------------------- сеть и файлы
def _http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "consilium-estimates-snapshot"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def write_new(directory, stem, ext, text):
    """Append-only: существующий файл не трогаем, пишем <stem>__2.<ext>, __3 ... Режим 'x' -- гонки не перезапишут."""
    os.makedirs(directory, exist_ok=True)
    n = 1
    while True:
        name = "%s.%s" % (stem, ext) if n == 1 else "%s__%d.%s" % (stem, n, ext)
        try:
            with open(os.path.join(directory, name), "x", encoding="utf-8") as f:
                f.write(text)
            return name
        except FileExistsError:
            n += 1


def _dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def run(as_of, out_dir, tickers, max_requests, key, deps, log):
    """Один прогон дня. Возвращает (манифест, код)."""
    get, sleep, now = deps["get"], deps["sleep"], deps["now"]
    explicit = bool(tickers)
    universe = tickers if explicit else load_watchlist()
    day_dir = os.path.join(out_dir, as_of)
    state = {"n": 0}

    def request(url):
        if state["n"]:
            sleep(MIN_PAUSE_S)
        state["n"] += 1
        fetched = now().strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            return get(url), fetched, None
        except Exception as e:      # сеть: отказ по одному запросу не останавливает остальные
            return None, fetched, redact("%s: %s" % (type(e).__name__, e), key)

    manifest = {"as_of": as_of, "generated_at_utc": now().strftime("%Y-%m-%dT%H:%M:%SZ"),
                "max_requests": max_requests, "universe": universe, "snapshots": [], "refusals": []}
    # 1. календарь
    curl = url_for("EARNINGS_CALENDAR", key, horizon="3month")
    log("запрос календаря %s" % public_url(curl, key))
    raw, fetched, err = request(curl)
    cal_rows = None
    cal = {"as_of": as_of, "fetched_at_utc": fetched, "source_url": public_url(curl, key)}
    if err is not None:
        cal["refusal"] = {"refusal": "ошибка сети при запросе календаря", "provider_text": err}
    else:
        raw = redact(raw, key)
        cal["raw"], cal["sha256"] = raw, hashlib.sha256(raw.encode("utf-8")).hexdigest()
        cal_rows, ref = parse_calendar(raw, key)
        if ref:
            cal["refusal"] = ref
        else:
            cal["rows"] = cal_rows
    cal_file = write_new(day_dir, "CALENDAR", "json", _dump(cal))
    manifest["calendar"] = {"file": cal_file, "sha256": cal.get("sha256"), "refusal": cal.get("refusal"),
                            "rows": None if cal_rows is None else len(cal_rows)}
    if cal_rows is None:
        log("календарь недоступен: %s -- отчёты сегодня/завтра неизвестны, идёт только ротация"
            % cal["refusal"]["refusal"])
    plan = make_plan(as_of, universe, cal_rows, max_requests, explicit)
    manifest["plan"] = plan
    manifest["not_taken_limit"] = ["не снято сегодня: лимит -- %s" % t for t in plan["not_taken_limit"]]
    # 2. тикеры
    for t in plan["tickers"]:
        url = url_for("EARNINGS_ESTIMATES", key, symbol=t)
        log("запрос %s %s" % (t, public_url(url, key)))
        raw, fetched, err = request(url)
        if err is not None:
            manifest["refusals"].append({"ticker": t, "refusal": "ошибка сети", "provider_text": err})
            continue
        raw_s = redact(raw, key)
        sha = hashlib.sha256(raw_s.encode("utf-8")).hexdigest()
        recs, ref = parse_estimates(raw_s, key)
        if ref:
            ref.update({"ticker": t, "sha256": sha, "fetched_at_utc": fetched})
            manifest["refusals"].append(ref)
            continue
        snap = {"ticker": t, "as_of": as_of, "fetched_at_utc": fetched, "source_url": public_url(url, key),
                "sha256": sha, "raw": raw_s, "raw_redacted": raw_s != raw, "estimates": recs,
                "status": "ok" if recs else "empty"}
        if not recs:
            snap["refusal"] = "поставщик вернул пустой estimates"
        name = write_new(day_dir, t, "json", _dump(snap))
        manifest["snapshots"].append({"ticker": t, "file": name, "sha256": sha, "status": snap["status"],
                                      "records": len(recs)})
    # 3. расшифровки звонков -- ПОСЛЕ снимков и только на остаток бюджета; сбой шага не должен стоить ни одного снимка
    if not explicit and max_requests - state["n"] <= 0:
        manifest["transcripts"] = {"refusal": "нет остатка запросов после снимков"}
    elif not explicit:
        try:
            import transcripts_fetch
            manifest["transcripts"] = transcripts_fetch.fetch_transcripts(
                as_of, out_dir, key, request, max_requests - state["n"], log)
        except Exception as e:
            manifest["transcripts"] = {"refusal": "сбой шага расшифровок", "provider_text": redact(type(e).__name__, key)}
            log("расшифровки: сбой шага (%s), снимки не затронуты" % type(e).__name__)
    manifest["requests_made"] = state["n"]
    mname = write_new(day_dir, "MANIFEST", "json", _dump(manifest))
    log("манифест %s, запросов %d, снято %d, отказов %d" % (mname, state["n"], len(manifest["snapshots"]),
                                                          len(manifest["refusals"])))
    return manifest, (0 if manifest["snapshots"] else 4)


# ---------------------------------------------------------------- функции потребителя
def _records(snapshot):
    if not isinstance(snapshot, dict):
        return None, refusal("снимок не словарь")
    if snapshot.get("status") not in ("ok",):
        return None, refusal("снимок без данных (status=%r): %s" % (snapshot.get("status"), snapshot.get("refusal")))
    ests = snapshot.get("estimates")
    if not isinstance(ests, list) or not ests:
        return None, refusal("в снимке нет записей estimates")
    return ests, None


def _valid_date(s):
    try:
        return dt.date.fromisoformat(s).isoformat() == s
    except (TypeError, ValueError):
        return False


def _one(ests, horizon, date):
    m = [r for r in ests if r.get("horizon") == horizon and r.get("date") == date]
    if not m:
        return None, refusal("нет записи horizon=%r date=%s" % (horizon, date))
    if len(m) > 1:
        return None, refusal("несколько записей horizon=%r date=%s -- неоднозначно" % (horizon, date))
    return m[0], None


def analyst_revision(snapshot, fiscal_year_end):
    """Среднее ожидание EPS сейчас и 90 дней назад, разница в %. Нет записи / null / аналитиков < 3 -- отказ."""
    ests, ref = _records(snapshot)
    if ref:
        return ref
    rec, ref = _one(ests, HORIZON["year"], fiscal_year_end)
    if ref:
        return ref
    now_v, ago = rec.get("eps_estimate_average"), rec.get("eps_estimate_average_90_days_ago")
    cnt = rec.get("eps_estimate_analyst_count")
    if now_v is None:
        return refusal("eps_estimate_average = null")
    if ago is None:
        return refusal("eps_estimate_average_90_days_ago = null")
    if cnt is None:
        return refusal("eps_estimate_analyst_count = null")
    if cnt < MIN_ANALYSTS:
        return refusal("аналитиков %s < %d" % (cnt, MIN_ANALYSTS))
    if ago == 0:
        return refusal("ожидание 90 дней назад = 0, процент не определён")
    return {"fiscal_year_end": fiscal_year_end, "eps_now": now_v, "eps_90d_ago": ago,
            "change_pct": (now_v - ago) / abs(ago) * 100.0, "pct_basis": "(now - ago) / abs(ago)",
            "analyst_count": cnt, "as_of": snapshot.get("as_of"), "sha256": snapshot.get("sha256")}


def nearest_unreported_fiscal_year(snapshot, as_of):
    """Ближайший финансовый год с date > as_of. Таких нет -- отказ."""
    ests, ref = _records(snapshot)
    if ref:
        return ref
    if not _valid_date(as_of):
        return refusal("as_of не YYYY-MM-DD: %r" % (as_of,))
    cand = [r for r in ests if r.get("horizon") == HORIZON["year"] and _valid_date(r.get("date")) and r["date"] > as_of]
    if not cand:
        return refusal("нет записи fiscal year с date > %s" % as_of)
    best = min(cand, key=lambda r: r["date"])
    return {"fiscal_year_end": best["date"], "as_of": as_of, "record": best}


def consensus_for_period(snapshot, period_end, metric, horizon="year"):
    """metric: eps|revenue; horizon: quarter|year. Среднее обязательно; min/max/число -- None с именем, если null."""
    if metric not in ("eps", "revenue"):
        return refusal("metric должен быть eps или revenue: %r" % (metric,))
    if horizon not in HORIZON:
        return refusal("horizon должен быть quarter или year: %r" % (horizon,))
    ests, ref = _records(snapshot)
    if ref:
        return ref
    rec, ref = _one(ests, HORIZON[horizon], period_end)
    if ref:
        return ref
    p = "%s_estimate_" % metric
    out = {"average": rec.get(p + "average"), "low": rec.get(p + "low"), "high": rec.get(p + "high"),
           "analyst_count": rec.get(p + "analyst_count")}
    if out["average"] is None:
        return refusal("%saverage = null" % p)
    out["missing"] = sorted(k for k, v in out.items() if v is None)
    out.update({"metric": metric, "horizon": horizon, "period_end": period_end,
                "as_of": snapshot.get("as_of"), "sha256": snapshot.get("sha256")})
    return out


# ---------------------------------------------------------------- CLI
def main(argv=None, deps=None, out=print):
    ap = argparse.ArgumentParser(description="Снимки ожиданий аналитиков (Alpha Vantage)")
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--tickers", default=None, help="через запятую; без параметра -- список наблюдения + ротация")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--max-requests", type=int, default=DEFAULT_MAX_REQUESTS)
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if not _valid_date(a.as_of):
        out("--as-of должен быть YYYY-MM-DD")
        return 2
    if a.max_requests < 1:
        out("--max-requests должен быть >= 1")
        return 2
    tickers = [t.strip().upper() for t in a.tickers.split(",") if t.strip()] if a.tickers else None
    if a.tickers is not None and not tickers:
        out("--tickers пуст")
        return 2
    universe = tickers or load_watchlist()
    if a.plan:
        p = make_plan(a.as_of, universe, None, a.max_requests, bool(tickers))
        out(json.dumps(p, ensure_ascii=False, indent=2))
        out("план без запросов: компании с отчётом сегодня/завтра станут известны после запроса календаря")
        return 0
    key = os.environ.get(KEY_ENV)
    if not key:
        out("%s не задан: запросы без ключа не отправляем" % KEY_ENV)
        return 2
    deps = deps or {"get": _http_get, "sleep": time.sleep, "now": lambda: dt.datetime.now(dt.timezone.utc)}
    _, code = run(a.as_of, a.out_dir, tickers, a.max_requests, key, deps, out)
    return code


if __name__ == "__main__":
    sys.exit(main())
