#!/usr/bin/env python3
"""Разбор (#951): числитель прибыли на акцию в проверке 1.3. ТОЛЬКО измерение: ни один расчёт этот файл не импортирует, правил не меняет.

Для каждой компании списка, у которой читается годовой 10-K, и каждого из трёх последних ФГ -- таблица:
  напечатанная  -- us-gaap:EarningsPerShareDiluted документа, из которого взято число акций года (как читает проверка 1.3: G.printed_eps);
  делитель      -- разводнённое число акций (как в проверке 1.3: G.series, "shares_diluted");
  А             -- числитель, который проверка 1.3 берёт сейчас (G.series "net_income": NetIncomeLoss, иначе ProfitLoss);
  Б             -- us-gaap:NetIncomeLossAvailableToCommonStockholdersBasic;
  В             -- us-gaap:NetIncomeLossAvailableToCommonStockholdersDiluted.
Граница и правило знака -- те же функции, что в расчёте (V.eps_year_check): [0,90; 1,10], |напечатанная| < 0,05 не проверяется.
Missing != zero != default: нет тега / нет значения в том же документе -- именованный отказ; А вместо Б или В не подставляется.
Числитель Б или В берётся ТОЛЬКО из того же документа (accession), что и число акций года; значение из другого документа не подставляется.

  python3 tools/eps_numerator_report.py --live [--save-dir DIR] [--as-of YYYY-MM-DD] [--out FILE]   (SEC живьём, User-Agent из env SEC_USER_AGENT)
  python3 tools/eps_numerator_report.py --facts-dir DIR [--as-of YYYY-MM-DD] [--out FILE]            (офлайн: DIR/<ТИКЕР>.json)
"""
import csv
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import valuation_gather as G  # noqa: E402
import valuation_v4 as V  # noqa: E402

WATCHLIST = os.path.join(ROOT, "config", "watchlist.csv")
TAG_B = "NetIncomeLossAvailableToCommonStockholdersBasic"
TAG_V = "NetIncomeLossAvailableToCommonStockholdersDiluted"
NUMS = ("A", "B", "V")
LETTER = {"A": "А", "B": "Б", "V": "В"}
PASS, FAIL, NOTCHK = "пройден", "не пройден", "не проверен"


def ref(code, reason):
    return {"refused": code, "reason": reason}


def is_ref(x):
    return isinstance(x, dict) and "refused" in x


def numerator_from_doc(facts, tag, accn, end):
    """Значение числителя Б/В за ФГ end ИЗ ДОКУМЕНТА accn (10-K, период 350–380 дней, USD). Нет -- отказ с причиной; несколько разных -- отказ."""
    rows = G._rows(facts, "us-gaap", tag, "USD")
    if not rows and not G._units(facts, "us-gaap", tag):
        return ref("NO_TAG", "тега us-gaap:%s нет в данных компании" % tag)
    vals = []
    for r in rows:
        if r.get("accn") != accn or r.get("form") != G.ANNUAL_FORM or r.get("end") != end or not r.get("start") or not V.num(r.get("val")):
            continue
        if not G.DURATION_DAYS[0] <= G._days(r["start"], end) <= G.DURATION_DAYS[1]:
            continue
        vals.append(r["val"])
    vals = sorted(set(vals))
    if not vals:
        return ref("NOT_IN_DOC", "тег us-gaap:%s есть у компании, но за ФГ %s в документе %s значения нет" % (tag, end, accn))
    if len(vals) > 1:
        return ref("AMBIGUOUS", "тег us-gaap:%s: за ФГ %s в документе %s несколько разных значений %s" % (tag, end, accn, vals))
    return {"value": vals[0], "tag": "us-gaap:" + tag, "accn": accn, "end": end}


def year_state(chk):
    if not chk.get("checked"):
        return NOTCHK
    return PASS if chk["ok"] else FAIL


def company_state(year_states):
    """Как printed_eps_check: хотя бы один проверенный год не пройден -> не пройдена; проверенных нет -> не выполнена; иначе пройдена."""
    if any(s == FAIL for s in year_states):
        return "не пройдена"
    if all(s == NOTCHK for s in year_states):
        return "не выполнена"
    return "пройдена"


def analyze(ticker, facts, as_of):
    """-> {"ticker", "refused"?, "years": [...], "states": {A,B,V}}. Чистая функция от companyfacts."""
    out = {"ticker": ticker}
    if not isinstance(facts, dict) or "facts" not in facts:
        out["refused"] = ref("NO_FACTS", "companyfacts SEC не получен")
        return out
    ends, data_accn, data_filed = G.year_ends(facts, as_of)
    if not ends or not ends[0]:
        out["refused"] = ref("NO_10K", "в companyfacts нет годовых данных формы 10-K (чистая прибыль и выручка за год не читаются)")
        return out
    out["data_accn"], out["data_filed"] = data_accn, data_filed
    ni_s = G.series(facts, "net_income", ends, as_of)
    sd_s = G.series(facts, "shares_diluted", ends, as_of)
    sb_s = G.series(facts, "shares_basic", ends, as_of)
    for i, e in enumerate(ends):          # то же исключение п. 0.4, что в G.build_inputs: убыточный год без разводнённого -- базовое среднее
        sd, sb, ni = sd_s[i], sb_s[i], ni_s[i]
        if is_ref(sd) and sd.get("refused") == "NOT_READ" and not is_ref(sb) and not is_ref(ni) and ni["value"] <= 0:
            sd_s[i] = dict(sb, note="исключение из п. 0.4: за убыточный год разводнённое число акций не указано, взято базовое среднее")
    years = []
    for i in range(3):
        e = ends[i] if i < len(ends) else None
        y = {"end": e}
        if e is None:
            y["refused"] = ref("ABSENT", "годового отчёта за этот год нет")
            years.append(y)
            continue
        ni, sd = ni_s[i], sd_s[i]
        y["ni_fact"], y["shares_fact"] = ni, sd
        if is_ref(sd):
            y["refused"] = ref("NO_SHARES", "число акций года не прочитано (%s): документ напечатанной величины не определён" % sd.get("reason"))
            years.append(y)
            continue
        accn = sd["accn"]
        y["accn"] = accn
        pv = G.printed_eps(facts, accn, e)
        y["printed_raw"] = pv
        y["num"] = {"A": ni if not is_ref(ni) else ni,
                    "B": numerator_from_doc(facts, TAG_B, accn, e),
                    "V": numerator_from_doc(facts, TAG_V, accn, e)}
        amb = isinstance(pv, list) and len(pv) > 1
        printed = pv[0]["val"] if isinstance(pv, list) and len(pv) == 1 else None
        unit = pv[0].get("unit") if isinstance(pv, list) and len(pv) == 1 else None
        y["printed"], y["printed_unit"] = printed, unit
        y["checks"] = {}
        for k in NUMS:
            n = y["num"][k]
            nval = n["value"] if not is_ref(n) else None
            if amb:
                chk = {"checked": False, "ok": None, "ratio": None, "why": "напечатанных значений за год несколько: величина считается непрочитанной"}
            elif is_ref(pv):
                chk = {"checked": False, "ok": None, "ratio": None, "why": pv["reason"]}
            elif is_ref(n):
                chk = {"checked": False, "ok": None, "ratio": None, "why": "не напечатано: " + n["reason"]}
            else:
                same = (n.get("accn") == accn == sd["accn"])
                not_cmp = None if same else "числитель, число акций и напечатанная величина из разных документов: год не проверяется"
                chk = V.eps_year_check((nval / sd["value"]) if sd["value"] > 0 else None, printed, unit, not_cmp)
            chk["computed"] = (nval / sd["value"]) if nval is not None and sd["value"] > 0 else None
            y["checks"][k] = chk
        years.append(y)
    out["years"] = years
    out["states"] = {k: company_state([year_state(y["checks"][k]) if "checks" in y else NOTCHK for y in years]) for k in NUMS}
    return out


def tickers_from_watchlist(path=WATCHLIST):
    with open(path, encoding="utf-8") as fh:
        return [(r["ticker"], r["role"]) for r in csv.DictReader(fh)]


# ----------------------------------------------------------------------------- вывод

def fmt(x, f="%.4f"):
    return "—" if x is None else (f % x).replace(".", ",")


def fint(x):
    return "—" if x is None else "{:,}".format(int(round(x))).replace(",", " ") if float(x).is_integer() else str(x).replace(".", ",")


def num_cell(n):
    return "не напечатано" if is_ref(n) else fint(n["value"])


def year_rows(res):
    """Строки таблицы: компания × год -> dict со всеми полями вывода."""
    rows = []
    for y in res.get("years") or []:
        r = {"ticker": res["ticker"], "end": y.get("end")}
        if "checks" not in y:
            r["refused"] = y["refused"]
        else:
            r.update(y)
        rows.append(r)
    return rows


def render_table(results):
    L = ["| Компания | ФГ | Документ (accession) | Напечатано (EarningsPerShareDiluted) | Число акций (тег) | А: числитель (тег) | Б: числитель | В: числитель | А: расчёт / напечатано | Б: расчёт / напечатано | В: расчёт / напечатано | А | Б | В |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for res in results:
        if "refused" in res:
            continue
        for y in res["years"]:
            if "checks" not in y:
                L.append("| %s | %s | — | не напечатано: %s | — | — | — | — | — | — | — | — | — | — |" % (res["ticker"], y["end"] or "—", y["refused"]["reason"]))
                continue
            pv = y["printed_raw"]
            if is_ref(pv):
                ptxt = "не напечатано: " + pv["reason"]
            elif len(pv) > 1:
                ptxt = "несколько значений: " + "; ".join(fmt(p["val"], "%.4g") for p in pv)
            else:
                ptxt = "%s %s" % (fmt(pv[0]["val"], "%.4g"), pv[0]["unit"])
            sd, ni = y["shares_fact"], y["ni_fact"]
            a = y["num"]["A"]
            acell = ("не прочитано: " + a["reason"]) if is_ref(a) else "%s (%s, %s)" % (fint(a["value"]), a["tag"], a["accn"])
            cells = [res["ticker"], y["end"], y["accn"], ptxt, "%s (%s)" % (fint(sd["value"]), sd["tag"]), acell]
            for k in ("B", "V"):
                n = y["num"][k]
                cells.append(("не напечатано: " + n["reason"]) if is_ref(n) else "%s (%s, %s)" % (fint(n["value"]), n["tag"], n["accn"]))
            for k in NUMS:
                c = y["checks"][k]
                cells.append(fmt(c["ratio"]) if c.get("checked") else "— (%s)" % (c.get("why") or "не проверен"))
            for k in NUMS:
                c = y["checks"][k]
                cells.append(year_state(c) + (" (знак разный)" if c.get("sign_differs") else ""))
            L.append("| " + " | ".join(cells) + " |")
    return "\n".join(L)


def counts(results):
    """Счёт компаний-лет и компаний. Проверенный год = checked; passes/fails/notchk по каждому числителю."""
    c = {k: {PASS: 0, FAIL: 0, NOTCHK: 0} for k in NUMS}
    flips_year, flips_co = {}, {}
    comp = {k: {} for k in NUMS}
    for res in results:
        if "refused" in res:
            continue
        for y in res["years"]:
            if "checks" not in y:
                for k in NUMS:
                    c[k][NOTCHK] += 1
                continue
            st = {k: year_state(y["checks"][k]) for k in NUMS}
            for k in NUMS:
                c[k][st[k]] += 1
            for k in ("B", "V"):
                if st[k] != st["A"]:
                    flips_year.setdefault(k, []).append((res["ticker"], y["end"], st["A"], st[k]))
        for k in NUMS:
            comp[k][res["ticker"]] = res["states"][k]
        for k in ("B", "V"):
            if res["states"][k] != res["states"]["A"]:
                flips_co.setdefault(k, []).append((res["ticker"], res["states"]["A"], res["states"][k]))
    return c, flips_year, flips_co, comp


def render_summary(results):
    c, fy, fc, comp = counts(results)
    ok = [r for r in results if "refused" not in r]
    n_years = sum(len(r["years"]) for r in ok)
    L = ["Компаний с читаемым 10-K: %d; компаний-лет в таблице: %d (по три последних ФГ на компанию; год без числа акций тоже учтён строкой)." % (len(ok), n_years), ""]
    L.append("Компании-годы: сколько проходят границу [0,90; 1,10] и правило знака при каждом числителе (остальное — «не проверен»: напечатанной величины нет, она по модулю меньше 0,05 или числитель не напечатан):")
    L.append("")
    L.append("| Числитель | пройден | не пройден | не проверен |")
    L.append("|---|---|---|---|")
    names = {"A": "А (сейчас: NetIncomeLoss / ProfitLoss)", "B": "Б (… AvailableToCommonStockholdersBasic)", "V": "В (… AvailableToCommonStockholdersDiluted)"}
    for k in NUMS:
        L.append("| %s | %d | %d | %d |" % (names[k], c[k][PASS], c[k][FAIL], c[k][NOTCHK]))
    L.append("")
    L.append("Исход проверки 1.3 по компании (как в расчёте: хотя бы один проверенный год не пройден → «не пройдена»; проверенных лет нет → «не выполнена»):")
    L.append("")
    L.append("| Числитель | компаний «пройдена» | «не пройдена» | «не выполнена» |")
    L.append("|---|---|---|---|")
    for k in NUMS:
        v = list(comp[k].values())
        L.append("| %s | %d | %d | %d |" % (LETTER[k], v.count("пройдена"), v.count("не пройдена"), v.count("не выполнена")))
    L.append("")
    for k in ("B", "V"):
        cf = [x for x in fc.get(k, []) if "не выполнена" not in (x[1], x[2])]
        lost = [x for x in fc.get(k, []) if x[1] != "не выполнена" and x[2] == "не выполнена"]
        gain = [x for x in fc.get(k, []) if x[1] == "не выполнена" and x[2] != "не выполнена"]
        L.append("Числитель %s, по компании: смена исхода «пройдена» ↔ «не пройдена» (в обе стороны):" % LETTER[k])
        L.extend(["- %s: при А «%s» → при %s «%s»" % (t, a, LETTER[k], b) for t, a, b in cf] or ["- таких нет"])
        L.append("Числитель %s, по компании: проверка перестаёт выполняться («не выполнена», потому что числитель не напечатан или напечатанной величины нет): %s." % (
            LETTER[k], ", ".join("%s (при А «%s»)" % (t, a) for t, a, _ in lost) or "таких нет"))
        L.append("Числитель %s, по компании: проверка начинает выполняться (при А «не выполнена»): %s." % (
            LETTER[k], ", ".join("%s (при %s «%s»)" % (t, LETTER[k], b) for t, _, b in gain) or "таких нет"))
        fyk = fy.get(k, [])
        flip = [x for x in fyk if NOTCHK not in (x[2], x[3])]
        L.append("Числитель %s, по компаниям-годам: смена «пройден» ↔ «не пройден»:" % LETTER[k])
        L.extend(["- %s, ФГ %s: при А «%s» → при %s «%s»" % (t, e, a, LETTER[k], b) for t, e, a, b in flip] or ["- таких нет"])
        L.append("Числитель %s, по компаниям-годам: год становится «не проверен» при проверенном годе при А: %d; год становится проверенным при непроверенном при А: %d." % (
            LETTER[k], len([x for x in fyk if x[3] == NOTCHK]), len([x for x in fyk if x[2] == NOTCHK])))
        L.append("")
    nob = [r["ticker"] for r in ok if all(is_ref(y["num"]["B"]) and is_ref(y["num"]["V"]) for y in r["years"] if "num" in y)]
    nov = [r["ticker"] for r in ok if all(is_ref(y["num"]["V"]) for y in r["years"] if "num" in y)]
    nob_only = [r["ticker"] for r in ok if all(is_ref(y["num"]["B"]) for y in r["years"] if "num" in y)]
    L.append("Компании, где ни Б, ни В не напечатаны ни за один из трёх лет: %s." % (", ".join(nob) or "таких нет"))
    L.append("Компании, где Б не напечатан ни за один год: %s." % (", ".join(nob_only) or "таких нет"))
    L.append("Компании, где В не напечатан ни за один год: %s." % (", ".join(nov) or "таких нет"))
    return "\n".join(L)


def render_skipped(results, roles):
    L = []
    for res in results:
        if "refused" in res:
            L.append("- %s (%s): %s — %s" % (res["ticker"], roles.get(res["ticker"], "?"), res["refused"]["refused"], res["refused"]["reason"]))
    return "\n".join(L) or "- таких нет"


def render_report(results, roles, meta):
    L = ["# Числитель прибыли на акцию в проверке 1.3 — живой отчёт по списку (разбор #951)", "",
         "Дата прогона: %s. Источник: SEC companyfacts (живьём). Только факты; текста правила здесь нет, вывод о правиле — за архитектором. Расчёт, закон, `tools/valuation*.py`, `config/`, `Reports/` не менялись." % meta["date"],
         "Скрипт: `tools/eps_numerator_report.py` (читает те же ряды и ту же проверку знака и границ, что расчёт: `valuation_gather.series/printed_eps`, `valuation_v4.eps_year_check`; в расчёты не подключён).", "",
         "## Итог простыми словами", "", render_summary(results), "",
         "## Как читать", "",
         "- А — числитель, который проверка 1.3 берёт сейчас: `us-gaap:NetIncomeLoss` (если его нет — `ProfitLoss`), тег назван в каждой строке.",
         "- Б — `us-gaap:NetIncomeLossAvailableToCommonStockholdersBasic`; В — `us-gaap:NetIncomeLossAvailableToCommonStockholdersDiluted`. Берутся только из того же документа (accession), что и число акций года. Нет тега или нет значения в этом документе — «не напечатано» с причиной; А вместо них не подставляется, другой тег тоже.",
         "- Делитель во всех трёх расчётах один: разводнённое число акций года (сырое, на базе документа), как в проверке сейчас.",
         "- «Расчёт / напечатано» = (числитель / делитель) / `EarningsPerShareDiluted`. Проходит: отношение в [0,90; 1,10]; разные знаки дают отрицательное отношение и не проходят. Год с |напечатанная| < 0,05 не проверяется.",
         "- Здесь не применяются остальные проверки (1.2, 1.4) и стоп по отрасли (финансовые компании в боевом расчёте останавливаются раньше; для OSCR и SOFI ранний отчёт `mailbox/REPORT_2026-12-10_SHARES_CHECK_LIVE.md` называет SIC 6324 и 6199).", "",
         "## Компании без читаемого 10-K (названа причина)", "", render_skipped(results, roles), "",
         "## Таблица: компания × финансовый год", "", render_table(results), ""]
    return "\n".join(L)


def main(argv):
    def opt(n):
        return argv[argv.index(n) + 1] if n in argv else None
    fdir, sdir, out, as_of = opt("--facts-dir"), opt("--save-dir"), opt("--out"), opt("--as-of") or dt.date.today().isoformat()
    if not fdir and "--live" not in argv:
        print("нужен --facts-dir DIR или --live", file=sys.stderr)
        return 2
    wl = tickers_from_watchlist()
    roles = dict(wl)
    if fdir:
        def facts_for(t):
            p = os.path.join(fdir, t + ".json")
            if not os.path.isfile(p):
                return None
            with open(p, encoding="utf-8") as fh:
                return json.load(fh)
    else:
        micro = os.path.join(ROOT, sorted(d for d in os.listdir(ROOT) if d.startswith("CONSILIUM_REPO_v4_2_"))[-1], "microservice")
        sys.path.insert(0, micro)
        import edgar_facts as ef

        def facts_for(t):
            try:
                cik = ef._resolve_cik(t)
                if not cik:
                    print("%s: CIK не найден в company_tickers" % t)
                    return None
                f = ef._companyfacts(cik)
            except Exception as e:
                print("%s: SEC недоступен: %s" % (t, str(e)[:120]))
                return None
            print("%s: CIK %s, companyfacts получен" % (t, cik))
            if sdir:
                os.makedirs(sdir, exist_ok=True)
                with open(os.path.join(sdir, t + ".json"), "w", encoding="utf-8") as fh:
                    json.dump(f, fh)
            return f
    results = [analyze(t, facts_for(t), as_of) for t, _ in wl]
    for r in results:
        if "refused" in r:
            print("%s: пропущена: %s — %s" % (r["ticker"], r["refused"]["refused"], r["refused"]["reason"]))
    text = render_report(results, roles, {"date": as_of})
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text)
        print("записано: %s" % out)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
