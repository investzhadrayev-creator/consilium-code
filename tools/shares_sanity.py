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

Использование:
  python3 tools/shares_sanity.py --facts-dir DIR [--json] [ТИКЕР ...]     # companyfacts из DIR/<ТИКЕР>.json
  python3 tools/shares_sanity.py --live [--json] [ТИКЕР ...]              # SEC живьём (SEC_USER_AGENT)
Без тикеров -- все тикеры базы, у которых последний файл оценки видел годовой 10-K.
"""
import datetime as dt
import glob
import json
import os
import sys
import xml.etree.ElementTree as ET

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


def _rows(facts, tax, tag, unit):
    try:
        return facts["facts"][tax][tag]["units"].get(unit) or []
    except (KeyError, TypeError, AttributeError):
        return []


def _dedupe(vals):
    seen, out = set(), []
    for v in vals:
        k = (v["end"], v["val"])
        if k not in seen:
            seen.add(k)
            out.append(v)
    return out


def cover_values(facts, accn):
    """Все значения dei:EntityCommonStockSharesOutstanding документа accn (10-K). Нет -- отказ (не ноль)."""
    rows = [{"end": r.get("end"), "val": r["val"]} for r in _rows(facts, "dei", "EntityCommonStockSharesOutstanding", "shares")
            if r.get("accn") == accn and r.get("form") == G.ANNUAL_FORM and num(r.get("val"))]
    rows = sorted(_dedupe(rows), key=lambda r: (r["end"] or "", r["val"]))
    if not rows:
        return refusal("NOT_READ", "на обложке документа %s нет dei:EntityCommonStockSharesOutstanding" % accn)
    return rows


def balance_values(facts, accn, end):
    """us-gaap:CommonStockSharesOutstanding на конец ФГ из документа accn (без разреза). Нет -- отказ."""
    rows = [{"end": r.get("end"), "val": r["val"]} for r in _rows(facts, "us-gaap", "CommonStockSharesOutstanding", "shares")
            if r.get("accn") == accn and r.get("form") == G.ANNUAL_FORM and r.get("end") == end and not r.get("start") and num(r.get("val"))]
    rows = _dedupe(rows)
    if not rows:
        return refusal("NOT_READ", "нет стандартного показателя CommonStockSharesOutstanding (без разреза) на %s в документе %s" % (end, accn))
    return rows


def printed_eps(facts, accn, end):
    """us-gaap:EarningsPerShareDiluted за ФГ с концом end из документа accn (без разреза по классам). Нет -- отказ."""
    rows = []
    for r in _rows(facts, "us-gaap", "EarningsPerShareDiluted", "USD/shares"):
        if r.get("accn") != accn or r.get("form") != G.ANNUAL_FORM or r.get("end") != end or not r.get("start") or not num(r.get("val")):
            continue
        if not G.DURATION_DAYS[0] <= G._days(r["start"], end) <= G.DURATION_DAYS[1]:
            continue
        rows.append({"end": end, "val": r["val"]})
    rows = _dedupe(rows)
    if not rows:
        return refusal("NOT_READ", "нет стандартного показателя EarningsPerShareDiluted без разреза по классам за ФГ, закончившийся %s, в документе %s" % (end, accn))
    return rows


def parse_instance_cover(xml_text):
    """Обложка из самого документа (XBRL-экземпляр *_htm.xml): ВСЕ значения dei:EntityCommonStockSharesOutstanding с классом, если он
    назван в разрезе (companyfacts такие значения теряет). -> [{"val", "end", "class"}] | отказ. Класс -- имя члена разреза или None."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        return refusal("NOT_READ", "экземпляр XBRL не разобран: %s" % str(e)[:80])
    loc = lambda t: t.rsplit("}", 1)[-1]   # noqa: E731
    ctx = {}
    for c in root:
        if loc(c.tag) == "context":
            dims = [m.text.strip() for m in c.iter() if loc(m.tag) in ("explicitMember", "typedMember") and (m.text or "").strip()]
            inst = [e.text for e in c.iter() if loc(e.tag) == "instant"]
            ctx[c.get("id")] = (dims, inst[0] if inst else None)
    out = []
    for e in root:
        if loc(e.tag) != "EntityCommonStockSharesOutstanding" or e.get("contextRef") not in ctx:
            continue
        try:
            v = float(e.text)
        except (TypeError, ValueError):
            continue
        dims, end = ctx[e.get("contextRef")]
        out.append({"val": v, "end": end, "class": ", ".join(dims) or None})
    return out or refusal("NOT_READ", "в экземпляре XBRL нет dei:EntityCommonStockSharesOutstanding")


def _val(f):
    return f["value"] if isinstance(f, dict) and not is_ref(f) and "value" in f else None


def measure(ticker, I, facts, inst_cover=None):
    """Одна строка таблицы. I -- inputs из файла базы (как их собрал расчёт), facts -- companyfacts SEC или None, inst_cover -- обложка из
    экземпляра XBRL документа (parse_instance_cover) или None; берётся только если companyfacts обложки не дал. Чистая функция."""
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
    row["cap"] = px * s0 if num(px) else refusal("NOT_COMPUTED", "капитализация не считается: цены нет")
    ni = _val((S.get("net_income") or [None])[0])
    row["net_income"] = ni if num(ni) else refusal("NOT_READ", "чистая прибыль последнего ФГ не прочитана")
    row["ni_over_cap"] = ratio(ni, row["cap"] if num(row["cap"]) else None, "нет чистой прибыли или капитализации")
    if not isinstance(facts, dict) or "facts" not in facts:
        no = refusal("NO_FACTS", "companyfacts SEC не получен")
        row.update(cover=no, balance=no, eps=no)
    else:
        accn = I.get("data_accn")
        row["cover"] = cover_values(facts, accn)
        row["cover_source"] = "companyfacts"
        if is_ref(row["cover"]) and inst_cover is not None and not is_ref(inst_cover):
            row["cover"], row["cover_source"] = inst_cover, "экземпляр XBRL документа %s (companyfacts обложку не содержит)" % accn
        row["balance"] = balance_values(facts, accn, ends[0])
        row["eps"] = printed_eps(facts, accn, ends[0])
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


def run(files, facts_for, inst_for=lambda t: None):
    """files: {тикер: путь}; facts_for(тикер) -> companyfacts | None. Тикеры без годового 10-K в последнем файле базы пропускаются (названы)."""
    rows, skipped = [], []
    for t, p in files.items():
        I = load_inputs(p)
        if not (I.get("filings") or {}).get("has_10k") or not I.get("ends"):
            skipped.append(t)
            continue
        r = measure(t, I, facts_for(t), inst_for(t))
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
        covs = "н/о" if is_ref(cov) else "; ".join("%.0f" % c["val"] for c in cov)
        eps = r.get("eps_printed")
        epss = "н/о" if is_ref(eps) or eps is None else "; ".join("%.4g" % e for e in eps)
        yoy = " · ".join(_fmt(y, "%.3f") for y in r.get("yoy") or [])
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            r["ticker"], _fmt(r["s0"], "%.0f"), covs, _fmt(r.get("cover_sum"), "%.0f"), _fmt(r.get("cover_max"), "%.0f"), _fmt(r.get("s0_over_sum")),
            _fmt(r.get("s0_over_max")), _fmt(r.get("balance_over_s0")), epss, _fmt(r.get("eps_check")), _fmt(r.get("price")),
            _fmt(r.get("cap"), "%.4g"), _fmt(r.get("ni_over_cap")), yoy))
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


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    fdir = None
    if "--facts-dir" in argv:
        fdir = argv[argv.index("--facts-dir") + 1]
        args = [a for a in args if a != fdir]
    idir = argv[argv.index("--instances-dir") + 1] if "--instances-dir" in argv else None
    if idir:
        args = [a for a in args if a != idir]
    live = "--live" in argv
    if not fdir and not live:
        print("нужен --facts-dir DIR или --live", file=sys.stderr)
        return 2
    files = latest_valuation_files(tickers=set(args) or None)
    if live:
        micro = os.path.join(ROOT, sorted(d for d in os.listdir(ROOT) if d.startswith("CONSILIUM_REPO_v4_2_"))[-1], "microservice")
        sys.path.insert(0, micro)
        import edgar_facts as ef

        def facts_for(t):
            try:
                return ef._companyfacts(ef._resolve_cik(t))
            except Exception as e:
                print("SEC недоступен для %s: %s" % (t, str(e)[:120]), file=sys.stderr)
                return None
    else:
        def facts_for(t):
            p = os.path.join(fdir, t + ".json")
            if not os.path.isfile(p):
                return None
            with open(p, encoding="utf-8") as fh:
                return json.load(fh)
    def inst_for(t):
        p = os.path.join(idir, t + ".xml") if idir else None
        if not p or not os.path.isfile(p):
            return None
        with open(p, "rb") as fh:
            return parse_instance_cover(fh.read())
    rows, skipped = run(files, facts_for, inst_for)
    summ = summarize(rows)
    if "--json" in argv:
        print(json.dumps({"rows": rows, "skipped_no_10k": skipped, "summary": summ, "band": BAND, "generated": dt.date.today().isoformat()},
                         ensure_ascii=False, indent=1, sort_keys=True))
    else:
        print(render_table(rows))
        print()
        print(render_summary(summ))
        print("пропущены (нет годового 10-K в последнем файле базы): %s" % (", ".join(skipped) or "—"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
