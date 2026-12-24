#!/usr/bin/env python3
"""Пресс-релизы компаний о квартальных результатах (8-K, пункт 2.02, приложение EX-99.x) из SEC.

    python3 tools/earnings_releases.py --as-of YYYY-MM-DD --tickers NVDA,META [--quarters 8] --out-dir Reports/releases

Инструмент только читает SEC и пишет файлы. В оценки, вердикты и цены не подключён. ИИ в нём нет:
прогноз не извлекается и не пересказывается -- сохраняется текст первоисточника, а места, где прогноз
МОЖЕТ находиться, помечаются списком слов (outlook_candidates). Кандидат -- повод прочитать, не вывод.

Сетевой код, User-Agent (env SEC_USER_AGENT) и ограничение частоты запросов берутся из
CONSILIUM_REPO_v4_2_<новейший>/microservice/edgar_facts.py (_throttle, SEC_USER_AGENT); сетка кварталов --
из tools/quarterly_facts.py (_grid). Не дублируются.

ГЛАВНЫЙ ИНВАРИАНТ: Missing != zero != default. Чего нет (время приёма, приложение, квартал) -- в манифесте
{"refusal": причина} и запись в refusals, а не пустая строка, не дата подачи вместо времени приёма и не
"ближайший" квартал. Отказ по одному релизу не останавливает остальные.

Способ определения типа приложения: страница документов фильтра <accn>-index.htm, таблица
«Document Format Files», колонка Type (EX-99.1, EX-99.2 ...). Имя файла и порядок в списке не используются:
у Nvidia релиз -- q3fy27pr.htm, у других -- ex991.htm или произвольное имя.
Код возврата: 0 -- получена хотя бы одна компания; 2 -- неверные аргументы / нет SEC_USER_AGENT; 4 -- ни одной.

Режим --passages-only (длинная история): полные тексты приложений НЕ пишутся. В манифест по каждому приложению идут
outlook_blocks -- блоки прогноза целиком (от заголовка с Outlook/Guidance до следующего заголовка, не больше
PASSAGE_MAX символов; обрезка -- truncated: true и полная длина chars), а если такого заголовка нет -- outlook_candidates
с двумя соседними абзацами до и после; кандидаты вне блоков пишутся и когда блоки есть (прогноз бывает предложением без заголовка). sha256/chars -- полного текста (проверка, что прочитан тот же документ);
start/end и context_* -- смещения В ЭТОМ ПОЛНОМ ТЕКСТЕ (to_text() от скачанного приложения), а не в каком-либо файле.
"""
import argparse
import datetime as dt
import gzip
import hashlib
import html.parser
import json
import os
import re
import sys
import urllib.request

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import quarterly_facts as Q   # noqa: E402  (подключает edgar_facts новейшего дерева)

ef = Q.ef
BIND_MAX_DAYS = 100        # квартал привязывается, если конец квартала раньше подачи не более чем на 100 дней
EX_RE = re.compile(r"^EX-99(\.(\d+))?$", re.I)
SAFE_HARBOR_RE = re.compile(r"forward[- ]looking statements|safe harbor", re.I)

# Признаки прогноза. Список широкий намеренно: лучше лишний кандидат, чем пропущенный прогноз
# (пропуск молчаливый, лишний кандидат виден читателю). Обоснование -- в описании PR.
OUTLOOK_PATTERNS = [
    r"\boutlook\b", r"\bguidance\b", r"\bforecasts?\b", r"\bexpects?\b", r"\bexpected\b", r"\bexpecting\b",
    r"\banticipat\w*", r"\bprojects?\b", r"\bprojected\b", r"\bprojections?\b", r"\btargets?\b",
    r"\bfor the (?:\w+\s+){1,3}quarter of (?:fiscal|fy)", r"\bfull[- ]year\b", r"\bfull fiscal year\b",
    r"\bfor (?:fiscal|the year)\s+20\d\d\b", r"\bnext quarter\b", r"\bnext fiscal\b",
    r"\braises?\b", r"\braised\b", r"\blowers?\b", r"\blowered\b", r"\breaffirm\w*", r"\breiterat\w*",
    r"\bplus or minus\b", r"\b(?:is|are) (?:expected|projected) to be\b",
]
OUTLOOK_RE = re.compile("|".join(OUTLOOK_PATTERNS), re.I)

PASSAGE_MAX = 8000         # предел длины блока / абзаца с контекстом в режиме --passages-only
CAND_TEXT_MAX = 300        # предел текста кандидата в обычном режиме
CONTEXT_PARAS = 2          # абзацев до и после кандидата в режиме --passages-only
CLUSTER_DAYS = 45          # два конца периода ближе этого -- один квартал (52/53-недельный год)
QUARTER_DAYS = Q.QDAYS     # длина квартала в днях для подсчёта дыр сетки
PERIOD_TOL_DAYS = 7        # расхождение сетки и текста релиза больше этого -- period_mismatch
# Заголовок блока прогноза: короткая строка-заголовок, содержащая одно из этих слов. Список выведен по живым релизам
# (NVDA «Outlook», MSFT «Business Outlook», EFX «2026 Third Quarter and Full Year Guidance», «Forward-Looking Guidance»);
# «forward-looking statements» (юридическая оговорка) заголовком прогноза НЕ является.
OUTLOOK_HEADING_RE = re.compile(r"\b(?:outlook|guidance)\b", re.I)
SMALL_WORDS = {"a", "an", "and", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "vs", "with", "as", "per"}


class Refuse(Exception):
    pass


def _d(s):
    return dt.date.fromisoformat(s)


# ---------- сеть (только поверх edgar_facts) ----------

def _get_text(url):
    ef._throttle()
    req = urllib.request.Request(url, headers={"User-Agent": ef.SEC_USER_AGENT, "Accept-Encoding": "gzip, deflate",
                                               "Host": url.split("/")[2]})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", "replace")


def _live_deps():
    return {"resolve_cik": ef._resolve_cik, "companyfacts": ef._companyfacts,
            "submissions": lambda cik: ef._get("https://data.sec.gov/submissions/CIK%s.json" % cik),
            "submissions_page": lambda name: ef._get("https://data.sec.gov/submissions/%s" % name),
            "text": _get_text}


# ---------- HTML -> текст ----------

_BLOCK = {"p", "div", "br", "li", "ul", "ol", "table", "h1", "h2", "h3", "h4", "h5", "h6", "section", "hr",
          "center", "pre", "blockquote", "tbody", "thead"}


class _Text(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines, self.cur = [], []
        self.skip = 0
        self.in_row = False
        self.cell = None
        self.cell_depth = 0
        self.cells = []

    def _flush(self):
        t = " ".join("".join(self.cur).split())
        if t:
            self.lines.append(t)
        self.cur = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "td" or tag == "th":
            if self.cell is not None:
                self.cell_depth += 1
            elif self.in_row:
                self.cell = []
        elif tag == "tr":
            if self.cell is not None:
                self.cur.append(" ")
            else:
                self._flush()
                self.in_row, self.cells = True, []
        elif tag in _BLOCK:
            if self.cell is not None:
                self.cell.append(" ")
            else:
                self._flush()

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag == "td" or tag == "th":
            if self.cell is not None and self.cell_depth > 0:
                self.cell_depth -= 1
            elif self.cell is not None:
                t = " ".join("".join(self.cell).split())
                if t:                       # пустые ячейки-распорки отбрасываются, числа остаются в своей строке
                    self.cells.append(t)
                self.cell = None
        elif tag == "tr" and self.cell is None and self.in_row:
            if self.cells:
                self.lines.append("\t".join(self.cells))
            self.in_row, self.cells = False, []
        elif tag in _BLOCK and self.cell is None:
            self._flush()

    def handle_data(self, data):
        if self.skip:
            return
        (self.cell if self.cell is not None else self.cur).append(data)


def html_to_text(raw):
    p = _Text()
    p.feed(raw)
    p.close()
    p._flush()
    return "\n".join(p.lines) + "\n" if p.lines else ""


def to_text(name, raw):
    if name.lower().endswith((".htm", ".html")) or re.search(r"<\s*(html|body|table|p|div)\b", raw[:5000], re.I):
        return html_to_text(raw)
    lines = [" ".join(l.split()) for l in raw.replace("\r", "").split("\n")]
    out, blank = [], False
    for l in lines:
        if not l:
            if not blank and out:
                out.append("")
            blank = True
        else:
            out.append(l)
            blank = False
    return "\n".join(out).strip("\n") + "\n" if any(out) else ""


# ---------- страница документов фильтра ----------

class _Index(html.parser.HTMLParser):
    """Таблица «Document Format Files»: строки (Document, href, Type)."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_tbl = False
        self.found = False          # таблица «Document Format Files» встретилась
        self.row = None
        self.cell = None
        self.rows = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self.in_tbl = "Document Format Files" in (a.get("summary") or "")
            self.found = self.found or self.in_tbl
        elif self.in_tbl and tag == "tr":
            self.row = []
        elif self.in_tbl and self.row is not None and tag in ("td", "th"):
            self.cell = {"text": "", "href": None, "th": tag == "th"}
        elif self.cell is not None and tag == "a" and a.get("href"):
            self.cell["href"] = a["href"]

    def handle_endtag(self, tag):
        if tag == "table":
            self.in_tbl = False
        elif tag in ("td", "th") and self.cell is not None:
            self.row.append(self.cell)
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if len(self.row) >= 4 and not all(c["th"] for c in self.row):      # строка заголовков таблицы -- не документ
                self.rows.append(self.row)
            self.row = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell["text"] += data


class IndexNotRecognized(Exception):
    """Страница индекса получена, но таблица документов в ней не распознана (не то же, что «приложения 99.x нет»)."""


def parse_index(raw):
    """Строки таблицы документов. Страница без таблицы «Document Format Files» или без единой строки документа --
    IndexNotRecognized: по ней нельзя утверждать ни что приложение есть, ни что его нет."""
    p = _Index()
    p.feed(raw)
    if not p.found:
        raise IndexNotRecognized("таблица «Document Format Files» не найдена")
    if not p.rows:
        raise IndexNotRecognized("таблица «Document Format Files» без строк документов")
    out = []
    for r in p.rows:
        typ = " ".join(r[3]["text"].split())
        href = r[2]["href"]
        out.append({"name": href.rsplit("/", 1)[-1] if href else None, "href": href, "type": typ})
    return out


# ---------- привязка к кварталу, кандидаты ----------

def quarter_ends(facts):
    return [e for e in Q._grid(facts, 400) if e]


def bind_quarter(filed, ends):
    """Ближайший конец квартала, предшествующий подаче (строго раньше) не более чем на 100 дней."""
    prev = [e for e in ends if e < filed]
    if not prev:
        raise Refuse("в сетке кварталов компании нет конца квартала раньше даты подачи")
    e = max(prev)
    days = (_d(filed) - _d(e)).days
    if days > BIND_MAX_DAYS:
        raise Refuse("ближайший конец квартала %s раньше подачи на %d дн. (> %d)" % (e, days, BIND_MAX_DAYS))
    return e


def _lines(text):
    lines, pos = [], 0
    for line in text.split("\n"):
        lines.append((pos, pos + len(line), line))
        pos += len(line) + 1
    return lines


def _cut(text, a, b, limit):
    """Фрагмент text[a:b], не длиннее limit. -> (текст, полная длина, обрезан ли)."""
    full = b - a
    return text[a:b][:limit], full, full > limit


def _fit(a, b, cs, ce, limit):
    """Какой отрезок контекста [cs, ce) сохранить, чтобы найденный фрагмент [a, b) лежал внутри целиком.
    Режется окружение: сначала дальний край «до» (cs вперёд), потом хвост «после» (ce назад). Фрагмент длиннее лимита --
    сохраняется весь без окружения. -> (cs, ce, фрагмент_длиннее_лимита)."""
    if ce - cs <= limit:
        return cs, ce, False
    if b - a >= limit:
        return a, b, b - a > limit
    excess = (ce - cs) - limit
    cut_before = min(excess, a - cs)
    return cs + cut_before, ce - (excess - cut_before), False


def outlook_candidates(text, context=False):
    """Строки текста (абзац или строка таблицы) с признаками прогноза. start/end -- символы текста.
    Абзац-кандидат (не строка таблицы) захватывает примыкающие за ним строки таблицы: прогноз часто стоит
    таблицей под заголовком «Guidance», а в строках таблицы («Reported Revenue ... $6.710 billion») слов-признаков нет.
    Каждый кандидат несёт chars (полная длина) и truncated (текст обрезан до CAND_TEXT_MAX).
    context=True (--passages-only): текст кандидата -- с CONTEXT_PARAS соседними абзацами до и после, не длиннее
    PASSAGE_MAX; context_start/context_end -- границы СОХРАНЁННОГО фрагмента, в нём всегда лежит весь отрезок [start, end)
    (при усечении режется окружение, см. _fit); chars -- полная длина контекста до усечения; trimmed_before/trimmed_after --
    сколько символов окружения отрезано; fragment_over_limit -- сам отрезок длиннее PASSAGE_MAX и сохранён целиком.
    Абзац = строка; подряд идущие строки таблицы -- один абзац."""
    lines = _lines(text)
    units = []      # абзацы: (индекс первой строки, индекс последней строки)
    for i, (_s, _e, line) in enumerate(lines):
        if not line.strip():
            continue
        if units and "\t" in line and "\t" in lines[units[-1][1]][2] and units[-1][1] == i - 1:
            units[-1] = (units[-1][0], i)
        else:
            units.append((i, i))
    out, i = [], 0
    while i < len(lines):
        start, end, line = lines[i]
        if not (line.strip() and OUTLOOK_RE.search(line)):
            i += 1
            continue
        c = {"matched": sorted({m.group(0).lower() for m in OUTLOOK_RE.finditer(line)})}
        j = i + 1
        if "\t" not in line:
            while j < len(lines) and "\t" in lines[j][2]:
                j += 1
            if j > i + 1:
                c["table_rows_following"] = j - i - 1
        end = lines[j - 1][1]
        c.update({"start": start, "end": end})
        if context:
            ui = next(k for k, u in enumerate(units) if u[0] <= i <= u[1])
            uj = next(k for k, u in enumerate(units) if u[0] <= j - 1 <= u[1])
            first = units[max(0, ui - CONTEXT_PARAS)][0]
            last = units[min(len(units) - 1, uj + CONTEXT_PARAS)][1]
            cs, ce = lines[first][0], lines[last][1]
            ks, ke, over = _fit(start, end, cs, ce, PASSAGE_MAX)
            c["context_start"], c["context_end"] = ks, ke
            c["text"], c["chars"], c["truncated"] = text[ks:ke], ce - cs, (ks, ke) != (cs, ce)
            if c["truncated"]:
                c["trimmed_before"], c["trimmed_after"] = ks - cs, ce - ke
            if over:
                c["fragment_over_limit"] = True
        else:
            c["text"], c["chars"], c["truncated"] = _cut(text, start, end, CAND_TEXT_MAX)
        if SAFE_HARBOR_RE.search(line):
            c["safe_harbor_boilerplate"] = True
        out.append(c)
        i = j
    return out


def _is_heading(line):
    """Строка-заголовок: короткая, без табуляции и конечной пунктуации предложения, не маркер списка, слова с заглавной
    (или ВСЕ ЗАГЛАВНЫЕ, цифры, служебные слова). Намеренно строгая: заголовок обрывает блок прогноза, а ложный обрыв --
    потерянный прогноз, тогда как лишний хвост виден читателю и ограничен PASSAGE_MAX."""
    t = line.strip()
    if not t or len(t) > 90 or "\t" in t or t[-1] in ".,;:!?" or not t[0].isalnum():
        return False
    words = t.split()
    if len(words) > 12 or not any(w[0].isalpha() for w in words):
        return False
    for w in words:
        if w[0].isalpha() and w[0].islower() and w.lower() not in SMALL_WORDS:
            return False
    return True


def outlook_blocks(text):
    """Блоки прогноза целиком: от заголовка с Outlook/Guidance до следующего заголовка. Заголовки сразу под заголовком
    (до первой строки тела) блок не обрывают. start/end -- символы text; text обрезан до PASSAGE_MAX
    (truncated: true, chars -- полная длина). Строки таблиц сохраняются как есть (ячейки через табуляцию)."""
    lines = _lines(text)
    out, i = [], 0
    while i < len(lines):
        start, _e, line = lines[i]
        if not (_is_heading(line) and OUTLOOK_HEADING_RE.search(line)):
            i += 1
            continue
        j, body = i + 1, False
        while j < len(lines):
            l = lines[j][2]
            if l.strip():
                if _is_heading(l):
                    if body:
                        break
                else:
                    body = True
            j += 1
        end = lines[j - 1][1]
        while end > start and text[end - 1] == "\n":
            end -= 1
        b = {"heading": line.strip(), "start": start, "end": end, "has_body": body}
        b["text"], b["chars"], b["truncated"] = _cut(text, start, end, PASSAGE_MAX)
        out.append(b)
        i = j
    return out


# ---------- период, названный в самом релизе ----------

MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                         "september", "october", "november", "december"])}
_DATE = r"(%s)\.?\s+(\d{1,2})(?:st|nd|rd|th)?\s*,?\s+(20\d\d)" % "|".join(
    sorted(list(MONTHS) + [m[:3] for m in MONTHS] + ["sept"], key=len, reverse=True))
_GAP = r"[^.\n;]{0,45}?"
# «<единица> ... ended <дата>»; _GAP покрывает и «quarter of fiscal year 2026, ended», и «Three Months Ended Nine Months Ended <дата>»
_ENDED = r"\bended\s+" + _DATE
QUARTER_ENDED_RE = re.compile(r"\b(?:quarters?|(?:three|3)[- ]months?|(?:13|thirteen)[- ]weeks?|quarterly\s+period)\b" + _GAP + _ENDED, re.I)
# нарастающие итоги и недельные кварталы (Costco: 12/24/36 недель): дата конца та же, что у квартала
# Только 12+ недель и 6/9/12 месяцев: «four weeks ended February 26» (месячные продажи Costco) -- не квартал.
CUMULATIVE_ENDED_RE = re.compile(
    r"\b(?:(?:1[2-9]|[2-5]\d|twelve|sixteen|twenty-four|thirty-six|forty(?:-\w+)?)[- ]weeks?|(?:6|9|12|six|nine|twelve)[- ]months?)\b"
    + _GAP + _ENDED, re.I)
YEAR_ENDED_RE = re.compile(r"\b(?:year|(?:twelve|12)[- ]months?|(?:52|53|fifty-two|fifty-three)[- ]weeks?)\b" + _GAP + _ENDED, re.I)
# ссылка на ранее поданный отчёт («Form 10-Q for the quarter ended March 31, 2020») -- не период этого релиза
REPORT_REF_RE = re.compile(r"\bForm\s+10-?[KQ]|\b(?:Annual|Quarterly)\s+Report|\b10-?[KQ]\b", re.I)


def _to_date(m):
    mon = m.group(1).lower().rstrip(".")
    num = MONTHS.get(mon) or next((v for k, v in MONTHS.items() if k.startswith(mon[:3])), None)
    try:
        return dt.date(int(m.group(3)), num, int(m.group(2))).isoformat()
    except (TypeError, ValueError):
        return None


def _is_report_reference(text, m):
    """Совпадение стоит в том же предложении после упоминания отчёта 10-K/10-Q -- это ссылка на другой документ."""
    before = text[max(0, m.start() - 150):m.start()]
    return bool(REPORT_REF_RE.search(re.split(r"[.\n]\s", before)[-1]))


def stated_period(text, filed):
    """Дата конца периода, названная в тексте релиза («quarter ended June 30, 2026», «three months ended ...»).
    Берутся даты не позже даты подачи; из них -- самая поздняя (предыдущие даты -- сравнение с прошлым годом),
    все найденные -- в all. Ссылки на отчёты 10-K/10-Q не считаются. Ступени: quarter (квартал) -> cumulative (N месяцев/недель)
    -> year (только год); следующая ступень -- лишь если предыдущая пуста. -> {"date", "kind", "all"} или Refuse с причиной."""
    for kind, rx in (("quarter", QUARTER_ENDED_RE), ("cumulative", CUMULATIVE_ENDED_RE), ("year", YEAR_ENDED_RE)):
        found = sorted({d for d in (_to_date(m) for m in rx.finditer(text) if not _is_report_reference(text, m)) if d and d <= filed})
        if found:
            return {"date": found[-1], "kind": kind, "all": found}
    raise Refuse("в тексте релиза нет формулировки конца периода («quarter ended <дата>», «three months ended <дата>» и т. п.) "
                 "вне ссылок на отчёты 10-K/10-Q")


# ---------- список релизов ----------

ROW_KEYS = ["accessionNumber", "form", "items", "filingDate", "acceptanceDateTime", "primaryDocument"]
CRITICAL_KEYS = ("accessionNumber", "form", "items", "filingDate")      # без них нельзя ни отобрать релиз, ни привязать его


def _rows(block):
    """Строки из параллельных массивов списка документов SEC. Массив другой длины, чем остальные, -- не «пусто»:
    строка получает _desync {ключ: длина} (ожидалась n), значение этого ключа None. Отсутствующий ключ -- просто None."""
    arrs = {k: block.get(k) for k in ROW_KEYS}
    n = max([len(v) for v in arrs.values() if v] or [0])
    for i in range(n):
        r, bad = {}, {}
        for k in ROW_KEYS:
            v = arrs[k]
            if v and len(v) != n:
                bad[k] = len(v)
                r[k] = None
            else:
                r[k] = v[i] if v else None
        if bad:
            r["_desync"] = dict(bad, _expected=n)
        r["_index"] = i
        yield r


def _is_202(r):
    return "2.02" in [x.strip() for x in str(r.get("items") or "").split(",")]


def _undetermined(r):
    """Причина, по которой строку нельзя отнести ни к выбранным релизам, ни к посторонним filings; None -- можно."""
    bad = {k: v for k, v in (r.get("_desync") or {}).items() if k in CRITICAL_KEYS}
    if bad:
        return "рассинхрон массивов списка документов SEC: %s (длина %s, ожидалась %d); форма, пункты и дата этой строки неизвестны" % (
            ", ".join(sorted(bad)), ", ".join("%d" % bad[k] for k in sorted(bad)), r["_desync"]["_expected"])
    if r.get("form") == "8-K" and _is_202(r) and not r.get("filingDate"):
        return "в списке документов SEC у 8-K с пунктом 2.02 нет даты подачи"
    return None


def find_filings(cik, as_of, n, deps, ends=None):
    """8-K с пунктом 2.02, поданные не позже as-of, за последние n РАЗНЫХ кварталов сетки (ends): подачи привязываются к кварталу
    (bind_quarter), и берутся все подачи n самых свежих кварталов -- предварительные результаты и вторая подача за тот же квартал
    не «съедают» глубину. Подача, не привязанная к кварталу, берётся (с отказом period_end), но квартал не занимает.
    ends=None (сетка недоступна): n подач, как раньше -- build_company пишет это в quarters_basis. 8-K/A -- отдельно, в n не входят.
    -> (chosen, amend, undetermined, rows): undetermined -- [(строка, причина)] строк, которые нельзя ни отобрать, ни исключить
    (рассинхрон массивов, нет даты подачи); такой релиз не пропадает молча -- по нему пишется отказ. rows -- все прочитанные строки."""
    sub = deps["submissions"](cik)
    pages = list(((sub.get("filings") or {}).get("files")) or [])
    rows = list(_rows((sub.get("filings") or {}).get("recent") or {}))

    def pick():
        base = [r for r in rows if r["form"] == "8-K" and _is_202(r) and r["filingDate"] and r["filingDate"] <= as_of]
        return sorted(base, key=lambda r: (r["filingDate"], r["accessionNumber"]), reverse=True)

    def select():
        """-> (подачи, достаточно ли прочитано): достаточно, когда виден (n+1)-й квартал (подачи идут от новых к старым)."""
        base = pick()
        if ends is None:
            return base[:n], len(base) >= n
        got, seen = [], []
        for r in base:
            try:
                q = bind_quarter(r["filingDate"], ends)
            except Refuse:
                got.append(r)
                continue
            if q not in seen:
                if len(seen) == n:
                    return got, True
                seen.append(q)
            got.append(r)
        return got, False

    # старые страницы -- только если свежих не хватает
    chosen, enough = select()
    while not enough and pages:
        pg = pages.pop(0)
        rows += list(_rows(deps["submissions_page"](pg["name"])))
        chosen, enough = select()
    und = [(r, _undetermined(r)) for r in rows if _undetermined(r)]
    if not chosen:
        return [], [], und, rows
    floor = chosen[-1]["filingDate"]
    amend = [r for r in rows if r["form"] == "8-K/A" and _is_202(r) and r["filingDate"]
             and floor <= r["filingDate"] <= as_of]
    amend.sort(key=lambda r: (r["filingDate"], r["accessionNumber"]), reverse=True)
    return chosen, amend, und, rows


def _slug(typ):
    return typ.lower().replace("-", "").replace(".", "-")     # EX-99.1 -> ex99-1


def _exhibit_entry(d, url, txt, ticker, filed, accn, out_dir, passages):
    """Запись о приложении с текстом. passages=False: полный текст пишется в файл; True: файла нет, в записи -- блоки
    прогноза либо кандидаты с контекстом, sha256/chars описывают полный текст (его можно скачать по url и сверить)."""
    e = {"type": d["type"], "name": d["name"], "url": url,
         "sha256": hashlib.sha256(txt.encode("utf-8")).hexdigest(), "chars": len(txt)}
    if not passages:
        fn = "%s_%s_%s.txt" % (filed, accn, _slug(d["type"]))
        tdir = os.path.join(out_dir, ticker)
        os.makedirs(tdir, exist_ok=True)
        with open(os.path.join(tdir, fn), "w", encoding="utf-8", newline="\n") as f:
            f.write(txt)
        e["file"] = "%s/%s" % (ticker, fn)
        cands = outlook_candidates(txt)
        e["outlook_candidates"] = cands
        if not cands:
            e["outlook_candidates_note"] = "признаков прогноза не найдено"
        return e
    e["full_text_stored"] = False
    blocks = outlook_blocks(txt)
    cands = outlook_candidates(txt, context=True)
    if blocks:
        # Заголовок есть, но прогноз может стоять и предложением без заголовка (NVDA до 2022: «NVIDIA's outlook for the fourth
        # quarter ... is as follows:» + заголовок только у таблицы сверки). Кандидаты ВНЕ блоков не теряются.
        cands = [c for c in cands if not any(c["start"] <= b["end"] and b["start"] <= c["end"] for b in blocks)]
        e["outlook_blocks"] = blocks
        e["outlook_source"] = "blocks+candidates" if cands else "blocks"
        if cands:
            e["outlook_candidates"] = cands
    else:
        e["outlook_source"] = "candidates" if cands else "none"
        e["outlook_candidates"] = cands
        if not cands:
            e["outlook_candidates_note"] = "признаков прогноза не найдено"
    return e


COPY_KEYS = ("url", "file", "sha256", "chars", "full_text_stored", "outlook_source", "outlook_blocks",
             "outlook_candidates", "outlook_candidates_note")


def _primary(saved):
    """Первичный релиз среди приложений: тип с порядковым номером 1 (EX-99.1, EX-99.01); если такого нет и есть ровно одно
    приложение «EX-99» без номера -- оно, с пометкой в type_note (так подают INTU, ISRG, SPGI и др.). Больше одного без номера,
    или только EX-99.2+ -- первичного нет (отказ), EX-99.2 никогда не повышается. -> (запись, пометка | None)."""
    def num(e):
        m = EX_RE.match(e["type"])
        return m and m.group(2)
    firsts = [e for e in saved if num(e) is not None and int(num(e)) == 1]
    if len(firsts) > 1:
        # два приложения с порядковым номером 1 (например, два EX-99.1): выбрать «первичное» по имени файла -- значит угадать
        return None, "несколько приложений с порядковым номером 1 (%s): первичное не определено, сохранены все" % ", ".join(
            "%s «%s»" % (e["type"], e.get("name")) for e in firsts)
    p = firsts[0] if firsts else None
    if p is not None:
        return p, (None if p["type"].upper() == "EX-99.1" else "тип «%s» (порядковый номер 1) принят за EX-99.1" % p["type"])
    un = [e for e in saved if EX_RE.match(e["type"]) and num(e) is None]
    if len(un) == 1:
        return un[0], "приложение без номера «%s» принято за EX-99.1: другого первичного в фильтре нет" % un[0]["type"]
    return None, None


def process_release(r, cik, ticker, ends, out_dir, deps, passages=False):
    """-> (запись манифеста, список отказов). Сбой одного релиза не бросает исключение наружу."""
    accn, filed = r["accessionNumber"], r["filingDate"]
    rec = {"accn": accn, "form": r["form"], "items": r["items"], "filed": filed}
    if r["form"] == "8-K/A":
        rec["amendment"] = True
    refs = []

    def refuse(field, why):
        refs.append({"accn": accn, "field": field, "reason": why})
        return {"refusal": why}

    if r.get("acceptanceDateTime"):
        rec["acceptance_datetime"] = r["acceptanceDateTime"]
    elif "acceptanceDateTime" in (r.get("_desync") or {}):
        rec["acceptance_datetime"] = refuse("acceptance_datetime", "массив acceptanceDateTime в списке документов SEC "
                                            "рассинхронизирован (длина %d, ожидалась %d)" % (r["_desync"]["acceptanceDateTime"], r["_desync"]["_expected"]))
    else:
        rec["acceptance_datetime"] = refuse("acceptance_datetime", "в списке документов SEC нет времени приёма (acceptanceDateTime)")
    try:
        rec["period_end"] = bind_quarter(filed, ends)
        rec["period_end_basis"] = "grid"
    except Refuse as e:
        rec["period_end"] = refuse("period_end", str(e))
    nodash = accn.replace("-", "")
    base = "https://www.sec.gov/Archives/edgar/data/%d/%s/" % (int(cik), nodash)
    rec["index_url"] = base + "%s-index.htm" % accn
    texts = {}      # id записи приложения -> текст (не по типу: два приложения одного типа не затирают друг друга)
    primary_text = None
    try:
        docs = parse_index(deps["text"](rec["index_url"]))
    except IndexNotRecognized as e:
        docs = None
        rec["exhibit"] = refuse("exhibit", "страница индекса фильтра не распознана: %s" % e)
    except Exception as e:
        docs = None
        rec["exhibit"] = refuse("exhibit", "ошибка сети при загрузке списка документов фильтра: %s" % str(e)[:120])
    if docs is not None:
        exs = [(d, EX_RE.match(d["type"])) for d in docs]
        exs = sorted([(d, m) for d, m in exs if m], key=lambda x: (int(x[1].group(2) or 0), x[0]["name"] or ""))
        if not exs:
            rec["exhibit"] = refuse("exhibit", "страница индекса распознана (документов: %d), приложения типа EX-99.x в документе нет" % len(docs))
        else:
            saved = []
            for d, _m in exs:
                if not d["href"]:
                    saved.append({"type": d["type"], "name": d["name"], "url": None,
                                  "refusal": refuse("exhibit_text:%s" % d["type"], "в строке индекса у приложения нет ссылки на документ")})
                    continue
                url = "https://www.sec.gov" + d["href"] if d["href"].startswith("/") else base + d["name"]
                try:
                    txt = to_text(d["name"], deps["text"](url))
                except Exception as e:
                    saved.append({"type": d["type"], "name": d["name"], "url": url,
                                  "refusal": refuse("exhibit_text:%s" % d["type"], "ошибка сети при загрузке приложения: %s" % str(e)[:120])})
                    continue
                if not txt.strip():
                    saved.append({"type": d["type"], "name": d["name"], "url": url,
                                  "refusal": refuse("exhibit_text:%s" % d["type"], "после преобразования текст пуст")})
                    continue
                saved.append(_exhibit_entry(d, url, txt, ticker, filed, accn, out_dir, passages))
                texts[id(saved[-1])] = txt
            prim, note = _primary(saved)
            if prim is None and note:
                rec["exhibit"] = refuse("exhibit", note)
            elif prim is None:
                rec["exhibit"] = refuse("exhibit", "нет приложения EX-99.1 (есть: %s)" % ", ".join(e["type"] for e in saved))
            elif "refusal" in prim:
                rec["exhibit"] = prim["refusal"]
            else:
                rec["exhibit"] = {"name": prim["name"], "type": prim["type"]}
                if note:
                    rec["exhibit"]["type_note"] = note
                for k in COPY_KEYS:
                    if k in prim:
                        rec[k] = prim[k]
            primary_text = texts.get(id(prim)) if prim is not None else None
            others = [e for e in saved if e is not prim]
            if others:
                rec["other_exhibits"] = others
    # период, названный в самом релизе (первичное приложение): рядом с сеткой, не вместо неё
    if primary_text is not None:
        try:
            st = stated_period(primary_text, filed)
            rec["period_end_stated"] = st["date"]
            rec["period_end_stated_kind"] = st["kind"]
            rec["period_end_stated_all"] = st["all"]
        except Refuse as e:
            rec["period_end_stated"] = refuse("period_end_stated", str(e))
    else:
        rec["period_end_stated"] = refuse("period_end_stated", "нет текста первичного приложения (EX-99.1), период из текста релиза не определить")
    if isinstance(rec["period_end"], str) and isinstance(rec["period_end_stated"], str):
        gap = abs((_d(rec["period_end"]) - _d(rec["period_end_stated"])).days)
        if gap <= PERIOD_TOL_DAYS:
            rec["period_mismatch"] = False
        elif rec["period_end_stated_kind"] == "year":
            # в тексте назван только конец года: в релизе за 1-3 квартал это конец прошлого года, а не расхождение
            rec["period_mismatch_note"] = "сравнение не выполнено: в тексте назван только конец года (%s)" % rec["period_end_stated"]
        else:
            rec["period_mismatch"] = True
            rec["period_gap_days"] = gap
    return rec, refs


def _clusters(ends):
    """Концы кварталов -> группы: концы ближе CLUSTER_DAYS друг к другу -- один квартал (52/53-недельный год и конец месяца
    дают два конца в пределах нескольких дней). -> [[конец, ...], ...]."""
    out = []
    for e in sorted(set(ends)):
        if out and (_d(e) - _d(out[-1][-1])).days < CLUSTER_DAYS:
            out[-1].append(e)
        else:
            out.append([e])
    return out


def quarter_gaps(ends, releases, rows):
    """Кварталы сетки между первым и последним найденным релизом компании, по которым нет релиза (8-K, не поправка).
    -> [{"quarter_end", "refusal", ...}]: именованный отказ на каждый такой квартал, молчаливого пропуска нет.
    Дыра самой сетки (между соседними концами больше полутора квартала) -- отдельная запись «grid_hole»: назвать квартал нельзя,
    но пропуск назван. other_8k_in_window -- 8-K компании без пункта 2.02, поданные в окне этого квартала (СПИСОК, не прочитаны,
    в серию не включены): релиз о результатах бывает подан под пунктом 7.01 или без указания пункта."""
    have = {r["period_end"] for r in releases if not r.get("amendment") and isinstance(r.get("period_end"), str)}
    amended = {}
    for r in releases:
        if r.get("amendment") and isinstance(r.get("period_end"), str):
            amended.setdefault(r["period_end"], []).append(r["accn"])
    if not have:
        return []
    lo, hi = min(have), max(have)
    cl = _clusters([e for e in ends if lo <= e <= hi])
    used = {r["accn"] for r in releases}
    out = []
    for k, c in enumerate(cl):
        if k and (_d(c[0]) - _d(cl[k - 1][-1])).days > QUARTER_DAYS * 1.5:
            miss = round((_d(c[0]) - _d(cl[k - 1][-1])).days / QUARTER_DAYS) - 1
            out.append({"grid_hole": [cl[k - 1][-1], c[0]], "missing_grid_quarters": miss, "refusal":
                        "в сетке кварталов между %s и %s нет концов %d кварталов (дыра самой сетки): релиз за них искать не по чему" % (
                            cl[k - 1][-1], c[0], miss)})
        if have & set(c):
            continue
        q = max(c)
        other = []
        for r in rows:
            if r["form"] in ("8-K", "8-K/A") and r["filingDate"] and r["accessionNumber"] not in used:
                try:
                    if bind_quarter(r["filingDate"], ends) in c:
                        other.append({"accn": r["accessionNumber"], "form": r["form"], "filed": r["filingDate"], "items": r["items"]})
                except Refuse:
                    pass
        other.sort(key=lambda x: (x["filed"], x["accn"]))
        am = sorted({a for e in c for a in amended.get(e, [])})
        if am:
            why = ("релиз за квартал %s не найден: в выборке только 8-K/A (%s), исходной подачи 8-K с пунктом 2.02 за этот квартал "
                   "в списке подач SEC нет" % (q, ", ".join(am)))
        else:
            why = "релиз за квартал %s не найден: 8-K с пунктом 2.02, привязанных к этому концу квартала, в списке подач SEC нет" % q
        g = {"quarter_end": q, "refusal": why}
        if other:
            g["other_8k_in_window"] = other
            g["other_8k_note"] = "8-K без пункта 2.02 в окне квартала: не прочитаны и в серию не включены; в них может быть релиз о результатах"
        out.append(g)
    return out


# ---------- пропущенные кварталы: релиз в 8-K без пункта 2.02 ----------
# Релиз о результатах бывает подан под пунктом 7.01 или 9.01 (Celsius, Brinker, Rocket Lab). Подача считается релизом
# о результатах ТОЛЬКО при обоих условиях в ПЕРВИЧНОМ приложении 99.x (_primary): (1) период, названный в тексте
# (stated_period, ступени quarter/cumulative -- год один не годится), кончается не дальше PERIOD_TOL_DAYS от конца
# пропущенного квартала; (2) есть таблица или строка с выручкой этого квартала. Живые примеры, по которым выведен критерий:
#   * CELH 0001829126-23-001650 «to Release Fourth Quarter ... Results» и CELH 0000950170-23-016913 -- анонс даты: период
#     назван («quarter ended December 31, 2022»), выручки нет -> НЕ релиз (поэтому одного периода мало);
#   * CELH 0001829126-23-001786 / 0000950170-23-019609 -- релиз без таблиц, выручка в строке-заголовке («Q4 Revenue of $178.0
#     million», «first quarter revenue of $260 million») -> релиз;
#   * EAT 0000703351-23-000004 / -000013 -- таблица, строка «Total revenues<TAB>$<TAB>1,019.0» -> релиз;
#   * RKLB 0001193125-21-329944 EX-99.1 -- нет таблицы; маркер списка «Revenue above high end of prior guidance range at $5.3
#     million» под заголовком «Q3 2021 Financial Results Highlights»; строка «Revenue to range between $23 million to $25
#     million» под «Q4 2021 Guidance» -- прогноз, выручкой квартала НЕ считается (слово guidance после prior/previous -- не прогноз);
#   * CELH 0000950170-23-007453 EX-99.2 (презентация: «12M ended December 31, 2022»; год один) и RKLB EX-99.2 (презентация
#     инвестора) -- не первичное приложение / период только год -> НЕ релиз.
FOUND_VIA = "8-K без пункта 2.02"
REV_ROW_RE = re.compile(r"^(?:total\s+|consolidated\s+)?(?:net\s+)?(?:operating\s+)?(?:revenues?|sales)(?:\s*,\s*net)?(?:\s*\(\d\))?"
                        r"(?:\t[^\n]*)?\t\s*(?:\(?\$?\s*\d{1,3}(?:,\d{3})+(?:\.\d+)?|\(?\$?\s*\d+\.\d+|\$\s*\d)", re.I)
REV_LABEL_RE = re.compile(r"\b(?:revenues?|net sales|total sales)\b", re.I)
MONEY_RE = re.compile(r"\$\s?\d")
QUARTER_MARK_RE = re.compile(r"\bQ[1-4]\b|\b(?:first|second|third|fourth)\s+(?:fiscal\s+)?quarter\b|\bquarter\b", re.I)
FORWARD_RE = re.compile(r"\b(?:expect\w*|anticipat\w*|forecast\w*|outlook|to range|range between|will (?:be|range)|(?:is|are) projected"
                        r"|(?<!prior\s)(?<!previous\s)(?<!original\s)guidance)\b", re.I)


def revenue_evidence(text):
    """Строка или таблица с выручкой квартала: -> {"kind", "line"} или None. kind: table_row (строка таблицы «Revenues<TAB>числа»);
    sentence (строка с «revenue» и суммой в $ и признаком квартала в той же строке); heading_scoped (то же, но признак квартала
    -- в ближайшем заголовке выше, и заголовок не про прогноз). Строка с признаком прогноза (FORWARD_RE) не считается никогда."""
    lines = text.split("\n")
    for i, ln in enumerate(lines):
        t = ln.strip()
        if t and REV_ROW_RE.match(t) and not FORWARD_RE.search(t):
            return {"kind": "table_row", "line": t[:200]}
    for i, ln in enumerate(lines):
        t = ln.strip()
        if not (t and REV_LABEL_RE.search(t) and MONEY_RE.search(t)) or FORWARD_RE.search(t):
            continue
        if QUARTER_MARK_RE.search(t):
            return {"kind": "sentence", "line": t[:200]}
        for j in range(i - 1, -1, -1):
            h = lines[j].strip()
            if h and _is_heading(h):
                if QUARTER_MARK_RE.search(h) and not FORWARD_RE.search(h):
                    return {"kind": "heading_scoped", "line": t[:200], "heading": h}
                break
    return None


def results_release_check(text, quarter_end, filed):
    """Критерий «это релиз о результатах за quarter_end» для текста одного приложения. -> {"release": bool, "reason": str, ...}."""
    try:
        st = stated_period(text, filed)
    except Refuse as e:
        return {"release": False, "reason": "период не назван: %s" % e}
    gap = abs((_d(st["date"]) - _d(quarter_end)).days)
    if st["kind"] == "year":
        return {"release": False, "reason": "назван только конец года (%s): это не квартал" % st["date"]}
    if gap > PERIOD_TOL_DAYS:
        return {"release": False, "reason": "назван период с концом %s, а нужен квартал с концом %s (расхождение %d дн. > %d)" % (
            st["date"], quarter_end, gap, PERIOD_TOL_DAYS)}
    ev = revenue_evidence(text)
    if ev is None:
        return {"release": False, "period_stated": st["date"],
                "reason": "период назван верно (%s), но таблицы или строки с выручкой за квартал нет" % st["date"]}
    return {"release": True, "period_stated": st["date"], "period_stated_kind": st["kind"], "revenue_evidence": ev,
            "reason": "период %s и выручка (%s)" % (st["date"], ev["kind"])}


def assess_filing(row, cik, quarter_end, deps):
    """Читает приложения 99.x одной подачи без пункта 2.02. -> {"accn","form","filed","items","release","reason","exhibits":[...]}.
    Релиз -- только если первичное приложение (_primary) прошло results_release_check. Не прочитано (сеть, индекс) -- release=None
    с причиной, а не «не релиз»."""
    accn = row["accessionNumber"]
    out = {"accn": accn, "form": row["form"], "filed": row["filingDate"], "items": row["items"], "exhibits": []}
    base = "https://www.sec.gov/Archives/edgar/data/%d/%s/" % (int(cik), accn.replace("-", ""))
    try:
        docs = parse_index(deps["text"](base + "%s-index.htm" % accn))
    except Exception as e:
        return dict(out, release=None, reason="не прочитано: страница индекса фильтра недоступна (%s)" % str(e)[:100])
    exs = sorted([(d, EX_RE.match(d["type"])) for d in docs if EX_RE.match(d["type"])],
                 key=lambda x: (int(x[1].group(2) or 0), x[0]["name"] or ""))
    if not exs:
        return dict(out, release=False, reason="приложений EX-99.x в подаче нет (документы: %s)" % ", ".join(
            sorted({d["type"] or "—" for d in docs})))
    saved, unread = [], []
    for d, _m in exs:
        e = {"type": d["type"], "name": d["name"]}
        if not (d["href"] or "").strip():
            e["refusal"] = "в строке индекса нет ссылки на документ"
        else:
            url = "https://www.sec.gov" + d["href"] if d["href"].startswith("/") else base + d["name"]
            try:
                e["text"] = to_text(d["name"], deps["text"](url))
                e["check"] = results_release_check(e["text"], quarter_end, row["filingDate"]) if e["text"].strip() else {
                    "release": False, "reason": "после преобразования текст пуст"}
            except Exception as x:
                e["refusal"] = "ошибка сети при загрузке приложения: %s" % str(x)[:100]
        if "refusal" in e:
            unread.append(e)
        saved.append(e)
    prim, note = _primary(saved)
    out["exhibits"] = [{"type": e["type"], "name": e["name"], "verdict": e.get("check", {}).get("reason") or e.get("refusal")}
                       for e in saved]
    if prim is None:
        return dict(out, release=None if unread else False, reason=note or "первичное приложение EX-99.1 не определено (есть: %s)" % ", ".join(
            e["type"] for e in saved))
    if "refusal" in prim:
        return dict(out, release=None, reason="не прочитано первичное приложение %s: %s" % (prim["type"], prim["refusal"]))
    chk = prim["check"]
    others = [e["type"] for e in saved if e is not prim and e.get("check", {}).get("release")]
    why = "первичное приложение %s: %s" % (prim["type"], chk["reason"])
    if not chk["release"] and others:
        why += "; критерий проходит только %s (не первичное приложение)" % ", ".join(others)
    return dict(out, release=chk["release"], reason=why, primary_type=prim["type"], check=chk)


def _collect_rows(cik, accns, deps):
    """Строки списка подач SEC для нужных номеров; старые страницы -- только пока не все найдены."""
    sub = deps["submissions"](cik)
    pages = list(((sub.get("filings") or {}).get("files")) or [])
    rows = {r["accessionNumber"]: r for r in _rows((sub.get("filings") or {}).get("recent") or {})}
    while pages and not set(accns) <= set(rows):
        rows.update({r["accessionNumber"]: r for r in _rows(deps["submissions_page"](pages.pop(0)["name"]))})
    return rows


def _recovery_done(g):
    """Пробел уже разобран, если все его подачи прочитаны определённо (release True/False); не прочитанные (None) читаются заново."""
    rd = g.get("other_8k_read")
    return rd is not None and all(a.get("release") is not None for a in rd)


def recover_gaps(base, ticker, cik, ends, rows, out_dir, deps, passages=False):
    """Для каждого пропуска quarter_gaps читает подачи other_8k_in_window и добавляет найденные релизы в серию (found_via).
    Меняет base на месте. Найден -- пробел снимается (и отказ quarter:<q> из refusals); не найден -- пробел остаётся, в причину
    дописано, сколько подач прочитано и почему каждая не подошла. rows -- строки списка подач SEC (dict accn -> строка либо
    список строк): нужны acceptanceDateTime и primaryDocument. Пробел с other_8k_read уже разобран -- повторно не читается.
    8-K/A без исходной подачи в квартале получает original_missing: true (время публикации -- время самой 8-K/A)."""
    rowmap = rows if isinstance(rows, dict) else {r["accessionNumber"]: r for r in rows}
    recovery, kept = [], []
    for g in base.get("quarter_gaps") or []:
        q = g.get("quarter_end")
        if not q or _recovery_done(g) or not g.get("other_8k_in_window"):
            kept.append(g)
            continue
        found, read = [], []
        for o in g["other_8k_in_window"]:
            r = rowmap.get(o["accn"])
            if r is None:
                a = {"accn": o["accn"], "form": o["form"], "filed": o["filed"], "items": o["items"], "exhibits": [], "release": None,
                     "reason": "не прочитано: строки этой подачи нет в списке подач SEC"}
            else:
                a = assess_filing(r, cik, q, deps)
            read.append(a)
            if a["release"]:
                found.append((r, a))
        new = []
        for r, a in found:
            try:
                rec, refs = process_release(r, cik, ticker, ends, out_dir, deps, passages)
            except Exception as e:
                a["release"], a["reason"] = None, "не прочитано: внутренняя ошибка при сборке записи: %s" % str(e)[:100]
                continue
            rec["found_via"] = FOUND_VIA
            rec["results_check"] = {"quarter_end": q, "primary_type": a["primary_type"], "period_stated": a["check"]["period_stated"],
                                    "revenue_evidence": a["check"]["revenue_evidence"]}
            base["refusals"] += refs
            new.append(rec)
        new.sort(key=lambda x: (x.get("acceptance_datetime") if isinstance(x.get("acceptance_datetime"), str) else "", x["accn"]),
                 reverse=True)
        for rec in new:
            k = sum(1 for x in base["releases"] if not x.get("amendment") and x["filed"] >= rec["filed"])
            base["releases"].insert(k, rec)
        recovery.append({"quarter_end": q, "outcome": "found" if any(not x.get("amendment") for x in new) else "not_found",
                         "read": read, "added": [x["accn"] for x in new]})
        if any(not x.get("amendment") for x in new):
            base["refusals"] = [x for x in base["refusals"] if x.get("field") != "quarter:%s" % q]
            continue
        n_un = sum(1 for a in read if a["release"] is None)
        why = ("; прочитано подач 8-K без пункта 2.02: %d из %d (%s)" % (len(read) - n_un, len(read), "; ".join(
            "%s [%s]: %s" % (a["accn"], a["items"], a["reason"]) for a in read)))
        g["refusal"] = g["refusal"].split("; прочитано подач 8-K")[0] + why      # повторный разбор не дублирует текст
        g["other_8k_read"] = read
        g["other_8k_note"] = ("8-K без пункта 2.02 в окне квартала прочитаны (приложения 99.x): ни одна не прошла критерий релиза о результатах"
                              if not n_un else "8-K без пункта 2.02 в окне квартала: подач не прочитано %d из %d (см. other_8k_read), прочитанные критерий не прошли" % (n_un, len(read)))
        for x in base["refusals"]:
            if x.get("field") == "quarter:%s" % q:
                x["reason"] = g["refusal"]
        cl = next((c for c in _clusters(ends) if q in c), [q])
        for x in base["releases"]:
            if x.get("amendment") and x.get("period_end") in cl and not any(
                    not y.get("amendment") and y.get("period_end") in cl for y in base["releases"]):
                x["original_missing"] = True
                x["publication_time"] = x["acceptance_datetime"]
                x["publication_time_basis"] = "время приёма 8-K/A %s: исходной подачи за квартал %s в списке подач SEC и в окне квартала нет" % (x["accn"], q)
        kept.append(g)
    base["quarter_gaps"] = kept
    if recovery:
        redone = {x["quarter_end"] for x in recovery}
        base["gap_recovery"] = [x for x in (base.get("gap_recovery") or []) if x["quarter_end"] not in redone] + recovery
    quarter_order(base["releases"])
    return base


def quarter_order(releases):
    """Поля порядка внутри квартала: filings_in_quarter -- сколько подач (8-K и 8-K/A) в манифесте привязано к тому же концу квартала,
    seq_in_quarter -- номер по времени приёма (1 -- самая ранняя). Ничего не выбрасывается и «главный» не выбирается -- решает
    потребитель. Нельзя определить (нет привязки к кварталу, нет времени приёма, времена совпали) -- именованный отказ."""
    groups = {}
    for r in releases:
        if isinstance(r.get("period_end"), str):
            groups.setdefault(r["period_end"], []).append(r)
    for r in releases:
        if "refusal" in r and "accn" in r and "period_end" not in r:     # запись «внутренняя ошибка»
            r["filings_in_quarter"] = {"refusal": "нет привязки к кварталу: запись релиза не построена"}
            r["seq_in_quarter"] = {"refusal": "нет привязки к кварталу: запись релиза не построена"}
        elif not isinstance(r.get("period_end"), str):
            why = "подача не привязана к кварталу сетки (см. period_end)"
            r["filings_in_quarter"] = {"refusal": why}
            r["seq_in_quarter"] = {"refusal": why}
    for g in groups.values():
        for r in g:
            r["filings_in_quarter"] = len(g)
        times = [r.get("acceptance_datetime") for r in g]
        if not all(isinstance(t, str) for t in times):
            why = "у подачи этого квартала нет времени приёма (acceptance_datetime): порядок не определить"
        elif len(set(times)) != len(times):
            why = "в квартале есть подачи с одинаковым временем приёма: порядок не определить"
        else:
            why = None
        if why:
            for r in g:
                r["seq_in_quarter"] = {"refusal": why}
        else:
            for k, r in enumerate(sorted(g, key=lambda x: x["acceptance_datetime"]), 1):
                r["seq_in_quarter"] = k


def build_company(ticker, as_of, n, out_dir, deps, passages=False):
    base = {"ticker": ticker, "as_of": as_of, "quarters_requested": n, "releases": [], "refusals": []}
    if passages:
        base["mode"] = "passages-only"
    try:
        cik = deps["resolve_cik"](ticker)
    except Exception as e:
        return dict(base, company_refusal={"reason": "ошибка сети при поиске CIK: %s" % str(e)[:120]})
    if not cik:
        return dict(base, company_refusal={"reason": "неизвестный тикер: нет в списке SEC"})
    base["cik"] = cik
    # сетка нужна ДО отбора: --quarters считается по кварталам сетки, а не по подачам
    ends = None
    try:
        raw = deps["companyfacts"](cik)
        ends = quarter_ends(ef._filter_facts_as_of(raw, as_of))
    except Exception as e:
        grid_why = "ошибка сети/данных при загрузке сетки кварталов: %s" % str(e)[:120]
    base["quarters_basis"] = "grid" if ends is not None else "filings: сетка кварталов недоступна, взяты последние %d подач (%s)" % (n, grid_why)
    try:
        chosen, amend, und, rows = find_filings(cik, as_of, n, deps, ends)
    except Exception as e:
        return dict(base, company_refusal={"reason": "ошибка сети при загрузке списка документов: %s" % str(e)[:120]})
    base["undetermined"] = []       # не отобрано и не исключено: запись с причиной, а не молчание; в «найдено из N» не входит
    for r, why in und:
        base["undetermined"].append({"accn": r.get("accessionNumber"), "index_in_list": r["_index"], "form": r.get("form"),
                                     "filed": r.get("filingDate"), "refusal": why})
        base["refusals"].append({"accn": r.get("accessionNumber"), "field": "release", "reason": why})
    if not chosen:
        why = "нет 8-K с пунктом 2.02, поданных не позже as-of"
        if und:
            why += "; строк списка с неопределённым составом: %d (рассинхрон массивов или нет даты подачи, см. undetermined)" % len(und)
        return dict(base, company_refusal={"reason": why})
    for r in chosen + amend:
        if ends is None:
            rec, refs = process_release_no_grid(r, cik, ticker, grid_why, out_dir, deps, passages)
        else:
            try:
                rec, refs = process_release(r, cik, ticker, ends, out_dir, deps, passages)
            except Exception as e:
                rec = {"accn": r["accessionNumber"], "form": r["form"], "items": r["items"], "filed": r["filingDate"],
                       "refusal": "внутренняя ошибка: %s" % str(e)[:120]}
                refs = [{"accn": r["accessionNumber"], "field": "release", "reason": rec["refusal"]}]
        base["releases"].append(rec)
        base["refusals"] += refs
    quarter_order(base["releases"])
    base["quarter_gaps"] = quarter_gaps(ends, base["releases"], rows) if ends is not None else []
    for g in base["quarter_gaps"]:
        base["refusals"].append({"accn": None, "field": "quarter:%s" % (g.get("quarter_end") or "grid_hole"), "reason": g["refusal"]})
    if ends is not None and base["quarter_gaps"]:
        try:
            recover_gaps(base, ticker, cik, ends, rows, out_dir, deps, passages)
        except Exception as e:      # сбой поиска не ломает серию: пробелы остаются как были, причина названа
            base["refusals"].append({"accn": None, "field": "gap_recovery", "reason": "поиск релизов в 8-K без пункта 2.02 не выполнен: %s" % str(e)[:120]})
    return base


def process_release_no_grid(r, cik, ticker, why, out_dir, deps, passages=False):
    """Сетка кварталов недоступна: привязка -- отказ, остальное как обычно (передаём пустую сетку)."""
    rec, refs = process_release(r, cik, ticker, [], out_dir, deps, passages)
    for x in refs:
        if x["field"] == "period_end":
            x["reason"] = why
            rec["period_end"] = {"refusal": why}
    return rec, refs


# ---------- вывод ----------

def coverage_md(as_of, n, results):
    L = ["# Покрытие пресс-релизов о результатах на %s" % as_of, "",
         "Релиз = 8-K с пунктом 2.02, поданный не позже as-of; берутся подачи последних %d РАЗНЫХ кварталов сетки (вторая подача за тот же квартал глубину "
         "не съедает; порядок внутри квартала -- filings_in_quarter / seq_in_quarter в манифесте). 8-K/A считаются отдельно и в %d не входят. "
         "Пропущенный квартал между первым и последним найденным релизом -- именованный отказ (список ниже), не молчание; "
         "перед отказом читаются 8-K без пункта 2.02 из окна квартала, найденные релизы (found_via) идут сверх %d и в глубину не считаются, поэтому «Кварталов с релизом» может быть больше %d. "
         "Кандидаты прогноза — места текста с признаками прогноза (список слов), не извлечённый прогноз. Блок прогноза — текст от заголовка "
         "Outlook/Guidance до следующего заголовка (только --passages-only; в обычном режиме «—»). period_mismatch — сетка кварталов и "
         "период из текста релиза расходятся больше чем на %d дней. «Без того и другого» — релиз (включая релизы без текста), в котором нет ни блока, "
         "ни кандидата. Отказы — с причиной, подстановок нет." % (n, n, n, n, PERIOD_TOL_DAYS), "",
         "| Компания | Кварталов с релизом из %d | Подач 8-K | Самый ранний квартал | Пропущено кварталов | С текстом EX-99.1 | Привязано к кварталу | С кандидатами прогноза | 8-K/A | Отказов | "
         "С period_mismatch | С блоком прогноза | Только кандидаты | Без того и другого | Неопределённых строк | Первая причина отказа |" % n,
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for t, r in results:
        if r.get("company_refusal"):
            L.append("| %s | — | — | — | — | — | — | — | — | компания целиком | — | — | — | — | — | %s |" % (t, r["company_refusal"]["reason"]))
            continue
        rels = [x for x in r["releases"] if not x.get("amendment")]
        am = [x for x in r["releases"] if x.get("amendment")]
        txt = sum(1 for x in rels if "sha256" in x)
        bound = sum(1 for x in rels if isinstance(x.get("period_end"), str))
        cand = sum(1 for x in rels if x.get("outlook_candidates"))
        first = "%s, %s: %s" % (r["refusals"][0]["accn"], r["refusals"][0]["field"], r["refusals"][0]["reason"]) if r["refusals"] else "—"
        if r.get("mode") == "passages-only":
            mism = sum(1 for x in rels if x.get("period_mismatch") is True)
            blk = sum(1 for x in rels if x.get("outlook_blocks"))
            only = sum(1 for x in rels if not x.get("outlook_blocks") and x.get("outlook_candidates"))
            nei = len(rels) - blk - only
            extra = "%d | %d | %d | %d" % (mism, blk, only, nei)
        else:
            extra = "— | — | — | —"
        qs = sorted({x["period_end"] for x in rels if isinstance(x.get("period_end"), str)})
        gaps = r.get("quarter_gaps") or []
        L.append("| %s | %d из %d | %d | %s | %d | %d | %d | %d | %d | %d | %s | %d | %s |" % (
            t, len(qs), n, len(rels), qs[0] if qs else "—", len(gaps), txt, bound, cand, len(am), len(r["refusals"]), extra,
            len(r.get("undetermined") or []), first))
    gl = [(t, g) for t, r in results for g in (r.get("quarter_gaps") or [])]
    L += ["", "## Пропущенные кварталы (между первым и последним найденным релизом компании)", ""]
    if not gl:
        L.append("Нет.")
    for t, g in gl:
        extra = ""
        if g.get("other_8k_read") is not None:
            extra = " Прочитаны другие 8-K окна (без пункта 2.02): %s." % "; ".join(
                "%s %s [%s]" % (x["filed"], x["accn"], x["items"]) for x in g["other_8k_read"])
        elif g.get("other_8k_in_window"):
            extra = " Другие 8-K в окне квартала (без пункта 2.02, не прочитаны): %s." % "; ".join(
                "%s %s [%s]" % (x["filed"], x["accn"], x["items"]) for x in g["other_8k_in_window"])
        L.append("- %s: %s.%s" % (t, g["refusal"], extra))
    fl = [(t, x) for t, r in results for x in (r.get("releases") or []) if x.get("found_via")]
    if fl:
        L += ["", "## Релизы, найденные в 8-K без пункта 2.02 (found_via)", ""]
        for t, x in fl:
            L.append("- %s: %s %s, пункты %s, квартал %s, приём %s (%s)" % (
                t, x["form"], x["accn"], x["items"], x.get("period_end") if isinstance(x.get("period_end"), str) else "—",
                x.get("acceptance_datetime") if isinstance(x.get("acceptance_datetime"), str) else "—", x["found_via"]))
    om = [(t, x) for t, r in results for x in (r.get("releases") or []) if x.get("original_missing")]
    if om:
        L += ["", "## 8-K/A без исходной подачи (original_missing)", ""]
        for t, x in om:
            L.append("- %s: 8-K/A %s, время публикации = время приёма этой поправки %s" % (t, x["accn"], x["publication_time"]))
    return "\n".join(L) + "\n"


def _tickers(s):
    seen, res = set(), []
    for t in (x.strip().upper() for x in s.split(",")):
        if t and t not in seen:
            seen.add(t)
            res.append(t)
    return res


def recover_in_place(tickers, as_of, out_dir, deps):
    """--recover-gaps: поиск релизов в 8-K без пункта 2.02 по записанным манифестам. Манифесты без пробелов не трогаются."""
    for t in tickers:
        path = os.path.join(out_dir, "%s_releases_%s.json" % (t, as_of))
        if not os.path.exists(path):
            print("%s: нет манифеста, пропущен" % t)
            continue
        with open(path, encoding="utf-8") as f:
            base = json.load(f)
        todo = [g for g in base.get("quarter_gaps") or [] if g.get("other_8k_in_window") and not _recovery_done(g)]
        if not todo or not base.get("cik"):
            print("%s: пробелов к разбору нет" % t)
            continue
        ends = quarter_ends(ef._filter_facts_as_of(deps["companyfacts"](base["cik"]), as_of))
        rows = _collect_rows(base["cik"], [o["accn"] for g in todo for o in g["other_8k_in_window"]], deps)
        before = len(base["quarter_gaps"])
        recover_gaps(base, t, base["cik"], ends, rows, out_dir, deps, base.get("mode") == "passages-only")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(base, f, ensure_ascii=False, indent=1)
        print("%s: пробелов было %d, стало %d" % (t, before, len(base["quarter_gaps"])))
    return 0


def main(argv, deps=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--tickers", default="")
    ap.add_argument("--quarters", type=int, default=8)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--passages-only", action="store_true",
                    help="полные тексты не писать; в манифест -- блоки прогноза / кандидаты с контекстом, sha256 и длина полного текста")
    ap.add_argument("--recover-gaps", action="store_true",
                    help="по уже записанным манифестам --tickers в --out-dir: прочитать 8-K без пункта 2.02 из quarter_gaps и дописать найденные "
                         "релизы на месте (другие компании и кварталы не запрашиваются)")
    ap.add_argument("--coverage-only", action="store_true",
                    help="без сети: собрать COVERAGE по уже записанным манифестам --tickers в --out-dir (для прогона по частям)")
    a = ap.parse_args(argv)
    try:
        _d(a.as_of)
    except ValueError:
        print("as-of должна быть датой YYYY-MM-DD")
        return 2
    tickers = _tickers(a.tickers)
    if not tickers or a.quarters < 1:
        print("не заданы тикеры (--tickers) или --quarters < 1")
        return 2
    if a.coverage_only:
        results, missing = [], []
        for t in tickers:
            path = os.path.join(a.out_dir, "%s_releases_%s.json" % (t, a.as_of))
            if not os.path.exists(path):
                missing.append(t)
                continue
            with open(path, encoding="utf-8") as f:
                results.append((t, json.load(f)))
        if missing:     # неполная сводка не пишется: пропуск компании был бы молчаливым
            print("нет манифестов: %s -- сводка не записана" % ", ".join(missing))
            return 4
        with open(os.path.join(a.out_dir, "COVERAGE_%s.md" % a.as_of), "w", encoding="utf-8") as f:
            f.write(coverage_md(a.as_of, a.quarters, results))
        print("сводка по %d компаниям записана" % len(results))
        return 0
    if deps is None:
        if not os.environ.get("SEC_USER_AGENT"):
            print("SEC_USER_AGENT не задан: запросы в SEC без настоящего User-Agent не отправляем")
            return 2
        deps = _live_deps()
    if a.recover_gaps:
        return recover_in_place(tickers, a.as_of, a.out_dir, deps)
    os.makedirs(a.out_dir, exist_ok=True)
    results, got = [], 0
    for t in tickers:
        try:
            r = build_company(t, a.as_of, a.quarters, a.out_dir, deps, a.passages_only)
        except Exception as e:      # сбой одной компании не останавливает остальные
            r = {"ticker": t, "as_of": a.as_of, "releases": [], "refusals": [],
                 "company_refusal": {"reason": "внутренняя ошибка: %s" % str(e)[:120]}}
        with open(os.path.join(a.out_dir, "%s_releases_%s.json" % (t, a.as_of)), "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
        if not r.get("company_refusal"):
            got += 1
        results.append((t, r))
    with open(os.path.join(a.out_dir, "COVERAGE_%s.md" % a.as_of), "w", encoding="utf-8") as f:
        f.write(coverage_md(a.as_of, a.quarters, results))
    print("компаний получено: %d из %d" % (got, len(tickers)))
    return 0 if got else 4


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
