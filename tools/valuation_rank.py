#!/usr/bin/env python3
"""Место в списке (п. 3.7 закона редакции 4): команда поверх valuation_v4.rank_list.

    python3 tools/valuation_rank.py --dir DIR --as-of YYYY-MM-DD [--ticker T] [--markdown ПУТЬ]

Вход -- папка с машинными выходами <T>_<дата>_valuation.json и <T>_<дата_время>_facts_valuation.json; вложенные папки обходятся
(Reports/base/<T>/...). --markdown ПУТЬ записывает таблицу списка для человека. Берётся новейший расчёт каждой компании не позже дня расчёта; расчёты
старше 30 дней в упорядочивание не входят (толкование архитектора к п. 3.7, п. 2.13). Это справка, не совет.
Коды: 0 -- место напечатано (или таблица); 4 -- не посчитано (названная причина); 2 -- ошибка запуска.
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import valuation_v4 as V  # noqa: E402


VALUATION_NAME = re.compile(r"^(?P<t>[A-Za-z0-9.\-]+)_\d[0-9\-_:TZ]*?_(?:facts_)?valuation\.json$")   # дата или дата_время -- как есть
STAMP = re.compile(r"^(?P<s>\d{4}-\d{2}-\d{2}(?:_\d{4})?)_(?:facts_)?valuation\.json$")   # отметка в имени после тикера: дата или дата_ЧЧММ -- порядок файлов считается только по ней
LATER_REASON = "не вошла: расчёт новее дня списка"
STAMP_REASON = "не вошла: в имени файла нет отметки даты (ГГГГ-ММ-ДД или ГГГГ-ММ-ДД_ЧЧММ), порядок файлов неизвестен: "
MD_TOP = "Справка, не совет. Правила не проверены на истории"


def valuation_files(path):
    """Все файлы оценки в папке и во вложенных: <T>_<дата>_valuation.json и <T>_<дата_время>_facts_valuation.json. -> [(тикер из имени, путь)]."""
    out = []
    for root, dirs, files in os.walk(path):
        dirs.sort()
        for name in sorted(files):
            m = VALUATION_NAME.match(name)
            if m:
                out.append((m.group("t").upper(), os.path.join(root, name)))
    return out


def scan_dir(path, as_of, root=None):
    """-> (записи для списка, [{ticker, reason}] -- файлы, из которых записи нет). Берётся новейший расчёт каждой компании.
    Причина «не вошла» -- по новейшему файлу компании (по отметке даты в имени), а не по первому встреченному: старый файл (до дополнения 2)
    не перекрывает настоящую причину остановки в новом. Файл новее дня списка причину не перекрывает, пока есть иная."""
    best, bad = {}, {}

    def note(t, f, reason, later=False):
        sm = STAMP.match(os.path.basename(f)[len(t) + 1:])      # имя после «<тикер>_»; регистр тикера в имени не важен
        stamp = (0 if later else 1, sm.group("s") if sm else "")        # файл «новее дня списка» -- самая слабая причина; среди прочих побеждает новейшая отметка
        if t not in bad or stamp > bad[t][0]:
            bad[t] = (stamp, reason)

    for t, f in valuation_files(path):
        if not STAMP.match(os.path.basename(f)[len(t) + 1:]):    # порядок «новейший файл» без отметки не определить: названный отказ, не молчаливый порядок; файл в места не входит
            bad[t] = ((2, ""), STAMP_REASON + os.path.basename(f))
            continue
        try:
            with open(f, encoding="utf-8") as fh:
                R = json.load(fh)
        except (OSError, ValueError):
            note(t, f, "не вошла: файл расчёта не читается")
            continue
        if isinstance(R, dict) and V.is_old_form_output(R, root):      # файл дополнения 2 есть, а выход читал по-старому: в места не входит, причина названа
            note(t, f, V.SHARES_OLD_FORM_REASON)
            continue
        rec = R.get("rank_record") if isinstance(R, dict) else None
        if not isinstance(rec, dict) or not rec.get("ticker"):
            stop = ((R.get("shares_check") or {}).get("stop") or {}).get("reason") if isinstance(R, dict) else None
            if isinstance(stop, str) and stop:         # п. 1.5: расчёт остановлен проверкой числа акций -- причина доезжает и без записи для списка
                note(t, f, V.shares_stop_excluded_reason(stop))
            else:
                ref = R.get("refusal") if isinstance(R, dict) else None
                why = ref.get("reason") if isinstance(ref, dict) and ref.get("refused") not in V.SHARES_REFUSALS else None     # остановка до проверок: настоящая причина выхода
                if isinstance(why, str) and why:
                    note(t, f, "не вошла: в файле расчёта нет записи для списка (расчёт не выполнен): " + (why[len("не рассчитано: "):] if why.startswith("не рассчитано: ") else why))
                else:
                    note(t, f, "не вошла: в файле расчёта нет записи для списка (расчёт не выполнен)")
            continue
        if str(rec.get("calc_date") or "") > as_of:           # не молча: файл назван в «не вошли», если у компании нет более раннего расчёта
            note(t, f, LATER_REASON, later=True)
            continue
        cur = best.get(rec["ticker"])
        if cur is None or rec["calc_date"] > cur["calc_date"]:
            best[rec["ticker"]] = rec
    missing = [{"ticker": t, "reason": bad[t][1]} for t in sorted(bad) if t not in best]
    return [best[t] for t in sorted(best)], missing


def records_from_dir(path, as_of, root=None):
    return scan_dir(path, as_of, root)[0]


def _pc(x):
    return ("%.1f %%" % (x * 100)).replace(".", ",")


def excluded_items(ranking, missing):
    """«Не вошли» -- ОДНА функция для консоли и для --markdown: [(тикер, причина)] по тикеру. Тикера нет -- «(тикер не назван)», не None."""
    items = [(x.get("ticker") or "(тикер не назван)", x.get("reason") or "причина не названа") for x in list(ranking["excluded"]) + list(missing)]
    return sorted(items)


def reserve_cell(x):
    """Ячейка таблицы: «место посчитано с запасом» и причины (пометки Денег, затем Долга; базис долга «до вычета дисконта» -- среди них); нет пометок -- «—»."""
    if x.get("marks") is None:
        return V.MARKS_UNDEFINED    # в записи нет поля marks (расчёт до дополнения 1) -- это не «пометок нет»
    t = V.mark_texts(x.get("marks"))
    return "%s: %s" % (V.RESERVE_PLACE, "; ".join(t)) if t else "—"


def markdown_table(ranking, recs, missing, as_of):
    """Таблица списка для человека: место · компания · доходность прибыли · отдача на капитал · дата расчёта; ниже -- кто не вошёл и почему."""
    dates = {r["ticker"]: r.get("calc_date") for r in recs}
    L = [MD_TOP, "", "# Место в списке на %s" % as_of, ""]
    if ranking["ranked"]:
        L += ["| Место | Компания | Доходность прибыли | Отдача на капитал | Дата расчёта | Пометки (п. 3.0 дополнения 1) |", "|---|---|---|---|---|---|"]
        for x in ranking["ranked"]:
            L.append("| %d | %s | %s | %s | %s | %s |" % (x["place"], x["ticker"], _pc(x["earn_yield"]), _pc(x["k1"]), dates.get(x["ticker"]) or "—",
                                                       reserve_cell(x)))
    else:
        L.append(V.NO_RANK_LINE)
    excl = excluded_items(ranking, missing)
    L += ["", "## Не вошли в упорядочивание", ""]
    L += ["- %s: %s" % x for x in excl] if excl else ["- таких нет"]
    return "\n".join(L) + "\n"


def main(argv=None, root=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", required=True)
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--ticker")
    ap.add_argument("--markdown", help="записать таблицу списка для человека в этот файл")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code not in (0, None) else 0
    recs, missing = scan_dir(a.dir, a.as_of, root) if os.path.isdir(a.dir) else ([], [])
    r = V.rank_list(recs, a.as_of) if recs else {"ranked": [], "excluded": [], "M": 0}
    if a.markdown:
        with open(a.markdown, "w", encoding="utf-8") as fh:
            fh.write(markdown_table(r, recs, missing, a.as_of))
    if not recs:
        print(V.NO_RANK_LINE)
        for x in excluded_items(r, missing):
            print("— %s: %s" % x)
        return 4
    if a.ticker:
        t = a.ticker.upper()
        fy = next((x.get("fy_end") for x in recs if x["ticker"] == t), None)
        line = V.place_line(r, t, (fy or "")[:4] or "?")
        print(line)
        return 0 if any(x["ticker"] == t for x in r["ranked"]) else 4
    for x in r["ranked"]:
        print("%d. %s (доходность прибыли %.1f %%, отдача на капитал %.1f %%)%s" % (x["place"], x["ticker"], x["earn_yield"] * 100, x["k1"] * 100,
                                                                              "; " + V.MARKS_UNDEFINED if x.get("marks") is None else V.reserve_suffix(x.get("marks"))))
    for x in excluded_items(r, missing):
        print("— %s: %s" % x)
    return 0


if __name__ == "__main__":
    sys.exit(main())
