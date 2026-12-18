#!/usr/bin/env python3
"""Слой 3 подбора конкурентов: граф «кто кого называет конкурентом» по годовым отчётам 10-K всех крупных компаний.

    python3 tools/peers_graph.py --as-of YYYY-MM-DD --sic-map Reports/peers/SIC_MAP_<дата>.json
                                 --watchlist config/watchlist.csv [--tickers A,B] [--aliases config/brand_aliases.csv]
                                 [--corpus-min-revenue 1e9] [--common-word-docs 3] --out-dir Reports/peers

Пишет GRAPH_<as-of>.json и .md. Инструмент только читает SEC и пишет файлы со списками; в оценки, вердикты и сообщения не
подключён. Внешние модели (LLM) не вызываются. Сеть -- только через ту же ef._get / peers_named.fetch_text (те же паузы и
User-Agent из SEC_USER_AGENT), что у слоя 2.

ГЛАВНЫЙ ИНВАРИАНТ: Missing != zero != default. Нет 10-K, пустой текст, сбой запроса -- запись в список сбоев с причиной
(узел остаётся в графе без рёбер «называет сам»), а не молчаливый ноль. Сбой одной компании не останавливает корпус.

Правила разбора:
  * из ВСЕГО текста отчёта берутся предложения со словом на compet (compete, competitor, competition, competitive...);
  * в них ищутся названия компаний корпуса (ключ -- как в слое 2: peers_named.name_keys, целой фразой, с учётом регистра,
    по границам слов) и марки из config/brand_aliases.csv (читаются как есть);
  * фильтр обычных слов вместо ручного списка: однословный ключ отсекается, если его написание строчными буквами встречается
    как обычное слово в отчётах не менее чем у --common-word-docs разных компаний корпуса. Марки фильтром не ограничены;
    COMMON_WORD_KEYS слоя 2 остаётся дополнительным запретом. Отсечённые ключи пишутся в файл;
  * ребро A->B: «в отчёте A в предложении о конкуренции названа B». Сама A и её классы акций (тот же CIK) не берутся.
    На ребре: accession отчёта A, одно предложение-цитата (<= 300 знаков), число таких предложений.
  * продолжение списка: предложение с корнем compet, кончающееся двоеточием либо словами include/includes/including/such as/are/from,
    читается вместе со следующими строками-пунктами (см. attach_list: маркер, либо предыдущая строка кончается на «;» «,» and or;
    не больше 30 строк и 4000 знаков). Пункты списка сами корня compet не содержат -- раньше их отбрасывали;
  * сила ребра (strength): strong -- название стоит ПОСЛЕ слова с корнем compet и после связки (with, against, from, include(s),
    including, such as, like, are, is, двоеточие), которая идёт не дальше 80 знаков за этим словом, либо внутри присоединённого списка;
    weak -- остальное. В ребре хранится цитата сильного совпадения, если оно есть.
"""
import argparse
import csv
import datetime as dt
import glob
import hashlib
import json
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peers_auto as P    # noqa: E402
import peers_named as N   # noqa: E402

ef = P.ef
ROOT = P.ROOT
QUOTE_MAX = N.QUOTE_MAX
COMPET = re.compile(r"(?i)\bcompet")
TOKEN = re.compile(r"[A-Za-z0-9]+")
LOWER_WORD = re.compile(r"\b[a-z]+\b")
_ABBREV = ("Inc", "Corp", "Co", "Ltd", "Cos", "No", "Nos", "vs", "Mr", "Ms", "Dr", "St", "U.S", "U.K", "L.P", "N.V", "S.A", "Jr", "Sr")
_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z“\"(])")


# ---------------------------------------------------------------- предложения

def split_sentences(text):
    """Предложения текста: по концам строк и по «. Заглавная»; после сокращений (Inc., Corp., U.S....) не режем."""
    out = []
    for line in text.split("\n"):
        pieces = _SPLIT.split(line)
        cur = ""
        for p in pieces:
            cur = (cur + " " + p).strip() if cur else p
            if cur.endswith(tuple(a + "." for a in _ABBREV)):
                continue
            out.append(cur)
            cur = ""
        if cur:
            out.append(cur)
    return [re.sub(r"\s+", " ", s).strip() for s in out if s.strip()]


LIST_MAX_LINES = 30
LIST_MAX_CHARS = 4000
CONNECT_REACH = 80
COMPET_WORD = re.compile(r"(?i)\bcompet\w*")
CONNECT = re.compile(r"(?i)\b(?:with|against|from|includes?|including|such as|like|are|is)\b|:")
LEAD_END = re.compile(r"(?i)(?::|\b(?:include|includes|including|such as|are|from)\s*:?)\s*$")
_MARKER = re.compile(r"^(?:[•·◦▪]|(?:[-–—*]|\(?\d{1,3}[.)]|\(?[A-Za-z][.)])(?=\s|$))")
_BARE_MARKER = re.compile(r"^[•·◦▪\-–—*]$")
_CONT_END = re.compile(r"(?i)(?:[;,]|\s(?:and|or))\s*$")


def attach_list(lines, i):
    """(пункты, индекс первой не присоединённой строки). Со строки i подряд присоединяются строки, похожие на пункты списка:
    начинаются с маркера (•, ·, ◦, ▪ -- с пробелом или без; -, –, —, * -- с пробелом; 1. 1) (1) a. a) (a) -- с пробелом) либо предыдущая
    присоединённая строка кончается на «;», «,», « and», « or» либо состоит из одного маркера. Не больше LIST_MAX_LINES строк и
    LIST_MAX_CHARS знаков (с пробелами-разделителями): строка, которая не влезла, не присоединяется. Пустая строка -- конец списка."""
    got, chars, prev = [], 0, None
    while i < len(lines) and len(got) < LIST_MAX_LINES:
        ln = re.sub(r"\s+", " ", lines[i]).strip()
        if not ln:
            break
        if not (_MARKER.match(ln) or (prev is not None and (_CONT_END.search(prev) or _BARE_MARKER.match(prev)))):
            break
        if chars + len(ln) + 1 > LIST_MAX_CHARS:
            break
        got.append(ln)
        chars += len(ln) + 1
        prev = ln
        i += 1
    return got, i


def competition_sentences(text):
    """[{"text", "list_from"}]: предложения с корнем compet. Если предложение кончает строку и кончается связкой списка (LEAD_END),
    к нему присоединены пункты (attach_list): text = предложение + " " + пункты, list_from -- позиция начала пунктов; иначе None."""
    lines = N._norm_text(text).split("\n")
    out, i = [], 0
    while i < len(lines):
        sents = split_sentences(lines[i])
        i += 1
        for s in sents:
            if not COMPET.search(s):
                continue
            rec = {"text": s, "list_from": None}
            if LEAD_END.search(s):     # связка списка стоит в конце предложения; не-последнее предложение строки кончается на .!?, не на связку
                items, j = attach_list(lines, i)
                if items:
                    rec = {"text": s + " " + " ".join(items), "list_from": len(s) + 1}
                    i = j
            out.append(rec)
    return out


def match_strength(text, list_from, pos):
    """True (strong): название на позиции pos внутри присоединённого списка либо после слова с корнем compet и связки, начинающейся
    не дальше CONNECT_REACH знаков от конца этого слова (название -- после связки)."""
    if list_from is not None and pos >= list_from:
        return True
    for w in COMPET_WORD.finditer(text):
        if w.start() >= pos:
            break
        for c in CONNECT.finditer(text, w.end()):
            if c.start() > w.end() + CONNECT_REACH or c.start() >= pos:
                break
            if c.end() <= pos:
                return True
    return False


def clip(sentence, pos, end):
    """Цитата не длиннее QUOTE_MAX; если предложение длиннее -- окно вокруг совпадения (совпадение внутри окна)."""
    if len(sentence) <= QUOTE_MAX:
        return sentence
    start = max(0, min(pos - (QUOTE_MAX - (end - pos)) // 2, len(sentence) - QUOTE_MAX))
    return sentence[start:start + QUOTE_MAX]


# ---------------------------------------------------------------- ключи

def build_keys(corpus_reps, aliases, by_ticker, reps):
    """Ключи поиска: [{"key", "kind": name|brand, "cik", "re", "first"}]. Название SEC -- peers_named.name_keys;
    марка -- как есть, владелец по тикеру через основной тикер его CIK; пустой тикер -- без ключа (ребра нет), счётчик в notes."""
    keys, no_owner, unresolved = [], [], []
    for cik, c in corpus_reps.items():
        for k in N.name_keys(c.get("name")):
            keys.append({"key": k, "kind": "name", "cik": cik})
    for alias, tkr in aliases:
        if tkr is None:
            no_owner.append(alias)
            continue
        owner = by_ticker.get(tkr)
        if owner is None:
            unresolved.append({"alias": alias, "ticker": tkr})
            continue
        keys.append({"key": alias, "kind": "brand", "cik": owner["cik"]})
    for k in keys:
        k["re"] = N._phrase_re(k["key"])
        m = TOKEN.search(k["key"])
        k["first"] = m.group(0) if m else k["key"]
    return keys, no_owner, unresolved


def index_by_first_token(keys):
    idx = {}
    for k in keys:
        idx.setdefault(k["first"], []).append(k)
    return idx


def is_single_word(key):
    return len(key.split()) == 1


def common_word_filter(keys, doc_counts, threshold):
    """(оставшиеся ключи, отсечённые {ключ: число документов}). Отсекаются ТОЛЬКО однословные ключи-названия; марки не трогаются."""
    kept, dropped = [], {}
    for k in keys:
        if k["kind"] == "name" and is_single_word(k["key"]):
            n_docs = doc_counts.get(k["key"].lower(), 0)
            if n_docs >= threshold:
                dropped[k["key"]] = n_docs
                continue
        kept.append(k)
    return kept, dropped


# ---------------------------------------------------------------- рёбра

def find_edges(from_cik, sentences, index):
    """{to_cik: {"sentences", "strong_sentences", "strength", "quote", "matched_by"}}: в каждом предложении каждая компания считается
    один раз; цитата -- лучшее совпадение (сильное раньше слабого, затем раньше по тексту), у ребра -- цитата первого сильного предложения."""
    found = {}
    for sent in sentences:
        text, lf = (sent, None) if isinstance(sent, str) else (sent["text"], sent.get("list_from"))
        toks = set(TOKEN.findall(text))
        best = {}
        for tok in toks:
            for k in index.get(tok, ()):
                if k["cik"] == from_cik:
                    continue
                for m in k["re"].finditer(text):
                    strong = match_strength(text, lf, m.start())
                    rank = (not strong, m.start(), k["key"])
                    cur = best.get(k["cik"])
                    if cur is None or rank < cur[0]:
                        best[k["cik"]] = (rank, m, k, strong)
        for cik, (_, m, k, strong) in best.items():
            quote, by = clip(text, m.start(), m.end()), {"kind": k["kind"], "key": k["key"]}
            e = found.get(cik)
            if e is None:
                found[cik] = {"sentences": 1, "strong_sentences": 1 if strong else 0, "strength": "strong" if strong else "weak",
                              "quote": quote, "matched_by": by}
                continue
            e["sentences"] += 1
            if strong:
                e["strong_sentences"] += 1
                if e["strength"] == "weak":
                    e.update(strength="strong", quote=quote, matched_by=by)
    return found


# ---------------------------------------------------------------- корпус и чтение

def build_corpus(smap, watchlist, min_revenue):
    """(корпус {cik: кандидат-представитель}, причины {cik: почему вошёл}, сбои списка). Корпус: компании с 10-Q и выручкой >= порога
    плюс все тикеры списка наблюдения; нет 10-K у них выяснится при чтении -- тогда это запись в сбоях, а не молчание."""
    reps = P.representatives(smap["candidates"])
    by_t = {c["ticker"]: c for c in smap["candidates"]}
    corpus, why, failures = {}, {}, []
    for cik, c in reps.items():
        if c.get("has_10q") is True and P._valid_revenue(c) and c["revenue"] >= min_revenue:
            corpus[cik], why[cik] = c, "revenue"
    for t in watchlist:
        c = by_t.get(t)
        if c is None:
            failures.append({"ticker": t, "reason": "тикера нет в круге кандидатов SIC_MAP: компания не в корпусе"})
            continue
        corpus.setdefault(c["cik"], reps[c["cik"]])
        why[c["cik"]] = why.get(c["cik"], "watchlist")
    return corpus, why, failures


def read_company(c, as_of, get, get_text, lower_keys):
    """{"filing", "sentences", "lower_hits"} либо {"refusal": причина}. Одна сетевая загрузка карточки и одна -- текста."""
    try:
        sub = get(P.SUBMISSIONS_URL % c["cik"])
    except Exception as e:
        return {"refusal": "карточка эмитента не получена: %s" % str(e)[:100]}
    filing, why = N.latest_10k(sub, as_of)
    if filing is None:
        return {"refusal": why}
    url = "https://www.sec.gov/Archives/edgar/data/%d/%s/%s" % (int(c["cik"]), filing["accession"].replace("-", ""),
                                                                 filing["primary_document"])
    try:
        raw = get_text(url)
    except Exception as e:
        return {"refusal": "текст 10-K не получен: %s" % str(e)[:100], "filing": filing}
    text = N.html_to_text(raw) if raw else ""
    if not text.strip():
        return {"refusal": "текст 10-K пуст", "filing": filing}
    return {"filing": dict(filing, url=url), "sentences": competition_sentences(text),
            "lower_hits": set(LOWER_WORD.findall(text)) & lower_keys, "chars": len(text)}


# ---------------------------------------------------------------- дисковый кэш прочитанных отчётов (--cache-dir)

CACHE_VERSION = 3     # 3: html_to_text не рвёт слова на границе строчных тегов; 2: предложения -- записи {text, list_from}; старые версии недействительны


def keys_fingerprint(lower_keys):
    """sha256 отсортированного списка однословных ключей, по которому считались lower_hits."""
    return hashlib.sha256(json.dumps(sorted(lower_keys), ensure_ascii=False).encode("utf-8")).hexdigest()


def cache_inside_repo(path):
    """True, если путь внутри дерева репозитория (кэш -- рабочий каталог, в репозиторий не попадает)."""
    real, root = os.path.realpath(path), os.path.realpath(ROOT)
    return os.path.commonpath([real, root]) == root


class ReportCache:
    """Файл на компанию: <cik>_<accession>.json. Читает без сети; отказы не пишет; плохой файл -- предупреждение, не ошибка."""

    def __init__(self, directory, as_of, lower_keys):
        self.dir, self.as_of, self.fp = directory, as_of, keys_fingerprint(lower_keys)
        self.warnings, self.from_cache, self.from_network, self.stale = [], 0, 0, 0

    def path(self, cik, accession):
        return os.path.join(self.dir, "%s_%s.json" % (cik, accession))

    @staticmethod
    def _valid_sentence(x):
        lf = x.get("list_from") if isinstance(x, dict) else 0
        return (isinstance(x, dict) and isinstance(x.get("text"), str)
                and (lf is None or (isinstance(lf, int) and not isinstance(lf, bool) and lf >= 0)))

    @staticmethod
    def _valid(rec, cik, fname):
        f = rec.get("filing")
        return (isinstance(f, dict) and isinstance(f.get("accession"), str) and fname == "%s_%s.json" % (cik, f["accession"])
                and isinstance(rec.get("sentences"), list) and all(ReportCache._valid_sentence(x) for x in rec["sentences"])
                and isinstance(rec.get("lower_hits"), list) and all(isinstance(x, str) for x in rec["lower_hits"])
                and isinstance(rec.get("chars"), int) and not isinstance(rec["chars"], bool) and rec.get("cik") == cik)

    def load(self, cik):
        """Результат чтения из кэша (как у read_company) либо None. Несовпавший as_of / отпечаток -- файл молча не берётся."""
        for fp in sorted(glob.glob(os.path.join(glob.escape(self.dir), "%s_*.json" % cik))):
            fname = os.path.basename(fp)
            try:
                with open(fp, encoding="utf-8") as f:
                    rec = json.load(f)
                if isinstance(rec, dict) and rec.get("version") != CACHE_VERSION:
                    self.stale += 1         # файл другой версии формата: не берётся, компания читается заново (одно предупреждение на запуск)
                    continue
                if not isinstance(rec, dict) or not self._valid(rec, cik, fname):
                    raise ValueError("неверная структура")
            except (OSError, ValueError) as e:
                self.warnings.append("файл кэша %s повреждён или нечитаем (%s): компания читается из сети" % (fname, str(e)[:80]))
                continue
            if rec.get("as_of") != self.as_of or rec.get("lower_keys_sha256") != self.fp:
                continue
            self.from_cache += 1
            return {"filing": rec["filing"], "sentences": rec["sentences"], "lower_hits": set(rec["lower_hits"]), "chars": rec["chars"]}
        return None

    def store(self, cik, r):
        """Атомарная запись (временный файл + переименование) успешного чтения. Сбой записи -- предупреждение."""
        rec = {"version": CACHE_VERSION, "cik": cik, "as_of": self.as_of, "lower_keys_sha256": self.fp, "filing": r["filing"],
               "sentences": r["sentences"], "lower_hits": sorted(r["lower_hits"]), "chars": r["chars"]}
        self.from_network += 1
        final = self.path(cik, r["filing"]["accession"])
        tmp = final + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(rec, f, ensure_ascii=False)
            os.replace(tmp, final)
        except OSError as e:
            self.warnings.append("запись кэша %s не удалась (%s)" % (os.path.basename(final), str(e)[:80]))
            return


def build_graph(smap, as_of, corpus, why, aliases, get, get_text, common_word_docs, progress=None, cache_dir=None):
    reps = P.representatives(smap["candidates"])
    by_t = {c["ticker"]: c for c in smap["candidates"]}
    keys, no_owner, unresolved = build_keys(corpus, aliases, by_t, reps)
    lower_keys = {k["key"].lower() for k in keys if k["kind"] == "name" and is_single_word(k["key"])}
    cache = ReportCache(cache_dir, as_of, lower_keys) if cache_dir else None
    read, failures = {}, []
    order = sorted(corpus.values(), key=lambda c: c["ticker"])
    for i, c in enumerate(order):
        if progress and i % 25 == 0:
            progress("отчёты: %d из %d" % (i, len(order)))
        r = cache.load(c["cik"]) if cache else None
        if r is None:
            try:
                r = read_company(c, as_of, get, get_text, lower_keys)
            except Exception as e:      # сбой одной компании не останавливает корпус
                r = {"refusal": "внутренняя ошибка: %s" % str(e)[:120]}
            if cache and "refusal" not in r:
                cache.store(c["cik"], r)    # отказы не кэшируются
        if "refusal" in r:
            failures.append({"ticker": c["ticker"], "cik": c["cik"], "reason": r["refusal"]})
        read[c["cik"]] = r
    if cache and cache.stale:
        cache.warnings.append("файлов кэша другой версии формата: %d -- не использованы, эти компании прочитаны из сети заново" % cache.stale)
    doc_counts = {}
    for r in read.values():
        for w in r.get("lower_hits") or ():
            doc_counts[w] = doc_counts.get(w, 0) + 1
    kept, dropped = common_word_filter(keys, doc_counts, common_word_docs)
    index = index_by_first_token(kept)
    edges, nodes = [], {}

    def node(cik):
        if cik not in nodes:
            c = reps.get(cik) or {}
            nodes[cik] = {"ticker": c.get("ticker"), "cik": cik, "name": c.get("name"), "revenue": c.get("revenue"),
                          "revenue_year": c.get("revenue_year"), "has_10q": c.get("has_10q"), "in_corpus": cik in corpus,
                          "corpus_reason": why.get(cik)}
        return nodes[cik]

    for cik, c in corpus.items():
        n_ = node(cik)
        r = read[cik]
        if "refusal" in r:
            n_["report"] = {"refusal": r["refusal"]}
            continue
        n_["report"] = {"accession": r["filing"]["accession"], "filed": r["filing"]["filed"], "chars": r["chars"],
                        "competition_sentences": len(r["sentences"]),
                        "lists_joined": sum(1 for x in r["sentences"] if x["list_from"] is not None)}
        for to_cik, e in sorted(find_edges(cik, r["sentences"], index).items()):
            node(to_cik)
            edges.append({"from": c["ticker"], "from_cik": cik, "to": reps[to_cik]["ticker"], "to_cik": to_cik,
                          "accession": r["filing"]["accession"], "quote": e["quote"], "sentences": e["sentences"],
                          "strength": e["strength"], "strong_sentences": e["strong_sentences"], "matched_by": e["matched_by"]})
    read_ok = sum(1 for r in read.values() if "refusal" not in r)
    g = {"as_of": as_of, "corpus_size": len(corpus), "reports_read": read_ok, "common_word_docs": common_word_docs,
         "nodes": sorted(nodes.values(), key=lambda n_: (n_["ticker"] or "", n_["cik"])), "edges": edges,
         "failures": failures, "dropped_keys": [{"key": k, "docs": v} for k, v in sorted(dropped.items())],
         "brands_without_owner": no_owner, "brands_unresolved": unresolved}
    if cache:   # только с --cache-dir: без него выходной JSON прежний
        g["cache"] = {"reports_from_cache": cache.from_cache, "reports_from_network": cache.from_network, "warnings": cache.warnings}
    return g


# ---------------------------------------------------------------- вывод

def graph_md(g):
    named = {}
    for e in g["edges"]:
        d = named.setdefault(e["to"], {"by": set(), "sentences": 0})
        d["by"].add(e["from"])
        d["sentences"] += e["sentences"]
    top = sorted(named.items(), key=lambda kv: (-len(kv[1]["by"]), -kv[1]["sentences"], kv[0]))[:20]
    L = ["# Граф упоминаний конкурентов — на %s" % g["as_of"], "",
         "Слой 3: в годовых отчётах крупных компаний взяты предложения о конкуренции и найдено, какие компании в них названы.", "",
         "- Компаний в корпусе: %d; отчётов прочитано: %d; не прочитано: %d." % (g["corpus_size"], g["reports_read"], len(g["failures"])),
         "- Рёбер («компания A называет компанию B конкурентом»): %d; из них сильных (прямое «конкурируем с…» или список конкурентов): %d, "
         "слабых (упомянуты рядом со словом о конкуренции): %d." % (len(g["edges"]), sum(1 for e in g["edges"] if e["strength"] == "strong"),
                                                                   sum(1 for e in g["edges"] if e["strength"] == "weak")),
         "- Названий отсечено фильтром обычных слов: %d." % len(g["dropped_keys"])]
    if "cache" in g:
        c_ = g["cache"]
        L.append("- Кэш: отчётов взято из кэша: %d; прочитано из сети в этом запуске: %d." % (c_["reports_from_cache"], c_["reports_from_network"]))
        L += ["- Предупреждение кэша: %s" % w for w in c_["warnings"]]
    L += ["",
         "## 20 самых часто называемых компаний", ""]
    if not top:
        L.append("Рёбер нет — список пуст.")
    for i, (t, d) in enumerate(top, 1):
        L.append("%d. %s — названа в отчётах %d компаний (предложений: %d)" % (i, t, len(d["by"]), d["sentences"]))
    if g["failures"]:
        L += ["", "## Не прочитано", ""] + ["- %s: %s" % (f["ticker"], f["reason"]) for f in g["failures"]]
    return "\n".join(L) + "\n"


def _tickers(args):
    out = [t.strip().upper() for t in (args.tickers or "").split(",") if t.strip()]
    if args.watchlist:
        with open(args.watchlist, encoding="utf-8") as f:
            out += [r["ticker"].strip().upper() for r in csv.DictReader(f) if (r.get("ticker") or "").strip()]
    return list(dict.fromkeys(out))


def main(argv, get=None, get_text=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--tickers", default="")
    ap.add_argument("--watchlist", default="")
    ap.add_argument("--sic-map", required=True)
    ap.add_argument("--aliases", default=os.path.join(ROOT, "config", "brand_aliases.csv"))
    ap.add_argument("--corpus-min-revenue", type=float, default=1_000_000_000)
    ap.add_argument("--common-word-docs", type=int, default=3)
    ap.add_argument("--cache-dir", default="")
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    try:
        dt.date.fromisoformat(a.as_of)
    except ValueError:
        print("as-of должна быть датой YYYY-MM-DD")
        return 2
    if a.corpus_min_revenue < 0 or a.common_word_docs < 1:
        print("--corpus-min-revenue < 0 или --common-word-docs < 1")
        return 2
    if a.cache_dir and cache_inside_repo(a.cache_dir):
        print("--cache-dir внутри дерева репозитория (%s): кэш рабочий и в репозиторий не попадает, укажите каталог вне репозитория "
              "(например, во временном каталоге)" % a.cache_dir)
        return 2
    aliases = N.read_aliases(a.aliases)
    if aliases is None:
        print("нет файла марок %s: без него граф неполон, остановка" % a.aliases)
        return 2
    with open(a.sic_map, encoding="utf-8") as f:
        smap = json.load(f)
    if get is None:
        if not os.environ.get("SEC_USER_AGENT"):
            print("SEC_USER_AGENT не задан: запросы в SEC без настоящего User-Agent не отправляем")
            return 2
        get = ef._get
    get_text = get_text or N.fetch_text
    corpus, why, pre_fail = build_corpus(smap, _tickers(a), a.corpus_min_revenue)
    if not corpus:
        print("корпус пуст: нет компаний с 10-Q и выручкой не ниже %s" % a.corpus_min_revenue)
        return 4
    if a.cache_dir:
        os.makedirs(a.cache_dir, exist_ok=True)
    g = build_graph(smap, a.as_of, corpus, why, aliases, get, get_text, a.common_word_docs, lambda m: print(m, file=sys.stderr, flush=True),
                    cache_dir=a.cache_dir or None)
    g["failures"] = pre_fail + g["failures"]
    g.update(sic_map=a.sic_map, aliases_file=a.aliases, aliases_count=len(aliases), corpus_min_revenue=a.corpus_min_revenue)
    os.makedirs(a.out_dir, exist_ok=True)
    with open(os.path.join(a.out_dir, "GRAPH_%s.json" % a.as_of), "w", encoding="utf-8") as f:
        json.dump(g, f, ensure_ascii=False, indent=1)
    with open(os.path.join(a.out_dir, "GRAPH_%s.md" % a.as_of), "w", encoding="utf-8") as f:
        f.write(graph_md(g))
    print("отчётов прочитано: %d из %d, рёбер: %d, сбоев: %d" % (g["reports_read"], g["corpus_size"], len(g["edges"]), len(g["failures"])))
    if "cache" in g:
        print("кэш: из кэша %d, из сети %d, предупреждений %d" % (g["cache"]["reports_from_cache"], g["cache"]["reports_from_network"],
                                                                 len(g["cache"]["warnings"])))
    return 0 if g["reports_read"] else 4


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
