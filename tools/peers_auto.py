#!/usr/bin/env python3
"""Автоматический подбор конкурентов по открытым данным SEC: та же отрасль (код SIC), ближайшие по выручке.

    python3 tools/peers_auto.py --as-of YYYY-MM-DD --watchlist config/watchlist.csv [--tickers A,B]
                                [--n 5] [--min-revenue 300000000] [--sic-map <файл>] --out-dir Reports/peers

Инструмент только читает SEC и пишет файлы со списками. В оценки, вердикты, цены и сообщения
оператору не подключён. Сеть -- ТОЛЬКО через ef._get (пауза и User-Agent из SEC_USER_AGENT) из
CONSILIUM_REPO_v4_2_<новейший>/microservice/edgar_facts.py; теги выручки берутся оттуда же
(ef.DURATION_TAGS["revenue"], тот же порядок).

ГЛАВНЫЙ ИНВАРИАНТ: Missing != zero != default. Нет кода SIC, нет выручки компании в срезе, не набралось
ни одного кандидата даже на двух цифрах -- именованный отказ с причиной, а не пустой и не «похожий» список.
Отказ по одной компании не останавливает остальные.

Решения, принятые здесь (подробности -- в описании PR):
  * Выручка кандидата при нескольких тегах: первый по приоритету тег таблицы, у которого в срезе есть
    значение (в годовом коде при отсутствии одного тега на всё окно -- тоже приоритет). Тег пишется в файл.
    Нулевая и отрицательная выручка -- отсутствие (как DROP_ZERO_FIELDS в годовом коде).
  * Выручка -- из двух срезов: календарный год as-of (Y) и предыдущий (Y-1). Есть оба -- берётся Y, один -- он;
    год пишется у каждой компании (revenue_year), а не один на файл. Круг кандидатов -- объединение обоих срезов.
  * Срез frames SEC не фильтруется по дате подачи (в нём нет поля filed): as-of выбирает только год среза
    и отсечку формы 10-Q по дате подачи (filingDate <= as-of).
  * Две строки одного CIK (классы акций) -- одна компания: в списке остаётся тикер, первый в порядке
    company_tickers.json (поле order у кандидата), без суффикса привилегированных бумаг/варрантов/units/прав; «не больше четырёх букв»
    при наличии order не применяется (CMCSA, GOOGL). В старом SIC_MAP без order -- прежняя эвристика (по алфавиту, не больше четырёх
    букв), и в выходной файл пишется предупреждение «пересоберите SIC_MAP».
  * Проверка выручки отобранных кандидатов (и самой компании) по её собственным данным companyfacts (годовой код ef):
    расхождение больше чем в 2 раза -- не берём, причина в файле. Нет данных для сверки -- кандидат остаётся
    с пометкой «не сверена», а не с молчаливым «проверено».
  * Компания с выручкой ниже --min-revenue: отказ слоя 1 с причиной (не подбор «по размеру»).
  * --named <NAMED_*.json>: слой 2 (tools/peers_named.py) идёт первым; меньше трёх -- добор из слоя 1 до трёх.
    Нет названных совсем -- итог целиком из слоя 1 (до --n) с пометкой. Пишет PEERS_<as-of>_v2.json/.md.
"""
import argparse
import csv
import datetime as dt
import glob
import json
import math
import os
import re
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def _latest_repo_dir():
    keyed = []
    for d in glob.glob(os.path.join(ROOT, "CONSILIUM_REPO_v4_2_*")):
        m = re.search(r"v4_2_(\d+)$", d)
        if m:
            keyed.append((int(m.group(1)), d))
    return max(keyed)[1] if keyed else None


_REPO = _latest_repo_dir()
if _REPO is None:
    raise SystemExit("нет каталога CONSILIUM_REPO_v4_2_*")
sys.path.insert(0, os.path.join(_REPO, "microservice"))
import edgar_facts as ef   # noqa: E402

REVENUE_TAGS = list(ef.DURATION_TAGS["revenue"])
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FRAMES_URL = "https://data.sec.gov/api/xbrl/frames/us-gaap/%s/USD/CY%d.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK%s.json"
MIN_POOL = 3
MIN_NAMED = 3
REVENUE_MISMATCH = 2.0
COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK%s.json"
SRC_SIC = "та же отрасль SEC, близкая выручка"
SRC_NAMED = "назван в годовом отчёте"
SRC_NAMED_BY_SELF = "назван в годовом отчёте компании"
SRC_MUTUAL = "называют друг друга конкурентами"
SRC_CALLS_US = "сам называет компанию конкурентом"
RANGE = 10.0
LEVELS = (4, 3, 2)
NOT_OPERATING = "не операционная компания (у эмитента нет кода SIC)"


class MapError(Exception):
    """Круг кандидатов построить нельзя (сетевой сбой): молча неполный круг хуже остановки."""


def _d(s):
    return dt.date.fromisoformat(s)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


# ---------------------------------------------------------------- круг кандидатов (сеть)

def _frame(get, tag, year):
    """Срез одного тега за календарный год. 404 -- среза нет (пусто); любой другой сбой -- MapError."""
    try:
        data = get(FRAMES_URL % (tag, year))
    except Exception as e:
        if getattr(e, "code", None) == 404:
            return []
        raise MapError("срез %s CY%d не получен: %s" % (tag, year, str(e)[:100]))
    rows = (data or {}).get("data")
    return rows if isinstance(rows, list) else []


def revenue_for_year(get, year):
    """{cik: {revenue, tag, accession, year}} за один календарный год; приоритет тегов -- по таблице."""
    out = {}
    for tag in REVENUE_TAGS:
        for r in _frame(get, tag, year):
            cik = r.get("cik")
            if cik is None or not _num(r.get("val")) or r["val"] <= 0:
                continue
            out.setdefault(int(cik), {"revenue": r["val"], "tag": tag, "accession": r.get("accn"), "year": year})
    return out


def revenue_by_cik(get, as_of):
    """((Y-1, Y), {cik: запись}): у компании есть Y -- берём Y, иначе Y-1; год пишется в запись. Оба среза пусты -- MapError."""
    y = _d(as_of).year
    cur, prev = revenue_for_year(get, y), revenue_for_year(get, y - 1)
    if not cur and not prev:
        raise MapError("срезы выручки SEC за CY%d и CY%d пусты" % (y - 1, y))
    merged = dict(prev)
    merged.update(cur)          # Y перекрывает Y-1
    return (y - 1, y), merged


def _has_10q(sub, as_of):
    rec = ((sub.get("filings") or {}).get("recent")) or {}
    forms, dates = rec.get("form") or [], rec.get("filingDate") or []
    return any(f == "10-Q" and i < len(dates) and dates[i] <= as_of for i, f in enumerate(forms))


def build_sic_map(get, as_of, min_revenue, targets, progress=None):
    years, rev = revenue_by_cik(get, as_of)
    try:
        trows = list(get(TICKERS_URL).values())
    except Exception as e:
        raise MapError("company_tickers.json не получен: %s" % str(e)[:100])
    by_ticker, order = {}, {}
    for i, r in enumerate(trows):                  # порядок company_tickers.json: у одной CIK главный класс идёт первым
        t = str(r["ticker"]).upper()
        by_ticker[t] = (str(r["cik_str"]).zfill(10), r.get("title"))
        order[t] = i
    not_found = sorted(t for t in targets if t not in by_ticker)
    target_ciks = {by_ticker[t][0] for t in targets if t in by_ticker}
    need = sorted({c for c, _ in by_ticker.values()
                   if c in target_ciks or (int(c) in rev and rev[int(c)]["revenue"] >= min_revenue)})
    subs, failures = {}, []
    for i, cik in enumerate(need):
        if progress and i % 100 == 0:
            progress("карточки эмитентов: %d из %d" % (i, len(need)))
        try:
            subs[cik] = get(SUBMISSIONS_URL % cik)
        except Exception as e:
            failures.append({"cik": cik, "reason": "карточка эмитента не получена: %s" % str(e)[:100]})
    cands = []
    for tkr in sorted(by_ticker):
        cik, title = by_ticker[tkr]
        if cik not in subs:
            continue
        s, r = subs[cik], rev.get(int(cik)) or {}
        cands.append({"ticker": tkr, "order": order[tkr], "cik": cik, "name": s.get("name") or title, "sic": (s.get("sic") or "").strip() or None,
                      "sic_description": s.get("sicDescription") or None, "has_10q": _has_10q(s, as_of),
                      "revenue": r.get("revenue"), "revenue_year": r.get("year"),
                      "revenue_tag": r.get("tag"), "revenue_accession": r.get("accession")})
    return {"as_of": as_of, "min_revenue": min_revenue, "revenue_years": list(years), "revenue_tags": REVENUE_TAGS,
            "tickers_not_found": not_found, "fetch_failures": failures, "candidates": cands}


# ---------------------------------------------------------------- выбор (чистые функции, без сети)

def _sic4(c):
    s = c.get("sic")
    return s.zfill(4) if isinstance(s, str) and s.isdigit() else None


def _valid_revenue(c):
    return _num(c.get("revenue")) and c["revenue"] > 0


def _share_class_key(c):
    return (c["order"] if _num(c.get("order")) else math.inf, c["ticker"])


# Суффикс привилегированных бумаг, варрантов, units, прав: «BAC-PL», «XYZ.PRA», «ABC-WT», «ABC-U». Класс «BRK-B» -- обыкновенная акция.
_NON_COMMON_SUFFIX = re.compile(r"[-.](P[A-Z]?|P-[A-Z]|PR[A-Z]?|W|WS|WT|WI|U|UN|R|RT)$")


def is_plain_ticker(t):
    """Похож на тикер обыкновенной акции: в основе не больше четырёх букв (пятая -- признак ADR/прав/прочих бумаг, как BSQKZ,
    TYGO) и нет суффикса привилегированных бумаг/варрантов/units/прав."""
    t = str(t or "").upper()
    base = re.split(r"[-.]", t, 1)[0]
    return 1 <= len(base) <= 4 and base.isalpha() and not _NON_COMMON_SUFFIX.search(t)


NO_ORDER_WARNING = "SIC_MAP без поля order: основной тикер выбран эвристикой, пересоберите SIC_MAP"


def has_order(cands):
    return any(_num(c.get("order")) for c in cands)


def representatives(cands):
    """{cik: основной тикер-строка}. Есть order у тикеров CIK (порядок company_tickers.json): берётся первый по order среди тикеров
    без суффикса привилегированных бумаг/варрантов/units/прав; «не больше четырёх букв» НЕ применяется (CMCSA, GOOGL -- обыкновенные
    акции); все с суффиксом -- остаётся первый (ничего не придумываем). Order нет ни у кого -- прежняя эвристика: первый по алфавиту
    «простой» тикер (is_plain_ticker, в основе не больше четырёх букв); простого нет -- первый. Об эвристике предупреждает main."""
    by_cik = {}
    for c in sorted(cands, key=_share_class_key):
        by_cik.setdefault(c["cik"], []).append(c)
    out = {}
    for cik, rows in by_cik.items():
        if has_order(rows):
            out[cik] = next((c for c in rows if not _NON_COMMON_SUFFIX.search(str(c["ticker"]).upper())), rows[0])
        else:
            out[cik] = next((c for c in rows if is_plain_ticker(c["ticker"])), rows[0])
    return out


def pick_peers_ex(company, cands, n, min_revenue, verify=None):
    """(уровень, [выбранные], [отклонённые проверкой выручки]). Пул пуст на двух цифрах -- (None, [], []).
    verify(c) -> {"status": "ok"|"mismatch"|"unverified", ...} вызывается только для отбираемых, по порядку близости."""
    sic, rev = _sic4(company), company["revenue"]
    eligible = []
    for c in sorted(representatives(cands).values(), key=_share_class_key):   # один CIK -- одна компания, основной тикер по правилу representatives
        if c["cik"] == company["cik"] or c["ticker"] == company["ticker"]:
            continue
        if not (c.get("has_10q") is True and _valid_revenue(c) and c["revenue"] >= min_revenue and _sic4(c)):
            continue
        eligible.append(c)
    for level in LEVELS:
        pool = [c for c in eligible if _sic4(c)[:level] == sic[:level]]
        if len(pool) >= MIN_POOL or level == LEVELS[-1]:
            pool.sort(key=lambda c: (abs(math.log(c["revenue"] / rev)), c["ticker"]))
            picked, rejected = [], []
            for c in pool:
                if len(picked) >= n:
                    break
                chk = verify(c) if verify else None
                if chk and chk.get("status") == "mismatch":
                    rejected.append({"ticker": c["ticker"], "reason": chk["reason"]})
                    continue
                picked.append(dict(c, revenue_check=chk))
            return (level, picked, rejected) if pool else (None, [], [])
    return None, [], []


def pick_peers(company, cands, n, min_revenue):
    """Возвращает (уровень, [кандидаты по близости выручки]); пул пуст на двух цифрах -- (None, [])."""
    level, picked, _ = pick_peers_ex(company, cands, n, min_revenue)
    return level, picked


# ---------------------------------------------------------------- сверка выручки с собственными данными компании

def compare_revenue(c, facts):
    """Сводная выручка кандидата против годового ряда той же компании (companyfacts, правила годового кода ef)."""
    own, year = c.get("revenue"), c.get("revenue_year")
    if not (_num(own) and own > 0 and isinstance(year, int)):
        return {"status": "unverified", "reason": "нет выручки или года среза для сверки"}
    try:
        series = ef._annual_merged(facts, REVENUE_TAGS, drop_zero=True)[0]
    except Exception as e:
        return {"status": "unverified", "reason": "собственные данные не разобраны: %s" % str(e)[:80]}
    target = dt.date(year, 12, 31)
    best = None
    for r in series:
        if not (_num(r.get("val")) and r["val"] > 0 and r.get("end")):
            continue
        gap = abs((_d(r["end"]) - target).days)
        if gap <= 200 and (best is None or gap < best[0]):
            best = (gap, r)
    if best is None:
        return {"status": "unverified", "reason": "в собственных данных компании нет годовой выручки за CY%d" % year}
    r = best[1]
    ratio = max(own, r["val"]) / min(own, r["val"])
    base = {"slice_revenue": own, "own_revenue": r["val"], "own_period_end": r["end"], "own_accession": r.get("accn"),
            "ratio": ratio}
    if ratio > REVENUE_MISMATCH:
        return dict(base, status="mismatch",
                    reason="выручка из сводного среза (%.4g) отличается от выручки в собственных данных компании "
                           "(%.4g, период до %s) в %.1f раза (порог %g)" % (own, r["val"], r["end"], ratio, REVENUE_MISMATCH))
    return dict(base, status="ok")


PLAUSIBILITY_REVENUE = 50e9        # выше этой выручки из сводного среза проверяем по четырём последним кварталам
PLAUSIBILITY_RATIO = 3.0
NOT_RECONCILED = "выручка не сверена"
NO_AS_OF = "дата as-of не передана: правдоподобие выручки не проверено"
QUARTERS_SPAN_DAYS = 300          # от period_end первого до последнего из четырёх кварталов
QUARTERS_GAP_DAYS = 125           # между соседними period_end


def quarterly_ttm(path, as_of):
    """(сумма выручки четырёх последних кварталов, период, None) либо (None, None, причина). Файл -- вывод tools/quarterly_facts.py
    (Reports/quarterly/<ТИКЕР>_<дата>.json). Берутся четыре последних квартала с period_end <= as-of; у любого из них нет
    выручки (отказ в ячейке) -- именованная причина, а не сумма трёх."""
    if not path or not os.path.exists(path):
        return None, None, "нет файла квартальных данных %s" % (os.path.basename(path) if path else "(каталог не задан)")
    try:
        with open(path, encoding="utf-8") as f:
            qs = json.load(f).get("quarters") or []
    except Exception as e:
        return None, None, "файл квартальных данных не разобран: %s" % str(e)[:80]
    qs = sorted((q for q in qs if isinstance(q.get("period_end"), str) and q["period_end"] <= as_of), key=lambda q: q["period_end"])[-4:]
    if len(qs) < 4:
        return None, None, "в квартальных данных меньше четырёх кварталов до %s" % as_of
    ends = [_d(q["period_end"]) for q in qs]
    if (ends[-1] - ends[0]).days > QUARTERS_SPAN_DAYS or any((b - a).days > QUARTERS_GAP_DAYS for a, b in zip(ends, ends[1:])):
        return None, None, "кварталы не подряд: %s (между первым и последним %d дн., порог %d; между соседними не больше %d дн.)" % (
            ", ".join(q["period_end"] for q in qs), (ends[-1] - ends[0]).days, QUARTERS_SPAN_DAYS, QUARTERS_GAP_DAYS)
    vals = []
    for q in qs:
        cell = ((q.get("fields") or {}).get("revenue")) or {}
        if not (_num(cell.get("value")) and cell["value"] > 0 and cell.get("unit") == "USD"):
            return None, None, "у квартала %s нет выручки в квартальных данных" % q["period_end"]
        vals.append(cell["value"])
    return sum(vals), (qs[0]["period_end"], qs[-1]["period_end"]), None


def plausibility(c, as_of, qdir):
    """Проверка правдоподобия выручки сводного среза против суммы четырёх последних кварталов (без сети).
    Нужна только при выручке выше PLAUSIBILITY_REVENUE: {"status": "ok"|"mismatch"|"unverified"|"not_needed", ...}.
    Число сотрудников в данных проекта не читается нигде -- «недоступно» всегда, поэтому для крупной выручки этот путь обязателен."""
    own = c.get("revenue")
    if not (_num(own) and own > PLAUSIBILITY_REVENUE):
        return {"status": "not_needed"}
    path = os.path.join(qdir, "%s_%s.json" % (c["ticker"], as_of)) if qdir else None
    ttm, span, why = quarterly_ttm(path, as_of)
    if ttm is None:
        return {"status": "unverified", "reason": "%s: %s" % (NOT_RECONCILED, why)}
    ratio = max(own, ttm) / min(own, ttm)
    base = {"slice_revenue": own, "ttm_revenue": ttm, "ttm_period": list(span), "ratio": ratio}
    if ratio > PLAUSIBILITY_RATIO:
        return dict(base, status="mismatch",
                    reason="выручка из сводного среза (%.4g) отличается от суммы четырёх последних кварталов (%.4g, периоды "
                           "%s..%s) в %.1f раза (порог %g)" % (own, ttm, span[0], span[1], ratio, PLAUSIBILITY_RATIO))
    return dict(base, status="ok")


def make_revenue_check(get, as_of=None, qdir=None):
    cache = {}

    def check(c):
        cik = c["cik"]
        if cik not in cache:
            try:
                cache[cik] = (get(COMPANYFACTS_URL % cik), None)
            except Exception as e:
                cache[cik] = (None, "companyfacts не получены: %s" % str(e)[:80])
        facts, err = cache[cik]
        if facts is None:
            res = {"status": "unverified", "reason": err or "companyfacts пусты"}
        else:
            res = compare_revenue(c, facts)
        if res["status"] == "mismatch":
            return res
        if as_of is None:                              # проверку правдоподобия не пропускаем молча
            return dict(res, status="unverified", reason=NO_AS_OF)
        pl = plausibility(c, as_of, qdir)
        if pl["status"] == "not_needed":
            return res
        if pl["status"] == "mismatch":
            return pl
        if pl["status"] == "unverified":              # «ok» годовой сверки не снимает вопроса: слой 1 ловил TYGO только так
            return dict(res, status="unverified", reason=pl["reason"], plausibility=pl)
        return dict(res, plausibility=pl)
    return check


def _peer_row(c, company):
    return {"ticker": c["ticker"], "name": c.get("name"), "revenue": c["revenue"],
            "revenue_ratio": c["revenue"] / company["revenue"], "sic": _sic4(c), "revenue_check": c.get("revenue_check"),
            "revenue_year": c.get("revenue_year"), "revenue_accession": c.get("revenue_accession")}


class OverrideError(Exception):
    """Файл поправок есть, но пуст или испорчен: это отказ, а не «поправок нет»."""


OVERRIDE_FILE = "config/peers_override.csv"
MIN_PEERS = 3
SET_SOURCE = "закреплено оператором 18.12.2026"


def read_override(path):
    """{ticker: {"add": [..], "remove": [..], "set": [..]|None, "missing": {ticker: причина}}}.

    Колонки: ticker (обязательна), add, remove, set, missing; списки через «;», missing -- «ТИКЕР: причина» через «|».
    Строки, начинающиеся с «#», -- комментарии. Файла нет -- None (нормальный случай). Файл есть, но пуст, без
    колонки ticker, без единой строки данных, с повтором тикера, со смешением set и add/remove, с тикером в своём
    же списке или в set и в missing одновременно -- OverrideError с причиной (никогда не «поправок нет»).
    """
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        lines = [ln for ln in f.read().splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        raise OverrideError("файл поправок %s пуст (нет ни шапки, ни строк): это не «поправок нет»" % path)
    rd = csv.DictReader(lines)
    if "ticker" not in [(h or "").strip() for h in (rd.fieldnames or [])]:
        raise OverrideError("в файле поправок %s нет колонки ticker (шапка: %s)" % (path, rd.fieldnames))
    out = {}
    for r in rd:
        if None in r:
            raise OverrideError("в файле поправок %s строка с лишними полями: %s" % (path, r.get("ticker")))
        t = (r.get("ticker") or "").strip().upper()
        if not t:
            if any((v or "").strip() for k, v in r.items() if k != "ticker"):
                raise OverrideError("в файле поправок %s строка с пустым ticker, но с заполненными полями: %s"
                                    % (path, {k: v for k, v in r.items() if (v or "").strip()}))
            continue
        if t in out:
            raise OverrideError("в файле поправок %s тикер %s задан дважды" % (path, t))
        lst = lambda k: [x.strip().upper() for x in (r.get(k) or "").split(";") if x.strip()]
        add, remove, full = lst("add"), lst("remove"), lst("set")
        missing = {}
        for item in (r.get("missing") or "").split("|"):
            if not item.strip():
                continue
            mt, sep, why = item.partition(":")
            if not sep or not mt.strip() or not why.strip():
                raise OverrideError("%s: пропуск «%s» без вида «ТИКЕР: причина»" % (t, item.strip()))
            missing[mt.strip().upper()] = why.strip()
        if full and (add or remove):
            raise OverrideError("%s: полный список (set) нельзя смешивать с add/remove" % t)
        if not full and missing:
            raise OverrideError("%s: missing задан без полного списка (set)" % t)
        if len(set(full)) != len(full):
            raise OverrideError("%s: в полном списке повторы" % t)
        if t in full or t in missing:
            raise OverrideError("%s: компания в собственном списке конкурентов" % t)
        if set(full) & set(missing):
            raise OverrideError("%s: тикер одновременно в set и в missing: %s" % (t, ", ".join(sorted(set(full) & set(missing)))))
        out[t] = {"add": add, "remove": remove, "set": full or None, "missing": missing}
    if not out:
        raise OverrideError("в файле поправок %s нет ни одной строки данных: это не «поправок нет»" % path)
    return out


SET_LEVEL = "operator_set"
SET_SOURCE_REC = {"type": "operator_set", "label": SET_SOURCE}
SET_MD_NOTE = "закреплено оператором 18.12.2026, сверка выручки в 2 раза не делалась"


def _set_peers(ticker, comp, by_t, o, ratio_reason=None):
    """Полный список оператора: каждый тикер остаётся, без данных -- строка без чисел с причиной (не подстановка).
    ratio_reason -- почему revenue_ratio пуст (выручка самой компании не проверена); тогда comp не используется."""
    peers, no_data = [], {}
    for t in o["set"]:
        c = by_t.get(t)
        if c and _valid_revenue(c) and c.get("has_10q") is True:
            if ratio_reason:
                row = {"ticker": c["ticker"], "name": c.get("name"), "revenue": c["revenue"], "revenue_ratio": None,
                       "revenue_ratio_reason": ratio_reason, "sic": _sic4(c), "revenue_check": c.get("revenue_check"),
                       "revenue_year": c.get("revenue_year"), "revenue_accession": c.get("revenue_accession")}
            else:
                row = _peer_row(c, comp)
            peers.append(dict(row, source=dict(SET_SOURCE_REC)))
            continue
        if c is None:
            why = "нет в карте SEC (company_tickers.json / круг кандидатов)"
        elif not _valid_revenue(c):
            why = "в карте SEC есть, но нет выручки в срезах"
        else:
            why = "в карте SEC есть, но нет квартальных данных (10-Q)"
        no_data[t] = why
        peers.append({"ticker": t, "name": c.get("name") if c else None, "revenue": None, "revenue_ratio": None,
                      "sic": None, "revenue_year": None, "revenue_accession": None, "manual_unverified": True,
                      "no_data_reason": why, "source": dict(SET_SOURCE_REC)})
    missing = [{"ticker": t, "reason": w} for t, w in o["missing"].items()]
    if len(o["set"]) < MIN_PEERS and not missing:
        missing = [{"ticker": None, "reason": "оператор задал %d конкурентов (< %d), причина в файле не указана; "
                    "автоматически не добираем" % (len(o["set"]), MIN_PEERS)}]
    return peers, no_data, missing


def _set_result(base, comp, by_t, o, auto, auto_refusal=None):
    """Закреплённый список оператора -> запись компании. level = "operator_set": автоматический уровень SIC в
    режиме set не пишем. auto_refusal -- отказ по выручке самой компании: список всё равно применяется, а
    revenue_ratio пуст с причиной (число, которого не проверяли, не подставляем)."""
    reason = "выручка компании не проверена: " + auto_refusal if auto_refusal else None
    peers, no_data, missing = _set_peers(base["ticker"], comp, by_t, o, reason)
    mo = {"file": OVERRIDE_FILE, "mode": "set", "source": SET_SOURCE, "peers": list(o["set"]),
          "no_data": no_data, "automatic_peers_replaced": auto}
    if auto_refusal:
        mo["automatic_refusal"] = auto_refusal
    base.pop("refusal", None)
    base.update(level=SET_LEVEL, peers=peers, missing_peers=missing, manual_override=mo)
    return base


def build_company(ticker, smap, n, override, verify=None):
    by_t = {c["ticker"]: c for c in smap["candidates"]}
    base = {"ticker": ticker}
    comp = by_t.get(ticker)
    o = (override or {}).get(ticker)
    pinned = bool(o and o.get("set"))
    if comp is None:
        if ticker in (smap.get("tickers_not_found") or []):
            return dict(base, refusal={"reason": "тикер не найден в company_tickers.json SEC: " + NOT_OPERATING})
        return dict(base, refusal={"reason": "тикера нет в круге кандидатов (карточка эмитента не получена или SIC_MAP собран без него)"})
    base.update(cik=comp["cik"], name=comp.get("name"))
    if not _sic4(comp):
        return dict(base, refusal={"reason": NOT_OPERATING})
    base.update(sic=_sic4(comp), sic_description=comp.get("sic_description"))

    def rev_refusal(reason):
        # отказ по выручке САМОЙ компании: закреплённый список применяется всё равно (отношение выручки пустое с причиной)
        if pinned:
            return _set_result(base, comp, by_t, o, None, reason)
        return dict(base, refusal={"reason": reason})

    if not _valid_revenue(comp):
        ys = smap.get("revenue_years") or [smap.get("revenue_year")]
        return rev_refusal("нет выручки компании в сводных срезах SEC за %s (ни по одному тегу)"
                           % " и ".join("CY%s" % y for y in ys))
    base.update(revenue=comp["revenue"], revenue_year=comp.get("revenue_year"), revenue_tag=comp.get("revenue_tag"),
                revenue_accession=comp.get("revenue_accession"))
    if comp["revenue"] < smap["min_revenue"]:      # слишком малая (или с ошибкой масштаба) выручка: «по размеру» не подбираем
        return rev_refusal("выручка компании %s ниже порога --min-revenue (%s): подбор по размеру "
                           "невозможен (малая компания или ошибка масштаба в данных SEC)"
                           % (_money(comp["revenue"]), _money(smap["min_revenue"])))
    if verify:
        own = verify(comp)
        if own.get("status") == "mismatch":
            return rev_refusal("выручка компании не подтверждена её собственными данными: " + own["reason"])
        base["revenue_check"] = own
    level, picked, rejected = pick_peers_ex(comp, smap["candidates"], n, smap["min_revenue"], verify)
    if rejected:
        base["rejected_candidates"] = rejected
    if pinned:
        return _set_result(base, comp, by_t, o, [c["ticker"] for c in picked])   # что подобрал бы автомат -- для аудита
    if not picked:
        return dict(base, refusal={"reason": "не набралось ни одного кандидата даже по первым двум цифрам SIC"
                                   + ("; все отобранные отклонены сверкой выручки" if rejected else "")})
    peers = [_peer_row(c, comp) for c in picked]
    base.update(level=level, peers=peers, manual_override=None)
    if o:
        applied = {"file": OVERRIDE_FILE, "add": [], "remove": [], "remove_not_in_list": [], "add_not_in_circle": []}
        for t in o["remove"]:
            keep = [p for p in peers if p["ticker"] != t]
            (applied["remove"] if len(keep) < len(peers) else applied["remove_not_in_list"]).append(t)
            peers = keep
        for t in o["add"]:
            if t == ticker or any(p["ticker"] == t for p in peers):
                continue
            c = by_t.get(t)
            if c and _valid_revenue(c):
                peers.append(_peer_row(c, comp))
            else:   # данных нет -- строка без чисел, не подстановка
                peers.append({"ticker": t, "name": None, "revenue": None, "revenue_ratio": None, "sic": None,
                              "revenue_year": None, "revenue_accession": None, "manual_unverified": True})
                applied["add_not_in_circle"].append(t)
            applied["add"].append(t)
        base["peers"], base["manual_override"] = peers, applied
    return base


# ---------------------------------------------------------------- сводка для оператора

def _money(v):
    return "нет данных" if v is None else "%.1f млрд $" % (v / 1e9) if v >= 1e9 else "%.0f млн $" % (v / 1e6)


def peers_md(as_of, res, warnings=()):
    ok = [r for r in res if "refusal" not in r]
    L = ["# Конкуренты по отрасли SEC — на %s" % as_of, "",
         "Подобраны автоматически (кроме закреплённых оператором — они помечены в колонке «Уровень отрасли»): та же отрасль по классификации SEC, ближайшие по размеру выручки. "
         "Уровень отрасли: 4 цифры кода — самая узкая, 3 — шире, 2 — самая широкая (набрано мало кандидатов). "
         "Компаний с готовым списком: %d из %d." % (len(ok), len(res)), "",
         "Выручка — за последний закрытый финансовый год каждой компании (срезы SEC за Y−1 и Y).", "",
         "| Компания | Отрасль | Конкуренты | Уровень отрасли | Отказ и причина |", "|---|---|---|---|---|"]
    for r in res:
        if "refusal" in r:
            ind = "%s (%s)" % (r["sic_description"], r["sic"]) if r.get("sic") else "—"
            L.append("| %s | %s | — | — | %s |" % (r["ticker"], ind, r["refusal"]["reason"]))
            continue
        pe = "; ".join("%s (%s)" % (p["ticker"], _money(p["revenue"])) + (" [вручную, не проверен]" if p.get("manual_unverified") else "")
                       for p in r["peers"]) or "— (все убраны поправкой)"
        mo = r.get("manual_override")
        lvl = "по первым %s цифрам кода" % r["level"]
        if mo and mo.get("mode") == "set":
            lvl = SET_MD_NOTE
            for p in r["peers"]:
                if p.get("no_data_reason"):
                    lvl += "; %s: нет данных (%s)" % (p["ticker"], p["no_data_reason"])
            for m in r.get("missing_peers") or []:
                lvl += "; пропуск %s: %s" % (m["ticker"] or "—", m["reason"])
        elif mo:
            lvl += "; применена ручная поправка оператора: добавлено [%s], убрано [%s]" % (", ".join(mo["add"]), ", ".join(mo["remove"]))
        L.append("| %s | %s (%s) | %s | %s | — |" % (r["ticker"], r.get("sic_description"), r.get("sic"), pe, lvl))
    if warnings:
        L += ["", "**Предупреждения:**"] + ["- " + w for w in warnings]
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- объединение слоёв

def _named_by_ticker(doc):
    return {r.get("ticker"): r for r in (doc or {}).get("companies") or []}


def _is_set(l1):
    return (l1.get("manual_override") or {}).get("mode") == "set"


def _pinned_out(ticker, l1, layer_key, layer_status):
    """Закреплённый оператором список доезжает в v2/v3 как есть: без добавления из названных/графа, с пометками."""
    peers = [dict(p, source=dict(SET_SOURCE_REC), stage=SET_LEVEL, group=SET_LEVEL, strength=None, industry_level=None)
             if layer_key == "layer3_status" else dict(p, source=dict(SET_SOURCE_REC)) for p in l1.get("peers") or []]
    out = {"ticker": ticker, "name": l1.get("name"), "cik": l1.get("cik"), "level": SET_LEVEL,
           "notes": [SET_MD_NOTE], "peers": peers, "missing_peers": l1.get("missing_peers") or [],
           "manual_override": l1["manual_override"], layer_key: layer_status}
    return out


def merge_company(ticker, l1, named_rec, smap, n, verify=None):
    """Итог по компании: названные (слой 2) от ближайшего по выручке; меньше MIN_NAMED -- добор из слоя 1 до MIN_NAMED.
    Названных нет совсем (отказ слоя 2 или пустой слой) -- итог целиком из слоя 1 (до n) с пометкой."""
    if _is_set(l1):
        return _pinned_out(ticker, l1, "layer2_status", "закреплено оператором: названные в годовом отчёте не добавляются")
    out = {"ticker": ticker, "name": l1.get("name"), "cik": l1.get("cik"), "notes": [], "peers": []}
    by_t = {c["ticker"]: c for c in smap["candidates"]}
    comp = by_t.get(ticker)
    l1_peers = l1.get("peers") or []
    if "refusal" in l1:
        out["layer1_refusal"] = l1["refusal"]
    if named_rec is None:
        out["layer2_status"] = "слой 2 не передан для этой компании"
    elif "refusal" in named_rec:
        out["layer2_status"] = "отказ слоя 2: " + named_rec["refusal"]["reason"]
    elif not named_rec.get("named"):
        out["layer2_status"] = "слой 2: конкурентов в тексте раздела не найдено"
    else:
        out["layer2_status"] = "слой 2: названо %d" % len(named_rec["named"])
    named_rows, dropped = [], []
    for nm in (named_rec or {}).get("named") or []:
        c = by_t.get(nm["ticker"])
        if c is None or c["cik"] == (comp or {}).get("cik"):
            dropped.append({"ticker": nm["ticker"], "reason": "нет в круге кандидатов SIC_MAP или это сама компания"})
            continue
        chk = verify(c) if (verify and _valid_revenue(c)) else None
        if chk and chk.get("status") == "mismatch":
            dropped.append({"ticker": nm["ticker"], "reason": chk["reason"]})
            continue
        row = _peer_row(c, comp) if (comp and _valid_revenue(comp) and _valid_revenue(c)) else \
            {"ticker": c["ticker"], "name": c.get("name"), "revenue": c.get("revenue") if _valid_revenue(c) else None,
             "revenue_ratio": None, "sic": _sic4(c), "revenue_year": c.get("revenue_year"),
             "revenue_accession": c.get("revenue_accession"), "revenue_check": None}
        row["revenue_check"] = chk
        row["source"] = {"type": "named", "label": SRC_NAMED, "accession": nm.get("accession"),
                         "quote": nm.get("sentence"), "matched_by": nm.get("matched_by")}
        named_rows.append(row)
    if dropped:
        out["named_dropped"] = dropped
    if comp and _valid_revenue(comp):
        named_rows.sort(key=lambda r: (r["revenue"] is None, abs(math.log(r["revenue"] / comp["revenue"])) if r["revenue"] else 0,
                                       r["ticker"]))
    elif named_rows:
        out["notes"].append("порядок названных не по близости выручки: выручка самой компании не определена (%s)"
                            % (l1.get("refusal") or {}).get("reason", "нет данных"))
    peers = named_rows[:n]
    if not named_rows:
        fill = l1_peers[:n]
        out["notes"].append("слой 2 пуст: список целиком из слоя 1" if fill else "слой 2 пуст, и слой 1 пуст")
    else:
        fill = l1_peers
        if len(peers) < min(MIN_NAMED, n):
            out["notes"].append("названных меньше %d: добрано из слоя 1" % MIN_NAMED)
    have = {p["ticker"] for p in peers}
    limit = n if not named_rows else min(MIN_NAMED, n)
    for p in fill:
        if len(peers) >= limit:
            break
        if p["ticker"] in have:
            continue
        have.add(p["ticker"])
        peers.append(dict(p, source={"type": "sic", "label": SRC_SIC, "sic": l1.get("sic"), "level": l1.get("level")}))
    out["peers"] = peers
    if not peers:
        out["refusal"] = {"reason": "ни слой 2, ни слой 1 не дали конкурентов: " + out["layer2_status"] +
                          ("; слой 1: " + l1["refusal"]["reason"] if "refusal" in l1 else "")}
    return out


def merged_md(as_of, res, status):
    ok = [r for r in res if "refusal" not in r]
    L = ["# Конкуренты: из годового отчёта компании + отрасль SEC — на %s" % as_of, "",
         "Сначала — компании, которых эмитент сам называет конкурентами в разделе о конкуренции годового отчёта (с цитатой); "
         "если их меньше трёх — добор по отрасли SEC и ближайшей выручке. Компаний со списком: %d из %d." % (len(ok), len(res)),
         "Сверка выручки кандидатов с их собственными данными: %s." % status, ""]
    for r in res:
        L.append("## %s" % r["ticker"])
        L.append("- Слой 2: %s" % r["layer2_status"])
        if "layer1_refusal" in r:
            L.append("- Отказ слоя 1: %s" % r["layer1_refusal"]["reason"])
        for note in r["notes"]:
            L.append("- Пометка: %s" % note)
        if "refusal" in r:
            L.append("- **Отказ:** %s" % r["refusal"]["reason"])
        for p in r["peers"]:
            src = p["source"]
            tail = "%s, отчёт %s: «%s»" % (src["label"], src.get("accession"), src.get("quote")) if src["type"] == "named" \
                else SET_MD_NOTE if src["type"] == "operator_set" else "%s (код %s)" % (src["label"], src.get("sic"))
            if p.get("no_data_reason"):
                tail += "; нет данных: %s" % p["no_data_reason"]
            chk = (p.get("revenue_check") or {}).get("status")
            warn = "; выручка не сверена: %s" % p["revenue_check"]["reason"] if chk == "unverified" else ""
            L.append("- %s (%s) — %s%s" % (p["ticker"], _money(p.get("revenue")), tail, warn))
        for m in r.get("missing_peers") or []:
            L.append("- Пропуск %s: %s" % (m["ticker"] or "—", m["reason"]))
        for d in r.get("named_dropped") or []:
            L.append("- Названный не взят: %s — %s" % (d["ticker"], d["reason"]))
        L.append("")
    return "\n".join(L)



# ---------------------------------------------------------------- слой 3: граф упоминаний (--graph)

GROUPS = ("mutual", "named", "calls")        # порядок групп: взаимные -> названные самой компанией -> называющие компанию
GROUP_SRC = {"mutual": SRC_MUTUAL, "named": SRC_NAMED_BY_SELF, "calls": SRC_CALLS_US}


def _edge_index(graph):
    out, inc = {}, {}
    for e in (graph or {}).get("edges") or []:
        out.setdefault(e["from_cik"], {})[e["to_cik"]] = e
        inc.setdefault(e["to_cik"], {})[e["from_cik"]] = e
    return out, inc


STRENGTHS = ("strong", "weak")
STRENGTH_RU = {"strong": "сильное", "weak": "слабое"}


def bad_strength_edges(graph):
    """Рёбра без поля strength со значением strong/weak (граф старого формата): силу не подставляем -- вызывающий отказывается."""
    return [e for e in (graph or {}).get("edges") or [] if e.get("strength") not in STRENGTHS]


def graph_candidates(cik, graph):
    """{cik кандидата: (группа, источник)}. Сильное хотя бы одно ребро между компанией T и кандидатом B -- кандидат сильный.
    «mutual» -- сильны ОБА ребра (T->B и B->T); иначе группа по сильному ребру: «named» (T называет B) либо «calls» (B называет T).
    Слабый кандидат -- только когда слабы ВСЕ рёбра: группа по наличию рёбер (оба -- mutual, T->B -- named, B->T -- calls).
    Источник: у mutual -- {"own": ребро T->B, "reverse": ребро B->T, "strength"}; у остальных -- {"edge": ребро, "strength"}."""
    out, inc = _edge_index(graph)
    res = {}
    for b in set(out.get(cik) or {}) | set(inc.get(cik) or {}):
        if b == cik:
            continue
        e, back = (out.get(cik) or {}).get(b), (inc.get(cik) or {}).get(b)
        s_e, s_b = e is not None and e["strength"] == "strong", back is not None and back["strength"] == "strong"
        if s_e and s_b:
            res[b] = ("mutual", {"own": e, "reverse": back, "strength": "strong"})
        elif s_e:
            res[b] = ("named", {"edge": e, "strength": "strong"})
        elif s_b:
            res[b] = ("calls", {"edge": back, "strength": "strong"})
        elif e is not None and back is not None:
            res[b] = ("mutual", {"own": e, "reverse": back, "strength": "weak"})
        elif e is not None:
            res[b] = ("named", {"edge": e, "strength": "weak"})
        else:
            res[b] = ("calls", {"edge": back, "strength": "weak"})
    return res


def industry_level(company, c):
    """Уровень отрасли кандидата относительно компании: 0 -- совпадают 4 цифры SIC, 1 -- три, 2 -- две, 3 -- не совпадает.
    Нет кода SIC у одной из сторон -- 3 (совпадение не доказано, не подставляем «близко»)."""
    a, b = _sic4(company), _sic4(c)
    if not a or not b:
        return 3
    for lvl, k in ((0, 4), (1, 3), (2, 2)):
        if a[:k] == b[:k]:
            return lvl
    return 3


def _closeness(c, comp_rev):
    return abs(math.log(c["revenue"] / comp_rev)) if comp_rev and _valid_revenue(c) else math.inf


def _graph_source(group, src):
    if group == "mutual":
        o, r = src["own"], src["reverse"]
        return {"type": "mutual", "label": GROUP_SRC[group], "strength": src["strength"], "accession": o.get("accession"),
                "quote": o.get("quote"), "own_strength": o["strength"],
                "reverse": {"accession": r.get("accession"), "quote": r.get("quote"), "strength": r["strength"]}}
    e = src["edge"]
    return {"type": group, "label": GROUP_SRC[group], "strength": src["strength"], "accession": e.get("accession"), "quote": e.get("quote")}


def merge_graph_company(ticker, l1, graph, smap, n, verify=None):
    """Итог слоя 3 по компании T. Ступени (до n по ступеням подряд):
      1. сильные «взаимные» и «названные T» (любая отрасль) и сильные «называющие T» с уровнем отрасли 0-2;
      2. кандидаты слоя 1 (та же отрасль SEC, близкая выручка), которых ещё нет в списке;
      3. (только чтобы добрать до трёх) сильные «называющие T» без совпадения отрасли, затем слабые.
    Ключ сортировки внутри ступени: уровень отрасли -> группа (mutual, named, calls) -> в диапазоне выручки 1/10..10 раньше, чем вне его
    -> близость выручки -> тикер. Диапазон НЕ отсекает: он только ключ. Без 10-Q кандидат не берётся. Рёбер нет совсем -- ступень 2 целиком."""
    if _is_set(l1):
        return _pinned_out(ticker, l1, "layer3_status", "закреплено оператором: граф упоминаний не добавляет конкурентов")
    out = {"ticker": ticker, "name": l1.get("name"), "cik": l1.get("cik"), "notes": [], "peers": []}
    reps = representatives(smap["candidates"])
    by_t = {c["ticker"]: c for c in smap["candidates"]}
    comp0 = by_t.get(ticker)
    comp = reps.get(comp0["cik"]) if comp0 else None
    l1_peers = l1.get("peers") or []
    if "refusal" in l1:
        out["layer1_refusal"] = l1["refusal"]
    comp_rev = comp["revenue"] if comp and _valid_revenue(comp) else None
    if comp_rev is not None and verify:
        own = verify(comp)
        if own.get("status") == "mismatch":
            out["notes"].append("выручка самой компании не подтверждена (%s): близость и диапазон по выручке не применяются" % own["reason"])
            comp_rev = None
    node = {n_["cik"]: n_ for n_ in (graph or {}).get("nodes") or []}.get(comp["cik"]) if comp else None
    if comp is None:
        out["layer3_status"] = "тикера нет в круге кандидатов SIC_MAP"
        cands_g = {}
    else:
        cands_g = graph_candidates(comp["cik"], graph)
        rep_note = (node or {}).get("report") or {}
        if node is None:
            out["layer3_status"] = "компании нет среди узлов графа: рёбра «называет сама» неизвестны"
        elif "refusal" in rep_note:
            out["layer3_status"] = "отчёт компании не прочитан (%s): известны только рёбра «называют её»" % rep_note["refusal"]
        else:
            out["layer3_status"] = "граф: кандидатов %d" % len(cands_g)
    if comp_rev is None and cands_g:
        out["notes"].append("порядок внутри групп не по близости выручки: выручка самой компании не определена")
    dropped, usable = [], []
    for cik_b, (group, src) in cands_g.items():
        c = reps.get(cik_b)
        if c is None:
            dropped.append({"cik": cik_b, "reason": "нет в круге кандидатов SIC_MAP"})
        elif c.get("has_10q") is not True:
            dropped.append({"ticker": c["ticker"], "reason": "нет формы 10-Q на дату as-of"})
        else:
            usable.append((group, src, c))

    def in_range(c):
        return comp_rev is not None and _valid_revenue(c) and comp_rev / RANGE <= c["revenue"] <= comp_rev * RANGE

    def sort_key(r):
        return (industry_level(comp, r[2]), GROUPS.index(r[0]), 0 if (comp_rev is None or in_range(r[2])) else 1,
                _closeness(r[2], comp_rev), r[2]["ticker"])

    def is_stage1(r):
        return r[1]["strength"] == "strong" and (r[0] in ("mutual", "named") or industry_level(comp, r[2]) <= 2)

    stage1 = sorted([r for r in usable if is_stage1(r)], key=sort_key)
    strong_rest = sorted([r for r in usable if r[1]["strength"] == "strong" and not is_stage1(r)], key=sort_key)
    weak_rows = sorted([r for r in usable if r[1]["strength"] == "weak"], key=sort_key)
    peers, have = [], set()

    def take(rows, limit, stage):
        for group, src, c in rows:
            if len(peers) >= limit:
                return
            chk = verify(c) if (verify and _valid_revenue(c)) else None
            if chk and chk.get("status") == "mismatch":
                dropped.append({"ticker": c["ticker"], "reason": chk["reason"]})
                continue
            row = _peer_row(c, comp) if (comp_rev is not None and _valid_revenue(c)) else \
                {"ticker": c["ticker"], "name": c.get("name"), "revenue": c["revenue"] if _valid_revenue(c) else None,
                 "revenue_ratio": None, "sic": _sic4(c), "revenue_year": c.get("revenue_year"),
                 "revenue_accession": c.get("revenue_accession")}
            row["revenue_check"] = chk
            row["source"] = _graph_source(group, src)
            row.update(stage=stage, group=group, strength=src["strength"], industry_level=industry_level(comp, c))
            if comp_rev is not None and not in_range(c):
                row["out_of_range"] = True
            peers.append(row)
            have.add(c["ticker"])

    take(stage1, n, 1)
    n_stage1 = len(peers)
    for p in l1_peers:                                         # ступень 2: слой 1
        if len(peers) >= n:
            break
        if p["ticker"] in have:
            continue
        have.add(p["ticker"])
        lvl = industry_level(comp, {"sic": p["sic"]}) if p.get("sic") else None
        peers.append(dict(p, source={"type": "sic", "label": SRC_SIC, "sic": l1.get("sic"), "level": l1.get("level")},
                          stage=2, group="sic", strength=None, industry_level=lvl))
    n_stage2 = len(peers) - n_stage1
    take(strong_rest + weak_rows, min(MIN_NAMED, n), 3)       # ступень 3: только чтобы добрать до трёх
    n_weak = sum(1 for p in peers[n_stage1 + n_stage2:] if p["strength"] == "weak")
    if n_weak:
        out["notes"].append("сильных связей набралось %d из %d: добавлено слабых (названия рядом со словом о конкуренции): %d"
                            % (len(peers) - n_stage2 - n_weak, min(MIN_NAMED, n), n_weak))
    if dropped:
        out["graph_dropped"] = dropped
    if not usable:
        out["notes"].append("граф не дал кандидатов: список целиком из слоя 1" if n_stage2 else "граф не дал кандидатов, и слой 1 пуст")
    elif n_stage1 < min(MIN_NAMED, n) and n_stage2:
        out["notes"].append("из графа набралось меньше %d: добрано из слоя 1" % MIN_NAMED)
    out["peers"] = peers
    if not peers:
        out["refusal"] = {"reason": "ни граф, ни слой 1 не дали конкурентов: " + out["layer3_status"] +
                          ("; слой 1: " + l1["refusal"]["reason"] if "refusal" in l1 else "")}
    return out


def graph_md(as_of, res, status, warnings=()):
    ok = [r for r in res if "refusal" not in r]
    L = ["# Конкуренты: граф упоминаний в годовых отчётах + отрасль SEC — на %s" % as_of, "",
         "Ступень 1: сильные связи — те, кто называет друг друга конкурентами, названные самой компанией (любая отрасль) и те, кто "
         "называет конкурентом её, если отрасль SEC совпадает хотя бы на две цифры; внутри ступени — уровень отрасли (0 — четыре цифры SIC, "
         "1 — три, 2 — две, 3 — не совпадает), группа, выручка в диапазоне 1/10…10 раньше, чем вне его, близость выручки. "
         "Ступень 2: та же отрасль SEC и близкая выручка. Ступень 3 (только чтобы набрать три): сильные без совпадения отрасли, затем слабые. "
         "Компаний со списком: %d из %d." % (len(ok), len(res)),
         "Сверка выручки кандидатов с их собственными данными: %s." % status, ""]
    if warnings:
        L += ["## Предупреждения"] + ["- %s" % w for w in warnings] + [""]
    for r in res:
        L.append("## %s" % r["ticker"])
        L.append("- Граф: %s" % r["layer3_status"])
        if "layer1_refusal" in r:
            L.append("- Отказ слоя 1: %s" % r["layer1_refusal"]["reason"])
        for note in r["notes"]:
            L.append("- Пометка: %s" % note)
        if "refusal" in r:
            L.append("- **Отказ:** %s" % r["refusal"]["reason"])
        for p in r["peers"]:
            src = p["source"]
            if src["type"] == "operator_set":
                tail = SET_MD_NOTE + ("; нет данных: %s" % p["no_data_reason"] if p.get("no_data_reason") else "")
            elif src["type"] == "sic":
                tail = "%s (код %s)" % (src["label"], src.get("sic"))
            else:
                tail = "%s (%s), отчёт %s: «%s»" % (src["label"], STRENGTH_RU[src["strength"]], src.get("accession"), src.get("quote"))
                if src["type"] == "mutual":
                    tail += "; обратно (%s), отчёт %s: «%s»" % (STRENGTH_RU[src["reverse"]["strength"]], src["reverse"].get("accession"),
                                                              src["reverse"].get("quote"))
            chk = p.get("revenue_check") or {}
            warn = "; выручка не сверена: %s" % chk["reason"] if chk.get("status") == "unverified" else ""
            rng = "; выручка вне диапазона 1/10…10" if p.get("out_of_range") else ""
            meta = SET_LEVEL if src["type"] == "operator_set" else "ступень %s, группа %s, сила %s, уровень отрасли %s" % (
                p.get("stage"), src["type"], STRENGTH_RU.get(p.get("strength"), "не применимо"),
                "не определён" if p.get("industry_level") is None else p["industry_level"])
            L.append("- %s (%s) [%s] — %s%s%s" % (p["ticker"], _money(p.get("revenue")), meta, tail, rng, warn))
        for m in r.get("missing_peers") or []:
            L.append("- Пропуск %s: %s" % (m["ticker"] or "—", m["reason"]))
        for d in r.get("graph_dropped") or []:
            L.append("- Кандидат не взят: %s — %s" % (d.get("ticker") or d.get("cik"), d["reason"]))
        L.append("")
    return "\n".join(L)


# ---------------------------------------------------------------- запуск

def _tickers(args):
    out = [t.strip().upper() for t in (args.tickers or "").split(",") if t.strip()]
    if args.watchlist:
        with open(args.watchlist, encoding="utf-8") as f:
            out += [r["ticker"].strip().upper() for r in csv.DictReader(f) if (r.get("ticker") or "").strip()]
    seen, res = set(), []
    for t in out:
        if t not in seen:
            seen.add(t)
            res.append(t)
    return res


def _progress(msg):
    print(msg, file=sys.stderr, flush=True)


def main(argv, get=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--tickers", default="")
    ap.add_argument("--watchlist", default="")
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--min-revenue", type=float, default=300_000_000)
    ap.add_argument("--sic-map", default="")
    ap.add_argument("--named", default="")
    ap.add_argument("--graph", default="")
    ap.add_argument("--quarterly-dir", default=os.path.join(ROOT, "Reports", "quarterly"))
    ap.add_argument("--override", default=os.path.join(ROOT, "config", "peers_override.csv"))
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    try:
        _d(a.as_of)
    except ValueError:
        print("as-of должна быть датой YYYY-MM-DD")
        return 2
    tickers = _tickers(a)
    if not tickers or a.n < 1 or a.min_revenue < 0:
        print("не заданы тикеры (--tickers / --watchlist), либо --n < 1, либо --min-revenue < 0")
        return 2
    try:
        override = read_override(a.override)
    except OverrideError as e:
        print("файл поправок конкурентов не прочитан: %s" % e)
        return 2
    os.makedirs(a.out_dir, exist_ok=True)
    warnings = []
    for t in sorted(set(override or {}) - set(tickers)):      # опечатка или не в списке наблюдения -- не молчим
        w = "строка файла не применена: %s (тикера нет в этом прогоне)" % t
        warnings.append(w)
        print("ПРЕДУПРЕЖДЕНИЕ: " + w, file=sys.stderr, flush=True)
    if a.sic_map:
        with open(a.sic_map, encoding="utf-8") as f:
            smap = json.load(f)
        if a.min_revenue < smap["min_revenue"]:
            print("--min-revenue (%s) ниже порога готового круга (%s): кандидаты ниже порога круга в нём отсутствуют"
                  % (a.min_revenue, smap["min_revenue"]))
            return 2
        map_src = a.sic_map
        if smap.get("as_of") != a.as_of:
            w = "дата готового круга (%s) не совпадает с --as-of (%s): годы выручки и отсечка 10-Q могут не соответствовать запросу" \
                % (smap.get("as_of") or "не указана", a.as_of)
            warnings.append(w)
            print("ПРЕДУПРЕЖДЕНИЕ: " + w, file=sys.stderr, flush=True)
    else:
        if get is None:
            if not os.environ.get("SEC_USER_AGENT"):
                print("SEC_USER_AGENT не задан: запросы в SEC без настоящего User-Agent не отправляем")
                return 2
            get = ef._get
        try:
            smap = build_sic_map(get, a.as_of, a.min_revenue, set(tickers), _progress)
        except MapError as e:
            print("круг кандидатов не построен: %s" % e)
            return 4
        map_src = os.path.join(a.out_dir, "SIC_MAP_%s.json" % a.as_of)
        with open(map_src, "w", encoding="utf-8") as f:
            json.dump(smap, f, ensure_ascii=False, indent=1)
    if smap.get("candidates") and not has_order(smap["candidates"]):
        warnings.append(NO_ORDER_WARNING)
        print("ПРЕДУПРЕЖДЕНИЕ: " + NO_ORDER_WARNING, file=sys.stderr, flush=True)
    if get is None and os.environ.get("SEC_USER_AGENT"):
        get = ef._get
    verify = make_revenue_check(get, a.as_of, a.quarterly_dir) if get else None
    check_status = "выполнена" if verify else "НЕ выполнена (нет SEC_USER_AGENT): выручка кандидатов не сверена с их собственными данными"
    res = []
    for t in tickers:
        try:
            r = build_company(t, smap, a.n, override, verify)
        except Exception as e:      # сбой одной компании не останавливает остальные
            r = {"ticker": t, "refusal": {"reason": "внутренняя ошибка: %s" % str(e)[:120]}}
        res.append(r)
    doc = {"as_of": a.as_of, "n": a.n, "min_revenue": smap["min_revenue"], "sic_map": map_src,
           "revenue_years": smap.get("revenue_years"), "warnings": warnings,
           "override_file_present": override is not None, "revenue_check": check_status,
           "candidate_order": "company_tickers.json" if any(_num(c.get("order")) for c in smap["candidates"])
           else "нет (SIC_MAP без поля order): класс акций выбирается по алфавиту",
           "companies": res}
    with open(os.path.join(a.out_dir, "PEERS_%s.json" % a.as_of), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    with open(os.path.join(a.out_dir, "PEERS_%s.md" % a.as_of), "w", encoding="utf-8") as f:
        f.write(peers_md(a.as_of, res, warnings))
    got = sum(1 for r in res if "refusal" not in r)
    print("компаний со списком: %d из %d" % (got, len(res)))
    if a.named:
        with open(a.named, encoding="utf-8") as f:
            named_doc = json.load(f)
        nby = _named_by_ticker(named_doc)
        l1 = {r["ticker"]: r for r in res}
        merged = [merge_company(t, l1[t], nby.get(t), smap, a.n, verify) for t in tickers]
        v2 = {"as_of": a.as_of, "n": a.n, "min_named": MIN_NAMED, "sic_map": map_src, "named_file": a.named, "warnings": warnings,
              "revenue_check": check_status, "companies": merged}
        with open(os.path.join(a.out_dir, "PEERS_%s_v2.json" % a.as_of), "w", encoding="utf-8") as f:
            json.dump(v2, f, ensure_ascii=False, indent=1)
        with open(os.path.join(a.out_dir, "PEERS_%s_v2.md" % a.as_of), "w", encoding="utf-8") as f:
            f.write(merged_md(a.as_of, merged, check_status))
        got2 = sum(1 for r in merged if "refusal" not in r)
        print("итог с названными: компаний со списком %d из %d" % (got2, len(merged)))
        if not a.graph:
            return 0 if got2 else 4
    return _graph_output(a, tickers, res, smap, map_src, verify, check_status, warnings, got)


def _graph_output(a, tickers, res, smap, map_src, verify, check_status, warnings, got):
    if not a.graph:
        return 0 if got else 4
    with open(a.graph, encoding="utf-8") as f:
        graph = json.load(f)
    bad = bad_strength_edges(graph)
    if bad:
        print("граф %s старого формата: у %d рёбер нет поля strength (strong/weak); силу не подставляем -- пересоберите граф peers_graph.py"
              % (a.graph, len(bad)))
        return 2
    if graph.get("as_of") != a.as_of:
        w = "дата графа (%s) не совпадает с --as-of (%s)" % (graph.get("as_of") or "не указана", a.as_of)
        warnings.append(w)
        print("ПРЕДУПРЕЖДЕНИЕ: " + w, file=sys.stderr, flush=True)
    l1 = {r["ticker"]: r for r in res}
    merged = []
    for t in tickers:
        try:
            merged.append(merge_graph_company(t, l1[t], graph, smap, a.n, verify))
        except Exception as e:      # сбой одной компании не останавливает остальные
            merged.append({"ticker": t, "name": None, "cik": None, "notes": [], "peers": [], "layer3_status": "внутренняя ошибка",
                           "refusal": {"reason": "внутренняя ошибка: %s" % str(e)[:120]}})
    v3 = {"as_of": a.as_of, "n": a.n, "min_named": MIN_NAMED, "sic_map": map_src, "graph_file": a.graph, "warnings": warnings,
          "revenue_check": check_status, "companies": merged}
    with open(os.path.join(a.out_dir, "PEERS_%s_v3.json" % a.as_of), "w", encoding="utf-8") as f:
        json.dump(v3, f, ensure_ascii=False, indent=1)
    with open(os.path.join(a.out_dir, "PEERS_%s_v3.md" % a.as_of), "w", encoding="utf-8") as f:
        f.write(graph_md(a.as_of, merged, check_status, warnings))
    got3 = sum(1 for r in merged if "refusal" not in r)
    print("итог по графу: компаний со списком %d из %d" % (got3, len(merged)))
    return 0 if got3 else 4


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
