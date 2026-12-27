#!/usr/bin/env python3
"""Цифры иностранных компаний (форма 20-F / 6-K): годы из companyfacts, кварталы из таблиц пресс-релизов 6-K.

    python3 tools/foreign_facts.py --as-of YYYY-MM-DD --tickers ASML,NVO,DLO,NBIS [--since 2024-01-01] --out-dir Reports/quarterly_foreign

Инструмент только читает SEC и пишет файлы. В оценки, вердикты, отчёты и карточки НЕ подключён. ИИ в нём нет:
числа берутся программой из ячеек таблиц; ничего не пересказывается и не достаётся из памяти.
Результат -- ОТДЕЛЬНЫЙ каталог (не quarterly_long_v2): там доллары и US GAAP, здесь валюта и стандарт каждой компании.

ГЛАВНЫЙ ИНВАРИАНТ: Missing != zero != default. Чего нет -- {"refusal": причина}: нет масштаба (тысячи/миллионы),
нет валюты, у столбца нет названного конца периода, нет предыдущего накопленного значения, две таблицы дают разные числа.
Прочерк «—» в таблице -- не ноль, а отсутствие числа. Валюта НЕ пересчитывается. Число НЕ пересчитывается на акцию ADR.
Отказ по одному числу / релизу / компании не останавливает остальные.

Правила (задача №1322):
  * столбец -- только три месяца с названным концом периода; накопленные (6/9/12 мес.) -> квартал вычитанием
    method=ytd_minus_prior, нет предыдущего накопленного -> отказ;
  * отчётные (basis=reported) и скорректированные (basis=adjusted) числа не смешиваются; скорректированные -- отдельным списком;
  * continuing_operations у каждого числа (Nebius: бизнес продан, показатели переизданы); числа с разной базой в один ряд не ставятся;
  * контроль: сумма четырёх кварталов против года из 20-F (допуск 0,5 %), квартал год назад из нового релиза против старого (restated).
Правила (задача №1345):
  * дата расчёта (as-of) не может быть позже фактической даты по UTC: иначе отказ с причиной, файлы не пишутся;
  * в каждом JSON и в шапке COVERAGE / PR_TABLE -- generated_at_utc (фактическое время прогона), отдельно от as-of;
  * готовый файл НЕ перезаписывается: повторный прогон за ту же дату -- названный отказ (код 3), файлы не тронуты.
    Новая редакция пишется только явным ключом --revision N (N >= 2): имена вида <ТИКЕР>_<дата>_rN.json; занятая редакция -- тот же отказ;
  * строка капзатрат пишется как напечатана; сумма «основные средства + нематериальные активы» НЕ вычисляется: объединённая строка
    отчёта (capex_incl_intangibles) и отдельная покупка нематериальных активов (capex_intangibles) -- отдельные ряды рядом с capex.
Код возврата: 0 -- получена хотя бы одна компания; 2 -- неверные аргументы / нет SEC_USER_AGENT / as-of позже сегодняшней даты UTC;
3 -- файлы за эту дату (редакцию) уже есть, ничего не записано; 4 -- ни одной компании.
Сетевой код и User-Agent -- из edgar_facts новейшего дерева (через tools/quarterly_facts.py), не дублируются.
"""
import argparse
import calendar
import datetime as dt
import html.parser
import json
import os
import re
import sys
from decimal import Decimal

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import earnings_releases as R   # noqa: E402  (сеть, parse_index, _live_deps; подключает edgar_facts)

ef = R.ef

YEAR_TOL = 0.005            # сумма четырёх кварталов против года: до 0,5 % -- сходится
YEARS_BACK = 8
SINCE_DEFAULT = "2024-01-01"
DATE_TOL_DAYS = 7           # конец периода в разных релизах (52/53 недели) -- тот же квартал, если не дальше 7 дней
FLOW = ["revenue", "operating_income", "pretax_income", "net_income", "net_income_continuing", "eps_diluted", "shares_diluted", "ocf", "capex"]
CAPEX_EXTRA = ["capex_intangibles", "capex_incl_intangibles"]   # второй ряд капзатрат: только строки, названные в отчёте явно
QUARTER_METRICS = ["revenue", "operating_income", "net_income", "net_income_continuing", "eps_diluted", "eps_basic", "ocf", "capex"] + CAPEX_EXTRA
CORE_METRICS = {"revenue", "operating_income", "net_income", "net_income_continuing", "eps_diluted"}   # «основные показатели» релиза
MIN_CORE = 2                # документ, где найдено меньше двух основных показателей, пропускается -- с записью в document_refusals
RELEASE_LAG_DAYS = 45       # квартал, закончившийся позже (as_of - 45 дней), релиза ещё могло не иметь: в «нет релиза» не входит
ADDITIVE = {"revenue", "operating_income", "net_income", "net_income_continuing", "ocf", "capex", "capex_intangibles", "capex_incl_intangibles"}   # сумма кварталов обязана равняться году
STANDARD = {"us-gaap": "US GAAP", "ifrs-full": "IFRS"}

YEAR_TAGS = {
    "us-gaap": {
        "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
                    "RevenueFromContractWithCustomerIncludingAssessedTax"],
        "operating_income": ["OperatingIncomeLoss"],
        "pretax_income": ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
                          "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"],
        "net_income": ["NetIncomeLoss", "ProfitLoss"],
        "net_income_continuing": ["IncomeLossFromContinuingOperations"],
        "eps_diluted": ["EarningsPerShareDiluted"],
        "shares_diluted": ["WeightedAverageNumberOfDilutedSharesOutstanding"],
        "ocf": ["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
        "capex": ["PaymentsToAcquirePropertyPlantAndEquipment"],
    },
    "ifrs-full": {
        "revenue": ["Revenue"],
        "operating_income": ["ProfitLossFromOperatingActivities"],
        "pretax_income": ["ProfitLossBeforeTax"],
        "net_income": ["ProfitLoss"],
        "net_income_continuing": ["ProfitLossFromContinuingOperations"],
        "eps_diluted": ["DilutedEarningsLossPerShare"],
        "shares_diluted": ["AdjustedWeightedAverageShares", "WeightedAverageShares"],
        "ocf": ["CashFlowsFromUsedInOperatingActivities"],
        "capex": ["PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"],
    },
}
# Деньги и долг -- моментные факты. Долг НЕ суммируется из частей: каждая часть -- отдельный ряд со своим тегом.
INSTANT_TAGS = {
    "us-gaap": {"cash": ["CashAndCashEquivalentsAtCarryingValue"],
                "debt_long_term": ["LongTermDebt", "LongTermDebtNoncurrent"], "debt_current": ["LongTermDebtCurrent", "DebtCurrent"],
                "debt_convertible_notes": ["ConvertibleNotesPayable", "ConvertibleDebt"]},
    "ifrs-full": {"cash": ["CashAndCashEquivalents"], "debt_total_borrowings": ["Borrowings"],
                  "debt_noncurrent": ["NoncurrentPortionOfNoncurrentBorrowings"], "debt_current": ["CurrentBorrowings"]},
}
FORMS_ANNUAL = ("20-F", "20-F/A")


class Refuse(Exception):
    pass


def refuse(why):
    return {"refusal": why}


def _d(s):
    return dt.date.fromisoformat(s)


# =====================================================================================================================
# ГОДЫ: companyfacts, формы 20-F и 20-F/A
# =====================================================================================================================

def _taxonomy(facts):
    """Какой стандарт компания подаёт в годовых отчётах: у какой таксономии больше фактов в 20-F. Не угадывается по названию."""
    best, best_n = None, 0
    for tx in ("us-gaap", "ifrs-full"):
        n = 0
        for x in (facts.get("facts", {}).get(tx) or {}).values():
            for rows in x.get("units", {}).values():
                n += sum(1 for r in rows if r.get("form") in FORMS_ANNUAL)
        if n > best_n:
            best, best_n = tx, n
    return best


def _annual_rows(facts, tx, tag, instant=False):
    out = []
    x = (facts.get("facts", {}).get(tx) or {}).get(tag)
    if not x:
        return out
    for unit, rows in x.get("units", {}).items():
        for r in rows:
            if r.get("form") not in FORMS_ANNUAL or not r.get("end"):
                continue
            if instant:
                if r.get("start"):
                    continue
            else:
                if not r.get("start") or not 340 <= (_d(r["end"]) - _d(r["start"])).days <= 380:
                    continue
            cur = unit.split("/")[0] if "/" in unit else unit
            out.append({"value": r["val"], "unit": unit, "currency": None if unit in ("shares", "pure") else cur,
                        "tag": tag, "accn": r.get("accn"), "filed": r.get("filed"), "form": r.get("form"),
                        "start": r.get("start"), "end": r["end"], "fy": r.get("fy")})
    return out


def _pick_latest(rows):
    """Из нескольких подач одного периода -- последняя по дате подачи; расходящиеся значения остаются в other_values."""
    rows = sorted(rows, key=lambda r: (r["filed"] or "", r["accn"] or ""))
    last = rows[-1]
    others = [{"value": r["value"], "accn": r["accn"], "filed": r["filed"], "form": r["form"]}
              for r in rows[:-1] if r["value"] != last["value"]]
    res = dict(last)
    if others:
        res["other_values"] = others
    return res


def years_block(facts, n_years=YEARS_BACK):
    tx = _taxonomy(facts)
    if not tx:
        return None, {"refusal": "в companyfacts нет ни us-gaap, ни ifrs-full фактов из форм 20-F / 20-F/A"}
    std = STANDARD[tx]
    res = {}
    for field in FLOW:
        by_end = {}
        for tag in YEAR_TAGS[tx][field]:
            for r in _annual_rows(facts, tx, tag):
                by_end.setdefault(r["end"], {}).setdefault(tag, []).append(r)
        ends = sorted(by_end, reverse=True)[:n_years]
        if not ends:
            res[field] = refuse("нет годовых фактов в формах 20-F/20-F/A по тегам: " + ", ".join(YEAR_TAGS[tx][field]))
            continue
        seq = []
        for e in sorted(ends):
            for tag in YEAR_TAGS[tx][field]:         # первый по списку тег, у которого есть значение за этот год
                if tag in by_end[e]:
                    v = _pick_latest(by_end[e][tag])
                    v["accounting_standard"] = std
                    v["taxonomy"] = tx
                    seq.append(v)
                    break
        res[field] = seq
    for field, tagmap in INSTANT_TAGS[tx].items():
        series = []
        found_tags = []
        for tag in tagmap:
            by_end = {}
            for r in _annual_rows(facts, tx, tag, instant=True):
                by_end.setdefault(r["end"], []).append(r)
            if by_end:
                found_tags.append(tag)
                for e in sorted(by_end, reverse=True)[:n_years]:
                    v = _pick_latest(by_end[e])
                    v["accounting_standard"] = std
                    v["taxonomy"] = tx
                    series.append(v)
        res[field] = sorted(series, key=lambda v: (v["tag"], v["end"])) if series else refuse(
            "нет годовых моментных фактов по тегам: " + ", ".join(tagmap))
    return res, {"taxonomy": tx, "accounting_standard": std}


# =====================================================================================================================
# ТАБЛИЦЫ из HTML (ячейки с colspan и пустые ячейки сохраняются -- по ним выравниваются столбцы)
# =====================================================================================================================

ZW = dict.fromkeys(map(ord, "​‌‍⁠﻿"), None)


def clean(s):
    return " ".join((s or "").translate(ZW).replace("\xa0", " ").split())


class Table:
    def __init__(self, caption, rows, source="html_table"):
        self.caption = caption         # до трёх последних непустых строк текста перед таблицей (дословно)
        self.rows = rows               # [[(text, c0, c1), ...]] -- ячейки со столбцовыми позициями
        self.source = source
        self.header_inferred = False   # заголовок столбцов взят с той же страницы ниже рядов, а не стоит над ними


class _Tables(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.lines, self.cur = [], [], []
        self.skip = 0
        self.ix_header = 0
        self.depth = 0
        self.table = None
        self.row = None
        self.cell = None
        self.col = 0
        self.cell_depth = 0

    def _flush(self):
        t = clean("".join(self.cur))
        if t:
            self.lines.append(t)
        self.cur = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "ix:header":
            self.ix_header += 1
        elif tag == "table":
            self.depth += 1
            if self.depth == 1:
                self._flush()
                self.table = {"caption": self.lines[-3:], "rows": []}
        elif self.depth == 1 and tag == "tr":
            self.row, self.col = [], 0
        elif self.depth == 1 and self.row is not None and tag in ("td", "th"):
            try:
                span = max(1, int(a.get("colspan", "1")))
            except ValueError:
                span = 1
            self.cell = {"t": [], "c0": self.col, "span": span}
            self.col += span
        elif self.depth > 1 and tag in ("td", "th"):
            self.cell_depth += 1
        elif tag in ("br", "p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6") and self.cell is None and self.depth == 0:
            self._flush()
        elif tag in ("br", "p", "div") and self.cell is not None:
            self.cell["t"].append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag == "ix:header":
            self.ix_header = max(0, self.ix_header - 1)
        elif tag == "table":
            if self.depth == 1 and self.table is not None:
                self.tables.append(self.table)
                self.table = None
            self.depth = max(0, self.depth - 1)
        elif self.depth == 1 and tag in ("td", "th") and self.cell is not None:
            self.row.append((clean("".join(self.cell["t"])), self.cell["c0"], self.cell["c0"] + self.cell["span"]))
            self.cell = None
        elif self.depth == 1 and tag == "tr" and self.row is not None:
            if any(c[0] for c in self.row):
                self.table["rows"].append(self.row)
            self.row = None
        elif tag in ("p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6") and self.cell is None and self.depth == 0:
            self._flush()

    def handle_data(self, data):
        if self.skip or self.ix_header:
            return
        if self.cell is not None:
            self.cell["t"].append(data)
        elif self.depth == 0:
            self.cur.append(data)


def html_tables(raw):
    p = _Tables()
    p.feed(raw)
    p.close()
    p._flush()
    return [Table(t["caption"], t["rows"]) for t in p.tables if t["rows"]]


# --- «таблицы» без тегов таблицы: текстовый слой слайдов (ASML, приложение 99.3). Колонки размечены двойными пробелами ---

NUM = r"\(?-?\d[\d,]*\.?\d*\)?"
_SLIDE_RE = re.compile(r'<FONT[^>]*font-size:1pt[^>]*>(.*?)</FONT>', re.S | re.I)
_NUMRUN = re.compile(r"(?:(?<=\s)|^)((?:%s|—|–)(?:\s*%%)?(?:\s+(?:%s|—|–)(?:\s*%%)?)*)(?=\s|$)" % (NUM, NUM))
_SLIDE_TITLE = re.compile(r"((?:Quarterly )?Summary US GAAP Consolidated (?:Statements of Operations|Balance Sheets|Statements of Cash Flows)"
                          r"|(?:Quarterly )?Summary US GAAP Ratios and Other Data)")
_DATES = re.compile(r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{1,2},)", re.I)


_HEAD_RE = re.compile(r"((?:(?:three|six|nine|twelve) months ended\s+)*)((?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{1,2},\s*)+)"
                      r"(\(unaudited[^)]*\))\s*((?:(?:19|20)\d\d\s+)+)", re.I)
ANCHOR_NET_INCOME = re.compile(r"(?:^|\s)net income$", re.I)


def _slide_rows(body, ncols):
    """Ряды «подпись + ровно ncols чисел» из текста слайда. Процентные значки отбрасываются."""
    rows, pos = [], 0
    for m in _NUMRUN.finditer(body):
        label = clean(body[pos:m.start()])
        nums = [n for n in m.group(1).split() if n != "%"]
        pos = m.end()
        if len(nums) != ncols or not label:
            continue
        rows.append([(label, 0, 1)] + [(n, 1 + i, 2 + i) for i, n in enumerate(nums)])
    return rows


def slide_tables(raw):
    """Каждый скрытый текстовый блок слайда -> Table. Ряд = подпись + ровно столько чисел, сколько столбцов с датами/годами.
    Заголовок столбцов («Three months ended <даты> (unaudited, ...) <годы>», регистр слова unaudited в релизах разных лет разный)
    ищется в блоке целиком. Если он стоит не в начале (отчёт о движении денег: заголовок виден только над разделом «финансовая
    деятельность»), ряды ДО него -- отдельная Table с пометкой header_inferred: заголовок ей дан не текстом над рядами, а с той же
    страницы ниже; extract_doc принимает такие числа только после сверки строки «Net income» с явно озаглавленной таблицей документа.
    Нет заголовка столбцов в тексте слоя -- Table без заголовка (числа из него будут отвергнуты: у столбца нет названного периода)."""
    out = []
    for blk in _SLIDE_RE.findall(raw):
        t = html.unescape(blk).replace("\xa0", " ")
        titles = _SLIDE_TITLE.findall(t)
        title = titles[-1] if titles else ""
        head = _HEAD_RE.search(t)
        dates = _DATES.findall(head.group(2)) if head else []
        years = head.group(4).split() if head else []
        if head and dates and len(dates) == len(years):
            # заголовок: «Three months ended» над датами; столбец i -> «<Три месяца> <дата> <год>»
            lead = clean(head.group(1))
            hdr = [(lead + " " + d.strip() + " " + y, 1 + i, 2 + i) for i, (d, y) in enumerate(zip(dates, years))]
            hrow = [(clean(head.group(3)), 0, 1)] + hdr
            rows = [hrow] + _slide_rows(t[head.end():], len(dates))
            if len(rows) > 1:
                out.append(Table([title], rows, source="slide_text_layer"))
            pre = _slide_rows(t[:head.start()], len(dates))
            if pre:
                tb = Table([title], [hrow] + pre, source="slide_text_layer")
                tb.header_inferred = True
                out.append(tb)
            continue
        # блок без заголовка столбцов: ряды берутся, но заголовка нет -> числа будут отвергнуты по периоду
        rows, pos = [], 0
        for m in _NUMRUN.finditer(t):
            label = clean(t[pos:m.start()])
            pos = m.end()
            nums = [n for n in m.group(1).split() if n != "%"]
            if label and len(nums) >= 2:
                rows.append([(label, 0, 1)] + [(n, 1 + i, 2 + i) for i, n in enumerate(nums)])
        if rows:
            out.append(Table([title], rows, source="slide_text_layer"))
    return out


# --- разбор строки таблицы ---

DECO = {"$", "€", "£", "us$", "usd", "eur", "dkk", "(€)", "($)"}
NUM_RE = re.compile(r"^\(?\s*-?\d[\d,]*\.?\d*\s*\)?$|^\(?\s*-?\.\d+\s*\)?$")
DASH = {"—", "–", "-", "−", "— —"}
YEARISH = re.compile(r"^(?:19|20)\d\d$")


def parse_number(text):
    """-> (value|None, printed). Скобки = минус. None -- не число. Прочерк -> (None, '—') отдельно через DASH."""
    t = text.strip()
    if not NUM_RE.match(t):
        return None
    neg = t.startswith("(") or t.startswith("-")
    core = re.sub(r"[()\s,-]", "", t)
    try:
        v = float(core)
    except ValueError:
        return None
    return -v if neg else v


def split_row(cells):
    """-> (label|None, [ {printed, value|None(dash), c0, c1, pct} ], texts_without_numbers). Подпись -- первая текстовая ячейка."""
    label, nums, texts = None, [], []
    pending_close = False
    for text, c0, c1 in cells:
        t = clean(text)
        if not t:
            continue
        low = t.lower()
        if low in DECO:
            continue
        if t == ")" and nums:
            continue
        if t in ("%", ")%") and nums:
            nums[-1]["pct"] = True
            continue
        if t in DASH:
            nums.append({"printed": t, "value": None, "dash": True, "c0": c0, "c1": c1, "pct": False})
            continue
        if re.match(r"^\(\s*\d[\d,]*\.?\d*$", t):        # «(130.2» -- закрывающая скобка в соседней ячейке
            v = parse_number(t + ")")
            nums.append({"printed": t + ")", "value": v, "c0": c0, "c1": c1, "pct": False})
            continue
        v = parse_number(t)
        if v is not None and (label is not None or nums):
            nums.append({"printed": t, "value": v, "c0": c0, "c1": c1, "pct": t.endswith("%")})
            continue
        if re.match(r"^-?\d[\d,]*\.?\d*\s*%$|^\(\s*\d[\d,]*\.?\d*\s*\)\s*%$", t):
            neg = t.startswith("(") or t.startswith("-")
            vv = float(re.sub(r"[()\s,%-]", "", t))
            nums.append({"printed": t, "value": -vv if neg else vv, "c0": c0, "c1": c1, "pct": True})
            continue
        if label is None and not nums:
            label = t
        else:
            texts.append((t, c0, c1))
    return label, nums, texts


def norm_label(label):
    s = clean(label).lower()
    s = re.sub(r"\(\s*\d{1,2}\s*\)\s*$", "", s)           # сноска «(1)» в конце
    s = re.sub(r"[¹²³*†‡]+$", "", s)
    s = re.sub(r"(?<=[a-z\)])\s?\d{1}$", "", s)           # сноска-цифра, приклеенная к слову: «Blood disorders1»
    s = re.sub(r"[:;]\s*$", "", s)
    return " ".join(s.split())


def parse_table(tb):
    """Разбор Table -> dict(header=[...], rows=[...]) или None. Заголовок -- ряды до первой строки с подписью и не годовыми числами."""
    header, data = [], []
    in_header = True
    for cells in tb.rows:
        label, nums, texts = split_row(cells)
        vals = [n for n in nums if not n["pct"]]
        yearish = vals and all(YEARISH.match(n["printed"]) for n in vals)
        if in_header and (not vals or yearish) and not (label and vals and not yearish):
            header.append(cells)
            continue
        if in_header and not vals and not label:
            header.append(cells)
            continue
        in_header = False
        data.append((label, nums, cells))
    return {"header": header, "rows": data}


def column_parts(header_rows, n):
    """Для числовой ячейки n (c0, c1) -- тексты заголовка, перекрывающие её столбцы (сверху вниз), без подписи-единиц в 0-м столбце."""
    parts = []
    for cells in header_rows:
        row_parts = []
        for text, c0, c1 in cells:
            t = clean(text)
            if t and c0 < n["c1"] and c1 > n["c0"] and not (c0 == 0 and c1 <= n["c0"]):
                row_parts.append(t)
        if row_parts:
            parts.append(" ".join(row_parts))
    return parts


MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
DATE_RE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})\s*,?\s*((?:19|20)\d\d)\b", re.I)
MONTHS_RE = [
    (3, re.compile(r"\b(three|3)[- ]months?\b|\bquarter\b|\bq[1-4]\b|\b13[- ]weeks?\b", re.I)),
    (6, re.compile(r"\b(six|6)[- ]months?\b|\bh1\b|\b6m\b|\bfirst half\b", re.I)),
    (9, re.compile(r"\b(nine|9)[- ]months?\b|\b9m\b", re.I)),
    (12, re.compile(r"\b(twelve|12)[- ]months?\b|\byear ended\b|\bfull[- ]year\b|\bfy\b", re.I)),
]
QCODE_RE = re.compile(r"\bq([1-4])\s*((?:19|20)\d\d)\b", re.I)
MCODE_RE = re.compile(r"\b(6|9)m\s*((?:19|20)\d\d)\b", re.I)


def last_day(y, m):
    return dt.date(y, m, calendar.monthrange(y, m)[1])


def doc_period_end(text):
    """«1 January 2026 to 30 September 2026» -- период отчёта, названный в самом документе (Novo Nordisk)."""
    m = re.search(r"\b1 January\s+((?:19|20)\d\d)\s+to\s+(\d{1,2})\s+([A-Za-z]+)\s+((?:19|20)\d\d)", text)
    if not m:
        return None
    mon = MONTHS.get(m.group(3)[:3].lower())
    if not mon or m.group(1) != m.group(4):
        return None
    try:
        return dt.date(int(m.group(4)), mon, int(m.group(2)))
    except ValueError:
        return None


CAL_RES = [
    (re.compile(r"\bq([1-4])\s*((?:19|20)\d\d)\b", re.I), "q", 1, 2),
    (re.compile(r"\b((?:19|20)\d\d)\s*q([1-4])\b", re.I), "q", 2, 1),
    (re.compile(r"\bh([12])\s*((?:19|20)\d\d)\b", re.I), "h", 1, 2),
    (re.compile(r"\b((?:19|20)\d\d)\s*h([12])\b", re.I), "h", 2, 1),
    (re.compile(r"\b([69])m\s*((?:19|20)\d\d)\b", re.I), "m", 1, 2),
    (re.compile(r"\b((?:19|20)\d\d)\s*([69])m\b", re.I), "m", 2, 1),
]


def _calendar_code(s):
    """Колонка вида «Q3 2026», «2024 Q1», «H1 2025», «9M 2026», голый год -> (months, year, month_of_end) или None."""
    for rx, kind, gn, gy in CAL_RES:
        m = rx.search(s)
        if m:
            n, y = int(m.group(gn)), int(m.group(gy))
            if kind == "q":
                return 3, y, n * 3
            if kind == "h":
                return (6, y, 6) if n == 1 else None
            return n, y, n
    if re.fullmatch(r"(?:19|20)\d\d", s.strip()):
        return 12, int(s.strip()), 12
    return None


def parse_column(parts, doc_end):
    """parts -- тексты заголовка. -> (months, end_date) или refusal. Конец периода должен быть НАЗВАН: дата в заголовке
    либо календарный код («Q3 2026», «2024 Q1», «H1 2025», «9M 2026», год) + документ, который сам называет период «1 января … по …»
    (так доказано, что финансовый год календарный)."""
    s = " ".join(parts)
    if not s:
        return refuse("у столбца нет заголовка")
    if "%" in s or re.search(r"\bchange\b|\bgrowth\b|\byoy\b|\bcer\b", s, re.I):
        return refuse("столбец изменений, не значений")
    hit = {m for m, rx in MONTHS_RE if rx.search(s)}
    if len(hit) > 1:
        return refuse("в заголовке столбца названы несколько длительностей (%s): столбец не определён: «%s»" % (sorted(hit), s))
    months = next(iter(hit)) if hit else None
    d = DATE_RE.search(s)
    if d:
        try:
            end = dt.date(int(d.group(3)), MONTHS[d.group(1).lower()[:3]], int(d.group(2)))
        except ValueError:
            return refuse("дата в заголовке не разобрана: «%s»" % s)
        if months is None:
            return refuse("не названа длительность периода (три месяца / накопленный): «%s»" % s)
        return months, end
    code = _calendar_code(s)
    if code is None:
        if months is None:
            return refuse("не названа длительность периода (три месяца / накопленный): «%s»" % s)
        return refuse("у столбца нет названного конца периода: «%s»" % s)
    m_code, y, mon = code
    if months is not None and months != m_code:
        return refuse("длительность в заголовке противоречива: «%s»" % s)
    if not doc_end or doc_end != last_day(doc_end.year, doc_end.month) or doc_end.month % 3:
        return refuse("столбец «%s»: конец периода не назван датой, а документ не называет календарный период «1 января … по …»" % s)
    if y > doc_end.year:
        return refuse("столбец «%s»: год позже периода документа" % s)
    if m_code == 12 and doc_end.month != 12:
        return refuse("столбец «%s»: годовой столбец в документе не за полный год" % s)
    return m_code, last_day(y, mon)


# --- метрики: подписи строк ---

def _m(rx):
    return re.compile(rx)


CASH_NEG = re.compile(r"investing|financing|continuing|discontinued|before|per share|free cash")
LABEL_RULES = [
    ("revenue", _m(r"^(?:total )?(?:net )?(?:revenues?|sales)(?: from continuing operations)?$|^total net sales$|^net revenues?$")),
    ("operating_income", _m(r"^(?:operating (?:profit|income)(?: ?/ ?\(?loss\)?| \(loss\))?|operating \(?loss\)? ?/ ?(?:profit|income)"
                           r"|(?:income|profit|loss)(?: ?/ ?\(?(?:income|profit|loss)\)?)? from operations"
                           r"|\(?loss\)? ?/ ?(?:income|profit) from operations|income \(loss\) from operations)$")),
    ("net_income_continuing", _m(r"^net (?:income|profit|loss)(?: ?/ ?\(?(?:income|profit|loss)\)?)? from continuing operations$")),
    ("net_income", _m(r"^(?:net (?:income|profit|loss)(?: ?/ ?\(?(?:income|profit|loss)\)?| \(loss\))?|profit for the (?:period|year)"
                      r"|net \(?loss\)? ?/ ?(?:income|profit))$")),
    ("eps_diluted", _m(r"^diluted (?:net )?(?:income |earnings |profit )?(?:\(?loss\)? ?/ ?)?(?:income |earnings )?(?:/ ?\(?loss\)? )?per (?:ordinary )?share(?:/adr| / adr)?(?: \([a-z$€]*\))?$|^diluted earnings per share.*$")),
    ("eps_basic", _m(r"^basic (?:net )?(?:income |earnings |profit )?(?:\(?loss\)? ?/ ?)?(?:income |earnings )?(?:/ ?\(?loss\)? )?per (?:ordinary )?share(?: \([a-z$€]*\))?$|^basic earnings per share.*$")),
    ("capex", _m(r"^(?:purchases? of|payments? (?:for|to acquire)|acquisitions? of) property(?:,| and) plant and equipment$|^purchases? of property and equipment$|^capital expenditures?$")),
    # второй ряд: только явно названные строки. Объединённая строка отчёта и отдельная покупка нематериальных активов -- разные числа
    ("capex_incl_intangibles", _m(r"^(?:purchases? of|payments? (?:for|to acquire)|acquisitions? of) property(?:, plant)? and equipment and intangible assets$")),
    ("capex_intangibles", _m(r"^(?:purchases?|acquisitions?|additions?|payments?)(?: (?:of|for|to acquire))? (?:other )?intangible assets$")),
]
EXPLICIT_INTANGIBLE_LABELS = "Purchase(s)/Acquisition(s)/Additions/Payments (of|for|to acquire) [other] intangible assets"


EPS_SECTION = re.compile(r"^net (?:income|profit|loss)(?: ?/ ?\(?(?:income|profit|loss)\)?| \(loss\))? per share attributable to ordinary shareholders$")


def classify_in_section(label, section):
    """Строка «Basic» / «Diluted» без слова «на акцию» в подписи: что это, говорит заголовок раздела над ней (Nebius). Берётся только раздел
    «Net income / (loss) per share attributable to ordinary shareholders» -- общая прибыль на акцию. Разделы «from continuing operations» и
    «from discontinued operations» -- другие числа, в этот ряд не входят. -> (metric|None, adjusted:False)."""
    n = norm_label(label)
    if n not in ("basic", "diluted") or not section:
        return None, False
    if EPS_SECTION.match(norm_label(section)):
        return "eps_" + n, False
    return None, False


SECTION_PREFIX = re.compile(r"^cash flows? from (?:operating|investing|financing) activities:?\s+")


def classify_label(label):
    """-> (metric|None, adjusted:bool). Строка «Adjusted …» -- скорректированная база, отдельно от отчётной."""
    n = norm_label(label)
    adj = False
    if n.startswith("adjusted "):
        adj, n = True, n[len("adjusted "):]
    sec = SECTION_PREFIX.match(n)
    if sec and dict(LABEL_RULES)["capex"].match(n[sec.end():]):
        return "capex", adj      # текстовый слой слайда без переводов строк: заголовок раздела приклеен к подписи первой строки раздела
    if n.startswith("net cash") and "operating activities" in n and not CASH_NEG.search(n):
        return "ocf", adj
    if n.startswith("net cash") is False and n == "cash flows from operating activities":
        return None, adj
    for metric, rx in LABEL_RULES:
        if rx.match(n):
            return metric, adj
    return None, adj


SCALE_RULES = [(1e9, re.compile(r"in billions|\bbillions?\b", re.I)),
               (1e6, re.compile(r"in millions|\bmillions?\b|\bmn\b", re.I)),
               (1e3, re.compile(r"in thousands|\bthousands?\b|\$\s?000|'000", re.I))]
CUR_RULES = [("EUR", re.compile(r"€|\beuros?\b|\bEUR\b", re.I)), ("USD", re.compile(r"U\.S\. dollars?|US\$|\bUSD\b|(?<!\w)\$(?!\w)", re.I)),
             ("DKK", re.compile(r"\bDKK\b|Danish kron", re.I)),
             ("RUB", re.compile(r"\bRUB\b|₽|\brubles?\b|\broubles?\b", re.I))]
NONGAAP_RE = re.compile(r"non-?gaap|non-?ifrs|adjusted|constant exchange|reconciliation of", re.I)


def table_context_text(tb, parsed):
    """Текст ВНУТРИ таблицы (заголовок и первые строки-разделы без чисел)."""
    bits = []
    for cells in parsed["header"]:
        bits.append(" ".join(clean(c[0]) for c in cells))
    for label, nums, cells in parsed["rows"][:2]:
        if label and not [n for n in nums if not n.get("dash") and n["value"] is not None]:
            bits.append(label)
    return " \n".join(bits)


def _detect(rules, inside, caption, none_msg, many_msg):
    """Сначала текст внутри таблицы; подпись перед таблицей -- только если внутри ничего нет (в соседней фразе бывают другие единицы)."""
    for text in (inside, caption):
        found = {k for k, rx in rules if rx.search(text)}
        if len(found) == 1:
            return found.pop(), None
        if len(found) > 1:
            return None, many_msg % sorted(found)
    return None, none_msg


def detect_scale(inside, caption=""):
    return _detect(SCALE_RULES, inside, caption, "в заголовке таблицы нет масштаба (тысячи/миллионы)", "в таблице названы разные масштабы: %s")


def detect_currency(inside, caption=""):
    return _detect(CUR_RULES, inside, caption, "в заголовке таблицы нет валюты", "в таблице названы разные валюты: %s")


def decimals(printed):
    m = re.search(r"\.(\d+)", printed)
    return len(m.group(1)) if m else 0


# =====================================================================================================================
# КВАРТАЛЫ: извлечение из одного документа
# =====================================================================================================================

def _net_income_by_column(tb, p, doc_end):
    """Явно озаглавленная таблица -> {(месяцы, конец периода): значение «Net income» в единицах валюты}. Опорные числа для сверки заголовка."""
    scale, _ = detect_scale(table_context_text(tb, p), " \n".join(tb.caption))
    out = {}
    if scale is None:
        return out
    for label, nums, cells in p["rows"]:
        if not label or classify_label(label) != ("net_income", False):
            continue
        for n in nums:
            if n["pct"] or n.get("dash") or n["value"] is None:
                continue
            col = parse_column(column_parts(p["header"], n), doc_end)
            if not isinstance(col, dict):
                out.setdefault((col[0], col[1].isoformat()), set()).add(n["value"] * scale)
    return out


def verify_inferred_header(tb, p, reference, doc_end):
    """Таблица без заголовка над рядами (header_inferred): столбцы названы текстом ниже на той же странице. Принимаем это только если
    строка «Net income» этой таблицы совпала по КАЖДОМУ столбцу с «Net income» явно озаглавленной таблицы того же документа за тот же
    период. -> (True, пояснение) | (False, причина). Порядок столбцов сам по себе периода не доказывает."""
    scale, _ = detect_scale(table_context_text(tb, p), " \n".join(tb.caption))
    anchor = next(((label, nums) for label, nums, cells in p["rows"] if label and ANCHOR_NET_INCOME.search(clean(label))), None)
    if anchor is None:
        return False, "заголовок столбцов стоит ниже рядов на той же странице, а строки «Net income» для сверки в таблице нет"
    if scale is None:
        return False, "заголовок столбцов стоит ниже рядов на той же странице, масштаб для сверки не назван"
    nums = [n for n in anchor[1] if not n["pct"]]
    if len(nums) < 2:
        return False, "заголовок столбцов стоит ниже рядов на той же странице, в строке «Net income» меньше двух столбцов для сверки"
    cols = []
    for n in nums:
        col = parse_column(column_parts(p["header"], n), doc_end)
        if isinstance(col, dict) or n.get("dash") or n["value"] is None:
            return False, "заголовок столбцов стоит ниже рядов на той же странице, столбец «Net income» не разобран"
        ref = reference.get((col[0], col[1].isoformat()))
        if not ref or not any(abs(n["value"] * scale - r) <= 1e-6 * max(1.0, abs(r)) for r in ref):
            return False, ("заголовок столбцов стоит ниже рядов на той же странице; «Net income» %s не совпал с явно озаглавленной "
                           "таблицей документа за %s мес. по %s: порядок столбцов не принят" % (n["printed"], col[0], col[1].isoformat()))
        cols.append((n, col, ref))
    # Сверка по одной строке ловит перестановку столбцов, только если прибыли разных периодов РАЗНЫЕ. Если в явно озаглавленной таблице
    # у двух периодов этой таблицы «Net income» одинаков, перестановка незаметна: отказ, а не «совпало».
    for n, col, ref in cols:
        for n2, col2, ref2 in cols:
            if col2 != col and any(abs(a - b) <= 1e-6 * max(1.0, abs(a)) for a in ref for b in ref2):
                return False, ("заголовок столбцов стоит ниже рядов на той же странице; в явно озаглавленной таблице «Net income» за %s мес. по %s "
                               "и за %s мес. по %s одинаков: перестановку столбцов такая сверка не ловит, порядок столбцов не принят"
                               % (col[0], col[1].isoformat(), col2[0], col2[1].isoformat()))
    return True, ("заголовок столбцов взят с той же страницы ниже рядов, а не сверху. Доказательство только одно: строка «Net income» совпала с "
                  "явно озаглавленной таблицей документа по %d столбцам (%s); остальные строки таблицы этой сверкой не проверялись"
                  % (len(nums), "; ".join("%s мес. по %s" % (c[0], c[1].isoformat()) for _n, c, _r in cols)))


def extract_doc(raw, text_for_period, std):
    """-> (observations, refusals). observation -- одно число из ячейки. Только три месяца и накопленные 6/9/12 мес. (YTD)."""
    tables = html_tables(raw)
    flat = slide_tables(raw)
    tables = tables + flat
    doc_end = doc_period_end(text_for_period)
    obs, refs = [], []
    parsed_all = []
    for tb in tables:
        p = parse_table(tb)
        if not p["rows"]:
            continue
        core = set()
        for label, nums, cells in p["rows"]:
            if label:
                m, adj = classify_label(label)
                if m and not adj:
                    core.add(m)
        parsed_all.append((tb, p, core))
    reference = {}
    for tb, p, core in parsed_all:
        if not tb.header_inferred:
            for k, v in _net_income_by_column(tb, p, doc_end).items():
                reference.setdefault(k, set()).update(v)
    for tb, p, core in parsed_all:
        if tb.header_inferred:
            inferred_ok, inferred_why = verify_inferred_header(tb, p, reference, doc_end)
        ctx = table_context_text(tb, p)
        nongaap = bool(NONGAAP_RE.search(ctx + " " + (tb.caption[-1] if tb.caption else "")))
        score = len(core & {"revenue", "operating_income", "net_income", "eps_diluted", "ocf", "capex", "net_income_continuing"})
        cap = " \n".join(tb.caption)
        scale, scale_why = detect_scale(ctx, cap)
        cur, cur_why = detect_currency(ctx, cap)
        title = tb.caption[-1] if tb.caption else None
        # область таблицы: сводка «по продолжающейся деятельности» (так сказано в тексте перед таблицей) -- не то же самое, что полная отчётность
        table_scope = "continuing_operations_summary" if re.search(r"continuing operations", cap, re.I) else "full_statement"
        has_cont = any("continuing operations" in (l or "").lower() for l, n, c in p["rows"]) or "discontinued" in (ctx + " " + (tb.caption[-1] if tb.caption else "")).lower() \
            or any("discontinued" in (l or "").lower() for l, n, c in p["rows"])
        section = None
        for label, nums, cells in p["rows"]:
            if not label:
                continue
            if not [n for n in nums if not n["pct"]]:
                section = label       # строка-заголовок раздела без чисел: подпись для следующих «Basic» / «Diluted»
                continue
            metric, adj = classify_label(label)
            if not metric:
                metric, adj = classify_in_section(label, section)
            if not metric:
                continue
            reconciliation_ok = metric in ("ocf", "capex", "capex_incl_intangibles", "capex_intangibles") and not adj
            if nongaap and not adj and not reconciliation_ok:
                continue
            if nongaap and not adj and metric == "capex" and norm_label(label).startswith("capital expenditure"):
                continue      # «Capital expenditures» в таблице скорректированного денежного потока -- не строка отчёта о движении денег
            basis = "adjusted" if adj else "reported"
            vals = [n for n in nums if not n["pct"]]
            for n in vals:
                parts = column_parts(p["header"], n)
                col = parse_column(parts, doc_end)
                base = {"metric": metric, "basis": basis, "row_label": label, "column_label": " | ".join(parts),
                        "table_title": title if title else refuse("перед таблицей нет текста-заголовка"),
                        "table_source": tb.source, "table_score": score, "printed": n["printed"]}
                if isinstance(col, dict):
                    refs.append(dict(base, refusal=col["refusal"]))
                    continue
                months, end = col
                base.update({"months": months, "period_end": end.isoformat()})
                if tb.header_inferred:
                    if not inferred_ok:
                        refs.append(dict(base, refusal=inferred_why))
                        continue
                    base["header_inferred"] = inferred_why
                if n.get("dash") or n["value"] is None:
                    refs.append(dict(base, refusal="в ячейке прочерк «%s»: это отсутствие числа, не ноль" % n["printed"]))
                    continue
                is_eps = metric.startswith("eps")
                if not is_eps and (scale is None):
                    refs.append(dict(base, refusal=scale_why))
                    continue
                if cur is None:
                    refs.append(dict(base, refusal=cur_why))
                    continue
                mult = 1 if is_eps else scale
                base.update({"value": n["value"] * mult, "scale": 1 if is_eps else int(scale), "currency": cur,
                             "decimals": decimals(n["printed"]), "accounting_standard": std,
                             "continuing_operations_marker": has_cont, "table_scope": table_scope})
                obs.append(base)
    return obs, refs


# =====================================================================================================================
# СБОРКА релизов и квартального ряда
# =====================================================================================================================

def _close(a, b):
    return abs((_d(a) - _d(b)).days) <= DATE_TOL_DAYS


def _tol(o1, o2):
    """Допуск округления: полуединица последнего напечатанного знака более грубого из двух значений."""
    def unit(o):
        return 0.5 * (10 ** -o["decimals"]) * o["scale"]
    return max(unit(o1), unit(o2))


def same_base(x, o):
    """Числа сопоставимы для вычитания только при одной валюте, одном стандарте и одной базе continuing_operations."""
    return (x["currency"] == o["currency"] and x.get("accounting_standard") == o.get("accounting_standard")
            and x.get("continuing_operations") == o.get("continuing_operations") and x.get("table_scope") == o.get("table_scope"))


def pick_best(group):
    """Из чисел одной метрики и одного столбца одного релиза (из разных таблиц) -> одно число или отказ.
    Берётся таблица с наибольшим «баллом» выписки; числа разных таблиц обязаны совпасть в пределах округления."""
    group = sorted(group, key=lambda o: -o["table_score"])
    best = group[0]
    for o in group[1:]:
        if abs(o["value"] - best["value"]) > _tol(o, best):
            return refuse("две таблицы релиза дают разные числа: %s %s (%s) и %s %s (%s)" %
                          (best["printed"], best["currency"], best["row_label"], o["printed"], o["currency"], o["row_label"]))
    return best


def add_months(d, k):
    y, m = divmod(d.year * 12 + d.month - 1 + k, 12)
    return last_day(y, m + 1) if d.day >= 28 else dt.date(y, m + 1, d.day)


def release_observations(rel_obs):
    """rel_obs -- числа ОДНОГО релиза. Группируем по (basis, metric, months, period_end); дубли из разных таблиц сводим."""
    groups = {}
    for o in rel_obs:
        groups.setdefault((o["basis"], o["metric"], o["months"], o["period_end"]), []).append(o)
    out, refs = [], []
    for key, g in groups.items():
        r = pick_best(g)
        if "refusal" in r:
            refs.append({"metric": key[1], "basis": key[0], "months": key[2], "period_end": key[3], "refusal": r["refusal"]})
        else:
            out.append(r)
    return out, refs


def derive_quarters(all_obs):
    """Превращает числа релизов в квартальные наблюдения. all_obs: [obs + release-поля]. -> (quarters, refusals).
    Квартал = столбец «3 месяца» (method=direct_3m_column) либо накопленный минус предыдущий накопленный (ytd_minus_prior)."""
    quarters, refs = [], []
    by_key = {}
    for o in all_obs:
        by_key.setdefault((o["basis"], o["metric"]), []).append(o)
    for (basis, metric), lst in by_key.items():
        direct = [o for o in lst if o["months"] == 3]
        have3 = {(o["accn"], o["period_end"]) for o in direct}
        for o in direct:
            q = dict(o)
            q["method"] = "direct_3m_column"
            q["mixed_vintage"] = False
            quarters.append(q)
        for o in lst:
            if o["months"] not in (6, 9, 12):
                continue
            end = _d(o["period_end"])
            # квартал уже дан столбцом «3 месяца» в ЭТОМ ЖЕ релизе -- вычитание не нужно
            if (o["accn"], o["period_end"]) in have3 or any(x["accn"] == o["accn"] and _close(x["period_end"], o["period_end"]) for x in direct):
                continue
            if metric.startswith("eps"):
                refs.append({"metric": metric, "basis": basis, "period_end": o["period_end"], "accn": o["accn"],
                             "refusal": "прибыль на акцию не вычитается (среднее число акций меняется): нужен столбец за три месяца"})
                continue
            prior_end = add_months(end, -3)
            ytd_start = add_months(end, -o["months"]).isoformat()
            # предыдущий накопленный: тот же показатель и база, на 3 месяца короче, то же начало года, вышел не позже вычитаемого релиза
            same_period = [x for x in lst if x is not o and x["months"] == o["months"] - 3 and _close(x["period_end"], prior_end.isoformat())
                           and _close(add_months(_d(x["period_end"]), -x["months"]).isoformat(), ytd_start)
                           and x["filing_date"] <= o["filing_date"]]
            cands = [x for x in same_period if same_base(x, o)]
            if not cands:
                why = ("нет предыдущего накопленного значения (%d мес. на %s) для вычитания из %d-месячного столбца"
                       % (o["months"] - 3, prior_end.isoformat(), o["months"]))
                if same_period:
                    why += "; найденное имеет другую валюту / стандарт / базу continuing_operations (%s) -- с другой базой не вычитаем" % \
                           "; ".join("%s %s %s cont=%s" % (x["accn"], x["currency"], x.get("accounting_standard"), x.get("continuing_operations"))
                                     for x in same_period)
                refs.append({"metric": metric, "basis": basis, "period_end": o["period_end"], "accn": o["accn"], "refusal": why})
                continue
            in_same_release = [x for x in cands if x["accn"] == o["accn"]]       # обе цифры одной редакции -- вычитать можно
            pool = in_same_release or cands
            prior = max(pool, key=lambda x: (x["filing_date"], x["accn"]))
            # накопленная цифра предыдущего периода пересмотрена между релизами: два релиза дают разные числа
            revised = any(abs(x["value"] - prior["value"]) > _tol(x, prior) for x in cands)
            mixed = bool(revised and not in_same_release)
            q = dict(o)
            q.update({"months": 3, "method": "ytd_minus_prior", "value": o["value"] - prior["value"],
                      "printed": "%s − %s" % (o["printed"], prior["printed"]),
                      "mixed_vintage": mixed,
                      "ytd_minus_prior": {"ytd_months": o["months"], "ytd_value": o["value"], "ytd_column_label": o["column_label"],
                                          "ytd_accn": o["accn"], "prior_value": prior["value"], "prior_months": prior["months"],
                                          "prior_accn": prior["accn"], "prior_file": prior["file"], "prior_row_label": prior["row_label"],
                                          "prior_column_label": prior["column_label"], "prior_period_end": prior["period_end"],
                                          "same_release": prior["accn"] == o["accn"], "mixed_vintage": mixed}})
            if prior.get("header_inferred") and not q.get("header_inferred"):
                q["header_inferred"] = "вычитаемое (предыдущее накопленное, %s): %s" % (prior["accn"], prior["header_inferred"])
                q["ytd_minus_prior"]["prior_header_inferred"] = prior["header_inferred"]
            if mixed:
                q["mixed_vintage_accns"] = sorted({o["accn"]} | {x["accn"] for x in cands})
                q["ytd_minus_prior"]["prior_values_seen"] = [{"accn": x["accn"], "value": x["value"], "filing_date": x["filing_date"]}
                                                             for x in sorted(cands, key=lambda x: (x["filing_date"], x["accn"]))]
            quarters.append(q)
    return _drop_conflicts(quarters, refs)


def _drop_conflicts(quarters, refs):
    """Один релиз (accn) дал для одного квартала РАЗНЫЕ числа из разных документов/таблиц (вычитание): не выбираем -- отказ с обоими числами.
    Квартал из столбца «3 месяца» и квартал из вычитания друг друга не вытесняют: расхождение между ними видно в observations."""
    keep, groups = [], {}
    for q in quarters:
        if q["method"] == "ytd_minus_prior":
            groups.setdefault((q["basis"], q["metric"], q["accn"], q["period_end"]), []).append(q)
        else:
            keep.append(q)
    for (basis, metric, accn, end), g in groups.items():
        if any(abs(x["value"] - g[0]["value"]) > _tol(x, g[0]) for x in g[1:]):
            refs.append({"metric": metric, "basis": basis, "period_end": end, "accn": accn,
                         "refusal": "релиз дал для квартала разные числа вычитанием из разных документов: %s; выбор не делаем" %
                                    "; ".join("%s: %s = %s" % (x["file"], x["printed"], x["value"]) for x in g)})
        else:
            keep.append(g[0])
    return keep, refs


def _fmt_obs(o):
    keep = ("value", "printed", "scale", "currency", "decimals", "accounting_standard", "basis", "method", "period_end", "months",
            "accn", "file", "url", "filing_date", "acceptance_datetime", "table_title", "row_label", "column_label",
            "continuing_operations", "ytd_minus_prior", "table_source", "mixed_vintage", "mixed_vintage_accns", "table_scope", "header_inferred")
    return {k: o[k] for k in keep if k in o}


def build_series(quarters, since, as_of):
    """Квартальные наблюдения -> ряд по метрике: первая публикация, restated, источник. Только reported (adjusted -- отдельно)."""
    out = {}
    clusters = {}
    for q in quarters:
        if q["period_end"] < since or q["period_end"] > as_of:
            continue
        key = (q["basis"], q["metric"])
        cl = clusters.setdefault(key, [])
        for c in cl:
            if _close(c["end"], q["period_end"]):
                c["obs"].append(q)
                break
        else:
            cl.append({"end": q["period_end"], "obs": [q]})
    for (basis, metric), cl in clusters.items():
        rows = []
        for c in sorted(cl, key=lambda c: c["end"]):
            obs = sorted(c["obs"], key=lambda o: (o["filing_date"], o["accn"]))
            # первая публикация -- релиз, вышедший сразу после конца периода: самый ранний по времени подачи
            first = obs[0]
            cur = dict(_fmt_obs(first))
            cur["observations"] = [_fmt_obs(o) for o in obs]
            cur["restated"] = False
            for o in obs[1:]:
                if o["currency"] != first["currency"]:
                    cur["restated"] = True
                    cur["restated_note"] = "валюта в новом релизе другая: %s -> %s" % (first["currency"], o["currency"])
                elif abs(o["value"] - first["value"]) > _tol(o, first):
                    cur["restated"] = True
            latest = obs[-1] if cur["restated"] else first      # текущее значение -- самое позднее; оба значения лежат в observations
            cur["latest_value"] = latest["value"]
            cur["latest_accn"] = latest["accn"]
            cur["latest_url"] = latest["url"]
            cur["latest_file"] = latest["file"]
            cur["latest_currency"] = latest["currency"]
            cur["latest_continuing_operations"] = latest.get("continuing_operations")
            cur["latest_header_inferred"] = latest.get("header_inferred")
            cur["latest_mixed_vintage"] = bool(latest.get("mixed_vintage"))
            cur["latest_mixed_vintage_accns"] = latest.get("mixed_vintage_accns")
            cur["source_kind"] = "own_release" if first["months"] == 3 and (_d(first["filing_date"]) - _d(c["end"])).days <= 130 \
                and _d(first["filing_date"]) >= _d(c["end"]) else "comparative_only"
            rows.append(cur)
        out[(basis, metric)] = rows
    return out


# --- контроль: год ---

def annual_base(years, end):
    """База годовых чисел 20-F по периоду end -> (True|False|None, причина). True -- в 20-F есть прекращённая деятельность (прибыль от продолжающейся
    деятельности отличается от общей) и показатели года -- продолжающейся деятельности; False -- обе прибыли равны; None -- не установлено."""
    def at(m):
        for y in (years.get(m) if isinstance(years.get(m), list) else []):
            if y["end"] == end:
                return y["value"]
        return None
    ni, nic = at("net_income"), at("net_income_continuing")
    if ni is None or nic is None:
        return None, "в годах 20-F нет и общей прибыли, и прибыли от продолжающейся деятельности"
    return ni != nic, "общая прибыль года %s, от продолжающейся деятельности %s" % (ni, nic)


def year_checks(series_rows, years, metric):
    """series_rows -- квартальный ряд метрики (reported). Проверка по годам 20-F. Меняет ряд (year_check) и возвращает сводку."""
    summary = []
    yrs = years.get(metric) if isinstance(years, dict) else None
    if metric not in ADDITIVE:
        for r in series_rows:
            r["year_check"] = "not_applicable: показатель на акцию не складывается"
        return summary
    if metric in CAPEX_EXTRA:
        for r in series_rows:
            r["year_check"] = "not_checkable: годовой ряд этого показателя из 20-F инструмент не извлекает"
            r["year_check_reason"] = "no_annual_series"
        return summary
    if not isinstance(yrs, list):
        for r in series_rows:
            r["year_check"] = "not_checkable: в годах нет значения (%s)" % ((yrs or {}).get("refusal", "нет ряда"))
            r["year_check_reason"] = "no_annual_value"
        return summary
    used = set()
    for y in yrs:
        end = _d(y["end"])
        start = add_months(end, -12)
        qs = [r for r in series_rows if start < _d(r["period_end"]) <= end + dt.timedelta(days=DATE_TOL_DAYS)
              and not (_d(r["period_end"]) <= start + dt.timedelta(days=DATE_TOL_DAYS))]
        if not qs:
            continue
        for r in qs:
            used.add(id(r))
        item = {"fiscal_year_end": y["end"], "annual_value": y["value"], "annual_accn": y["accn"], "currency": y["currency"],
                "quarters_found": len(qs)}
        flags = {q.get("latest_continuing_operations") for q in qs}
        cur_ok = {q["latest_currency"] for q in qs} == {y["currency"]}
        reason = None
        if len(qs) != 4:
            res = "not_checkable: в году найдено кварталов %d из 4" % len(qs)
            reason = "no_four_quarters"
        elif not cur_ok:
            res = "not_checkable: валюта кварталов %s не равна валюте года %s" % (sorted({q["latest_currency"] for q in qs}), y["currency"])
            reason = "currency_mismatch"
        elif len(flags) > 1:
            res = "not_checkable: у кварталов года разная база continuing_operations %s" % sorted(map(str, flags))
            reason = "different_base"
        elif flags != {None} and annual_base(years, y["end"])[0] != next(iter(flags)):
            ab, why = annual_base(years, y["end"])
            if ab is None:
                res = "not_checkable: база года по 20-F не установлена (%s); база кварталов continuing_operations=%s" % (why, next(iter(flags)))
                reason = "base_not_established"
            else:
                res = ("not_checkable: база кварталов continuing_operations=%s, база года из 20-F continuing_operations=%s: числа разной базы не сравниваем"
                       % (next(iter(flags)), ab))
                reason = "different_base"
        else:
            s = sum(q["latest_value"] for q in qs)
            a = y["value"]
            if metric == "capex":
                s, a = abs(s), abs(a)
            diff = s - a
            rel = abs(diff) / abs(a) if a else (0.0 if diff == 0 else float("inf"))
            item.update({"sum_of_quarters": s, "difference": diff, "difference_pct": None if rel == float("inf") else round(rel * 100, 4)})
            sf = sum(q["value"] for q in qs)
            sf = abs(sf) if metric == "capex" else sf
            item["sum_of_first_publication"] = sf
            item["first_publication_difference_pct"] = round(abs(sf - a) / abs(a) * 100, 4) if a else None
            res = "ok" if rel <= YEAR_TOL else "failed"
        mixed_q = [{"period_end": q["period_end"], "accns": q.get("latest_mixed_vintage_accns")} for q in qs if q.get("latest_mixed_vintage")]
        if mixed_q:
            item["mixed_vintage_quarters"] = mixed_q
            if res == "ok":      # год не получает голое «ok»: часть кварталов вычислена из релизов разных редакций
                res = "ok: в году есть квартал из релизов разных редакций (mixed_vintage): " + "; ".join(
                    "%s [%s]" % (m["period_end"], ", ".join(m["accns"] or [])) for m in mixed_q)
        rq = [{"period_end": q["period_end"], "first_value": q["value"], "first_accn": q["accn"], "latest_value": q["latest_value"],
               "latest_accn": q["latest_accn"], "delta": q["latest_value"] - q["value"]} for q in qs if q.get("restated")]
        if rq:     # сумма кварталов составлена из редакций разных дат: пересмотренные кварталы названы с обоими числами и accn
            item["restated_quarters"] = rq
            item["unrestated_quarters"] = [q["period_end"] for q in qs if not q.get("restated")]
        if reason:
            item["reason"] = reason
        item["result"] = res.split(":")[0]
        item["detail"] = res
        for r in qs:
            if res == "failed":
                r["year_check"] = "failed"
                r["year_check_numbers"] = {k: item[k] for k in ("fiscal_year_end", "sum_of_quarters", "annual_value", "difference_pct",
                                                               "annual_accn")}
            else:
                r["year_check"] = res
            if reason:
                r["year_check_reason"] = reason
        summary.append(item)
    for r in series_rows:
        if id(r) not in used:
            r["year_check"] = "not_checkable: нет годового значения 20-F за этот год (год ещё не подан или вне 8 лет)"
            r["year_check_reason"] = "no_annual_value"
    return summary


# =====================================================================================================================
# СЕТЬ: поиск релизов 6-K и разбор компании
# =====================================================================================================================

def _rows(block):
    n = len(block.get("accessionNumber", []))
    return [{k: (block[k][i] if k in block and i < len(block[k]) else None) for k in R.ROW_KEYS} for i in range(n)]


def find_6k(cik, since, as_of, deps):
    sub = deps["submissions"](cik)
    blocks = [sub.get("filings", {}).get("recent", {})]
    for f in sub.get("filings", {}).get("files", []) or []:
        if f.get("filingTo", "9999") >= since:
            blocks.append(deps["submissions_page"](f["name"]))
    rows = []
    for b in blocks:
        for r in _rows(b):
            if r["form"] in ("6-K", "6-K/A") and r["filingDate"] and since <= r["filingDate"] <= as_of:
                rows.append(r)
    rows.sort(key=lambda r: (r["filingDate"], r["accessionNumber"]))
    return rows


def _doc_url(cik, accn, name):
    return "https://www.sec.gov/Archives/edgar/data/%d/%s/%s" % (int(cik), accn.replace("-", ""), name)


def release_docs(cik, row, deps):
    """Документы 6-K, которые могут быть релизом: приложения EX-99.x (htm); если их нет -- основной документ (Novo Nordisk)."""
    accn = row["accessionNumber"]
    idx_url = _doc_url(cik, accn, accn + "-index.htm")
    try:
        docs = R.parse_index(deps["text"](idx_url))
    except Exception as e:     # noqa: BLE001 -- сеть/формат: именованный отказ по этому фильтру, остальные идут дальше
        return [], "страница документов фильтра не получена/не распознана: %s" % e
    ex = [d for d in docs if d["name"] and R.EX_RE.match(d["type"]) and d["name"].lower().endswith((".htm", ".html"))]
    if ex:
        return [dict(d, kind="exhibit") for d in ex], None
    prim = [d for d in docs if d["name"] and d["type"].upper().startswith("6-K") and d["name"].lower().endswith((".htm", ".html"))]
    return [dict(d, kind="primary_document") for d in prim[:1]], None


def process_company(ticker, as_of, since, deps, cache=None):
    res = {"ticker": ticker, "as_of": as_of, "generated_by": "tools/foreign_facts.py", "years": None, "quarterly": None,
           "refusals": []}
    cik = deps["resolve_cik"](ticker)
    if not cik:
        res["refusals"].append({"scope": "company", "refusal": "CIK по тикеру не найден в company_tickers.json"})
        return res
    res["cik"] = cik
    facts = deps["companyfacts"](cik)
    res["entity_name"] = facts.get("entityName")
    years, meta = years_block(facts)
    if years is None:
        res["years"] = meta
        res["refusals"].append({"scope": "years", "refusal": meta["refusal"]})
        std = None
    else:
        res["years"] = dict(meta, series=years)
        std = meta["accounting_standard"]
    # --- кварталы ---
    rows = find_6k(cik, since, as_of, deps)
    rel_all, doc_refs, releases, extra_refs = [], [], [], []
    for row in rows:
        accn = row["accessionNumber"]
        docs, why = release_docs(cik, row, deps)
        if why:
            doc_refs.append({"accn": accn, "filing_date": row["filingDate"], "kind": "index_not_received", "refusal": why})
            continue
        for d in docs:
            url = _doc_url(cik, accn, d["name"])
            try:
                raw = deps["text"](url)
            except Exception as e:   # noqa: BLE001
                doc_refs.append({"accn": accn, "file": d["name"], "filing_date": row["filingDate"], "kind": "document_not_received",
                                 "refusal": "документ не получен: %s" % e})
                continue
            plain = R.to_text(d["name"], raw)
            if not plain.strip() and "<" in raw:
                plain = " ".join(re.sub(r"<[^>]+>", " ", raw).split())
            obs, refs = extract_doc(raw, plain, std)
            extra_refs.extend(dict(r_, accn=accn, file=d["name"]) for r_ in refs if r_.get("metric") in CAPEX_EXTRA)
            core = {o["metric"] for o in obs if o["basis"] == "reported" and o["months"] in (3, 6, 9, 12)} & CORE_METRICS
            if len(core) < MIN_CORE:
                # не релиз о результатах -- но НЕ молча: документ записан с числом и названиями найденных показателей
                doc_refs.append({"accn": accn, "file": d["name"], "filing_date": row["filingDate"], "kind": "no_numbers", "found_count": len(core),
                                 "found_metrics": sorted(core),
                                 "refusal": "документ пропущен: основных показателей найдено меньше %d (см. found_count / found_metrics)" % MIN_CORE})
                continue
            acc_time = row.get("acceptanceDateTime")
            stamp = {"accn": accn, "file": d["name"], "url": url, "filing_date": row["filingDate"],
                     "acceptance_datetime": acc_time if acc_time else refuse("в списке документов SEC нет времени приёма (acceptanceDateTime)"),
                     "exhibit_type": d["type"], "release_kind": d["kind"]}
            for o in obs:
                o.update(stamp)
            for r_ in refs:
                r_.update({"accn": accn, "file": d["name"]})
            rel_all.append((stamp, obs, refs, plain))
            releases.append(dict(stamp, numbers=len(obs), refused_cells=len(refs)))
    all_obs, cell_refs = [], []
    for stamp, obs, refs, plain in rel_all:
        good, dup_refs = release_observations([o for o in obs])
        cont = _continuing_flag(ticker, plain, good)
        for o in good:
            o["continuing_operations"] = cont
        all_obs.extend(good)
        cell_refs.extend(refs + [dict(r, accn=stamp["accn"], file=stamp["file"]) for r in dup_refs])
    all_obs = [o for o in all_obs if o["period_end"] >= since]      # старые годы из пятилетних таблиц в ряд не входят
    quarters, ytd_refs = derive_quarters(all_obs)
    series = build_series([q for q in quarters if q["basis"] == "reported"], since, as_of)
    adjusted = build_series([q for q in quarters if q["basis"] == "adjusted"], since, as_of)
    qres = {"since": since, "releases": releases, "series": {}, "adjusted": {}}
    for metric in QUARTER_METRICS:
        rows_ = series.get(("reported", metric))
        if not rows_:
            if metric == "capex_intangibles":
                qres["series"][metric] = refuse("в таблицах релизов 6-K не найдена строка покупки нематериальных активов отдельно (ищутся подписи: %s); "
                                               "объединённая строка, если она есть, лежит в capex_incl_intangibles. Число не придумывается и не вычисляется"
                                               % EXPLICIT_INTANGIBLE_LABELS)
            elif metric == "capex_incl_intangibles":
                qres["series"][metric] = refuse("в таблицах релизов 6-K не найдена объединённая строка «Purchases of property[, plant] and equipment "
                                               "and intangible assets»: число не придумывается и не вычисляется")
            else:
                qres["series"][metric] = refuse("в таблицах релизов 6-K не найдено ни одного трёхмесячного столбца с названным концом периода"
                                               " (см. refusals по ячейкам)")
            continue
        flags = {r.get("latest_continuing_operations") for r in rows_}
        ysum = year_checks(rows_, (years or {}), metric)
        entry = {"year_checks": ysum}
        if len(flags) > 1:
            entry["mixed_continuing_operations"] = True
            entry["quarters_by_basis"] = {("continuing_operations_%s" % str(f).lower() if f is not None else "continuing_operations_unknown"):
                                          [r for r in rows_ if r.get("latest_continuing_operations") == f] for f in sorted(flags, key=str)}
            entry["note"] = "кварталы с разной базой continuing_operations в один ряд не поставлены"
        else:
            entry["quarters"] = rows_
        qres["series"][metric] = entry
    for (b, metric), rows_ in adjusted.items():
        qres["adjusted"][metric] = rows_
    qres["unparsed_cells"] = cell_refs
    qres["derivation_refusals"] = ytd_refs
    qres["document_refusals"] = doc_refs
    qres["missing_release_quarters"] = missing_release_quarters(series, doc_refs, since, as_of)
    plain_by = {}
    for stamp, _o, _r, plain in rel_all:
        plain_by[stamp["accn"]] = plain_by.get(stamp["accn"], "") + " " + plain
    qres["metric_gaps"] = metric_gaps(series, cell_refs, ytd_refs, since, as_of, plain_by)
    qres["capex_composition"] = capex_composition(series, plain_by, extra_refs)
    res["quarterly"] = qres
    res["adr_ratio"] = adr_ratio(cik, deps)
    return res


GAP_METRICS = ("capex", "eps_diluted", "eps_basic")
EPS_TEXT_RE = re.compile(r"per share|per ordinary share|per ADS|earnings per|\bEPS\b", re.I)
CAPEX_DEF_RE = re.compile(r"capital expenditures?\s+(?:consists?|comprises?|includes?|is defined|are defined|means)[^.]{0,260}\.", re.I)


def quarter_ends(since, as_of):
    """Календарные кварталы между since и (as_of - RELEASE_LAG_DAYS): позже релиза ещё могло не быть."""
    limit = _d(as_of) - dt.timedelta(days=RELEASE_LAG_DAYS)
    out = []
    for y in range(_d(since).year, _d(as_of).year + 1):
        for m in (3, 6, 9, 12):
            end = last_day(y, m)
            if _d(since) <= end <= limit:
                out.append(end.isoformat())
    return out


def metric_gaps(series, cell_refs, ytd_refs, since, as_of, plain_by_accn=None):
    """Для capex и прибыли на акцию: каждый календарный квартал, где в отчётном ряду нет числа, -> причина по тому, что реально нашёл разбор.
    Причины не сливаются: объединённая строка вместо строки основных средств / ячейка найдена, но отказана / вычитание невозможно /
    в таблицах квартала строки нет совсем. «Нет строки» -- это «разбор не нашёл строку по списку подписей», а не утверждение, что её нет в релизе."""
    def has(metric, end):
        return [r for r in (series.get(("reported", metric)) or []) if _close(r["period_end"], end)]
    out = {}
    for metric in GAP_METRICS:
        gaps = []
        for end in quarter_ends(since, as_of):
            if has(metric, end):
                continue
            own = [r for (b, m), rows in series.items() if b == "reported" for r in rows if _close(r["period_end"], end) and r.get("source_kind") == "own_release"]
            cells = [x for x in cell_refs if x.get("metric") == metric and x.get("period_end") and _close(x["period_end"], end)]
            ytd = [x for x in ytd_refs if x.get("metric") == metric and x.get("period_end") and _close(x["period_end"], end)]
            comb = has("capex_incl_intangibles", end) if metric == "capex" else []
            if comb:
                code = "combined_line_only"
                why = ("в релизе квартала строка капзатрат объединённая: «%s» (accn %s); ряд capex -- только основные средства, объединённое число в него "
                       "не ставится; оно лежит в ряду capex_incl_intangibles" % (comb[0]["row_label"], comb[0]["latest_accn"]))
            elif cells:
                code = "cell_refused"
                why = "строка найдена, число отказано: " + "; ".join(sorted({x["refusal"][:160] for x in cells}))
            elif ytd:
                code = "derivation_refused"
                why = "накопленное число найдено, квартал вычитанием не получен: " + "; ".join(sorted({x["refusal"][:160] for x in ytd}))
            elif own:
                code = "no_row_in_release"
                accns = sorted({r["accn"] for r in own})
                why = ("в таблицах собственного релиза квартала (%s) строка не найдена разбором по списку подписей; это не утверждение, что строки нет в релизе"
                       % ", ".join(accns))
                if metric.startswith("eps") and plain_by_accn is not None:
                    hits = sum(len(EPS_TEXT_RE.findall(plain_by_accn.get(a, ""))) for a in accns)
                    why += ("; в тексте этих релизов нет ни одного упоминания прибыли на акцию (per share / EPS)" if not hits else
                            "; в тексте этих релизов упоминаний прибыли на акцию (per share / EPS): %d, но таблицы с числами по ним не разобраны" % hits)
            else:
                code = "no_release_numbers"
                why = "собственного релиза квартала с числами нет (см. missing_release_quarters)"
            gaps.append({"quarter_end": end, "cause": code, "refusal": why})
        out[metric] = gaps
    return out


def capex_composition(series, plain_by_accn, extra_refs=None):
    """Что именно вошло в число capex: строки отчёта, из которых оно взято; есть ли отдельная строка покупки нематериальных активов; объединённая
    строка отчёта; определение капзатрат словами самого релиза (дословно). Состав берётся из строк, найденных разбором; суммы не вычисляются."""
    def lines(metric):
        agg = {}
        for r in series.get(("reported", metric)) or []:
            for o in r.get("observations") or []:
                a = agg.setdefault(o["row_label"], {"row_label": o["row_label"], "observations": 0, "periods": set(), "accns": set(),
                                                    "table_titles": set()})
                a["observations"] += 1
                a["periods"].add(o["period_end"])
                a["accns"].add(o["accn"])
                t = o.get("table_title")
                a["table_titles"].add(t if isinstance(t, str) else "перед таблицей нет текста-заголовка")
        return [{"row_label": a["row_label"], "observations": a["observations"], "first_period": min(a["periods"]), "last_period": max(a["periods"]),
                 "accns": sorted(a["accns"]), "table_titles": sorted(a["table_titles"])[:3]} for a in agg.values()]
    inc = lines("capex")
    intang = lines("capex_intangibles")
    comb = lines("capex_incl_intangibles")
    quotes = {}
    for accn, text in plain_by_accn.items():
        for m in CAPEX_DEF_RE.finditer(text):
            q = clean(m.group(0))
            quotes.setdefault(q, []).append(accn)
    refused = {}
    for x in extra_refs or []:
        k = (x["metric"], x["refusal"][:160])
        a = refused.setdefault(k, {"metric": x["metric"], "refusal": x["refusal"][:160], "cells": 0, "accns": set(), "row_labels": set()})
        a["cells"] += 1
        a["accns"].add(x["accn"])
        a["row_labels"].add(x.get("row_label", ""))
    same = []
    cx = {r["period_end"]: r for r in series.get(("reported", "capex")) or []}
    for r in series.get(("reported", "capex_incl_intangibles")) or []:
        for pe, c in cx.items():
            if _close(pe, r["period_end"]):
                same.append({"period_end": r["period_end"], "capex_value": c["latest_value"], "capex_accn": c["latest_accn"],
                             "combined_value": r["latest_value"], "combined_accn": r["latest_accn"],
                             "equal": abs(c["latest_value"] - r["latest_value"]) <= _tol(c, r)})
    res = {"capex_series_includes": inc if inc else refuse("в ряду capex нет ни одной строки"),
           "separate_intangibles_purchase_line": ({"found": True, "series": "capex_intangibles", "lines": intang} if intang else
                                                  {"found": False, "refusal": "разбор не нашёл в таблицах релизов отдельную строку покупки нематериальных активов "
                                                   "(ищутся подписи: %s); не означает, что покупок нет" % EXPLICIT_INTANGIBLE_LABELS}),
           "combined_line_ppe_and_intangibles": ({"found": True, "series": "capex_incl_intangibles", "lines": comb} if comb else
                                                 {"found": False, "refusal": "разбор не нашёл объединённую строку «основные средства и нематериальные активы»"}),
           "combined_vs_capex_same_quarter": same,
           "refused_cells_of_the_second_row": [{"metric": a["metric"], "refusal": a["refusal"], "cells": a["cells"], "accns": sorted(a["accns"])[:8],
                                                "row_labels": sorted(a["row_labels"])[:3]}
                                               for a in sorted(refused.values(), key=lambda a: (-a["cells"], a["refusal"]))[:6]],
           "definition_quotes_from_releases": [{"quote": q, "accns": sorted(set(a))} for q, a in sorted(quotes.items())][:6],
           "note": "capex -- как напечатана строка основных средств; нематериальные активы в него не добавлены и не вычитаны. Суммы инструмент не вычисляет."}
    return res


MISSING_CAUSE = {
    "index_not_received": "страница документов релиза не получена (сбой сети или доступа к SEC, не отсутствие релиза)",
    "document_not_received": "документ релиза не получен (сбой сети или доступа к SEC, не отсутствие релиза)",
    "no_numbers": "в документах релиза не найдено цифр основных показателей (документ получен, чисел разбор не дал)",
    "no_filings": "в срок после конца квартала нет ни одной подачи 6-K",
}


def missing_release_quarters(series, doc_refs, since, as_of):
    """Календарные кварталы между since и (as_of - RELEASE_LAG_DAYS), за которые в отчётном ряду нет ни одного числа из СОБСТВЕННОГО релиза квартала
    (source_kind=own_release). Не «ноль» и не «нет данных вообще»: квартал назван, рядом -- пропущенные документы, поданные в срок после его конца."""
    got = [r["period_end"] for (basis, _m), rows in series.items() if basis == "reported" for r in rows if r.get("source_kind") == "own_release"]
    limit = _d(as_of) - dt.timedelta(days=RELEASE_LAG_DAYS)
    out = []
    for y in range(_d(since).year, _d(as_of).year + 1):
        for m in (3, 6, 9, 12):
            end = last_day(y, m)
            if end < _d(since) or end > limit:
                continue
            if any(_close(g, end.isoformat()) for g in got):
                continue
            skipped = [x for x in doc_refs if x.get("filing_date") and 0 <= (_d(x["filing_date"]) - end).days <= 130]
            kinds = sorted({x.get("kind") or "unknown" for x in skipped})
            causes = "; ".join(MISSING_CAUSE.get(k, "причина документа не названа (%s)" % k) for k in kinds) or MISSING_CAUSE["no_filings"]
            out.append({"quarter_end": end.isoformat(), "causes": kinds or ["no_filings"],
                        "refusal": "релиз за квартал не найден: ни одного числа из собственного релиза квартала; причина: " + causes,
                        "skipped_documents": [{"accn": x["accn"], "file": x.get("file"), "filing_date": x["filing_date"], "kind": x.get("kind"),
                                               "refusal": x.get("refusal"), "found_count": x.get("found_count"),
                                               "found_metrics": x.get("found_metrics")} for x in skipped]})
    return out


def _continuing_flag(ticker, plain, good):
    """continuing_operations у числа: True -- в выписке релиза есть признак «продолжающаяся деятельность» (показатели переизданы);
    False -- признака нет, в таблицах релиза учтена вся деятельность. Применимо не ко всем компаниям: см. CONT_TICKERS."""
    if ticker not in CONT_TICKERS:
        return None
    return bool(any(o.get("continuing_operations_marker") for o in good))


CONT_TICKERS = {"NBIS"}
ADR_RE = re.compile(r"\b(?:American Depositary (?:Shares|Receipts)|ADSs?|ADRs?)\b[^\n.]{0,120}\brepresent\w*[^\n.\t]{0,80}", re.I)


def adr_ratio(cik, deps):
    """Соотношение «биржевая бумага США : обыкновенная акция» -- дословная цитата из обложки последнего 20-F. Нет -- отказ, не «1:1»."""
    try:
        sub = deps["submissions"](cik)
        rec = sub["filings"]["recent"]
        for i, f in enumerate(rec["form"]):
            if f == "20-F":
                accn, doc = rec["accessionNumber"][i], rec["primaryDocument"][i]
                url = _doc_url(cik, accn, doc)
                txt = R.to_text(doc, deps["text"](url))[:400000]
                m = ADR_RE.search(txt)
                if m:
                    return {"quote": clean(m.group(0)), "accn": accn, "file": doc, "url": url, "filing_date": rec["filingDate"][i],
                            "note": "числа на акцию НЕ пересчитываются на ADR"}
                return refuse("в тексте последнего 20-F (%s) нет фразы «депозитарная расписка/ADS … представляет …»: соотношение не установлено "
                              "(не означает, что бумага равна одной акции)" % accn)
        return refuse("в списке подач нет 20-F")
    except Exception as e:     # noqa: BLE001
        return refuse("20-F не получен: %s" % e)


# =====================================================================================================================
# Отчёты
# =====================================================================================================================

REASON_RU = {"no_four_quarters": "нет четырёх кварталов", "different_base": "разная база", "base_not_established": "база года не установлена",
             "currency_mismatch": "другая валюта", "no_annual_value": "нет годового значения 20-F",
             "no_annual_series": "годовой ряд не извлекается"}


def check_key(row):
    """Результат проверки года одной строкой для отчётов: «ok» / «failed» / «not_checkable (причина)». Причины not_checkable не сливаются."""
    base = str(row.get("year_check", "")).split(":")[0]
    reason = row.get("year_check_reason")
    return "%s (%s)" % (base, REASON_RU.get(reason, reason)) if base == "not_checkable" and reason else base


def run_header(as_of, generated_at, revision):
    """Две разные даты: as-of (на какую дату считаем) и фактическое время прогона по UTC. Не переданное время -- названный отказ, не подстановка."""
    return ("Дата расчёта (as-of): %s; фактическое время прогона (generated_at_utc): %s; редакция: %s"
            % (as_of, generated_at or "не передано (отказ: время прогона неизвестно)", revision if revision else 1))


def coverage_md(as_of, results, generated_at=None, revision=None):
    L = ["# COVERAGE %s -- иностранные компании (20-F / 6-K)" % as_of, "", run_header(as_of, generated_at, revision), "",
         "Сгенерировано tools/foreign_facts.py. Числа -- с выхода инструмента; отказы названы причиной.", "",
         "| Компания | Показатель | Лет (из 20-F) | Кварталов (3 мес.) | Сходимость года | Отказы |", "|---|---|---|---|---|---|"]
    for r in results:
        T = r["ticker"]
        y = (r.get("years") or {}).get("series") or {}
        q = (r.get("quarterly") or {}).get("series") or {}
        for metric in FLOW + CAPEX_EXTRA:
            ys = y.get(metric)
            ny = len(ys) if isinstance(ys, list) else 0
            qs = q.get(metric)
            nq, chk, why = 0, "—", []
            if isinstance(qs, dict) and "refusal" in qs:
                why.append(qs["refusal"])
            elif isinstance(qs, dict):
                rows = qs.get("quarters") or [x for v in (qs.get("quarters_by_basis") or {}).values() for x in v]
                nq = len(rows)
                cnt = {}
                for x in rows:
                    k = check_key(x)
                    cnt[k] = cnt.get(k, 0) + 1
                chk = ", ".join("%s: %d" % (k, v) for k, v in sorted(cnt.items())) or "—"
                nmix = sum(1 for x in rows if x.get("latest_mixed_vintage"))
                if nmix:
                    chk += "; mixed_vintage: %d" % nmix
                nhdr = sum(1 for x in rows if x.get("latest_header_inferred"))
                if nhdr:
                    chk += "; заголовок взят снизу (header_inferred): %d" % nhdr
                if qs.get("mixed_continuing_operations"):
                    why.append("разная база continuing_operations: ряды разделены")
                bad = [s for s in qs.get("year_checks", []) if s["result"] == "failed"]
                if bad:
                    why.append("год не сходится: " + "; ".join("%s сумма %.6g против %.6g (%.3f%%)" % (s["fiscal_year_end"], s["sum_of_quarters"],
                                                                                              s["annual_value"], s["difference_pct"]) for s in bad))
                    for s in bad:
                        if s.get("restated_quarters"):
                            why.append("%s: пересмотрено кварталов года %d (%s), не пересмотрено %d; сумма первых публикаций %.6g (%s%%)" % (
                                s["fiscal_year_end"], len(s["restated_quarters"]),
                                ", ".join("%s %+.6g %s→%s" % (x["period_end"], x["delta"], x["first_accn"], x["latest_accn"]) for x in s["restated_quarters"]),
                                len(s.get("unrestated_quarters") or []), s["sum_of_first_publication"], s["first_publication_difference_pct"]))
            if isinstance(ys, dict) and "refusal" in ys:
                why.append("годы: " + ys["refusal"])
            if metric in QUARTER_METRICS or ny:
                L.append("| %s | %s | %d | %d | %s | %s |" % (T, metric, ny, nq, chk, "; ".join(why).replace("|", "/") or "—"))
        qq = r.get("quarterly") or {}
        for sc, lst in (("ячейки таблиц", qq.get("unparsed_cells")), ("вывод квартала", qq.get("derivation_refusals")),
                        ("документы", qq.get("document_refusals"))):
            counts = {}
            for x in lst or []:
                k = x["refusal"][:110]
                counts[k] = counts.get(k, 0) + 1
            for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:8]:
                L.append("| %s | отказы: %s | | | | %d× %s |" % (T, sc, v, k.replace("|", "/")))
        for metric in QUARTER_METRICS:
            e = ((qq.get("series") or {}).get(metric))
            if isinstance(e, dict) and "refusal" not in e:
                for x in e.get("quarters") or [y for v in (e.get("quarters_by_basis") or {}).values() for y in v]:
                    if x.get("latest_mixed_vintage"):
                        L.append("| %s | смешанные редакции (mixed_vintage): %s %s | | | | квартал вычислен из релизов разных редакций: %s |"
                                 % (T, metric, x["period_end"], ", ".join(x.get("latest_mixed_vintage_accns") or ["accn не назван"])))
        for metric in QUARTER_METRICS:
            e = ((qq.get("series") or {}).get(metric))
            if isinstance(e, dict) and "refusal" not in e:
                for x in e.get("quarters") or [y_ for v in (e.get("quarters_by_basis") or {}).values() for y_ in v]:
                    if x.get("latest_header_inferred"):
                        L.append("| %s | число по заголовку снизу (header_inferred): %s %s | | | | заголовок столбцов взят с той же страницы ниже рядов; accn %s; %s |"
                                 % (T, metric, x["period_end"], x["latest_accn"], x["latest_header_inferred"].replace("|", "/")))
        for metric, gaps in sorted((qq.get("metric_gaps") or {}).items()):
            for g in gaps:
                L.append("| %s | нет числа: %s за %s | | | | %s: %s |" % (T, metric, g["quarter_end"], g["cause"], g["refusal"].replace("|", "/")))
        cc = qq.get("capex_composition")
        if isinstance(cc, dict):
            inc = cc.get("capex_series_includes")
            inc_txt = "; ".join("«%s» (%d набл., %s..%s)" % (l["row_label"], l["observations"], l["first_period"], l["last_period"]) for l in inc) \
                if isinstance(inc, list) else str(inc)
            sep = cc["separate_intangibles_purchase_line"]
            comb = cc["combined_line_ppe_and_intangibles"]
            L.append("| %s | состав капзатрат | | | | в capex вошли строки: %s; отдельная покупка нематериальных активов: %s; объединённая строка: %s |"
                     % (T, inc_txt.replace("|", "/"),
                        "найдена («%s»)" % "; ".join(l["row_label"] for l in sep["lines"]) if sep["found"] else "не найдена: " + sep["refusal"],
                        "найдена («%s»)" % "; ".join(l["row_label"] for l in comb["lines"]) if comb["found"] else "не найдена"))
        for x in qq.get("missing_release_quarters") or []:
            L.append("| %s | нет релиза за квартал %s | | | | %s; пропущено документов в срок: %d |"
                     % (T, x["quarter_end"], x["refusal"], len(x["skipped_documents"])))
        for x in r.get("refusals", []):
            L.append("| %s | %s | | | | %s |" % (T, x["scope"], x["refusal"].replace("|", "/")))
    L += ["", "Базы: `basis: reported` -- отчётные (IFRS/US GAAP); `basis: adjusted` лежит отдельно (`quarterly.adjusted`).",
          "Валюта не пересчитывается. Числа на акцию не пересчитываются на ADR."]
    return "\n".join(L) + "\n"


def millions(v):
    """Число в миллионах валюты отчёта БЕЗ округления значащих цифр: десятичное деление на 10^6 (значения кратны напечатанному знаку)."""
    d = Decimal(repr(round(v, 4))) / Decimal(1000000)
    t = format(d, "f")
    return t.rstrip("0").rstrip(".") if "." in t else t


def _pr_check(rows):
    cks = {check_key(r) for r in rows if r}
    return "/".join(sorted(cks)) if cks else "—"


def last_four_table(results, as_of=None, generated_at=None, revision=None):
    """Последние четыре квартала. Число, валюта и ссылка каждого показателя -- из ОДНОГО релиза (latest_accn). Ряды разной базы
    continuing_operations -- отдельные строки. Выручка и прибыль из разных релизов -- две ссылки."""
    L = [run_header(as_of or "не передано", generated_at, revision), "",
         "Числа в миллионах валюты отчёта, без округления значащих цифр. «Пересмотрено» -- число квартала менялось между релизами (да/нет). «Смешанные редакции» -- квартал вычислен вычитанием из релизов "
         "разных редакций (accn назван); это не то же, что «Пересмотрено».", "",
         "| Компания | Период | База continuing_operations | Выручка (млн) | Операционная прибыль (млн) | Валюта | Сходимость года | Пересмотрено | Релиз | Смешанные редакции (mixed_vintage) |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        q = (r.get("quarterly") or {}).get("series") or {}

        def rows_of(m):
            s = q.get(m)
            if not isinstance(s, dict) or "refusal" in s:
                return {}
            if "quarters" in s:
                return {(None, x["period_end"]): x for x in s["quarters"]}
            return {(k, x["period_end"]): x for k, v in (s.get("quarters_by_basis") or {}).items() for x in v}
        rev, op = rows_of("revenue"), rows_of("operating_income")
        keys = sorted(set(rev) | set(op), key=lambda k: (k[1], str(k[0])))
        keys = [k for k in keys if k[1] in sorted({e for _b, e in keys})[-4:]]
        if not keys:
            L.append("| %s | — | — | отказ | отказ | — | — | — | нет ни одного квартала | — |" % r["ticker"])
        for k in keys:
            a, b = rev.get(k), op.get(k)
            cur = {x["latest_currency"] for x in (a, b) if x}
            val = lambda x: millions(x["latest_value"]) if x else "отказ"
            links = []
            for name, x in (("выручка", a), ("операционная", b)):
                if x:
                    links.append((x["latest_accn"], x["latest_url"], name))
            if len({l[0] for l in links}) == 1:
                link = "[%s](%s)" % (links[0][0], links[0][1])
            else:
                link = "; ".join("%s: [%s](%s)" % (n, ac, u) for ac, u, n in links)
            bases = {x.get("latest_continuing_operations") for x in (a, b) if x}
            base = "/".join(sorted(str(b_) for b_ in bases if b_ is not None)) or "—"
            mix = "; ".join("%s: %s" % (n, ", ".join(x.get("latest_mixed_vintage_accns") or ["accn не назван"]))
                            for n, x in (("выр.", a), ("опер.", b)) if x and x.get("latest_mixed_vintage")) or "нет"
            L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                r["ticker"], k[1], base, val(a), val(b), "/".join(sorted(cur)) if cur else "—",
                "; ".join("%s: %s" % (n, _pr_check([x])) for n, x in (("выр.", a), ("опер.", b)) if x),
                "да" if any(x and x["restated"] for x in (a, b)) else "нет", link, mix))
    return "\n".join(L) + "\n"


def _tickers(s):
    return [t.strip().upper() for t in s.split(",") if t.strip()]


def utc_now():
    return dt.datetime.now(dt.timezone.utc)


def out_names(a_tickers, as_of, revision):
    """Имена файлов прогона. Редакция 1 (без ключа) -- без суффикса; --revision N -- суффикс _rN у всех файлов прогона."""
    stem = as_of if revision is None else "%s_r%d" % (as_of, revision)
    return ["%s_%s.json" % (t, stem) for t in a_tickers] + ["COVERAGE_%s.md" % stem, "PR_TABLE_%s.md" % stem], stem


def main(argv, deps=None, now=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--tickers", required=True)
    ap.add_argument("--since", default=SINCE_DEFAULT)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--revision", type=int, default=None, help="номер редакции (>=2): файлы получат суффикс _rN; без ключа готовый файл не перезаписывается")
    try:
        a = ap.parse_args(argv)
        _d(a.as_of), _d(a.since)
    except (SystemExit, ValueError):
        return 2
    if a.revision is not None and a.revision < 2:
        print("--revision: номер редакции начинается с 2 (редакция 1 -- файл без суффикса)")
        return 2
    started = (now or utc_now)()
    today_utc = started.astimezone(dt.timezone.utc).date()
    if _d(a.as_of) > today_utc:
        print("as-of %s позже фактической даты по UTC (%s): расчёт на будущую дату невозможен, файлы не пишутся" % (a.as_of, today_utc.isoformat()))
        return 2
    generated_at = started.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    names, stem = out_names(_tickers(a.tickers), a.as_of, a.revision)
    busy = [n for n in names if os.path.exists(os.path.join(a.out_dir, n))]
    if busy:
        print("файлы за %s уже есть: %s. Готовый файл не перезаписывается; новая редакция -- ключом --revision N (N >= 2). Ничего не записано"
              % (stem, ", ".join(busy)))
        return 3
    if deps is None:
        if not os.environ.get("SEC_USER_AGENT"):
            print("SEC_USER_AGENT не задан: запросы в SEC без настоящего User-Agent не отправляем")
            return 2
        deps = R._live_deps()
    os.makedirs(a.out_dir, exist_ok=True)
    results, got = [], 0
    for t in _tickers(a.tickers):
        try:
            r = process_company(t, a.as_of, a.since, deps)
        except Exception as e:     # noqa: BLE001 -- отказ одной компании не останавливает остальные
            r = {"ticker": t, "as_of": a.as_of, "years": None, "quarterly": None,
                 "refusals": [{"scope": "company", "refusal": "компания не обработана: %s: %s" % (type(e).__name__, e)}]}
        if r.get("years") or r.get("quarterly"):
            got += 1
        r["generated_at_utc"] = generated_at
        r["revision"] = a.revision if a.revision is not None else 1
        with open(os.path.join(a.out_dir, "%s_%s.json" % (t, stem)), "x", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=1, default=str)
        results.append(r)
        print("%s: годы=%s кварталов(выручка)=%s" % (t, "да" if r.get("years") and "series" in (r["years"] or {}) else "нет",
                                                    _nq(r, "revenue")))
    with open(os.path.join(a.out_dir, "COVERAGE_%s.md" % stem), "x", encoding="utf-8") as f:
        f.write(coverage_md(a.as_of, results, generated_at, a.revision))
    with open(os.path.join(a.out_dir, "PR_TABLE_%s.md" % stem), "x", encoding="utf-8") as f:
        f.write(last_four_table(results, a.as_of, generated_at, a.revision))
    return 0 if got else 4


def _nq(r, m):
    s = ((r.get("quarterly") or {}).get("series") or {}).get(m)
    if not isinstance(s, dict) or "refusal" in s:
        return 0
    return len(s.get("quarters") or [x for v in (s.get("quarters_by_basis") or {}).values() for x in v])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
