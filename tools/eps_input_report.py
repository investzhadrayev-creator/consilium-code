#!/usr/bin/env python3
"""Живой отчёт (#956, PR 2): прибыль на акцию от «прибыли для обыкновенных акций» (проект дополнения 3) против main, по всем компаниям config/watchlist.csv.

ИЗМЕРЕНИЕ: ничего не публикует и не пишет в базу, правил не меняет, ожиданий и выводов о правиле не печатает.
Требует код дополнения 3 в main (valuation_v4.ADDENDUM3_FILE, valuation_gather.eps_numerator_inputs) и файл закона; нет -- отказ по имени, отчёта нет.

«Было» -- расчёт tools/valuation.py по живым входам БЕЗ ключей дополнения 3 (addendum3, eps_numerator): расчёт до дополнения.
«Стало» -- рабочий расчёт main как есть: файл закона лежит в репозитории, замок и числитель приходят во входах от valuation_gather.
Входы одни на оба расчёта: SEC (User-Agent из env SEC_USER_AGENT) и Tiingo (env TIINGO_TOKEN) читаются один раз на компанию.

  SEC_USER_AGENT=... TIINGO_TOKEN=... python3 tools/eps_input_report.py --as-of YYYY-MM-DD --out FILE [ТИКЕР ...]
Без тикеров -- все строки config/watchlist.csv.
"""
import copy
import csv
import datetime as dt
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

WATCHLIST = os.path.join(ROOT, "config", "watchlist.csv")
LABELS = {"BUY": "Покупать", "WAIT": "Ждать", "DONT_BUY": "Не покупать", "NOT_COMPUTED": "Не рассчитано"}
OUT_OF_RULES_CODES = ("FINANCIAL",)


def num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x


def f2(x):
    return ("%.2f" % x).replace(".", ",") if num(x) else "нет"


def f4(x):
    return ("%.4f" % x).replace(".", ",") if num(x) else "нет"


def big(x):
    return ("{:,.0f}".format(x).replace(",", " ")) if num(x) else "нет"


def label(R):
    """Слово ответа: «Покупать» / «Ждать» / «Не покупать» / «Не рассчитано» / «вне правил» (финансовая компания) / спекулятивные слова как в расчёте."""
    if not isinstance(R, dict):
        return "нет расчёта"
    ref = R.get("refusal") or {}
    if R.get("answer") == "NOT_COMPUTED":
        if ref.get("refused") in OUT_OF_RULES_CODES:
            return "вне правил"
        return "Не рассчитано"
    return LABELS.get(R.get("answer")) or R.get("answer_text") or str(R.get("answer"))


def reason(R):
    ref = (R or {}).get("refusal") or {}
    return ("%s: %s" % (ref.get("refused"), ref.get("reason"))) if ref else None


def summarize(R):
    """Из выхода расчёта -- только то, что печатается в отчёте. Чего нет -- None (не ноль)."""
    if not isinstance(R, dict):
        return {"label": "нет расчёта", "engine": None, "value": None, "buy": None, "reason": None, "check13": None, "ratios": [], "answer": None}
    st = R.get("steps") or {}
    sc = R.get("shares_check") or {}
    ek = sc.get("printed_eps") if isinstance(sc, dict) else None
    ratios = []
    for y in (ek or {}).get("years") or []:
        ratios.append({"end": y.get("end"), "ratio": y.get("ratio") if y.get("checked") else None, "checked": bool(y.get("checked")), "why": y.get("why")})
    return {"label": label(R), "answer": R.get("answer"), "engine": R.get("engine"), "value": st.get("V") if num(st.get("V")) else None,
            "buy": st.get("buy_price") if num(st.get("buy_price")) else None, "reason": reason(R),
            "check13": (ek or {}).get("state") if sc.get("applies") else None, "ratios": ratios,
            "fy_end": R.get("fy_end"), "data_accn": (R.get("inputs") or {}).get("data_accn"),
            "price": ((R.get("inputs") or {}).get("price") or {})}


def classify(b, a):
    """-> 'answer' | 'numbers' | 'same'. Ответ/движок разные -- 'answer'; ответ тот же, оценка или цена покупки другие -- 'numbers'."""
    if b["label"] != a["label"] or b["engine"] != a["engine"]:
        return "answer"
    if b["value"] != a["value"] or b["buy"] != a["buy"]:
        return "numbers"
    return "same"


def sources_of(R):
    """Источники прибыли по годам из блока eps_input выхода «стало». -> (годы, предупреждение П-4 | None)."""
    ei = (R or {}).get("eps_input") if isinstance(R, dict) else None
    if not ei:
        return [], None
    return ei.get("years") or [], ei.get("mixed_warning")


def check13_changed(b, a):
    """Отношения проверки 1.3 «было» и «стало» различаются (состояние, проверенность или значение отношения по году). Ответ, движок, оценка и цена покупки здесь уже одинаковы."""
    def key(s):
        return (s["check13"], [(r["end"], r["checked"], r["ratio"]) for r in s["ratios"]])
    return key(b) != key(a)


def lines_cell(y):
    """Значения строк «для обыкновенных акций» года: разводнённая и базовая, каждая подписана; нет ни одной -- «—»."""
    parts = [("%s: %s" % (name, ", ".join(big(v) for v in y.get(k)))) for k, name in (("common_values", "разводнённая"), ("common_basic_values", "базовая")) if y.get(k)]
    return "; ".join(parts) or "—"


def cell_ans(s):
    t = s["label"]
    if s["label"] == "Не рассчитано" and s["reason"]:
        t += " (%s)" % s["reason"]
    return t


def cell_vb(s):
    return "оценка %s / цена покупки %s" % (f2(s["value"]), f2(s["buy"])) if (s["value"] is not None or s["buy"] is not None) else "оценки нет"


def cell_13(s):
    if s["check13"] is None:
        return "не выполнялась"
    return "%s (%s)" % ({"passed": "пройдена", "failed": "не пройдена", "not_run": "не выполнена"}.get(s["check13"], s["check13"]),
                        "; ".join("%s: %s" % ((r["end"] or "?")[:4], f4(r["ratio"]) if r["checked"] else "не проверен") for r in s["ratios"]))


def render(rows, meta):
    """rows: [{"ticker", "role", "before", "after", "years", "mixed", "error"}] (before/after -- summarize). -> текст отчёта."""
    ans, nums, same, mixed, errs, inc = [], [], [], [], [], []
    for r in rows:
        if r.get("error"):
            errs.append(r)
            continue
        if r.get("mixed"):
            mixed.append(r)
        if r.get("incomplete"):
            inc.append(r)
            continue
        k = classify(r["before"], r["after"])
        {"answer": ans, "numbers": nums, "same": same}[k].append(r)
    L = ["# Прибыль на акцию от прибыли для обыкновенных акций — живой отчёт по списку (карточка #956)", "",
         "Дата прогона (UTC): %s. Расчётная дата: %s. Код правила: %s." % (meta["run_utc"], meta["as_of"], meta["code"]),
         "Только факты с выхода инструментов; правило не оценивается. Дополнение 3 включено так, как включает его рабочий расчёт (файл закона лежит в репозитории). "
         "«Было» — тот же расчёт по тем же живым входам без ключей дополнения 3; «стало» — рабочий расчёт main с дополнением 3.", "", "## Итог простыми словами", "",
         "Компаний в списке: %d; сравнение «было / стало» проведено: %d; остановлено до оценки из-за цены, сравнения нет: %d; не прочитано (названа причина): %d." % (
             len(rows), len(rows) - len(errs) - len(inc), len(inc), len(errs)), ""]
    L.append("**Изменился ответ (или движок):** %d" % len(ans))
    for r in ans:
        b, a = r["before"], r["after"]
        L.append("- %s: ответ %s → %s; движок %s → %s; %s → %s" % (r["ticker"], cell_ans(b), cell_ans(a), b["engine"] or "нет", a["engine"] or "нет", cell_vb(b), cell_vb(a)))
    L += ["", "**Ответ тот же, изменились только числа (оценка, цена покупки):** %d" % len(nums)]
    for r in nums:
        b, a = r["before"], r["after"]
        L.append("- %s (%s): оценка %s → %s; цена покупки %s → %s" % (r["ticker"], b["label"], f2(b["value"]), f2(a["value"]), f2(b["buy"]), f2(a["buy"])))
    L += ["", "**Ответ, движок, оценка и цена покупки не изменились:** %d" % len(same), ("- " + ", ".join(r["ticker"] for r in same)) if same else "- таких нет"]
    only13 = [r for r in same if check13_changed(r["before"], r["after"])]
    L += ["", "**Из них изменились только отношения проверки 1.3:** %d" % len(only13)]
    for r in only13:
        L.append("- %s: проверка 1.3 было %s → стало %s" % (r["ticker"], cell_13(r["before"]), cell_13(r["after"])))
    if not only13:
        L.append("- таких нет")
    L += ["", "**Источники прибыли в годах расчёта разные (П-4):** %d" % len(mixed)]
    for r in mixed:
        L.append("- %s: %s" % (r["ticker"], r["mixed"]))
    if not mixed:
        L.append("- таких нет")
    if inc:
        L += ["", "**Расчёт остановлен до оценки (цена не получена), сравнения ответов нет — источники прибыли по годам ниже напечатаны:** %d" % len(inc)]
        for r in inc:
            L.append("- %s: %s" % (r["ticker"], r["incomplete"]))
    if errs:
        L += ["", "**Не прочитано / не рассчитано в одном из режимов:**"]
        for r in errs:
            L.append("- %s (%s): %s" % (r["ticker"], r.get("role") or "роль не названа", r["error"]))
    L += ["", "## Таблица", "",
          "| Компания | Движок было / стало | Ответ было / стало | Оценка и цена покупки было / стало | Проверка 1.3 было | Проверка 1.3 стало |", "|---|---|---|---|---|---|"]
    for r in rows:
        if r.get("error") or r.get("incomplete"):
            L.append("| %s | — | — | %s | — | — |" % (r["ticker"], r.get("error") or "цена не получена, сравнения нет"))
            continue
        b, a = r["before"], r["after"]
        L.append("| %s | %s / %s | %s / %s | %s / %s | %s | %s |" % (r["ticker"], b["engine"] or "нет", a["engine"] or "нет", cell_ans(b), cell_ans(a),
                                                                      cell_vb(b), cell_vb(a), cell_13(b), cell_13(a)))
    L += ["", "## Источник прибыли по годам (все годы истории)", "",
          "Три источника по порядку: «прибыль для обыкновенных акций (разводнённый расчёт)» — строка `us-gaap:NetIncomeLossAvailableToCommonStockholdersDiluted` из документа числа акций года; "
          "«прибыль для обыкновенных акций (базовая)» — строка `us-gaap:NetIncomeLossAvailableToCommonStockholdersBasic`, если первой нет; "
          "«чистая прибыль» — `us-gaap:NetIncomeLoss` / `ProfitLoss`, если нет обеих. «Не прочитано» — строка напечатана несколькими разными значениями: числителя года нет, причина в последнем столбце, "
          "на другую строку и на чистую прибыль расчёт не переходит. Столбец «В расчёте» — поле `used` рабочего расчёта (инструмент его не вычисляет): «нет» — год вне окна, которое расчёт читает (`window_years` — 3 года, у движка А 6), или прибыль на акцию года не посчитана («не участвует в расчёте»).", ""]
    for r in rows:
        if r.get("error"):
            continue
        L += ["### %s" % r["ticker"], "", "| ФГ | Источник | Значение, USD | Тег | Документ (accession) | В расчёте | Чистая прибыль рядом | Значения строки «для обыкновенных» | Причина |", "|---|---|---|---|---|---|---|---|---|"]
        for y in r["years"]:
            if y.get("source") is None:
                L.append("| %s | не прочитано | нет | нет | нет | нет | нет | нет | %s |" % (y.get("end") or "?", y.get("why") or "причина не записана"))
                continue
            L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                y["end"], y.get("source_ru"), big(y.get("value")), y.get("tag") or "нет", y.get("accn") or "нет", ("да" if y["used"] else "нет") if isinstance(y.get("used"), bool) else "поле расчёта не передано",
                ("%s (документ %s)" % (big(y.get("net_income")), y.get("net_income_accn") or "нет")) if (y.get("common_values") or y.get("common_basic_values")) else "—",
                lines_cell(y), y.get("why") or "—"))
        if r.get("mixed"):
            L += ["", "Предупреждение П-4: " + r["mixed"]]
        L.append("")
    L += ["## Происхождение чисел", "",
          "Оценка и цена покупки — выход `tools/valuation.py` (функция compute) по входам: годовой 10-K SEC (accession ниже), цена Tiingo на расчётную дату. Числа прибыли на акцию — из таблицы выше.", "",
          "| Компания | ФГ | Документ расчёта (accession) | Цена, USD | Источник и дата цены |", "|---|---|---|---|---|"]
    for r in rows:
        if r.get("error"):
            continue
        a = r["after"]
        p = a.get("price") or {}
        L.append("| %s | %s | %s | %s | %s |" % (r["ticker"], a.get("fy_end") or "нет", a.get("data_accn") or "нет", f2(p.get("value")) if "value" in p else "нет",
                                                 ("%s, %s" % (p.get("source"), p.get("date"))) if "value" in p else (p.get("reason") or "нет")))
    L += ["", "## Команды и вывод", "", "```", meta.get("commands", "").rstrip(), "```", "", "```", meta.get("output", "").rstrip(), "```", ""]
    return "\n".join(L)


# ----------------------------------------------------------------------------- живая часть

def tickers_from_watchlist(path=WATCHLIST):
    with open(path, encoding="utf-8") as fh:
        return [(r["ticker"].strip(), (r.get("role") or "").strip()) for r in csv.DictReader(fh) if r.get("ticker", "").strip()]


def run_company(ticker, as_of, token, VAL, G, V):
    """-> {"before", "after", "years", "mixed", "window"} | {"error"}. Входы читаются один раз.
    «Стало» -- рабочий расчёт main как есть (замок дополнения 3 и числитель приходят во входах от valuation_gather, файл закона лежит в репозитории).
    «Было» -- те же входы без ключей дополнения 3 (addendum3, eps_numerator): расчёт до дополнения."""
    I = G.live_inputs(ticker, as_of, token)
    if not V.addendum3_on(I.get("addendum3")):
        return {"error": "рабочий расчёт не включил дополнение 3 (файла закона нет в репозитории или замок не принят): «стало» не получить, прогон остановлен"}
    J = copy.deepcopy(I)
    for k in ("addendum3", "eps_numerator"):
        J.pop(k, None)
    before = VAL.compute(J)
    after = VAL.compute(copy.deepcopy(I))
    years, mixed = sources_of(after)
    out = {"before": summarize(before), "after": summarize(after), "years": years, "mixed": mixed,
           "window": ((after or {}).get("eps_input") or {}).get("window_years")}
    for k in ("price", "price_currency"):      # остановка по цене: сравнивать ответы нечем, прогон по компании нужно повторить (источник цены недоступен -- не подстановка)
        x = I.get(k)
        if isinstance(x, dict) and "refused" in x and (before.get("refusal") == x or after.get("refusal") == x):
            out["incomplete"] = "расчёт остановлен до оценки: %s (%s): ответ «было / стало» не сравнивается, прогон по компании нужно повторить" % (x.get("reason"), x.get("refused"))
    return out


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("tickers", nargs="*")
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--code", default="не названа", help="что написать в строке «Код правила» (ветка и коммит PR 1)")
    ap.add_argument("--commands", default="")
    ap.add_argument("--state", help="JSON-файл прогона: готовые компании читаются из него, незавершённые (цена не получена) и новые считаются заново")
    a = ap.parse_args(argv)
    token = os.environ.get("TIINGO_TOKEN") or ""
    if not token or not os.environ.get("SEC_USER_AGENT"):
        print("ОТКАЗ: нужны env TIINGO_TOKEN и SEC_USER_AGENT; отчёт НЕ записан.", file=sys.stderr)
        return 2
    import valuation as VAL
    import valuation_gather as G
    import valuation_v4 as V
    if not (hasattr(V, "ADDENDUM3_FILE") and hasattr(G, "eps_numerator_inputs")):
        print("ОТКАЗ: в дереве нет кода PR 1 (замок дополнения 3); отчёт НЕ записан.", file=sys.stderr)
        return 2
    roles = dict(tickers_from_watchlist())
    names = a.tickers or [t for t, _ in tickers_from_watchlist()]
    import json
    saved = {}
    if a.state and os.path.isfile(a.state):
        with open(a.state, encoding="utf-8") as fh:
            saved = json.load(fh)
        if saved.get("as_of") != a.as_of:
            print("ОТКАЗ: файл прогона относится к другой расчётной дате (%s), не %s; отчёт НЕ записан." % (saved.get("as_of"), a.as_of), file=sys.stderr)
            return 2
    done = saved.get("rows", {})
    rows, log = [], []
    for t in names:
        r = done.get(t)
        if r and not r.get("error") and not r.get("incomplete"):
            log.append("%-6s из файла прогона" % t)
        else:
            try:
                r = run_company(t, a.as_of, token, VAL, G, V)
            except Exception as e:                      # любой сбой источника -- именованный отказ строки, не подстановка
                r = {"error": "%s: %s" % (type(e).__name__, str(e)[:160])}
        r.update(ticker=t, role=roles.get(t))
        done[t] = r
        rows.append(r)
        s = r.get("after") or {}
        line = "%-6s %s" % (t, r.get("error") or ("цена не получена, сравнения нет" if r.get("incomplete") else
                                                  "было: %s | стало: %s" % ((r["before"] or {}).get("label")[:40], s.get("label")[:40])))
        log.append(line)
        print(line, flush=True)
    if a.state:
        with open(a.state, "w", encoding="utf-8") as fh:
            json.dump({"as_of": a.as_of, "rows": done}, fh, ensure_ascii=False, indent=1, default=str)
    meta = {"run_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M"), "as_of": a.as_of, "code": a.code, "commands": a.commands,
            "output": "\n".join(log)}
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(render(rows, meta))
    print("записано: %s" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
