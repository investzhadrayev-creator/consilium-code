#!/usr/bin/env python3
"""Измерение правдоподобия числа акций S0 (задача #771; ИЗМЕРЕНИЕ, правила и расчёт оценки не меняются).

Только чтение: ничего не публикует и не пишет в базу. Входы -- уже лежащий файл базы Reports/base/<T>/*_valuation.json
(цена, сплиты и ряды SEC, как их прочитал расчёт; Tiingo не вызывается) и companyfacts SEC (из каталога --facts-dir или живьём с
User-Agent из env SEC_USER_AGENT). Сегодняшние данные: ничего старше последнего файла базы не берётся.

Что считается для каждого тикера (пп. 0.4 и 0.5 закона ред. 4 -- как в tools/valuation.py, функция _context):
  S0           -- разводнённое средневзвешенное число акций последнего ФГ × сплиты после даты подачи документа;
  обложка      -- ВСЕ значения dei:EntityCommonStockSharesOutstanding документа этого ФГ (companyfacts класса не называет);
  баланс       -- us-gaap:CommonStockSharesOutstanding на конец ФГ из того же документа (только показатель без разреза);
  напечатанная -- us-gaap:EarningsPerShareDiluted за ФГ из того же документа (только без разреза по классам);
  ряд S        -- число акций по годам на единой базе после сплитов (как S0), изменение год к году S(t)/S(t-1).
Missing != zero != default: чего нет -- то {"refused": код, "reason": причина}, отношение не считается.

Обложка берётся из XBRL-экземпляра (*_htm.xml) того самого документа, на котором стоит расчёт (accession = data_accn, п. 0.9 закона):
в экземпляре у значения есть признак класса, поэтому два класса с одинаковым числом акций НЕ схлопываются. Экземпляр другого accession,
другого типа документа или с другим концом ФГ -- именованный отказ (ACCN_MISMATCH / DOC_MISMATCH), companyfacts вместо него не подставляется.
companyfacts (класса не называет) -- запасной источник только когда экземпляра нет вовсе; в строке это видно в cover_source.

Использование:
  python3 tools/shares_sanity.py --live [--save-dir DIR] [--json] [ТИКЕР ...]
      SEC живьём (User-Agent из env SEC_USER_AGENT): companyfacts и экземпляр XBRL каждого документа; с --save-dir DIR сырьё
      сохраняется в DIR/facts/<ТИКЕР>.json и DIR/inst/<ТИКЕР>_<accession>.xml (для повторного прогона без сети).
  python3 tools/shares_sanity.py --facts-dir DIR/facts [--instances-dir DIR/inst] [--json] [ТИКЕР ...]
      офлайн из сохранённого: companyfacts из DIR/<ТИКЕР>.json; экземпляры из каталога --instances-dir, файл <ТИКЕР>_<accession>.xml
      (без --instances-dir экземпляров нет: обложка из companyfacts без классов, это видно в cover_source).
  python3 tools/shares_sanity.py --addendum2-report (--live | --facts-dir DIR [--instances-dir DIR]) [--json] [ТИКЕР ...]
      отчёт сверки проверок числа акций по дополнению 2 (пп. 1.1–1.4): для каждого тикера списка ответ «до» (сохранённые входы как есть) и
      «после» (те же входы + обложка и напечатанная прибыль из SEC, замок дополнения 2 включён принудительно -- режим измерения, файла закона
      в репозитории нет); таблица, исходные значения для разбора вручную, годы T−3…T−5 с непрочитанным числом акций. Только чтение; Tiingo не вызывается.
  --json  -- вывод строк как JSON (все отказы с причиной, базис цены и файл базы);  без него -- таблица, базис цены и отказы.
Без тикеров -- все тикеры базы, у которых последний файл оценки видел годовой 10-K.
"""
import datetime as dt
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import valuation as VAL  # noqa: E402
import valuation_gather as G  # noqa: E402

BAND = (0.5, 2.0)                      # «в пределах» для отношений вида «одно число акций к другому» (задача #771, п. 2)
YOY_YEARS = 4                          # изменений год к году: 4 (пять точек рядов расчёта)
BASE_DIR = os.path.join(ROOT, "Reports", "base")


def refusal(code, reason):
    return {"refused": code, "reason": reason}


def is_ref(x):
    return isinstance(x, dict) and "refused" in x


def num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def in_band(x, band=BAND):
    """True/False; None -- отношение не определено (не «в пределах» и не «вне»)."""
    return None if not num(x) else band[0] <= x <= band[1]


def ratio(a, b, why):
    if not num(a) or not num(b) or b == 0:
        return refusal("NOT_COMPUTED", why)
    return a / b


_rows, _dedupe, cover_values = G._rows, G._dedupe, G.cover_values   # общий код с расчётом (valuation_gather): измеритель и расчёт читают обложку одним кодом


def balance_values(facts, accn, end):
    """us-gaap:CommonStockSharesOutstanding на конец ФГ из документа accn (без разреза). Нет -- отказ."""
    rows = [{"end": r.get("end"), "val": r["val"]} for r in _rows(facts, "us-gaap", "CommonStockSharesOutstanding", "shares")
            if r.get("accn") == accn and r.get("form") == G.ANNUAL_FORM and r.get("end") == end and not r.get("start") and num(r.get("val"))]
    rows = _dedupe(rows)
    if not rows:
        return refusal("NOT_READ", "нет стандартного показателя CommonStockSharesOutstanding (без разреза) на %s в документе %s" % (end, accn))
    return rows


printed_eps, parse_instance_cover, parse_instance, check_instance = G.printed_eps, G.parse_instance_cover, G.parse_instance, G.check_instance


def _val(f):
    return f["value"] if isinstance(f, dict) and not is_ref(f) and "value" in f else None


def measure(ticker, I, facts, inst_cover=None):
    """Одна строка таблицы. I -- inputs из файла базы (как их собрал расчёт), facts -- companyfacts SEC или None, inst_cover -- обложка из
    экземпляра XBRL документа (parse_instance) или None. Экземпляр -- основной источник обложки (у значения есть класс); companyfacts --
    запасной, только когда экземпляра нет вовсе. Экземпляр не того документа -- отказ, подмены нет. Чистая функция."""
    row = {"ticker": ticker, "as_of": I.get("as_of")}
    ends, S = I.get("ends") or [], I.get("series") or {}
    if not ends or not ends[0]:
        row["refused"] = refusal("NO_DATA", "в базе нет годовых данных: S0 не определено")
        return row
    row["fy_end"], row["accn"] = ends[0], I.get("data_accn")
    s_adj = VAL._context(I)["s_adj"]
    sd0 = (S.get("shares_diluted") or [None])[0]
    s0 = s_adj[0] if s_adj else None
    row["s0"] = s0 if num(s0) else refusal("NOT_READ", "разводнённое число акций последнего ФГ не прочитано")
    if not num(s0):
        return row
    k = s0 / sd0["value"]
    row["s0_raw"], row["s0_tag"], row["s0_accn"], row["split_k"] = sd0["value"], sd0.get("tag"), sd0.get("accn"), k
    row["s0_note"] = sd0.get("note")
    edge = ends[min(YOY_YEARS, len(ends) - 1)]
    row["splits_window"] = [s for s in I.get("splits") or [] if edge and s["date"] > edge]
    px = _val(I.get("price"))
    row["price"] = px if num(px) else refusal("NO_PRICES", "цены в файле базы нет")
    row["price_date"] = (I.get("price") or {}).get("date") if num(px) else None
    row["price_basis"] = ("%s, %s" % ((I.get("price") or {}).get("source"), (I.get("price") or {}).get("period"))) if num(px) else None
    row["cap"] = px * s0 if num(px) else refusal("NOT_COMPUTED", "капитализация не считается: цены нет")
    ni = _val((S.get("net_income") or [None])[0])
    row["net_income"] = ni if num(ni) else refusal("NOT_READ", "чистая прибыль последнего ФГ не прочитана")
    row["ni_over_cap"] = ratio(ni, row["cap"] if num(row["cap"]) else None, "нет чистой прибыли или капитализации")
    if not isinstance(facts, dict) or "facts" not in facts:
        no = refusal("NO_FACTS", "companyfacts SEC не получен")
        row.update(cover=no, balance=no, eps=no)
    else:
        accn = I.get("data_accn")
        row["balance"] = balance_values(facts, accn, ends[0])
        row["eps"] = printed_eps(facts, accn, ends[0])
    accn = I.get("data_accn")
    if inst_cover is not None:
        row["cover"] = check_instance(inst_cover, accn, ends[0])
        row["cover_source"] = "экземпляр XBRL документа %s" % inst_cover["accn"]
    elif isinstance(facts, dict) and "facts" in facts:
        row["cover"] = cover_values(facts, accn)
        row["cover_source"] = "companyfacts (экземпляра XBRL нет; класс не назван)"
    else:
        row["cover"] = refusal("NO_FACTS", "нет ни экземпляра XBRL, ни companyfacts")
        row["cover_source"] = None
    cov, bal, eps = row["cover"], row["balance"], row["eps"]
    if is_ref(cov):
        for f in ("cover_sum", "cover_max", "s0_over_sum", "s0_over_max"):
            row[f] = cov
    else:
        vals = [c["val"] * k for c in cov]                       # на базе S0 (сплиты после подачи документа)
        row["cover_sum"], row["cover_max"] = sum(vals), max(vals)
        row["s0_over_sum"] = ratio(s0, row["cover_sum"], "сумма пуста")
        row["s0_over_max"] = ratio(s0, row["cover_max"], "наибольшее пусто")
    if is_ref(bal):
        row["balance_total"], row["balance_over_s0"] = bal, bal
    else:
        row["balance_total"] = sum(b["val"] for b in bal) * k
        row["balance_over_s0"] = ratio(row["balance_total"], s0, "S0 пусто")
        if len(bal) > 1:
            row["balance_note"] = "строк на конец ФГ несколько (%d): взята сумма" % len(bal)
    if is_ref(eps):
        row["eps_printed"], row["eps_check"] = eps, eps
    else:
        row["eps_printed"] = [e["val"] for e in eps]
        if len(eps) > 1:
            row["eps_check"] = refusal("AMBIGUOUS", "напечатанных значений несколько (%d): сравнение не однозначно" % len(eps))
        else:
            # обе величины на базе подачи документа (до поздних сплитов): чистая прибыль / разводнённое число акций, как в документе
            row["eps_computed"] = ratio(ni, row["s0_raw"], "нет чистой прибыли")
            row["eps_check"] = ratio(row["eps_computed"], eps[0]["val"], "напечатанная прибыль на акцию равна нулю")
    series = [x if num(x) else None for x in s_adj[:YOY_YEARS + 1]]
    row["s_series"] = series
    row["yoy"] = [(series[i] / series[i + 1] if num(series[i]) and num(series[i + 1]) and series[i + 1] > 0 else
                   refusal("NOT_COMPUTED", "число акций за один из двух годов не прочитано")) for i in range(len(series) - 1)]
    return row


CHECKS = [
    ("a_s0_over_sum", "а) S0 / сумма на обложке", "s0_over_sum"),
    ("a2_s0_over_max", "а') S0 / наибольшее на обложке", "s0_over_max"),
    ("balance_over_s0", "баланс / S0", "balance_over_s0"),
    ("b_eps_check", "б) (чистая прибыль / S0) / напечатанная", "eps_check"),
]


def summarize(rows, band=BAND):
    """Счёт по отношениям: сколько в пределах band, сколько вне, сколько не определено; кто вне. Не решает за закон."""
    out = {}
    for key, title, field in CHECKS:
        inn, outt, undef = [], [], []
        for r in rows:
            v = r.get(field)
            b = in_band(v, band) if not is_ref(v) else None
            (inn if b else outt if b is False else undef).append(r["ticker"])
        out[key] = {"title": title, "in": sorted(inn), "out": sorted(outt), "undefined": sorted(undef)}
    big, nok = [], []
    for r in rows:
        v = r.get("ni_over_cap")
        if num(v):
            (big if v > 1 else nok).append(r["ticker"])
    out["c_ni_over_cap"] = {"title": "в) чистая прибыль года > капитализации по расчёту", "out": sorted(big), "in": sorted(nok),
                            "undefined": sorted(r["ticker"] for r in rows if not num(r.get("ni_over_cap"))),
                            "in_band_literal": sorted(r["ticker"] for r in rows if in_band(r.get("ni_over_cap")))}
    for thr in (1.5, 2.0):
        hit = sorted(r["ticker"] for r in rows if any(num(y) and (y > thr or y < 1 / thr) for y in r.get("yoy") or []))
        un = sorted(r["ticker"] for r in rows if not any(num(y) for y in r.get("yoy") or []))
        out["d_yoy_%s" % thr] = {"title": "г) число акций за год изменилось в %s раза и более (после сплитов), любой из %d лет" % (thr, YOY_YEARS),
                                 "out": hit, "in": sorted(set(r["ticker"] for r in rows) - set(hit) - set(un)), "undefined": un}
    return out


def latest_valuation_files(base_dir=BASE_DIR, tickers=None):
    out = {}
    for t in sorted(os.listdir(base_dir)):
        if tickers and t not in tickers:
            continue
        fs = sorted(glob.glob(os.path.join(base_dir, t, "%s_*_valuation.json" % t)))
        if fs:
            out[t] = fs[-1]
    return out


def load_inputs(path):
    with open(path, encoding="utf-8") as fh:
        d = json.load(fh)
    return d.get("inputs") or {}


def run(files, facts_for, inst_for=lambda t, accn: None):
    """files: {тикер: путь}; facts_for(тикер) -> companyfacts | None. Тикеры без годового 10-K в последнем файле базы пропускаются (названы)."""
    rows, skipped = [], []
    for t, p in files.items():
        I = load_inputs(p)
        if not (I.get("filings") or {}).get("has_10k") or not I.get("ends"):
            skipped.append(t)
            continue
        r = measure(t, I, facts_for(t), inst_for(t, I.get("data_accn")))
        r["file"] = os.path.relpath(p, ROOT)
        rows.append(r)
    return rows, skipped


def _fmt(x, f="%.4g"):
    if is_ref(x):
        return "н/о"
    return "—" if x is None else (f % x)


def render_table(rows):
    L = ["| тикер | S0 | обложка: значения | сумма | наиб. | S0/сумма | S0/наиб. | баланс/S0 | печ. EPS | выч./печ. | цена | капитализация | NI/кап. | S год к году (T/T−1 … T−3/T−4) |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if "refused" in r:
            L.append("| %s | н/о: %s |" % (r["ticker"], r["refused"]["reason"]))
            continue
        cov = r.get("cover")
        covs = "н/о" if is_ref(cov) else "; ".join("%.0f%s" % (c["val"], " [%s]" % c["class"].split(":")[-1].replace("Member", "") if c.get("class") else "")
                                                     for c in cov)
        eps = r.get("eps_printed")
        epss = "н/о" if is_ref(eps) or eps is None else "; ".join("%.4g" % e for e in eps)
        yoy = " · ".join(_fmt(y, "%.3f") for y in r.get("yoy") or [])
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            r["ticker"], _fmt(r["s0"], "%.0f"), covs, _fmt(r.get("cover_sum"), "%.0f"), _fmt(r.get("cover_max"), "%.0f"), _fmt(r.get("s0_over_sum")),
            _fmt(r.get("s0_over_max")), _fmt(r.get("balance_over_s0")), epss, _fmt(r.get("eps_check")), _fmt(r.get("price")),
            _fmt(r.get("cap"), "%.4g"), _fmt(r.get("ni_over_cap")), yoy))
    return "\n".join(L)


def collect_refusals(rows):
    """Все именованные отказы строк: [(тикер, [поля], код, причина)] -- одинаковые отказы одного тикера сводятся в одну запись."""
    out = []
    for r in rows:
        seen = {}
        if "refused" in r:
            seen[(r["refused"]["refused"], r["refused"]["reason"])] = ["строка целиком"]
        for k, v in r.items():
            vs = [(k, v)] if is_ref(v) else [("%s[%d]" % (k, i), x) for i, x in enumerate(v) if is_ref(x)] if isinstance(v, list) else []
            for name, x in vs:
                if k != "refused":
                    seen.setdefault((x["refused"], x["reason"]), []).append(name)
        out += [(r["ticker"], f, c, why) for (c, why), f in sorted(seen.items())]
    return out


def render_price_basis(rows):
    L = ["| тикер | цена | источник и дата закрытия | файл базы (откуда взято) | ФГ (конец) | документ (accession) | источник обложки |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        L.append("| %s | %s | %s | %s | %s | %s | %s |" % (
            r["ticker"], _fmt(r.get("price")), r.get("price_basis") or "н/о: цены в файле базы нет", r.get("file", "—"), r.get("fy_end", "—"),
            r.get("accn", "—"), r.get("cover_source") or "н/о"))
    return "\n".join(L)


def render_refusals(rows):
    L = ["| тикер | поля | код | причина |", "|---|---|---|---|"]
    for t, f, c, why in collect_refusals(rows):
        L.append("| %s | %s | %s | %s |" % (t, ", ".join(f), c, why.replace("|", "/")))
    return "\n".join(L)


def render_summary(summ):
    L = []
    for key, v in summ.items():
        if key == "c_ni_over_cap" or key.startswith("d_yoy"):
            L.append("- %s: сработало %d (%s); не сработало %d; не определено %d (%s)" % (
                v["title"], len(v["out"]), ", ".join(v["out"]) or "—", len(v["in"]), len(v["undefined"]), ", ".join(v["undefined"]) or "—"))
        else:
            L.append("- %s: в пределах %.1f–%.1f: %d; вне: %d (%s); не определено: %d (%s)" % (
                v["title"], BAND[0], BAND[1], len(v["in"]), len(v["out"]), ", ".join(v["out"]) or "—", len(v["undefined"]),
                ", ".join(v["undefined"]) or "—"))
    return "\n".join(L)


fetch_instance = G.fetch_instance


# ----------------------------------------------------------------------------- отчёт сверки по дополнению 2 (пп. 1.1–1.4)

MEASURE_LOCK = {"accepted": True, "file": G.V.ADDENDUM2_FILE,
                "sha256": "режим измерения: замок включён принудительно, файла закона в репозитории нет"}
EPS_TAG_RE = ("Diluted", "AvailableToCommon", "EarningsPerShare", "NetIncomeLoss", "ProfitLoss", "WeightedAverage")


def _code(R):
    return R.get("answer") if isinstance(R, dict) else None


def compare_one(ticker, I, facts, inst):
    """Одна компания: ответ до (входы как лежат в базе) и после (те же входы + входы дополнения 2). -> dict. Чистая функция по входам."""
    import copy
    before = VAL.compute(copy.deepcopy(I))
    J = copy.deepcopy(I)
    J["addendum2"] = dict(MEASURE_LOCK)
    if J.get("ends") and isinstance(facts, dict) and "facts" in facts:
        J["shares_check"] = G.shares_check_inputs(facts, J, inst)
    after = VAL.compute(J)
    sc = after.get("shares_check") or {}
    ends = I.get("ends") or []
    sd = (I.get("series") or {}).get("shares_diluted") or []
    early = V_early(sd, ends)
    import valuation_v4 as V
    warn = [l for l in VAL._shares_after_answer(after) if l.startswith(V.SH_EARLY_WARNING)] if after.get("status") == "OK" else []   # п. 1.1: печатается рядом с ответом
    return {"ticker": ticker, "fy_end": ends[0] if ends else None, "data_accn": I.get("data_accn"), "engine": after.get("engine"),
            "before": _code(before), "after": _code(after), "after_refusal": (after.get("refusal") or {}).get("reason"),
            "applies": sc.get("applies"), "cover": sc.get("cover"), "printed_eps": sc.get("printed_eps"), "proportion": sc.get("proportion"),
            "stop": sc.get("stop"), "early_unread": early, "early_warning": warn[0] if warn else None, "facts_read": isinstance(facts, dict) and "facts" in facts,
            "has_10k": bool((I.get("filings") or {}).get("has_10k"))}


def V_early(series, ends):
    import valuation_v4 as V
    return [{k: v for k, v in x.items() if k != "index"} for x in V.shares_early_unread(series, ends)]


def year_tags(facts, end):
    """Все показатели годового периода, заканчивающегося end, по которым читается прибыль на акцию: имя, единица, начало периода, значение, документ.
    Только то, что лежит в данных: причина расхождений не домысливается."""
    out = []
    for tax, d in ((facts or {}).get("facts") or {}).items():
        for tag, rec in d.items():
            if not any(k in tag for k in EPS_TAG_RE):
                continue
            for unit, rows in (rec.get("units") or {}).items():
                for r in rows:
                    if r.get("end") == end and r.get("start") and r.get("form") == G.ANNUAL_FORM:
                        out.append({"tag": "%s:%s" % (tax, tag), "unit": unit, "start": r["start"], "end": end, "val": r.get("val"),
                                    "accn": r.get("accn"), "filed": r.get("filed")})
    return sorted(out, key=lambda x: (x["tag"], x["accn"] or "", x["start"]))


def _r(x, f="%.4f"):
    return "—" if x is None else (f % x).replace(".", ",")


def _n(x):
    return "—" if x is None else ("{:,.0f}".format(x) if abs(x) >= 1000 else ("%.4g" % x)).replace(",", " ").replace(".", ",")


def _state(st):
    import valuation_v4 as V
    return V.STATE_RU.get(st, "—") if st else "—"


def table_row(c):
    t = c["ticker"]
    if not c["facts_read"] and c["applies"] is not True:
        return "| %s | — | не сверялась: нет входов (%s) | — | — | — | — | %s → %s |" % (
            t, "нет годового 10-K в файле базы" if not c["has_10k"] else "companyfacts не получен", c["before"], c["after"])
    ck, ek, pf = c["cover"], c["printed_eps"], c["proportion"]
    if not c["applies"]:
        why = ("остановлен п. 1.1 (число акций не прочитано)" if (c["stop"] or {}).get("refused") == "SHARES_UNREAD" else
               "расчёт остановлен до проверок: %s" % (c["after_refusal"] or "причина не названа"))
        return "| %s | %s | %s | — | — | — | нет | %s → %s%s |" % (t, c["engine"] or "—", why, c["before"], c["after"], "" if c["before"] == c["after"] else " (**ИЗМЕНИЛСЯ**)")
    yrs = " / ".join(_r(y.get("ratio")) if y.get("checked") else "—" for y in ek["years"])
    return "| %s | %s | %s %s | %s | %s | %s | %s | %s → %s%s |" % (
        t, c["engine"] or "—", _state(ck["state"]), _r(ck.get("ratio")), _state(ek["state"]), yrs,
        "да" if pf.get("fired") else "нет" if pf.get("fired") is not None else "не определён",
        ("да (годы: %s)" % ", ".join(x["fy_end"][:4] for x in c["early_unread"])) if c.get("early_warning") else "нет", c["before"], c["after"],
        " (не изменился)" if c["before"] == c["after"] else " (**ИЗМЕНИЛСЯ**)")


def needs_detail(c):
    if c["before"] != c["after"]:
        return True
    if not c["applies"]:
        return bool(c["stop"])
    return c["cover"]["state"] != "passed" or c["printed_eps"]["state"] != "passed" or bool(c["proportion"].get("fired"))


def detail_lines(c, I, facts):
    """Исходные значения: каждое отношение пересчитывается вручную (единицы, даты периодов, документ SEC, название показателя)."""
    L = ["### %s" % c["ticker"], "",
         "Ответ до → после: %s → %s. Движок: %s. Документ расчёта (годовой 10-K): %s, ФГ до %s." % (c["before"], c["after"], c["engine"] or "не выбран", c["data_accn"], c["fy_end"])]
    if c["after_refusal"]:
        L.append("Отказ после: %s" % c["after_refusal"])
    ck, ek = c["cover"], c["printed_eps"]
    if c["applies"] and ck:
        L += ["", "**П. 1.2, обложка (%s).** Число акций расчёта S0 = %s (разводнённое средневзвешенное последнего ФГ × сплиты после подачи документа, коэффициент %s). "
              "Показатель `dei:EntityCommonStockSharesOutstanding`, единица shares, источник: %s, документ %s (подан %s)." % (
                  _state(ck["state"]), _n(ck.get("s0")), ck.get("split_factor"), ck.get("source"), ck.get("doc_accn"), ck.get("doc_filed"))]
        for x in ck.get("classes") or []:
            L.append("- класс `%s`, на %s: %s (на базе S0: %s)" % (x.get("class") or "не назван", x.get("end"), _n(x.get("raw")), _n(x.get("adjusted"))))
        if not ck.get("classes") and ck.get("refusal"):
            L.append("- обложка не прочитана: %s" % ck["refusal"].get("reason"))
        sd0 = ((I.get("series") or {}).get("shares_diluted") or [None])[0]
        if isinstance(sd0, dict) and "value" in sd0:
            L.append("- число акций расчёта взято из показателя `us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding` (companyfacts, без разреза по классам: "
                     "класс он не называет), ФГ до %s: %s, документ %s; на базе S0 (сплиты после подачи): %s" % (sd0.get("end"), _n(sd0.get("value")), sd0.get("accn"), _n(ck.get("s0"))))
            if ck.get("classes"):
                L.append("- числа классов на обложке (на базе S0) и S0 ÷ число класса: %s" % "; ".join(
                    "`%s` %s → %s" % (x.get("class") or "класс не назван", _n(x.get("adjusted")), _r(ck["s0"] / x["adjusted"]) if x.get("adjusted") else "—") for x in ck["classes"]))
        L.append("- сумма на базе S0: %s; отношение S0 / сумма = %s; пределы [%s; %s]" % (_n(ck.get("sum")), _r(ck.get("ratio")), _r(ck["limits"][0]), _r(ck["limits"][1])))
        L += ["", "**П. 1.3, напечатанная прибыль на акцию (%s).** Пределы [%s; %s], год с |напечатанная| < %s не проверяется. "
              "Чистая прибыль `us-gaap:NetIncomeLoss` (USD), число акций `us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding` (shares), "
              "напечатанная `us-gaap:EarningsPerShareDiluted` (USD/shares)." % (_state(ek["state"]), _r(ek["limits"][0]), _r(ek["limits"][1]), _r(ek["min_printed"], "%.2f"))]
        S = I.get("series") or {}
        for i, y in enumerate(ek["years"]):
            ni = (S.get("net_income") or [None] * 3)[i] if i < len(S.get("net_income") or []) else None
            sd = (S.get("shares_diluted") or [None] * 3)[i] if i < len(S.get("shares_diluted") or []) else None
            L.append("- ФГ до %s: чистая прибыль %s (документ %s); разводнённое число акций %s (документ %s); по расчёту %s; напечатано %s (документ %s)%s; отношение %s" % (
                y.get("end"), _n(y.get("net_income")), (ni or {}).get("accn"), _n(y.get("diluted_shares_raw")), (sd or {}).get("accn"), _r(y.get("computed"), "%.4f"),
                _r(y.get("printed"), "%.4f") if y.get("printed") is not None else ("несколько: %s" % y.get("printed_all") if y.get("ambiguous") else "не прочитано"),
                y.get("accn"), "" if not y.get("printed_refusal") else " [отказ: %s]" % y["printed_refusal"].get("reason"),
                _r(y.get("ratio")) if y.get("checked") else "год не проверен (%s)" % y.get("why")))
    pf = c.get("proportion") or {}
    if c["applies"] and pf:
        L += ["", "**П. 1.4.** капитализация %s; чистая прибыль %s; свободный поток %s; выручка %s; признак: %s." % (
            _n(pf.get("market_cap")), _n(pf.get("net_income")), _n(pf.get("fcf")), _n(pf.get("revenue")),
            "да" if pf.get("fired") else "нет" if pf.get("fired") is not None else "не определён")]
    return L


def year_block(c, facts, year_end):
    """MP-вид: все показатели прибыли на акцию за ФГ year_end так, как лежат в companyfacts, плюс произведение напечатанной разводнённой на число акций."""
    rows = year_tags(facts, year_end)
    L = ["Показатели годового периода, закончившегося %s, как они лежат в companyfacts (форма 10-K):" % year_end, ""]
    L += ["| показатель | единица | начало периода | значение | документ | подан |", "|---|---|---|---|---|---|"]
    for r in rows:
        L.append("| `%s` | %s | %s | %s | %s | %s |" % (r["tag"], r["unit"], r["start"], r["val"], r["accn"], r["filed"]))
    def pick(tag):
        v = [r for r in rows if r["tag"] == tag]
        return v
    dil, eps = pick("us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding"), pick("us-gaap:EarningsPerShareDiluted")
    L.append("")
    seen = set()
    for d in dil:
        for e in eps:
            if d["accn"] == e["accn"] and (d["accn"], d["val"], e["val"]) not in seen:
                seen.add((d["accn"], d["val"], e["val"]))
                L.append("Документ %s: напечатанная разводнённая %s × разводнённое число акций %s = %s" % (d["accn"], e["val"], d["val"], _n(e["val"] * d["val"])))
    return L


def build_report(cases, ctx, argv_line, commit, skipped_no_input):
    """Текст отчёта. cases -- список compare_one; ctx[t] = (I, facts)."""
    import datetime
    L = ["# Сверка проверок числа акций (дополнение 2, пп. 1.1–1.4) на живых данных: отчёт измерения", "",
         "Команда: `%s`" % argv_line, "Коммит ветки #804 (`claude/shares-checks-addendum-2`): `%s`" % commit,
         "Дата прогона: %s. Входы: сохранённые `Reports/base/<ТИКЕР>/*_valuation.json` (последний файл тикера) и SEC (companyfacts, XBRL-экземпляр документа расчёта). "
         "Tiingo не вызывался. Расчёты на прошлых датах не делались. Замок дополнения 2 включён принудительно (режим измерения: файла закона в репозитории нет)." % datetime.date.today().isoformat(),
         "«До» — расчёт по сохранённым входам как они лежат в базе; «после» — те же входы плюс входы дополнения 2 и правила п. 1.1 с решением архитектора по годам T−3…T−5. "
         "Коды ответов — как в расчёте, без слов рекомендаций.", ""]
    L += ["## 1. Таблица по всем компаниям списка", "",
          "Отношения: п. 1.2 — S0 ÷ сумма классов на обложке; п. 1.3 — по годам T / T−1 / T−2 (расчётная ÷ напечатанная); «—» — год не проверен.", "",
          "| Компания | Движок | Обложка (1.2) | Печатная (1.3) | Отношения по годам | Признак 1.4 | Предупреждение об укороченной истории числа акций | Ответ до → после |", "|---|---|---|---|---|---|---|---|"]
    L += [table_row(c) for c in cases]
    L.append("")
    det = [c for c in cases if needs_detail(c)]
    L += ["## 2. Исходные значения по компаниям, где что-то не «пройдена» или ответ меняется", "",
          "Компании: %s." % (", ".join(c["ticker"] for c in det) or "нет"), ""]
    for c in det:
        I, facts = ctx[c["ticker"]]
        L += detail_lines(c, I, facts) + [""]
    mp = next((c for c in cases if c["ticker"] == "MP"), None)
    L += ["## 3. MP, год 2024", ""]
    if mp is None or "MP" not in ctx:
        L.append("MP не вошла в прогон.")
    else:
        I, facts = ctx["MP"]
        e24 = next((e for e in (I.get("ends") or []) if e and e.startswith("2024")), None)
        if not e24 or not isinstance(facts, dict):
            L.append("Данных за 2024 год нет (companyfacts не получен или года нет в ряду).")
        else:
            L += year_block(mp, facts, e24)
            L += ["", "Причина расхождения не домысливается: выше только то, что читается из данных."]
    L += ["", "## 3а. CELH, три последних года", ""]
    celh = next((c for c in cases if c["ticker"] == "CELH"), None)
    if celh is None or "CELH" not in ctx:
        L.append("CELH не вошла в прогон.")
    else:
        I, facts = ctx["CELH"]
        ends3 = [e for e in (I.get("ends") or [])[:3] if e]
        if not ends3 or not isinstance(facts, dict):
            L.append("Данных (companyfacts или годов) нет.")
        for e in ends3:
            L += ["### ФГ до %s" % e, ""] + year_block(celh, facts, e) + [""]
        if ends3:
            L.append("Причина расхождения не домысливается: выше только то, что читается из данных.")
    L += ["", "## 4. SMR", ""]
    smr = next((c for c in cases if c["ticker"] == "SMR"), None)
    if smr is None:
        L.append("SMR не вошла в прогон.")
    else:
        I, facts = ctx["SMR"]
        sd = (I.get("series") or {}).get("shares_diluted") or []
        L.append("Разводнённое число акций (`us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding`, shares), как в данных:")
        L.append("")
        for x in sd:
            L.append("- ФГ до %s: %s (документ %s, подан %s)" % ((x or {}).get("end"), (x or {}).get("value", x), (x or {}).get("accn"), (x or {}).get("filed")))
        L += ["", "Проверки: п. 1.1 — %s; п. 1.2 — %s %s; п. 1.3 — %s (отношения по годам: %s). Ответ после п. 1 записки: %s (до: %s)%s." % (
            "отказа нет" if (smr["stop"] or {}).get("refused") != "SHARES_UNREAD" else "ОТКАЗ: %s" % smr["stop"]["reason"],
            _state((smr["cover"] or {}).get("state")), _r((smr["cover"] or {}).get("ratio")),
            _state((smr["printed_eps"] or {}).get("state")), " / ".join(_r(y.get("ratio")) if y.get("checked") else "—" for y in ((smr["printed_eps"] or {}).get("years") or [])),
            smr["after"], smr["before"], ("; причина после: %s" % smr["after_refusal"]) if smr["after_refusal"] else "")]
        L += [""] + detail_lines(smr, I, facts)[2:]
    L += ["", "## 5. Годы T−3…T−5 с не положительным или непрочитанным числом акций, все компании", ""]
    any_early = False
    warned = [c["ticker"] for c in cases if c.get("early_warning")]
    L += ["Предупреждение «внимание: история числа акций укорочена…» печатается рядом с ответом у: %s." % (", ".join(warned) or "нет таких компаний"), ""]
    for c in cases:
        if c["early_unread"]:
            any_early = True
            L.append("- %s: %s" % (c["ticker"], "; ".join("ФГ до %s — %s (%s)" % (x["fy_end"], x["kind"], "значение в данных: %s" % x["value"] if x["value"] is not None else "значения в данных нет") for x in c["early_unread"])))
    if not any_early:
        L.append("Таких компаний нет.")
    if skipped_no_input:
        L += ["", "Без входов (нет файла базы или нет годов): %s." % ", ".join(skipped_no_input)]
    ch = [c for c in cases if c["before"] != c["after"]]
    L += ["", "## 6. Итог", ""]
    nr = []
    for c in cases:
        if not c["applies"]:
            nr.append("%s — проверки не выполнялись: %s" % (c["ticker"], ("нет входов (%s)" % ("нет годового 10-K в файле базы" if not c["has_10k"] else "companyfacts не получен"))
                      if not c["facts_read"] and c["applies"] is not True else (c["after_refusal"] or "причина не названа")))
        else:
            if c["cover"]["state"] == "not_run":
                nr.append("%s — п. 1.2 не выполнена: %s" % (c["ticker"], (c["cover"].get("refusal") or {}).get("reason") or "причина не названа"))
            if c["printed_eps"]["state"] == "not_run":
                ys = "; ".join("ФГ до %s: %s" % (y.get("end"), y.get("why") or (y.get("printed_refusal") or {}).get("reason") or "причина не названа") for y in c["printed_eps"]["years"] if not y.get("checked"))
                nr.append("%s — п. 1.3 не выполнена: %s" % (c["ticker"], ys))
    L += ["Компании, где проверки не выполнялись (полностью или частично), с причиной:", ""] + (["- " + x for x in nr] or ["- таких нет"]) + [""]
    ap = [c for c in cases if c["applies"]]
    r12 = [(c["ticker"], c["cover"]["ratio"]) for c in ap if c["cover"]["state"] in ("passed", "failed") and c["cover"]["ratio"] is not None]
    r12p = [(t, r) for t, r in r12 if next(c for c in ap if c["ticker"] == t)["cover"]["state"] == "passed"]
    r13 = [(c["ticker"], y["ratio"]) for c in ap for y in c["printed_eps"]["years"] if y.get("checked") and y.get("ratio") is not None]
    r13p = [(c["ticker"], y["ratio"]) for c in ap if c["printed_eps"]["state"] == "passed" for y in c["printed_eps"]["years"] if y.get("checked") and y.get("ratio") is not None]
    def mm(xs):
        return "нет значений" if not xs else "наименьшее %s (%s), наибольшее %s (%s)" % (_r(min(xs, key=lambda x: x[1])[1]), min(xs, key=lambda x: x[1])[0],
                                                                                   _r(max(xs, key=lambda x: x[1])[1]), max(xs, key=lambda x: x[1])[0])
    L += ["Всего компаний в прогоне: %d. Проверка 1.2 выполнена (пройдена или не пройдена): %d; проверка 1.3 выполнена хотя бы по одному году: %d." % (
              len(cases), len(r12), len([c for c in ap if c["printed_eps"]["state"] in ("passed", "failed")])),
          "Отношения 1.2 среди прошедших: %s." % mm(r12p),
          "Отношения 1.3 среди прошедших (все проверенные годы): %s." % mm(r13p), ""]
    def point(c):
        st = (c["stop"] or {}).get("refused")
        return POINTS.get(st, "не по проверкам числа акций")
    L.append("Ответ меняется у: %s." % ("; ".join("%s (%s → %s, %s)" % (c["ticker"], c["before"], c["after"], point(c)) for c in ch) or "ни у одной компании"))
    return "\n".join(L) + "\n"


POINTS = {"SHARES_UNREAD": "п. 1.1", "SHARES_COVER_FAILED": "п. 1.2", "SHARES_COVER_NOT_RUN": "п. 1.2", "SHARES_COVER_NOT_BASED": "п. 1.2",
          "SHARES_EPS_FAILED": "п. 1.3", "SHARES_EPS_NOT_RUN": "п. 1.3", "SHARES_PROPORTION_NOT_CHECKED": "п. 1.4", "SHARES_PROPORTION_UNDEFINED": "п. 1.4"}


def report_main(argv, files, facts_for, inst_for):
    import subprocess
    cases, ctx, skipped = [], {}, []
    for t, p in files.items():
        I = load_inputs(p)
        if not I.get("ends"):
            skipped.append(t)
        facts = facts_for(t) if I.get("ends") else None
        inst = inst_for(t, I.get("data_accn")) if I.get("ends") else None
        cases.append(compare_one(t, I, facts, inst))
        ctx[t] = (I, facts)
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip() or "не определён"
    line = "python3 tools/shares_sanity.py " + " ".join(argv)
    if "--json" in argv:
        print(json.dumps({"command": line, "commit": commit, "cases": cases}, ensure_ascii=False, indent=1, sort_keys=True, default=str))
    else:
        print(build_report(cases, ctx, line, commit, skipped), end="")
    return 0


def _opt(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def main(argv):
    fdir, idir, sdir = _opt(argv, "--facts-dir"), _opt(argv, "--instances-dir"), _opt(argv, "--save-dir")
    args = [a for a in argv if not a.startswith("--") and a not in (fdir, idir, sdir)]
    live = "--live" in argv
    if not fdir and not live:
        print("нужен --facts-dir DIR или --live", file=sys.stderr)
        return 2
    files = latest_valuation_files(tickers=set(args) or None)
    if live:
        micro = os.path.join(ROOT, sorted(d for d in os.listdir(ROOT) if d.startswith("CONSILIUM_REPO_v4_2_"))[-1], "microservice")
        sys.path.insert(0, micro)
        import edgar_facts as ef
        ciks = {}

        def facts_for(t):
            try:
                ciks[t] = ef._resolve_cik(t)
                f = ef._companyfacts(ciks[t])
            except Exception as e:
                print("SEC недоступен для %s: %s" % (t, str(e)[:120]), file=sys.stderr)
                return None
            if sdir:
                os.makedirs(os.path.join(sdir, "facts"), exist_ok=True)
                with open(os.path.join(sdir, "facts", t + ".json"), "w", encoding="utf-8") as fh:
                    json.dump(f, fh)
            return f

        def inst_for(t, accn):
            if t not in ciks or not accn:
                return None
            try:
                x = fetch_instance(ciks[t], accn, ef)
            except Exception as e:
                print("экземпляр XBRL %s %s недоступен: %s" % (t, accn, str(e)[:120]), file=sys.stderr)
                return None
            if x is None:
                return None
            if sdir:
                os.makedirs(os.path.join(sdir, "inst"), exist_ok=True)
                with open(os.path.join(sdir, "inst", "%s_%s.xml" % (t, accn)), "w", encoding="utf-8") as fh:
                    fh.write(x)
            return parse_instance(x, accn)
    else:
        def facts_for(t):
            p = os.path.join(fdir, t + ".json")
            if not os.path.isfile(p):
                return None
            with open(p, encoding="utf-8") as fh:
                return json.load(fh)

        def inst_for(t, accn):
            """Файл <ТИКЕР>_<accession>.xml; если для тикера лежит только экземпляр ДРУГОГО документа -- он отдаётся со своим accession
            (check_instance назовёт расхождение отказом), а не молча подменяется."""
            if not idir:
                return None
            have = sorted(glob.glob(os.path.join(idir, t + "_*.xml")))
            if not have:
                return None
            p = os.path.join(idir, "%s_%s.xml" % (t, accn))
            p = p if p in have else have[-1]
            with open(p, encoding="utf-8") as fh:
                return parse_instance(fh.read(), os.path.basename(p)[len(t) + 1:-4])
    if "--addendum2-report" in argv:
        return report_main(argv, files, facts_for, inst_for)
    rows, skipped = run(files, facts_for, inst_for)
    summ = summarize(rows)
    if "--json" in argv:
        print(json.dumps({"rows": rows, "skipped_no_10k": skipped, "refusals": collect_refusals(rows), "summary": summ, "band": BAND,
                          "generated": dt.date.today().isoformat()}, ensure_ascii=False, indent=1, sort_keys=True))
    else:
        print(render_table(rows))
        print()
        print("Базис цены, файл базы и документ:")
        print(render_price_basis(rows))
        print()
        print("Именованные отказы («н/о» в таблице -- причина здесь):")
        print(render_refusals(rows))
        print()
        print(render_summary(summ))
        print("пропущены (нет годового 10-K в последнем файле базы): %s" % (", ".join(skipped) or "—"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
