#!/usr/bin/env python3
"""Живой отчёт (#956, PR 2): прогон по всем компаниям config/watchlist.csv рабочим расчётом (valuation.compute) дважды на одних и тех же живых входах:
  «было»  -- правило дополнения 3 выключено (как в main: ключей addendum3/eps_input во входах нет);
  «стало» -- правило включено (замок задан временным каталогом с файлом-заглушкой; настоящего закона в репозитории нет, его sha256 в отчёте -- sha заглушки).
Сеть: SEC (User-Agent из env SEC_USER_AGENT) и Tiingo (токен из env TIINGO_TOKEN). Ничего не пишет в репозиторий, кроме --out. Выводов о правиле не делает.

  python3 tools/eps_input_report.py --live [--as-of YYYY-MM-DD] [--out FILE]
"""
import csv
import datetime as dt
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import valuation as VAL  # noqa: E402
import valuation_gather as G  # noqa: E402
import valuation_v4 as V  # noqa: E402

NO_ROOT = os.path.join(tempfile.gettempdir(), "consilium_eps_input_report_no_file_root")
NONE_MARK = "—"
CH_ANSWER, CH_NUMBERS, CH_SAME, CH_NO_PRICE = "answer", "numbers", "same", "no_price"


def _fmt(x, nd=4):
    return NONE_MARK if x is None else ("%.*f" % (nd, x)).replace(".", ",")


def _money(x):
    return NONE_MARK if x is None else format(x, ",.0f").replace(",", " ")


def snap(R):
    """Что сравниваем «было/стало»: ответ, движок, оценка, цена покупки, 1.3 -- прямо из выхода расчёта."""
    st = R.get("steps") or {}
    sc = R.get("shares_check") or {}
    ek = sc.get("printed_eps") if isinstance(sc.get("printed_eps"), dict) else None
    return {"answer": R.get("answer_text") or R.get("answer"), "status": R.get("status"), "engine": R.get("engine"),
            "refusal": (R.get("refusal") or {}).get("reason"), "refusal_code": (R.get("refusal") or {}).get("refused"), "V": st.get("V"), "buy": st.get("buy_price"),
            "e0": st.get("E0"), "g": (st.get("g") or {}).get("g") if isinstance(st.get("g"), dict) else None,
            "c13": V.STATE_RU.get(ek["state"]) if ek else None,
            "c13_years": [(y.get("end"), y.get("ratio"), y.get("checked"), y.get("why")) for y in (ek or {}).get("years", [])]}


def classify(a, b):
    """«Ответ, движок, оценка или цена покупки» изменились -> answer при смене ответа/движка; numbers -- только оценка/цена покупки; иначе same.
    Смена текста отказа при том же ответе -- тоже смена ответа (числа были/стали не сравнимы)."""
    if a.get("refusal_code") == "NO_PRICES" or b.get("refusal_code") == "NO_PRICES":
        return CH_NO_PRICE       # цен нет -- расчёт не состоялся ни «было», ни «стало»: сравнивать нечего, это не «ничего не изменилось»
    if a["answer"] != b["answer"] or a["engine"] != b["engine"] or a["refusal"] != b["refusal"]:
        return CH_ANSWER
    if a["V"] != b["V"] or a["buy"] != b["buy"] or a["e0"] != b["e0"]:
        return CH_NUMBERS
    return CH_SAME


def fetch(ticker, as_of, token, cache=None):
    """С кэшем (--cache DIR): ответ источника, однажды полученный, второй раз не запрашивается (лимит Tiingo); недополученное (нет цен) в кэш не кладётся."""
    path = os.path.join(cache, "%s_%s.json" % (ticker, as_of)) if cache else None
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            c = json.load(fh)
        c["rows"] = {k: tuple(v) for k, v in c["rows"].items()}
        accn = G.year_ends(c["facts"], as_of)[1] if c.get("facts") else None
        c["inst"] = G.parse_instance(c["inst_text"], accn) if c.get("inst_text") and accn else None
        print("%s: из кэша" % ticker)
        return c
    parts = _fetch_live(ticker, as_of, token)
    if path and parts["facts"] and parts["rows"] and parts["exch"]:
        os.makedirs(cache, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(dict(parts, inst=None, inst_text=parts.get("inst_text")), fh)
    return parts


def _fetch_live(ticker, as_of, token):
    """Живые входы одной компании (как G.live_inputs, но сырые части возвращаются, чтобы собрать входы дважды)."""
    micro = os.path.join(ROOT, sorted(d for d in os.listdir(ROOT) if d.startswith("CONSILIUM_REPO_v4_2_"))[-1], "microservice")
    if micro not in sys.path:
        sys.path.insert(0, micro)
    import edgar_facts as ef
    try:
        rows, exch = G.tiingo_rows(ticker, token, as_of), G.tiingo_exchange(ticker, token)
    except Exception as e:
        rows, exch = {}, ""
        print("%s: Tiingo недоступен: %s" % (ticker, e))
    facts = subs = inst = cik = inst_text = None
    try:
        cik = ef._resolve_cik(ticker)
        if cik:
            facts = ef._companyfacts(cik)
            subs = ef._get("https://data.sec.gov/submissions/CIK%s.json" % cik)
    except Exception as e:
        print("%s: SEC недоступен: %s" % (ticker, str(e)[:160]))
    if cik and facts and V.addendum2_on(G.addendum2_info()):
        _, accn, _ = G.year_ends(facts, as_of)
        try:
            x = G.fetch_instance(cik, accn, ef) if accn else None
            inst, inst_text = (G.parse_instance(x, accn) if x else None), x
        except Exception as e:
            print("%s: экземпляр XBRL %s недоступен: %s" % (ticker, accn, str(e)[:120]))
    print("%s: CIK %s, companyfacts %s, цен %d" % (ticker, cik, "получен" if facts else "НЕ получен", len(rows)))
    return {"facts": facts, "subs": subs, "rows": rows, "exch": exch, "inst": inst, "inst_text": inst_text}


def run_pair(ticker, as_of, parts, on_info):
    kw = dict(cover_instance=parts["inst"])
    I0 = G.build_inputs(ticker, as_of, parts["facts"], parts["subs"], parts["rows"], parts["exch"], addendum3=G.addendum3_info(root=NO_ROOT), **kw)
    I1 = G.build_inputs(ticker, as_of, parts["facts"], parts["subs"], parts["rows"], parts["exch"], addendum3=on_info, **kw)
    assert "addendum3" not in I0 and "eps_input" not in I0
    return VAL.compute(I0), VAL.compute(I1), I1


def tickers():
    with open(os.path.join(ROOT, "config", "watchlist.csv"), encoding="utf-8") as fh:
        return [r["ticker"].strip() for r in csv.DictReader(fh) if r.get("ticker", "").strip()]


def c13_text(s):
    if s["c13"] is None:
        return "не выполнялась (расчёт остановлен раньше или входов нет)"
    ys = "; ".join("%s: %s" % ((e or "?")[:4], ("%s" % _fmt(r)) if chk else "не проверен (%s)" % (why or "причина не названа")) for e, r, chk, why in s["c13_years"])
    return "%s [%s]" % (s["c13"], ys)


def ans_text(s):
    if s["refusal"] and s["answer"] and s["refusal"] not in s["answer"]:
        return "%s (%s)" % (s["answer"], s["refusal"])
    return s["answer"] or NONE_MARK


def vb(s):
    return "оценка %s / цена покупки %s" % (_fmt(s["V"], 2), _fmt(s["buy"], 2))


def render(cases, meta, commands):
    ch = {k: [c for c in cases if c["class"] == k] for k in (CH_ANSWER, CH_NUMBERS, CH_SAME, CH_NO_PRICE)}
    L = ["# Прибыль на акцию от прибыли для обыкновенных акций — живой отчёт по списку (#956, PR 2)", "",
         "Дата прогона (UTC): %s. Источники: SEC companyfacts и XBRL-экземпляры (живьём), цены Tiingo. Код: ветка PR #958 (`claude/eps-input-addendum3-code`), коммит %s. "
         "Закона дополнения 3 нет; «стало» — расчёт с правилом П-1…П-5, включённым замком по файлу-заглушке (sha256 заглушки %s, не закона). Только факты; выводов о правиле здесь нет." % (
             meta["date"], meta["commit"], meta["sha"]), "",
         "## Итог простыми словами", "",
         "Компаний в списке: %d; прогнано: %d; без входов: %d." % (meta["n_list"], len(cases), meta["n_list"] - len(cases)), ""]
    L.append("**Изменился ответ, движок или причина отказа (%d):**" % len(ch[CH_ANSWER]))
    L += ["- %s: ответ «%s» → «%s»; движок %s → %s; %s → %s" % (c["t"], ans_text(c["a"]), ans_text(c["b"]), c["a"]["engine"] or NONE_MARK, c["b"]["engine"] or NONE_MARK, vb(c["a"]), vb(c["b"]))
          for c in ch[CH_ANSWER]] or ["- таких нет"]
    L += ["", "**Изменились только числа, ответ тот же (%d):**" % len(ch[CH_NUMBERS])]
    L += ["- %s (%s): %s → %s; прибыль на акцию в основе (E0) %s → %s" % (c["t"], ans_text(c["b"]), vb(c["a"]), vb(c["b"]), _fmt(c["a"]["e0"]), _fmt(c["b"]["e0"])) for c in ch[CH_NUMBERS]] or ["- таких нет"]
    L += ["", "**Ничего не изменилось (%d):** %s" % (len(ch[CH_SAME]), ", ".join(c["t"] for c in ch[CH_SAME]) or "таких нет"), ""]
    L += ["**Расчёт не состоялся: цены закрытия не получены, сравнивать нечего (%d):** %s" % (len(ch[CH_NO_PRICE]), ", ".join(c["t"] for c in ch[CH_NO_PRICE]) or "таких нет"), ""]
    mixed = [c for c in cases if c.get("mixed")]
    L.append("**Источники прибыли по годам разные (П-4) (%d):**" % len(mixed))
    L += ["- %s: %s" % (c["t"], c["mixed"]) for c in mixed] or ["- таких нет"]
    L += ["", "Компании без входов или остановленные до расчёта названы в таблице с причиной.", "",
          "## Таблица", "",
          "| Компания | Движок было → стало | Ответ было → стало | Оценка / цена покупки было → стало | Проверка 1.3 было → стало (отношения по годам) |",
          "|---|---|---|---|---|"]
    for c in cases:
        a, b = c["a"], c["b"]
        L.append("| %s | %s → %s | %s → %s | %s → %s | %s → %s |" % (c["t"], a["engine"] or NONE_MARK, b["engine"] or NONE_MARK, ans_text(a), ans_text(b), vb(a), vb(b), c13_text(a), c13_text(b)))
    L += ["", "## Источник прибыли на акцию по годам (все годы истории; «было» везде — чистая прибыль)", "",
          "Тег чистой прибыли: `us-gaap:NetIncomeLoss` (если нет — `ProfitLoss`), в таблице значение и документ ряда; тег «для обыкновенных акций»: `%s`, только из документа числа акций года." % V.EPS_TAG_COMMON, "",
          "| Компания | ФГ | Источник стало | Документ числа акций | Чистая прибыль (документ) | Прибыль для обыкновенных акций | Причина, если взята чистая прибыль |", "|---|---|---|---|---|---|---|"]
    for c in cases:
        for y in c["years"]:
            if not y.get("end"):
                continue
            L.append("| %s | %s | %s | %s | %s (%s) | %s | %s |" % (
                c["t"], y["end"], V.EPS_SRC_RU[y["source"]], y.get("accn") or NONE_MARK, _money(y.get("net_income")), y.get("net_income_accn") or "документ не назван",
                _money(y.get("common_diluted")) if y["source"] == V.EPS_SRC_COMMON else NONE_MARK, y.get("reason") or NONE_MARK))
    L += ["", "## Компании без расчёта", ""]
    L += ["- %s: %s" % (t, why) for t, why in meta["skipped"]] or ["- таких нет"]
    L += ["", "## Команды и вывод", "", "```", commands.rstrip(), "```", ""]
    return "\n".join(L)


def main(argv):
    def opt(n):
        return argv[argv.index(n) + 1] if n in argv else None
    if "--live" not in argv:
        print("нужен --live", file=sys.stderr)
        return 2
    as_of, out = opt("--as-of") or dt.datetime.now(dt.timezone.utc).date().isoformat(), opt("--out")
    token = os.environ.get("TIINGO_TOKEN")
    if not token or not os.environ.get("SEC_USER_AGENT"):
        print("нужны TIINGO_TOKEN и SEC_USER_AGENT в окружении", file=sys.stderr)
        return 2
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "mailbox"))
    with open(os.path.join(d, V.ADDENDUM3_FILE), "w", encoding="utf-8") as fh:
        fh.write("файл-заглушка для прогона отчёта #956: закона дополнения 3 нет\n")
    on_info = G.addendum3_info(root=d)
    wl = tickers()
    cases, skipped = [], []
    for t in wl:
        parts = fetch(t, as_of, token, opt("--cache"))
        if not parts["facts"]:
            skipped.append((t, "отчётность SEC не получена (companyfacts)"))
            continue
        R0, R1, I1 = run_pair(t, as_of, parts, on_info)
        a, b = snap(R0), snap(R1)
        e = R1.get("eps_input") or {}
        cases.append({"t": t, "a": a, "b": b, "class": classify(a, b), "years": e.get("years") or [], "mixed": e.get("mixed_line")})
        print("%s: было «%s», стало «%s»" % (t, ans_text(a), ans_text(b)))
    commit = os.popen("git -C %s rev-parse --short HEAD" % ROOT).read().strip()
    meta = {"date": as_of, "commit": commit, "sha": on_info["sha256"], "n_list": len(wl), "skipped": skipped}
    log = "\n".join(open(opt("--log")).read().splitlines()) if opt("--log") else "(вывод консоли — в описании PR)"
    text = render(cases, meta, "python3 tools/eps_input_report.py --live --as-of %s --out %s\n%s" % (as_of, out or "-", log))
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text)
        print("записано: %s" % out)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
