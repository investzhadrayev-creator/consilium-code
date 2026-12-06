#!/usr/bin/env python3
"""Запись фикстур tests/fixtures/valuation/<T>_<YYYYMMDD>_{sec,px}.json (аудит #563: скрипт лежит рядом с тем, что им записано).

ВАЖНО: оригинальный скрипт, которым записаны четыре комплекта 20261206 (#563), в репозиторий не попал. Этот написан заново по
структуре файлов и описанию из #563. Что именно он воспроизводит, а что нет, говорит режим --check (офлайн), а не этот текст.

Запись (живая, ходит в SEC и Tiingo; нужны env SEC_USER_AGENT и TIINGO_TOKEN):
    python3 tests/fixtures/valuation/record_fixtures.py NVDA UBER ORCL IONQ --as-of 2026-12-06 [--out-dir DIR]
  _sec.json: {"out": выход адаптера К2, "facts": companyfacts на дату, урезанные до тегов, названных в коде чтения, "cik"}
  _px.json:  {"rows": {дата: [закрытие, splitFactor]}, "exch": биржа}
  Правило урезания -- список тегов, названных строками в microservice/edgar_facts.py, edgar_adapter.py и tools/floor1_card.py
  (code_tags()). Запись отказывается, если gather() на урезанных фактах даёт иной вход расчёта, чем на полных. Существующие файлы
  не перезаписываются. Точное правило оригинала неизвестно: в закоммиченном NVDA есть тег EarningsPerShareDiluted, которого в
  коде нет, поэтому --check называет такие теги предупреждением, а не молчит о них.

Проверка (офлайн, без env):
    python3 tests/fixtures/valuation/record_fixtures.py --check [--dir DIR]
  для каждого комплекта в каталоге: (1) gather() воспроизводится детерминированно; (2) теги фактов -- из code_tags(), прочие
  названы предупреждением (код возврата не меняют, но видны); (3) каждая строка цен читается как [закрытие, splitFactor].
  Код возврата 0 -- все комплекты прошли (1) и (3); 1 -- есть непрошедшие (названы); 2 -- ошибка запуска (нет комплектов).
"""
import argparse
import copy
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))     # корень рабочего дерева кода
ROOT = os.path.dirname(REPO)                                       # корень репозитория (tools/ лежит здесь)
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "tools", "guards"))
sys.dont_write_bytecode = True

import valuation as V    # noqa: E402
import floor1_card as fc  # noqa: E402


class Replay:
    """Источник с интерфейсом fc.LiveSource, но из записанных данных."""

    def __init__(self, sec):
        self.ef, self.ad = fc.load_sec_modules()
        self._s = sec

    def read(self, ticker):
        return copy.deepcopy(self._s["out"]), copy.deepcopy(self._s["facts"]), self._s["cik"]

    def listing(self, cik):
        raise RuntimeError("сети нет")


def gather_input(ticker, as_of, sec, rows, exch):
    I = V.gather(ticker, as_of, Replay(sec), rows, exch)
    return json.dumps(I, sort_keys=True, ensure_ascii=False, default=str)


def tags(facts):
    return [(ns, t) for ns, d in (facts or {}).get("facts", {}).items() for t in d]


def code_tags():
    """Теги, названные строковыми литералами в коде чтения фактов (правило урезания)."""
    src = ""
    for f in (os.path.join(REPO, "microservice", "edgar_facts.py"), os.path.join(REPO, "microservice", "edgar_adapter.py"),
              os.path.join(ROOT, "tools", "floor1_card.py")):
        with open(f, encoding="utf-8") as fh:
            src += fh.read()
    return set(re.findall(r'"([A-Za-z][A-Za-z0-9]{6,})"', src))


def trim(facts):
    """-> companyfacts только с тегами из code_tags()."""
    if not facts:
        return facts
    keep = code_tags()
    out = copy.deepcopy(facts)
    out["facts"] = {ns: {t: v for t, v in d.items() if t in keep} for ns, d in out["facts"].items()}
    return out


def parse_rows(px):
    return {d: tuple(v) for d, v in px["rows"].items()}


def check_set(sec_path, px_path):
    """-> список проблем комплекта (пусто -- прошёл); предупреждения печатаются отдельно."""
    name = os.path.basename(sec_path).replace("_sec.json", "")
    ticker, stamp = name.split("_")[0], name.split("_")[1]
    as_of = "%s-%s-%s" % (stamp[:4], stamp[4:6], stamp[6:])
    with open(sec_path, encoding="utf-8") as fh:
        sec = json.load(fh)
    with open(px_path, encoding="utf-8") as fh:
        px = json.load(fh)
    for d, v in px["rows"].items():
        if not (isinstance(v, list) and len(v) == 2 and v[0] is not None and isinstance(v[1], (int, float))):
            return ["%s: строка цен %s не [закрытие, splitFactor]: %r" % (name, d, v)]
    rows = parse_rows(px)
    bad = []
    if gather_input(ticker, as_of, sec, rows, px["exch"]) != gather_input(ticker, as_of, sec, rows, px["exch"]):
        bad.append("%s: gather недетерминирован" % name)
    known = code_tags()
    foreign = [t for _, t in tags(sec["facts"]) if t not in known]
    if foreign:
        print("  ПРЕДУПРЕЖДЕНИЕ %s: теги вне списка кода (правило урезания их не воспроизводит): %s" % (name, ", ".join(foreign)), file=sys.stderr)
    return bad


def cmd_check(d):
    secs = sorted(glob.glob(os.path.join(d, "*_sec.json")))
    if not secs:
        print("ОТКАЗ: в %s нет ни одного комплекта *_sec.json; проверять нечего (это не «прошло»)." % d, file=sys.stderr)
        return 2
    problems = []
    for sp in secs:
        pp = sp.replace("_sec.json", "_px.json")
        if not os.path.exists(pp):
            problems.append("%s: нет парного файла цен" % os.path.basename(sp))
            continue
        got = check_set(sp, pp)
        print("%s: %s" % (os.path.basename(sp).replace("_sec.json", ""), "прошёл" if not got else "НЕ ПРОШЁЛ"))
        problems += got
    for x in problems:
        print("  - " + x, file=sys.stderr)
    print("комплектов проверено: %d, проблем: %d" % (len(secs), len(problems)))
    return 1 if problems else 0


def cmd_record(tickers, as_of, out_dir):
    token = os.environ.get("TIINGO_TOKEN") or ""
    if not token or not (os.environ.get("SEC_USER_AGENT") or "").strip():
        print("ОТКАЗ: нужны env TIINGO_TOKEN и SEC_USER_AGENT; ничего не записано.", file=sys.stderr)
        return 2
    stamp = as_of.replace("-", "")
    os.makedirs(out_dir, exist_ok=True)
    failed = 0
    for t in (x.upper() for x in tickers):
        sp, pp = [os.path.join(out_dir, "%s_%s_%s.json" % (t, stamp, k)) for k in ("sec", "px")]
        if os.path.exists(sp) or os.path.exists(pp):
            print("ОТКАЗ %s: файлы уже есть, не перезаписываются: %s" % (t, out_dir), file=sys.stderr)
            failed += 1
            continue
        try:
            rows, exch = V.tiingo_rows(t, token, as_of), V.tiingo_exchange(t, token)
            out, facts, cik = fc.LiveSource(as_of).read(t)
        except Exception as e:
            print("ОТКАЗ %s: источник недоступен: %s" % (t, str(e).replace(token, "***")[:200]), file=sys.stderr)
            failed += 1
            continue
        full = {"out": out, "facts": facts, "cik": cik}
        small = dict(full, facts=trim(facts))
        if gather_input(t, as_of, small, rows, exch) != gather_input(t, as_of, full, rows, exch):
            print("ОТКАЗ %s: урезание изменило вход расчёта; не записано" % t, file=sys.stderr)
            failed += 1
            continue
        pxo = {"rows": {d: list(v) for d, v in sorted(rows.items())}, "exch": exch}
        tmps = [(sp + ".tmp", sp, small, {"separators": (",", ":")}), (pp + ".tmp", pp, pxo, {})]
        try:
            for tmp, _, obj, kw in tmps:
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.write(json.dumps(obj, ensure_ascii=False, **kw))
            for tmp, path, _, _ in tmps:
                os.replace(tmp, path)
        except BaseException:
            for tmp, path, _, _ in tmps:
                for x in (tmp, path):
                    if os.path.exists(x):
                        os.remove(x)
            raise
        print("%s: записано %s и %s (тегов фактов: %d)" % (t, os.path.basename(sp), os.path.basename(pp), len(tags(small["facts"]))))
    return 1 if failed else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Запись и проверка фикстур valuation.py", epilog=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tickers", nargs="*")
    ap.add_argument("--as-of")
    ap.add_argument("--out-dir", default=HERE)
    ap.add_argument("--check", action="store_true", help="офлайн-проверка закоммиченных комплектов")
    ap.add_argument("--dir", default=HERE)
    a = ap.parse_args(argv)
    if a.check:
        return cmd_check(a.dir)
    if not a.tickers or not a.as_of:
        ap.error("для записи нужны тикеры и --as-of")
    return cmd_record(a.tickers, a.as_of, a.out_dir)


if __name__ == "__main__":
    sys.exit(main())
