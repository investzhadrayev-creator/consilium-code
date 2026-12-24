#!/usr/bin/env python3
"""Даты и время публикации квартальных результатов: только СПИСОК подач SEC, тексты и приложения не скачиваются.

    python3 tools/release_dates.py --as-of YYYY-MM-DD --out-dir Reports/release_dates [--tickers A,B] [--floor 2019-01-01]
    python3 tools/release_dates.py --as-of YYYY-MM-DD --out-dir DIR --coverage-only     # сводка по записанным файлам, без сети

Без --tickers: все тикеры --quarterly-dir (Reports/quarterly_long_v2), которых нет в --releases-dir (Reports/releases_long) --
там время пресс-релиза уже собрано.

Зачем: проверке на прошлом нужно знать, с какого момента рынок видел результаты квартала. Дата отчёта 10-Q/10-K бывает на дни и
недели позже релиза; программа в эти дни считала бы, что плохого квартала ещё нет.

Переиспользовано из tools/earnings_releases.py (не скопировано): чтение списка подач (_rows, _is_202, _undetermined), сетка
кварталов (quarter_ends -> quarterly_facts._grid), привязка подачи к кварталу (bind_quarter), группы концов кварталов (_clusters),
сетевой слой и User-Agent (_live_deps -> edgar_facts: env SEC_USER_AGENT, пауза между запросами).

ГЛАВНЫЙ ИНВАРИАНТ: Missing != zero != default.
  * Подача, которую нельзя привязать к одному кварталу, -- запись в refusals с причиной; в квартал не пишется.
  * Квартал без 8-K с пунктом 2.02 -- запись в quarter_gaps с причиной. Дата НЕ подставляется: ни дата 10-Q, ни дата 8-K без пункта 2.02
    (такие 8-K только перечислены в other_8k_in_window как СПИСОК, не прочитаны).
  * Нет времени приёма у какой-либо 8-K квартала -- самая ранняя неизвестна: first_acceptance_datetime = {"refusal": ...}, а не время
    другой подачи.
  * Время приёма берётся только из acceptanceDateTime списка SEC, дата подачи (filingDate) на его место не ставится.

Поля квартала: period_end, first_acceptance_datetime (самая ранняя 8-K, НЕ 8-K/A), first_filed, accn, items, n_filings (число 8-K, не поправок),
n_amendments, other_filings (остальные подачи квартала, 8-K/A в том числе). Несколько 8-K за квартал (предварительные результаты) --
n_filings > 1, first_acceptance_datetime всё равно самая ранняя.
Код возврата: 0 -- получена хотя бы одна компания; 2 -- неверные аргументы / нет SEC_USER_AGENT; 4 -- ни одной.
"""
import argparse
import datetime as dt
import glob
import json
import os
import re
import statistics
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import earnings_releases as R   # noqa: E402  (подключает quarterly_facts и edgar_facts новейшего дерева)

ef = R.ef
FLOOR = "2019-01-01"          # подачи раньше этой даты не берутся
GAP_CHECK_MAX = 45            # разрыв «первая публикация выручки минус релиз» больше этого числа дней или отрицательный -- в «проверить»
ACCEPT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
FORMS = ("8-K", "8-K/A")


def _d(s):
    return dt.date.fromisoformat(s)


# ---------- чтение списка подач ----------

def read_rows(cik, floor, deps):
    """Все строки списка подач SEC (свежие + старые страницы), которые могут содержать подачи не раньше floor.
    Старая страница пропускается ТОЛЬКО если SEC сам сообщает, что она кончается раньше floor (filingTo); нет filingTo -- страница читается."""
    sub = deps["submissions"](cik)
    filings = sub.get("filings") or {}
    rows = list(R._rows(filings.get("recent") or {}))
    for pg in filings.get("files") or []:
        to = pg.get("filingTo")
        if isinstance(to, str) and to < floor:
            continue
        rows += list(R._rows(deps["submissions_page"](pg["name"])))
    return rows


def select(rows, floor, as_of):
    """8-K и 8-K/A с пунктом 2.02, поданные в [floor, as_of]. -> (подачи, undetermined: [(строка, причина)])."""
    und = [(r, R._undetermined(r)) for r in rows if R._undetermined(r)]
    got = [r for r in rows if r["form"] in FORMS and R._is_202(r) and r["filingDate"] and floor <= r["filingDate"] <= as_of]
    got.sort(key=lambda r: (r["filingDate"], r["accessionNumber"]))
    return got, und


# ---------- сборка кварталов ----------

def _entry(r):
    e = {"accn": r["accessionNumber"], "form": r["form"], "items": r["items"], "filed": r["filingDate"]}
    t = r.get("acceptanceDateTime")
    if isinstance(t, str) and ACCEPT_RE.match(t):
        e["acceptance_datetime"] = t
    elif t:
        e["acceptance_datetime"] = {"refusal": "время приёма в списке SEC в неизвестном формате: %r" % t[:40]}
    elif "acceptanceDateTime" in (r.get("_desync") or {}):
        e["acceptance_datetime"] = {"refusal": "массив acceptanceDateTime в списке SEC рассинхронизирован (длина %d, ожидалась %d)" % (
            r["_desync"]["acceptanceDateTime"], r["_desync"]["_expected"])}
    else:
        e["acceptance_datetime"] = {"refusal": "в списке подач SEC нет времени приёма (acceptanceDateTime)"}
    return e


def _time(e):
    t = e.get("acceptance_datetime")
    return t if isinstance(t, str) else None


def build_quarters(filings, ends):
    """Подачи -> (кварталы, отказы). Квартал -- конец сетки по bind_quarter (та же привязка, что в earnings_releases)."""
    groups, refusals = {}, []
    for r in filings:
        try:
            pe = R.bind_quarter(r["filingDate"], ends)
        except R.Refuse as ex:
            refusals.append({"accn": r["accessionNumber"], "form": r["form"], "filed": r["filingDate"], "field": "period_end", "reason": str(ex)})
            continue
        groups.setdefault(pe, []).append(r)
    quarters = []
    for pe in sorted(groups):
        ents = [_entry(r) for r in groups[pe]]
        orig = [e for e in ents if e["form"] == "8-K"]
        amend = [e for e in ents if e["form"] != "8-K"]      # select() пропускает только 8-K и 8-K/A
        if not orig:
            # только поправки: исходной подачи нет, дату поправки вместо неё не ставим
            refusals.append({"accn": None, "form": None, "filed": None, "field": "quarter:%s" % pe, "reason":
                             "квартал %s: в списке подач SEC есть только 8-K/A (%s), исходной 8-K с пунктом 2.02 нет; дата не подставлена" % (
                                 pe, ", ".join(e["accn"] for e in amend))})
            continue
        q = {"period_end": pe, "n_filings": len(orig), "n_amendments": len(amend)}
        untimed = [e for e in orig if _time(e) is None]
        if untimed:
            q["first_acceptance_datetime"] = {"refusal": "у 8-K этого квартала нет читаемого времени приёма (%s): самая ранняя подача неизвестна" % (
                ", ".join(e["accn"] for e in untimed))}
            refusals.append({"accn": None, "form": None, "filed": None, "field": "first_acceptance_datetime:%s" % pe,
                             "reason": q["first_acceptance_datetime"]["refusal"]})
            orig.sort(key=lambda e: (e["filed"], e["accn"]))
            q["first_filed"] = {"refusal": "первая подача не определена (см. first_acceptance_datetime)"}
            q["accn"] = {"refusal": "первая подача не определена (см. first_acceptance_datetime)"}
            q["items"] = {"refusal": "первая подача не определена (см. first_acceptance_datetime)"}
            rest = orig + amend
        else:
            orig.sort(key=lambda e: (_time(e), e["accn"]))
            first = orig[0]
            q["first_acceptance_datetime"] = first["acceptance_datetime"]
            q["first_filed"] = first["filed"]
            q["accn"] = first["accn"]
            q["items"] = first["items"]
            rest = orig[1:] + amend
        rest.sort(key=lambda e: (e["filed"], e["accn"]))
        q["other_filings"] = rest
        quarters.append(q)
    return quarters, refusals


def quarter_gaps(ends, quarters, rows, floor, as_of):
    """Кварталы сетки (конец не раньше floor и не позже as_of), по которым нет 8-K с пунктом 2.02. Дата не подставляется.
    other_8k_in_window -- 8-K без пункта 2.02 в окне квартала, СПИСКОМ (не прочитаны): релиз бывает подан под пунктом 7.01."""
    have = {q["period_end"] for q in quarters}
    used = {e["accn"] for q in quarters for e in q["other_filings"]} | {q["accn"] for q in quarters if isinstance(q["accn"], str)}
    out = []
    for c in R._clusters([e for e in ends if floor <= e <= as_of]):
        if have & set(c):
            continue
        q = max(c)
        other = []
        for r in rows:
            if r["form"] in FORMS and r["filingDate"] and r["accessionNumber"] not in used and not R._is_202(r):
                try:
                    if R.bind_quarter(r["filingDate"], ends) in c:
                        other.append({"accn": r["accessionNumber"], "form": r["form"], "filed": r["filingDate"], "items": r["items"]})
                except R.Refuse:
                    pass
        other.sort(key=lambda x: (x["filed"], x["accn"]))
        g = {"quarter_end": q, "refusal": "квартал %s: 8-K с пунктом 2.02, привязанных к этому концу квартала, в списке подач SEC нет; "
                                          "дата не подставлена (в том числе дата 10-Q)" % q}
        age = (_d(as_of) - _d(q)).days
        if age <= R.BIND_MAX_DAYS:
            g["within_bind_window"] = True
            g["note"] = "с конца квартала прошло %d дн. (<= %d): подачи могло ещё не быть; причина отсутствия неизвестна" % (age, R.BIND_MAX_DAYS)
        if other:
            g["other_8k_in_window"] = other
            g["other_8k_note"] = "8-K без пункта 2.02 в окне квартала: не прочитаны, даты из них не взяты; в них может быть релиз о результатах"
        out.append(g)
    return out


def build_company(ticker, as_of, floor, deps):
    base = {"ticker": ticker, "as_of": as_of, "floor": floor, "quarters": [], "quarter_gaps": [], "refusals": []}
    try:
        cik = deps["resolve_cik"](ticker)
    except Exception as e:
        return dict(base, company_refusal={"reason": "ошибка сети при поиске CIK: %s" % str(e)[:120]})
    if not cik:
        return dict(base, company_refusal={"reason": "неизвестный тикер: нет в списке SEC"})
    base["cik"] = cik
    try:
        ends = R.quarter_ends(ef._filter_facts_as_of(deps["companyfacts"](cik), as_of))
    except Exception as e:
        return dict(base, company_refusal={"reason": "ошибка сети/данных при загрузке сетки кварталов: %s" % str(e)[:120]})
    if not ends:
        return dict(base, company_refusal={"reason": "сетка кварталов пуста: привязывать подачи не к чему"})
    try:
        rows = read_rows(cik, floor, deps)
    except Exception as e:
        return dict(base, company_refusal={"reason": "ошибка сети при загрузке списка подач: %s" % str(e)[:120]})
    filings, und = select(rows, floor, as_of)
    base["undetermined"] = []
    for r, why in und:
        base["undetermined"].append({"accn": r.get("accessionNumber"), "index_in_list": r["_index"], "form": r.get("form"),
                                     "filed": r.get("filingDate"), "refusal": why})
        base["refusals"].append({"accn": r.get("accessionNumber"), "form": r.get("form"), "filed": r.get("filingDate"), "field": "filing", "reason": why})
    if not filings:
        why = "нет 8-K / 8-K/A с пунктом 2.02, поданных с %s по %s" % (floor, as_of)
        if und:
            why += "; строк списка с неопределённым составом: %d (см. undetermined)" % len(und)
        return dict(base, company_refusal={"reason": why})
    base["quarters"], refs = build_quarters(filings, ends)
    base["refusals"] += refs
    base["quarter_gaps"] = quarter_gaps(ends, base["quarters"], rows, floor, as_of)
    for g in base["quarter_gaps"]:
        base["refusals"].append({"accn": None, "form": None, "filed": None, "field": "quarter:%s" % g["quarter_end"], "reason": g["refusal"]})
    return base


# ---------- разрыв с первой публикацией выручки ----------

def revenue_gaps(manifest, quarterly):
    """-> (записи, не_сравнено). Запись: период, дата релиза (filed первой 8-K), first_filed выручки (quarterly_long_v2), разрыв в днях
    (first_filed - дата релиза). Нет квартала в файле выручки / у выручки нет first_filed / у квартала нет даты -- в не_сравнено с причиной."""
    rev = {}
    for x in (quarterly or {}).get("quarters") or []:
        f = ((x.get("fields") or {}).get("revenue")) or {}
        rev[x.get("period_end")] = f.get("first_filed") if isinstance(f.get("first_filed"), str) else None
    out, skipped = [], []
    for q in manifest.get("quarters") or []:
        pe, rel = q["period_end"], q.get("first_filed")
        if not isinstance(rel, str):
            skipped.append({"period_end": pe, "reason": "у квартала нет определённой даты релиза"})
        elif pe not in rev:
            skipped.append({"period_end": pe, "reason": "квартала с таким концом нет в файле выручки"})
        elif rev[pe] is None:
            skipped.append({"period_end": pe, "reason": "у выручки этого квартала нет first_filed"})
        else:
            out.append({"period_end": pe, "release_filed": rel, "revenue_first_filed": rev[pe], "gap_days": (_d(rev[pe]) - _d(rel)).days})
    return out, skipped


def suspicious(gaps):
    return [g for g in gaps if g["gap_days"] < 0 or g["gap_days"] > GAP_CHECK_MAX]


def _load_quarterly(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def coverage_md(as_of, rows):
    """rows: [(ticker, manifest, gaps|None, skipped|None, quarterly_missing)]."""
    L = ["# Даты публикации квартальных результатов (8-K, пункт 2.02), список подач SEC, as-of %s" % as_of, "",
         "Тексты не читались. Дата квартала без подачи НЕ подставлена. Разрыв = first_filed выручки (10-Q/10-K) минус дата подачи первой 8-K.", "",
         "| Тикер | Кварталов с датой | Пропусков | Из них в 100-дневном окне | Отказов по подачам | Сравнено с выручкой | Медиана разрыва, дн. | Примечание |",
         "|---|---|---|---|---|---|---|---|"]
    check, refused = [], []
    tot = {"q": 0, "g": 0}
    for t, m, gaps, skipped, qmissing in rows:
        if m.get("company_refusal"):
            L.append("| %s | - | - | - | - | - | - | отказ: %s |" % (t, m["company_refusal"]["reason"]))
            refused.append((t, m["company_refusal"]["reason"]))
            continue
        qs, gs = m.get("quarters") or [], m.get("quarter_gaps") or []
        tot["q"] += len(qs)
        tot["g"] += len(gs)
        dated = sum(1 for q in qs if isinstance(q.get("first_acceptance_datetime"), str))
        undated = len(qs) - dated
        win = sum(1 for g in gs if g.get("within_bind_window"))
        med, note = "-", ""
        if qmissing:
            note = "файла выручки нет"
        elif gaps:
            med = "%g" % statistics.median(g["gap_days"] for g in gaps)
        elif gaps is not None:
            note = "нечего сравнивать"
        if undated:
            note += ("; " if note else "") + "без времени приёма: %d" % undated
        L.append("| %s | %d | %d | %d | %d | %d | %s | %s |" % (t, dated, len(gs), win, len(m.get("refusals") or []) - len(gs),
                                                              len(gaps or []), med, note))
        for g in suspicious(gaps or []):
            check.append((t, g))
    L += ["", "Всего: кварталов %d, пропусков %d, компаний с отказом %d." % (tot["q"], tot["g"], len(refused)), "",
          "## Проверить (разрыв отрицательный или больше %d дней)" % GAP_CHECK_MAX, ""]
    if check:
        L += ["| Тикер | Конец квартала | Релиз (filed) | first_filed выручки | Разрыв, дн. |", "|---|---|---|---|---|"]
        for t, g in check:
            L.append("| %s | %s | %s | %s | %d |" % (t, g["period_end"], g["release_filed"], g["revenue_first_filed"], g["gap_days"]))
    else:
        L.append("Таких строк нет.")
    return "\n".join(L) + "\n"


# ---------- запуск ----------

def _tickers(s):
    return R._tickers(s)


def default_tickers(quarterly_dir, releases_dir):
    q = {os.path.basename(f).split("_")[0] for f in glob.glob(os.path.join(quarterly_dir, "*_*.json"))}
    r = {os.path.basename(f).split("_releases_")[0] for f in glob.glob(os.path.join(releases_dir, "*_releases_*.json"))}
    return sorted(q - r)


def _quarterly_path(qdir, t, as_of_q):
    return os.path.join(qdir, "%s_%s.json" % (t, as_of_q))


def _out_path(out_dir, t, as_of):
    return os.path.join(out_dir, "%s_%s.json" % (t, as_of))


def compare_with_releases(manifest, releases_manifest, floor=FLOOR):
    """Контроль на известных: first_acceptance_datetime по кварталам против releases_long (8-K, не поправки, самая ранняя по времени приёма).
    -> (сравнено, [расхождения])."""
    theirs = {}
    for r in releases_manifest.get("releases") or []:
        if r.get("amendment") or not isinstance(r.get("period_end"), str) or not isinstance(r.get("acceptance_datetime"), str):
            continue
        if not isinstance(r.get("filed"), str) or r["filed"] < floor:      # вне окна release_dates (подачи с пола)
            continue
        cur = theirs.get(r["period_end"])
        if cur is None or r["acceptance_datetime"] < cur:
            theirs[r["period_end"]] = r["acceptance_datetime"]
    mine = {q["period_end"]: q["first_acceptance_datetime"] for q in manifest.get("quarters") or []}
    n, diff = 0, []
    for pe in sorted(theirs):
        n += 1
        if pe not in mine:
            diff.append({"period_end": pe, "releases_long": theirs[pe], "release_dates": None, "why": "в release_dates квартала нет"})
        elif mine[pe] != theirs[pe]:
            diff.append({"period_end": pe, "releases_long": theirs[pe], "release_dates": mine[pe], "why": "время приёма различается"})
    return n, diff


def main(argv, deps=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--tickers", default="")
    ap.add_argument("--floor", default=FLOOR)
    ap.add_argument("--quarterly-dir", default="Reports/quarterly_long_v2")
    ap.add_argument("--releases-dir", default="Reports/releases_long")
    ap.add_argument("--quarterly-as-of", default="2026-12-19", help="суффикс даты в именах файлов --quarterly-dir")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--coverage-only", action="store_true", help="без сети: COVERAGE по записанным файлам --tickers (или по всем тикерам по умолчанию)")
    ap.add_argument("--compare-with", default="", help="каталог releases_long: сравнить first_acceptance_datetime по --tickers (контроль на известных)")
    a = ap.parse_args(argv)
    try:
        _d(a.as_of)
        _d(a.floor)
    except ValueError:
        print("--as-of и --floor должны быть датами YYYY-MM-DD")
        return 2
    tickers = _tickers(a.tickers) or default_tickers(a.quarterly_dir, a.releases_dir)
    if not tickers:
        print("нет тикеров: --tickers пуст и в %s нет тикеров, отсутствующих в %s" % (a.quarterly_dir, a.releases_dir))
        return 2
    results, got = [], 0
    if a.coverage_only:
        missing = [t for t in tickers if not os.path.exists(_out_path(a.out_dir, t, a.as_of))]
        if missing:     # неполная сводка не пишется: пропуск компании был бы молчаливым
            print("нет файлов: %s -- сводка не записана" % ", ".join(missing))
            return 4
        for t in tickers:
            with open(_out_path(a.out_dir, t, a.as_of), encoding="utf-8") as f:
                results.append((t, json.load(f)))
    else:
        if deps is None:
            if not os.environ.get("SEC_USER_AGENT"):
                print("SEC_USER_AGENT не задан: запросы в SEC без настоящего User-Agent не отправляем")
                return 2
            deps = R._live_deps()
        os.makedirs(a.out_dir, exist_ok=True)
        for t in tickers:
            try:
                m = build_company(t, a.as_of, a.floor, deps)
            except Exception as e:      # сбой одной компании не останавливает остальные
                m = {"ticker": t, "as_of": a.as_of, "quarters": [], "quarter_gaps": [], "refusals": [],
                     "company_refusal": {"reason": "внутренняя ошибка: %s" % str(e)[:120]}}
            with open(_out_path(a.out_dir, t, a.as_of), "w", encoding="utf-8") as f:
                json.dump(m, f, ensure_ascii=False, indent=1)
            results.append((t, m))
    got = sum(1 for _t, m in results if not m.get("company_refusal"))
    rows = []
    for t, m in results:
        q = _load_quarterly(_quarterly_path(a.quarterly_dir, t, a.quarterly_as_of))
        if q is None:
            rows.append((t, m, None, None, True))
        else:
            g, s = revenue_gaps(m, q)
            rows.append((t, m, g, s, False))
    if a.compare_with:
        bad = 0
        for t, m in results:
            p = os.path.join(a.compare_with, "%s_releases_%s.json" % (t, a.quarterly_as_of))
            if not os.path.exists(p):
                print("%s: нет файла releases_long -- не сравнено" % t)
                bad += 1
                continue
            with open(p, encoding="utf-8") as f:
                n, diff = compare_with_releases(m, json.load(f), a.floor)
            print("%s: сравнено кварталов %d, расхождений %d" % (t, n, len(diff)))
            for d in diff:
                print("   %s: releases_long=%s release_dates=%s (%s)" % (d["period_end"], d["releases_long"], d["release_dates"], d["why"]))
            bad += len(diff)
        return 0 if not bad else 1
    with open(os.path.join(a.out_dir, "COVERAGE_%s.md" % a.as_of), "w", encoding="utf-8") as f:
        f.write(coverage_md(a.as_of, rows))
    print("компаний получено: %d из %d" % (got, len(results)))
    return 0 if got else 4


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
