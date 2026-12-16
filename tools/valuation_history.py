#!/usr/bin/env python3
"""Проверка правил оценки (ред. 4) на истории -- по порядку mailbox/PREREG_2026-12-08_VALUATION_HISTORY_CHECK.md (разделы 3-8).

Что это. Исторический прогон: на дни D1 и D2 для каждой бумаги списка вызывается РАБОЧИЙ расчёт (valuation.compute + valuation_gather.build_inputs);
своих формул оценки здесь нет. Здесь только: правило прошлой даты (п. 3.3), группы (п. 4.3), доходности (пп. 4.4-4.5), строгая линейка (п. 4.6),
сводки (раздел 5), состояния дат и общий вывод (раздел 6), панель качества и исходы (раздел 7), сохранение входов и воспроизводимость (пп. 3.4, 3.6).

Замок закрепления (пп. 3.1-3.2). Инструмент отказывается считать (код возврата 2, именованный отказ), если нет файла закрепления
mailbox/PREREG_2026-12-08_VALUATION_HISTORY_CHECK_PIN_2.md или хеш коммита, контрольная сумма таблицы показателей, параметры запуска, текст порядка и
закона, таблица компаний или результаты граничных тестов не совпадают с записанными. Список бумаг, даты, пороги -- константы ниже; тест сверяет их с
текстом порядка. Команда --make-pin печатает будущий файл закрепления и сама ничего не пишет.

Missing != zero != default: нет данных -> именованный отказ с причиной, подстановок нет.

Запуск (нужны env SEC_USER_AGENT и TIINGO_TOKEN; git с полной историей, fetch-depth: 0):
    python3 tools/valuation_history.py --make-pin
    python3 tools/valuation_history.py run --out <папка запуска>
"""
import argparse
import copy
import datetime as dt
import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from decimal import Decimal, localcontext
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import valuation as VAL  # noqa: E402
import valuation_gather as G  # noqa: E402
import valuation_v4 as V  # noqa: E402

TOOL_VERSION = "2026-12-08/1"
PIN_ADDENDUM2_SENTENCE = ("Дополнение 2 (проверка числа акций) внесено до закрепления кода и до первого расчёта на прошлых датах, по случаю FOUR от 09.12.2026 "
                          "и по сверке кода на текущих данных от 10.12.2026 (случаи CELH, MP, SMR; уточнены правила для непрочитанных и неопределённых величин, "
                          "пределы 1/3–3 и 0,90–1,10 не менялись). Все просмотренные случаи — разработочные, а не независимая проверка")   # п. 3.3 дополнения 2, дословно
PIN_FILE = "mailbox/PREREG_2026-12-08_VALUATION_HISTORY_CHECK_PIN_2.md"
PIN_SUPERSEDED = "mailbox/PREREG_2026-12-08_VALUATION_HISTORY_CHECK_PIN.md"      # первое закрепление: не используется, в репозитории остаётся без изменений
PIN_SUPERSEDES_PARAGRAPH = (
    "Первое закрепление (коммит f53bcce207fd4cb68c87af78c172be3f72a6b054, слито 14.12.2026) не использовано: прогон по нему не запускался и расчётов на прошлых датах не было. "
    "Перед запуском архитектор посчитал, что прогону нужно около 65 обращений к источнику цен при пределе 50 в час; инструмент научен ждать сброса предела, "
    "код изменился, поэтому закрепление выпущено заново. Прежний файл остаётся в репозитории без изменений.")
PREREG_FILE = "mailbox/PREREG_2026-12-08_VALUATION_HISTORY_CHECK.md"
LAW_FILE = V.LAW_V4_FILE
ALLOWED_AFTER_PIN = ("mailbox/", "journal/", "Reports/")         # сюда постоянно пишет автоматика; .github/, tools/, config/, код -- нет

# ----------------------------------------------------------------------------- константы порядка (сверяются с его текстом тестом)
TICKERS = ("ADBE", "AMZN", "ASTS", "AVGO", "CBRS", "CELH", "DLO", "FOUR", "GOOG", "IONQ", "ISRG", "LLY", "MA", "MELI", "META", "MP", "MSFT",
           "NBIS", "NFLX", "NVDA", "NVO", "OKLO", "ORCL", "OSCR", "PLTR", "RDDT", "RKLB", "SHOP", "SMR", "SNPS", "SOFI", "SPCX", "SPGI", "UBER")
BENCH = "VOO"
D1, D2, END = "2021-12-31", "2022-12-30", "2026-11-30"
PANEL_DATE = "2018-12-31"
OUTCOME_FROM, OUTCOME_TO = "2019-01-01", "2023-12-31"
OUTCOME_PERIODS = 5
MIN_PAPERS = 3                                   # пп. 5.4, 6.3
FAIL_DIFF_PP = Fraction(-500, 100)               # п. 6.3: разница строго меньше -5,00 п.п. в год
MARGIN_KEEP_PP = Fraction(-500, 100)             # п. 7.2: «не меньше -5,00 п.п.»
DAYS_IN_YEAR = 365                               # п. 4.4
TIINGO_START = "2009-01-01"
MIN_REPORTS_PANEL = 3                            # п. 7.5

G_NODATA, G_OUT, G_B, G_NC, G_BUY, G_WAIT, G_DONT = "NO_DATA", "OUT_OF_RULES", "ENGINE_B", "NOT_COMPUTED", "BUY", "WAIT", "DONT_BUY"
GROUPS = (G_NODATA, G_OUT, G_B, G_NC, G_BUY, G_WAIT, G_DONT)
GROUP_RU = {G_NODATA: "Нет данных на дату", G_OUT: "Вне правил", G_B: "Движок Б", G_NC: "Не рассчитано", G_BUY: "Покупать", G_WAIT: "Ждать",
            G_DONT: "Не покупать"}
ANSWER_GROUPS = (G_BUY, G_WAIT, G_DONT)
UNDEF = "UNDEFINED"
STRICT_RU = dict(GROUP_RU, **{UNDEF: "не определено"})

ST_FAIL, ST_INCOMPLETE, ST_SILENT, ST_OK = "FAIL", "INCOMPLETE", "SILENT", "NO_FAIL"
STATE_RU = {ST_FAIL: "явный провал", ST_INCOMPLETE: "оценка неполна", ST_SILENT: "правила молчат", ST_OK: "провала не видно"}
OV_FAIL, OV_INCOMPLETE, OV_SILENT_BOTH, OV_ONE_SILENT, OV_OK = "явный провал", "оценка неполна", \
    "на этом списке правила почти не дают сигналов; проверить их здесь нельзя", "на одной дате провала не видно, на другой правила молчали", \
    "явного провала не видно"
NOT_CONFIRMATION = "Ни один из выводов не является подтверждением доходности (п. 1.2 порядка)."
TELEGRAM_RULE = {OV_FAIL: "Включение сообщений «покупать» в Telegram запрещено до пересмотра правил новым законом (п. 8.2 порядка).",
                 OV_INCOMPLETE: "Эта проверка не служит основанием для включения сообщений «покупать» (п. 8.2 порядка).",
                 }
TELEGRAM_OTHER = "Решает оператор новым законом; до его решения сообщения выключены (п. 7.1 закона)."

YES, NO, UNK = "да", "нет", "не определено"
SIC_BASIS = "код SIC — на день выгрузки, истории кода у SEC нет"
EXCHANGE_BASIS = "биржа — по данным Tiingo на день выгрузки, истории биржи нет"
SPLIT_UNKNOWN = "в данных Tiingo нет splitFactor за %d дн. до D: сплиты неизвестны, расчёт по цене невозможен"
NO_10K_UNKNOWN = "не удалось установить, есть ли годовой отчёт, поданный раньше D"
CALC_ERROR_REASON = "ошибка расчёта"
NOT_RECORDED_PROBE = "не записано (проба)"
PROVISIONAL = "вывод предварительный: есть ошибки расчёта, применяется п. 8.3 порядка"


def run_params():
    """Параметры запуска (п. 3.1): записываются в файл закрепления и сверяются замком."""
    return {"tool_version": TOOL_VERSION, "tickers": list(TICKERS), "benchmark": BENCH, "dates": [D1, D2], "end": END,
            "calendar_days": {D1: (_d(END) - _d(D1)).days, D2: (_d(END) - _d(D2)).days}, "days_in_year": DAYS_IN_YEAR,
            "panel_date": PANEL_DATE, "outcome_window": [OUTCOME_FROM, OUTCOME_TO], "outcome_periods": OUTCOME_PERIODS,
            "thresholds": {"min_papers": MIN_PAPERS, "fail_diff_pp": "-5.00", "fail_share": "k > n/2", "margin_keep_pp": "-5.00",
                           "min_reports_panel": MIN_REPORTS_PANEL},
            "annual_form": G.ANNUAL_FORM, "filing_rule": "filed < D (строго)", "price_field": "close (нескорректированное закрытие дня D)",
            "return_field": "adjClose", "tiingo_start": TIINGO_START, "table_version": G.TABLE_VERSION}


def _d(s):
    return dt.date.fromisoformat(s)


def _sha(b):
    return hashlib.sha256(b if isinstance(b, bytes) else b.encode("utf-8")).hexdigest()


def _file_sha(path):
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as fh:
        return _sha(fh.read())


def _canon_json(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class NamedRefusal(Exception):
    def __init__(self, code, reason):
        super().__init__("%s: %s" % (code, reason))
        self.code, self.reason = code, reason


# ----------------------------------------------------------------------------- граничные тесты п. 4.6 (на искусственных данных)

def strict_answer(price, strict_value, growth):
    """п. 4.6: ответ по строгой оценке. strict_value -- число | None; growth -- результат V.growth_g (dict | отказ).
    Условия п. 2.9 закона -- рабочая V.answer_a с подстановкой строгой оценки и строгой цены покупки; рост без изменений (п. 2.5).
    Сначала проверяется строгая оценка, затем рост; «не определено» никогда не становится «не покупать»."""
    if strict_value is None:
        return {"answer": UNDEF, "reason": "строгая оценка не определена: данных за 5 лет нет или результат не положителен (п. 3.3 закона)",
                "value": None, "buy_price": None}
    v, buy = V.valuation(strict_value, strict_value)
    if V.is_ref(growth):
        return {"answer": UNDEF, "reason": "не определено: рост не определён", "value": v, "buy_price": buy}
    ans = V.answer_a(price, v, buy, v, growth["negative"], False, False)["answer"]
    return {"answer": ans, "reason": None, "value": v, "buy_price": buy}


def _growth(rev5, rev3, eps5=None, eps3=None):
    return V.growth_g(eps5, eps3, rev5, rev3)


def boundary_cases():
    """Граничные тесты п. 4.6: вход, ожидаемый ответ, слова и объяснение по закону. Строгая оценка 130,00 -> строгая цена покупки 100,00."""
    g_plus, g_zero, g_minus = _growth(0.05, 0.05), _growth(0.0, 0.0), _growth(-0.02, -0.02)
    return [
        {"id": "price_equals_buy_price", "price": 100.00, "strict": 130.00, "growth": g_plus, "expect": G_BUY,
         "why": "цена 100,00 равна строгой цене покупки 100,00 (130,00 / 1,3): «покупать» -- цена НЕ ВЫШЕ цены покупки (п. 2.9 закона), рост положителен"},
        {"id": "price_above_buy_price_by_a_cent", "price": 100.01, "strict": 130.00, "growth": g_plus, "expect": G_WAIT,
         "why": "цена выше цены покупки на цент и не выше оценки: «ждать»"},
        {"id": "price_equals_valuation", "price": 130.00, "strict": 130.00, "growth": g_plus, "expect": G_WAIT,
         "why": "цена равна строгой оценке: не выше оценки -- «ждать», а не «не покупать» (п. 2.9 закона: «не покупать» только при цене ВЫШЕ оценки)"},
        {"id": "price_above_valuation_by_a_cent", "price": 130.01, "strict": 130.00, "growth": g_plus, "expect": G_DONT,
         "why": "цена выше строгой оценки: «не покупать»"},
        {"id": "growth_equals_zero", "price": 100.00, "strict": 130.00, "growth": g_zero, "expect": G_BUY,
         "why": "рост равен нулю -- он НЕ отрицателен (п. 2.9: «покупать» невозможно только при отрицательном росте): «покупать»"},
        {"id": "growth_negative", "price": 100.00, "strict": 130.00, "growth": g_minus, "expect": G_WAIT,
         "why": "рост отрицателен, цена не выше цены покупки: «покупать» невозможно, ответ «ждать» (п. 2.9 закона)"},
        {"id": "strict_valuation_undefined", "price": 100.00, "strict": None, "growth": g_plus, "expect": UNDEF,
         "why": "строгая оценка не определена: «не определено» с причиной, не «не покупать» (п. 4.6)"},
        {"id": "growth_undefined", "price": 100.00, "strict": 130.00, "growth": V.refusal("NO_GROWTH_HISTORY", "нет истории роста"), "expect": UNDEF,
         "why": "рост не определён: «не определено: рост не определён» (п. 4.6)"},
    ]


def run_boundary_tests():
    out = []
    for c in boundary_cases():
        got = strict_answer(c["price"], c["strict"], c["growth"])
        out.append({"id": c["id"], "price": c["price"], "strict_value": c["strict"], "expected": c["expect"], "got": got["answer"],
                    "ok": got["answer"] == c["expect"], "why": c["why"]})
    return out


# ----------------------------------------------------------------------------- замок закрепления (пп. 3.1-3.2)

def git_runner(root=ROOT):
    def run(args):
        p = subprocess.run(["git"] + list(args), cwd=root, capture_output=True, text=True)
        return p.returncode, p.stdout.strip()
    return run


def addendum_state(root=None):
    """Состояние дополнения 1 в рабочем дереве СЕЙЧАС: то же чтение, которым build_inputs решает, читать ли Деньги и Долг по дополнению.
    Один вызов -- одно чтение файла; корень -- репозиторий, другой только явным параметром root."""
    info = G.addendum_info(root)
    return {"accepted": V.addendum_on(info), "sha256": info.get("sha256") if V.addendum_on(info) else None}


def addendum2_state(root=None):
    """То же для дополнения 2 (проверка числа акций): ОДНО чтение файла -- «принято» и контрольная сумма из одного состояния."""
    info = G.addendum2_info(root)
    return {"accepted": V.addendum2_on(info), "sha256": info.get("sha256") if V.addendum2_on(info) else None}


def pin_content_expected(git_fn, root=None):
    """Что должно лежать в файле закрепления для ТЕКУЩЕГО кода: -> dict (поля, которые считает инструмент)."""
    rc, head = git_fn(["rev-parse", "HEAD"])
    if rc != 0 or not head:
        raise NamedRefusal("GIT_UNAVAILABLE", "не удалось получить хеш текущего коммита (git rev-parse HEAD)")
    ad2 = addendum2_state(root)
    ad = addendum_state(root)        # ОДНО чтение: «принято» и контрольная сумма из одного и того же состояния файла
    return {"commit": head, "table_sha256": G.table_info()["sha256"], "table_version": G.TABLE_VERSION, "params": run_params(),
            "prereg_sha256": _file_sha(os.path.join(ROOT, PREREG_FILE)), "law_sha256": _file_sha(os.path.join(ROOT, LAW_FILE)),
            "addendum1_accepted": ad["accepted"], "addendum1_sha256": ad["sha256"],
            "addendum2_accepted": ad2["accepted"], "addendum2_sha256": ad2["sha256"],
            "boundary_tests": [{k: t[k] for k in ("id", "expected", "got")} for t in run_boundary_tests()]}


def parse_pin(text):
    start = text.find("```json")
    if start < 0:
        raise NamedRefusal("PIN_UNREADABLE", "в файле закрепления нет блока ```json")
    end = text.find("```", start + 7)
    try:
        pin = json.loads(text[start + 7:end])
    except ValueError as e:
        raise NamedRefusal("PIN_UNREADABLE", "блок ```json в файле закрепления не разбирается: %s" % e)
    if not isinstance(pin, dict):
        raise NamedRefusal("PIN_UNREADABLE", "блок ```json в файле закрепления не объект")
    return pin


def check_companies(pin):
    """Таблица «компания - CIK - тикер Tiingo - класс акций»: все 34 компании, все поля заполнены (пустое поле -- отказ, не подстановка)."""
    rows = pin.get("companies")
    if not isinstance(rows, list):
        raise NamedRefusal("PIN_COMPANIES_INCOMPLETE", "в файле закрепления нет таблицы компаний")
    by = {r.get("ticker"): r for r in rows if isinstance(r, dict)}
    if sorted(by) != sorted(TICKERS) or len(rows) != len(TICKERS):
        raise NamedRefusal("PIN_COMPANIES_INCOMPLETE", "таблица компаний в файле закрепления не совпадает со списком порядка (п. 2.1)")
    blank = [t for t in TICKERS if not (str(by[t].get("cik") or "").strip().isdigit() and str(by[t].get("tiingo") or "").strip() and
                                         str(by[t].get("share_class") or "").strip())]
    if blank:
        raise NamedRefusal("PIN_COMPANIES_INCOMPLETE", "в таблице закрепления не заполнены CIK, тикер Tiingo или класс акций: %s" % ", ".join(blank))
    return by


def check_tree_clean(git_fn, out_dir=None):
    """Отказ при любых незакоммиченных изменениях (включая неотслеживаемые файлы) вне mailbox/, journal/, Reports/ и папки вывода запуска.
    Охраняется всё, кроме разрешённого: имя рабочего дерева не зашито."""
    rc, dirty = git_fn(["status", "--porcelain", "--untracked-files=all", "--no-renames"])
    if rc != 0:
        raise NamedRefusal("PIN_TREE_DIRTY", "git status не выполнился: чистоту дерева установить нельзя")
    skip = tuple(ALLOWED_AFTER_PIN)
    if out_dir:
        rel = os.path.relpath(os.path.realpath(out_dir), os.path.realpath(ROOT)).replace(os.sep, "/")
        if not rel.startswith(".."):
            skip += (rel.rstrip("/") + "/",)
    bad = [ln for ln in dirty.splitlines() if ln and not ln.split(None, 1)[-1].strip('"').startswith(skip)]
    if bad:
        raise NamedRefusal("PIN_TREE_DIRTY", "в рабочем дереве есть неучтённые изменения вне mailbox/, journal/, Reports/ и папки вывода: %s" % bad[:3])


RU_YN = {True: "да", False: "нет"}
HASH_RE = re.compile(r"[0-9a-f]{40}")


def read_pin_from_commit(git_fn):
    """Файл закрепления читается ТОЛЬКО из текущего коммита (git show HEAD:<путь>), не с диска; незакоммиченная правка файла -- отказ."""
    rc, st = git_fn(["status", "--porcelain", "--untracked-files=all", "--no-renames", "--", PIN_FILE])
    if rc != 0:
        raise NamedRefusal("PIN_TREE_DIRTY", "git status не выполнился: чистоту файла закрепления установить нельзя")
    if st:
        raise NamedRefusal("PIN_TREE_DIRTY", "файл закрепления %s изменён и не закоммичен: замок читает его только из коммита" % PIN_FILE)
    rc, text = git_fn(["show", "HEAD:" + PIN_FILE])
    if rc != 0 or not text:
        raise NamedRefusal("PIN_MISSING", "нет файла закрепления %s в текущем коммите: считать нельзя (пп. 3.1-3.2 порядка)" % PIN_FILE)
    return parse_pin(text)


def check_lock(root=ROOT, git_fn=None, out_dir=None):
    """Отказывается (NamedRefusal), если закрепление не выполнено. Возвращает (pin, таблица компаний)."""
    git_fn = git_fn or git_runner(root)
    pin = read_pin_from_commit(git_fn)
    exp = pin_content_expected(git_fn, root)
    rec = pin.get("commit")
    if not (isinstance(rec, str) and HASH_RE.fullmatch(rec)):
        raise NamedRefusal("PIN_COMMIT_INVALID", "хеш коммита в файле закрепления не 40 шестнадцатеричных знаков: %r" % (rec,))
    if rec != exp["commit"]:
        rc, _ = git_fn(["merge-base", "--is-ancestor", rec, exp["commit"]])
        if rc != 0:
            raise NamedRefusal("PIN_COMMIT_MISMATCH", "коммит %s не совпадает с записанным в закреплении (%s) и не является его потомком" % (exp["commit"], rec))
        rc, names = git_fn(["diff", "--name-only", "--no-renames", rec, exp["commit"]])
        bad = [n for n in names.splitlines() if n and not n.startswith(ALLOWED_AFTER_PIN)]
        if rc != 0 or bad:
            raise NamedRefusal("PIN_COMMIT_MISMATCH", "после закреплённого коммита изменены файлы вне mailbox/, journal/, Reports/: %s" % ", ".join(bad[:5] or ["git diff не выполнился"]))
    check_tree_clean(git_fn, out_dir)
    if pin.get("table_sha256") != exp["table_sha256"]:
        raise NamedRefusal("PIN_TABLE_MISMATCH", "контрольная сумма таблицы показателей %s не совпадает с записанной %s" % (exp["table_sha256"], pin.get("table_sha256")))
    if _canon_json(pin.get("params")) != _canon_json(exp["params"]):
        raise NamedRefusal("PIN_PARAMS_MISMATCH", "параметры запуска не совпадают с записанными в закреплении (список, даты D1, D2, E или пороги)")
    if pin.get("prereg_sha256") != exp["prereg_sha256"] or pin.get("law_sha256") != exp["law_sha256"]:
        raise NamedRefusal("PIN_TEXT_MISMATCH", "текст порядка или закона отличается от записанного в закреплении")
    if (pin.get("addendum1_accepted") is not exp["addendum1_accepted"] or "addendum1_sha256" not in pin       # поле не записано -- не «нет»
            or pin["addendum1_sha256"] != exp["addendum1_sha256"]):
        raise NamedRefusal("PIN_ADDENDUM_MISMATCH", "состояние дополнения 1 в рабочем дереве (принято: %s, sha256 %s) отличается от закреплённого (принято: %s, sha256 %s): "
                           "слияние или правка файла дополнения после закрепления молча поменяла бы чтение Денег и Долга"
                           % (RU_YN[exp["addendum1_accepted"]], exp["addendum1_sha256"], (RU_YN[pin["addendum1_accepted"]] if isinstance(pin.get("addendum1_accepted"), bool) else "не записано"), pin.get("addendum1_sha256")))
    if (pin.get("addendum2_accepted") is not exp["addendum2_accepted"] or "addendum2_sha256" not in pin
            or pin["addendum2_sha256"] != exp["addendum2_sha256"]):
        raise NamedRefusal("PIN_ADDENDUM2_MISMATCH", "состояние дополнения 2 в рабочем дереве (принято: %s, sha256 %s) отличается от закреплённого (принято: %s, sha256 %s): "
                           "слияние или правка файла дополнения после закрепления молча поменяла бы проверки числа акций"
                           % (RU_YN[exp["addendum2_accepted"]], exp["addendum2_sha256"], (RU_YN[pin["addendum2_accepted"]] if isinstance(pin.get("addendum2_accepted"), bool) else "не записано"), pin.get("addendum2_sha256")))
    if _canon_json(pin.get("boundary_tests")) != _canon_json(exp["boundary_tests"]) or not all(t["ok"] for t in run_boundary_tests()):
        raise NamedRefusal("PIN_BOUNDARY_MISMATCH", "результаты граничных тестов п. 4.6 не совпадают с записанными в закреплении")
    return pin, check_companies(pin)


def make_pin(git_fn=None, root=None):
    """Текст будущего файла закрепления (в mailbox/ не пишется). Поля, которые заполняет архитектор, пустые."""
    git_fn = git_fn or git_runner(ROOT)
    check_tree_clean(git_fn)
    exp = pin_content_expected(git_fn, root)
    exp["companies"] = [{"ticker": t, "cik": "", "tiingo": "", "share_class": ""} for t in TICKERS]
    bt = run_boundary_tests()
    head = ["## ДЛЯ ОПЕРАТОРА",
            "- Что меняется: записывается версия кода и данные запуска исторической проверки правил оценки — ДО первого расчёта. Файл меняться не будет.",
            "- Тип: ЗАКОН (закрепление из п. 3.1 порядка проверки) — достаточно проверить, что таблица компаний заполнена архитектором.",
            "- Риск, если слить с ошибкой: проверка пойдёт по другому коду или другим данным, чем записано, и её придётся повторять (п. 3.7).", "",
            "supersedes: " + PIN_SUPERSEDED, "", PIN_SUPERSEDES_PARAGRAPH, "",
            "# PIN 2026-12-08 — закрепление кода исторической проверки правил оценки (п. 3.1 порядка)", "",
            "Основание: `%s`. Файл сформирован командой `python3 tools/valuation_history.py --make-pin`; поля таблицы компаний "
            "(CIK, тикер Tiingo, класс акций) заполняет архитектор. Инструмент не считает, пока хоть одно поле пусто." % PREREG_FILE, "",
            "Дополнение 1 принято: %s%s." % (RU_YN[exp["addendum1_accepted"]], " (sha256 файла %s)" % exp["addendum1_sha256"] if exp["addendum1_accepted"] else ""), "",
            "Дополнение 2 принято: %s%s." % (RU_YN[exp["addendum2_accepted"]], " (sha256 файла %s)" % exp["addendum2_sha256"] if exp["addendum2_accepted"] else ""), "",
            PIN_ADDENDUM2_SENTENCE, "",
            "## Граничные тесты п. 4.6 (строгая оценка 130,00, строгая цена покупки 100,00)", "",
            "| тест | ожидалось | получено | почему |", "|---|---|---|---|"]
    head += ["| %s | %s | %s | %s |" % (t["id"], STRICT_RU[t["expected"]], STRICT_RU[t["got"]], t["why"]) for t in bt]
    head += ["", "## Машинная часть (читает замок)", "", "```json", json.dumps(exp, ensure_ascii=False, indent=1, sort_keys=True), "```", ""]
    return "\n".join(head)


# ----------------------------------------------------------------------------- правило прошлой даты (п. 3.3): фильтры входных данных

def filter_facts(facts, D):
    """companyfacts без значений, поданных в день D или позже (строго раньше D). Рабочий расчёт после этого читает их как обычно."""
    if not isinstance(facts, dict) or "facts" not in facts:
        return facts
    out = copy.deepcopy(facts)
    for tax in out["facts"].values():
        for node in tax.values():
            for unit, lst in (node.get("units") or {}).items():
                node["units"][unit] = [f for f in lst if (f.get("filed") or "9999") < D]
    return out


def count_undated(facts, subs):
    """Записи без даты подачи: фильтр их не использует (считаются «будущими»), но они считаются и печатаются. -> {"facts": n, "subs": n}."""
    n_f = n_s = 0
    if isinstance(facts, dict):
        for tax in (facts.get("facts") or {}).values():
            for node in tax.values():
                for lst in (node.get("units") or {}).values():
                    n_f += sum(1 for f in lst if not f.get("filed"))
    if isinstance(subs, dict):
        rec = (subs.get("filings") or {}).get("recent") or {}
        n_s = sum(1 for d in (rec.get("filingDate") or []) if not d)
    return {"facts": n_f, "subs": n_s}


SUBS_ARRAYS = ("form", "filingDate", "accessionNumber", "reportDate")


def submissions_shape_problem(subs):
    """Массивы списка подач (форма, дата подачи, номер, дата отчёта и любые другие списки) должны быть одной длины: иначе строка i относится к разным документам.
    -> причина | None. Усечения по самому короткому нет."""
    if not isinstance(subs, dict) or "filings" not in subs:
        return None
    rec = (subs.get("filings") or {}).get("recent") or {}
    lens = {k: len(rec.get(k) or []) for k in SUBS_ARRAYS}
    lens.update({k: len(v) for k, v in rec.items() if isinstance(v, list)})
    if len(set(lens.values())) > 1:
        return "массивы списка подач SEC разной длины (%s): соответствие строк документам неизвестно" % ", ".join("%s=%d" % kv for kv in sorted(lens.items()))
    return None


def filter_submissions(subs, D):
    """Список подач без документов, поданных в день D или позже. Массивы разной длины -- именованный отказ, не усечение."""
    if not isinstance(subs, dict) or "filings" not in subs:
        return subs
    bad = submissions_shape_problem(subs)
    if bad:
        raise NamedRefusal("SUBMISSIONS_ARRAYS_MISMATCH", bad)
    out = copy.deepcopy(subs)
    rec = (out.get("filings") or {}).get("recent") or {}
    dates = rec.get("filingDate") or []
    keep = [i for i, d in enumerate(dates) if d and d < D]
    for k, v in list(rec.items()):
        if isinstance(v, list):
            rec[k] = [v[i] for i in keep]
    return out


OTHER_ANNUAL_FORMS = ("20-F", "40-F")


def other_annual_forms(subs):
    """Годовые формы иностранных эмитентов (20-F, 40-F), видные в списке подач (уже отфильтрованном по D). Списка нет или форм нет -- пустой кортеж (слов не добавляется)."""
    if not isinstance(subs, dict) or "filings" not in subs:
        return ()
    forms = (subs.get("filings") or {}).get("recent", {}).get("form") or []
    return tuple(f for f in OTHER_ANNUAL_FORMS if f in forms)


def count_10k_reports(facts):
    """Число разных годовых отчётов 10-K (по номеру документа) в данных."""
    accn = set()
    if isinstance(facts, dict):
        for tax in (facts.get("facts") or {}).values():
            for node in tax.values():
                for lst in (node.get("units") or {}).values():
                    accn.update(f.get("accn") for f in lst if f.get("form") == G.ANNUAL_FORM and f.get("accn"))
    return len(accn)


def merge_submission_pages(main, pages):
    """Основной ответ SEC о компании + дополнительные файлы подач (старые документы) -> один список (filings.recent)."""
    if not isinstance(main, dict) or "filings" not in main:
        return main
    out = copy.deepcopy(main)
    rec = out["filings"].setdefault("recent", {})
    for p in pages:
        if not isinstance(p, dict):
            continue
        for k, v in p.items():
            if isinstance(v, list):
                rec.setdefault(k, [])
                rec[k] = rec[k] + v
    return out


# ----------------------------------------------------------------------------- цены Tiingo

def parse_prices(data):
    """Ответ Tiingo (список дней) -> {дата: {close, adj, split}}. Нет данных -> пустой словарь. Нет splitFactor -> split None (неизвестно)."""
    book = {}
    for x in data or []:
        d = (x.get("date") or "")[:10]
        if d:
            book[d] = {"close": (float(x["close"]) if x.get("close") is not None else None),
                       "adj": (float(x["adjClose"]) if x.get("adjClose") is not None else None),
                       "split": (float(x["splitFactor"]) if x.get("splitFactor") is not None else None)}   # нет поля -- None, не 1.0; divCash не читается: доходность по adjClose
    return book


def book_rows(book, upto):
    """Строки для рабочего расчёта: цены и сплиты не позже дня upto (п. 3.3: сплиты -- только вступившие в силу не позже D)."""
    return {d: (v["close"], v["split"]) for d, v in book.items() if d <= upto}


def split_unknown_days(book, upto):
    """Сколько дней не позже upto без splitFactor: сплит на эти дни неизвестен (не единица)."""
    return sum(1 for d, v in (book or {}).items() if d <= upto and v["split"] is None)


def total_return(book, D, E):
    """п. 4.4: R = adjClose(E) / adjClose(D) - 1. -> (R | None, причина | None). Нет adjClose -- «не определена», не ноль."""
    a0, a1 = (book.get(D) or {}).get("adj"), (book.get(E) or {}).get("adj")
    if a0 is None:
        return None, "нет adjClose на день D"
    if a1 is None:
        return None, "нет adjClose на день E"
    if a0 <= 0:
        return None, "adjClose на день D не положителен"
    return a1 / a0 - 1, None


def exact_ratio(book, D, E):
    """adjClose(E) / adjClose(D) как Fraction от исходных цен (десятичная запись числа из ответа), без округления. Нет цены -- None."""
    a0, a1 = (book.get(D) or {}).get("adj"), (book.get(E) or {}).get("adj")
    if a0 is None or a1 is None or a0 <= 0:
        return None
    return _frac(a1) / _frac(a0)


def _iroot(x, k):
    """Целая часть корня k-й степени из неотрицательного целого x."""
    if x < 2:
        return x
    r = 1 << ((x.bit_length() + k - 1) // k)
    while True:
        y = ((k - 1) * r + x // r ** (k - 1)) // k
        if y >= r:
            return r
        r = y


def _exact_power(q, e):
    """q ** e (e -- положительная Fraction) как Fraction, если результат рационален; иначе None."""
    p, k = e.numerator, e.denominator
    num, den = q.numerator ** p, q.denominator ** p
    rn, rd = _iroot(num, k), _iroot(den, k)
    if rn ** k == num and rd ** k == den:
        return Fraction(rn, rd)
    return None


def _dec(q):
    return Decimal(q.numerator) / Decimal(q.denominator)


def sign_of_annual_diff(ratio_a, ratio_b, n_days, c=Fraction(0)):
    """Знак величины ratio_a^(365/N) - ratio_b^(365/N) - c (то есть G бумаги минус G VOO минус c) без округления до float: разница считается в десятичной
    арифметике с запасом (100 знаков), решение принимается только когда |величина| больше 1e-80. Равенство -- только если оно точное (одинаковые
    отношения при c = 0). Иначе -- именованный отказ, не угадывание."""
    if c == 0 and ratio_a == ratio_b:
        return 0
    if ratio_a < 0 or ratio_b <= 0:
        raise NamedRefusal("COMPARISON_UNDECIDABLE", "отношение цен не положительно: сравнение годовых доходностей невозможно")
    e = Fraction(DAYS_IN_YEAR, n_days)                  # несократимая дробь p/q; если обе степени рациональны, сравнение точное в Fraction
    xa, xb = _exact_power(ratio_a, e), _exact_power(ratio_b, e)
    if xa is not None and xb is not None:
        d = xa - xb - c
        return (d > 0) - (d < 0)
    with localcontext() as ctx:
        ctx.prec = 100
        e = Decimal(DAYS_IN_YEAR) / Decimal(n_days)
        x = (_dec(ratio_a) ** e) if ratio_a else Decimal(0)
        diff = x - _dec(ratio_b) ** e - _dec(c)
        eps = Decimal(10) ** -80
        if diff > eps:
            return 1
        if diff < -eps:
            return -1
    raise NamedRefusal("COMPARISON_UNDECIDABLE", "разница годовых доходностей неотличима от порога в пределах 1e-80: решить без догадки нельзя")


def annualize(r, n_days):
    """п. 4.4: G = (1 + R)^(365 / N) - 1."""
    if r is None:
        return None
    return (1 + r) ** (DAYS_IN_YEAR / n_days) - 1


# ----------------------------------------------------------------------------- расчёт одной бумаги на одну дату

def _provenance_lookup(facts):
    idx = {}
    for tax, tags in ((facts or {}).get("facts") or {}).items():
        for tag, node in tags.items():
            for unit, lst in (node.get("units") or {}).items():
                for f in lst:
                    idx.setdefault(("%s:%s" % (tax, tag), f.get("accn"), f.get("end")), f)
    return idx


def enrich_provenance(I, facts):
    """п. 3.4: к каждому входу добавляются форма и начало периода (из исходных данных SEC); конец периода, номер документа, дата подачи,
    показатель и единица в записи уже есть. Не нашли -- None (не подстановка)."""
    idx = _provenance_lookup(facts)

    def one(f):
        if isinstance(f, dict) and "tag" in f and "end" in f:
            c0 = (f.get("components") or [{"tag": f["tag"], "accn": f.get("accn")}])[0]
            src = idx.get((c0["tag"], c0["accn"], f["end"])) or {}
            f["form"], f["start"] = src.get("form"), src.get("start")
        return f
    for lst in (I.get("series") or {}).values():
        for f in lst:
            one(f)
    for k in ("cash", "debt"):
        if isinstance(I.get(k), dict):
            one(I[k])
    return I


def classify(I, R, price_ok, source_errors, split_unknown=0, other_forms=()):
    """п. 4.3: группа = первая подошедшая по порядку 1-5; все найденные причины сохраняются. -> {group, reasons:[{group, reason}], engine}."""
    reasons = []

    def add(g, why):
        reasons.append({"group": g, "reason": why})
    for e in source_errors:
        add(G_NODATA, "сбой источника: %s" % e)
    if not price_ok and not split_unknown:
        add(G_NODATA, "в Tiingo нет цены закрытия на день D")
    if split_unknown:
        add(G_NODATA, SPLIT_UNKNOWN % split_unknown)
    filings = I.get("filings")
    has_10k = filings.get("has_10k") if isinstance(filings, dict) else None
    if has_10k is None:                                   # неизвестное не выводится из другого поля: именованный отказ
        add(G_NODATA, NO_10K_UNKNOWN)
    elif not has_10k or not I.get("has_data"):
        add(G_NODATA, "нет годового отчёта 10-K, поданного раньше D" + ("; у компании найдены годовые отчёты другой формы: %s" % ", ".join(other_forms) if other_forms else ""))
    sic = VAL.val(I.get("sic"))
    if V.num(sic) and sic in V.FIN_SIC:
        add(G_OUT, "финансовая компания (код SIC %s), п. 6 закона" % sic)
    c = VAL._context(I)
    eps3 = [V.ABSENT if c["absent"][i] else c["eps"][i] for i in range(3)] if I.get("has_data") else []
    eng = V.select_engine(sic, has_10k, eps3)
    engine = None
    if V.is_ref(eng):
        if eng["refused"] not in ("NO_10K", "FINANCIAL"):
            add(G_NC, "движок не выбран: %s" % eng["reason"])
    else:
        engine = eng
        if eng == "B":
            add(G_B, "по п. 1.2 закона компания на эту дату относится к движку Б")
            if (R.get("refusal") or {}).get("refused") in V.SHARES_REFUSALS:       # п. 1.5 дополнения 2: расчёт остановлен проверкой числа акций; причина сохраняется
                add(G_NC, R["refusal"]["reason"])
        elif R.get("status") != "OK":
            add(G_NC, (R.get("refusal") or {}).get("reason") or "расчёт остановлен")
    if reasons:
        group = min((r["group"] for r in reasons), key=GROUPS.index)
    else:
        group = R["answer"]
    sic_used = V.num(sic) and (group == G_OUT or engine is not None)
    return {"group": group, "reasons": reasons, "engine": engine, "sic_basis": SIC_BASIS if sic_used else None,
            "has_10k_unknown": has_10k is None}


def strict_block(I, price):
    """п. 4.6: строгая оценка и строгий ответ. Входы -- те же, что у рабочего расчёта (VAL._context), формулы -- рабочие V.strict_ruler / V.growth_g."""
    c = VAL._context(I)
    eps, rev = c["eps"], c["rev_ps"]
    sr, _ = V.strict_ruler(eps[:5], c["fcf_ps"][:5])
    g = V.growth_g(V.growth_k(VAL.at(eps, 0), VAL.at(eps, 5), 5), V.growth_k(VAL.at(eps, 0), VAL.at(eps, 3), 3),
                   V.growth_k(VAL.at(rev, 0), VAL.at(rev, 5), 5), V.growth_k(VAL.at(rev, 0), VAL.at(rev, 3), 3))
    out = strict_answer(price, sr, g)
    out["strict_value"] = sr
    return out


EXCHANGE_NOT_REQUESTED = "не рассчитано: биржа не запрашивалась (у бумаги нет цены ни на одну из дат проверки)"


def _mark_exchange_not_requested(I, exchange):
    """exchange None -- запрос не делался; в причине так и сказано, а не «биржа '' не из списка»."""
    if exchange is None and isinstance(I.get("price_currency"), dict) and I["price_currency"].get("refused") == "PRICE_CURRENCY_UNKNOWN":
        I["price_currency"] = G.refusal("PRICE_CURRENCY_UNKNOWN", EXCHANGE_NOT_REQUESTED)


DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FILED_UNREAD = "дата подачи документа не прочитана"


def _valid_date(x):
    if not isinstance(x, str) or not DATE_RE.match(x):
        return False
    try:
        dt.date.fromisoformat(x)
        return True
    except ValueError:
        return False


def filed_dates(facts, subs):
    """{номер документа: множество дат подачи} по НЕотфильтрованным данным (список подач SEC и записи companyfacts): по ним проверяется, что документ проверок подан раньше D."""
    out = {}
    if isinstance(facts, dict):
        for tax in (facts.get("facts") or {}).values():
            for node in tax.values():
                for lst in (node.get("units") or {}).values():
                    for f in lst:
                        if f.get("accn") and f.get("filed"):
                            out.setdefault(f["accn"], set()).add(f["filed"])
    if isinstance(subs, dict):
        rec = (subs.get("filings") or {}).get("recent") or {}
        for a, d in zip(rec.get("accessionNumber") or [], rec.get("filingDate") or []):
            if a and d:
                out.setdefault(a, set()).add(d)
    return out


def check_no_lookahead(sc, D, known=None):
    """п. 3.3 порядка: обложка и напечатанная прибыль на акцию -- только из 10-K, поданного СТРОГО раньше D. Фильтр входных данных это обеспечивает;
    здесь -- проверка результата по КАЖДОМУ документу блока: обложка; по каждому году 1.3 -- документ напечатанной величины, чистой прибыли и числа акций.
    Документ, поданный в день D или позже, -- ошибка кода клетки (NamedRefusal LOOKAHEAD_DOC), не подстановка. known -- {номер: даты подачи} (filed_dates).
    Дата подачи не прочитана или нечитаема -- тоже ошибка кода клетки (NamedRefusal FILED_DATE_UNREAD): по п. 1.5 дополнения 2 «не выполнена» не равно «пройдена»,
    а п. 3.3 порядка для такой клетки не подтверждён; клетка идёт в «Не рассчитано», оценка и цена покупки не печатаются. -> None, если все даты прочитаны и раньше D."""
    if not isinstance(sc, dict) or not sc.get("applies") or sc.get("unread"):
        return None                                  # проверки не дошли до документов: смотреть нечего (причина остановки печатается отдельно)
    docs = []
    ck = sc.get("cover") or {}
    docs.append(("обложка", ck.get("doc_accn"), {ck.get("doc_filed")} if ck.get("doc_filed") is not None else set()))
    for y in (sc.get("printed_eps") or {}).get("years") or []:
        e = (y.get("end") or "?")[:4]
        for what, key in (("напечатанная величина", "accn"), ("чистая прибыль", "ni_accn"), ("число акций", "shares_accn")):
            if y.get(key):
                docs.append(("%s года %s" % (what, e), y[key], set()))
    unread = []
    for what, accn, own in docs:
        dates = set(own) | set((known or {}).get(accn) or ())
        if not dates:
            unread.append("%s (документ %s): %s" % (what, accn or "не назван", FILED_UNREAD))
            continue
        bad = sorted(d for d in dates if not _valid_date(d))
        if bad:
            unread.append("%s (документ %s): %s, формат даты не ГГГГ-ММ-ДД: %s" % (what, accn, FILED_UNREAD, ", ".join(repr(d) for d in bad)))
            continue
        late = sorted(d for d in dates if not d < D)
        if late:
            raise NamedRefusal("LOOKAHEAD_DOC", "%s: документ %s подан %s, не раньше дня расчёта %s: п. 3.3 порядка нарушен" % (what, accn, ", ".join(late), D))
    if unread:
        raise NamedRefusal("FILED_DATE_UNREAD", "проверка числа акций не выполнена, п. 3.3 порядка не подтверждён: " + "; ".join(unread))
    return None


def compute_cell(ticker, D, facts, subs, book, exchange, source_errors):
    """Одна бумага на одну дату D -> (row, inputs, attempt). Рабочий расчёт вызывается как есть; ошибка кода -- в attempt и в строке."""
    su = split_unknown_days(book, D)
    rows = book_rows(book, D) if book and not su else {}      # сплиты неизвестны -- цены в расчёт не идут
    price_ok = bool(book) and not su and D in book and book[D]["close"] is not None
    attempt = {"ticker": ticker, "date": D, "kind": "compute", "ok": True, "error": None}
    row = {"ticker": ticker, "date": D, "calc_error": False, "has_10k_unknown": False, "split_unknown": su, "undated": None, "notes": [], "sic_basis": None,
           "shares_check": None, "shares_stop_before": None, "eps_input": None, "eps_warning": None}   # undated None = не удалось сосчитать; shares_check None = блок не получен (ошибка расчёта)
    I = None
    try:
        und = count_undated(facts, subs)
        row["undated"] = und
        if und["facts"] or und["subs"]:
            row["notes"].append("записей без даты подачи не использовано: показателей SEC %d, документов в списке подач %d" % (und["facts"], und["subs"]))
        f, s = filter_facts(facts, D), filter_submissions(subs, D)      # разная длина массивов -- ошибка этой строки, не обрыв прогона
        I = G.build_inputs(ticker, D, f, s, rows, exchange)
        _mark_exchange_not_requested(I, exchange)
        if not price_ok:
            I["price"] = (G.refusal("SPLIT_UNKNOWN", SPLIT_UNKNOWN % su) if su else G.refusal("NO_PRICE_ON_D", "в Tiingo нет цены закрытия на день D"))
        enrich_provenance(I, f)
        R = VAL.compute(I)
        row["shares_check"] = copy.deepcopy(R.get("shares_check"))            # блок целиком, как отдаёт рабочий расчёт (п. А.3 заявки #877)
        row["eps_input"] = copy.deepcopy(R.get("eps_input"))                  # дополнение 3: источник прибыли на акцию по годам (None -- дополнение не включено)
        row["eps_warning"] = (R.get("eps_input") or {}).get("mixed_warning")  # п. 1.6: предупреждение о смешанном ряду -- и при отказе расчёта
        row["shares_stop_before"] = (R.get("refusal") or {}).get("reason")    # чем остановлен расчёт; смысл -- только если блок не дошёл до проверок (applies False)
        check_no_lookahead(row["shares_check"], D, filed_dates(facts, subs))     # LOOKAHEAD_DOC / FILED_DATE_UNREAD -- ошибка клетки (в except ниже)
        cl = classify(I, R, price_ok, source_errors, su, other_annual_forms(s))
        row["sic_basis"], row["has_10k_unknown"] = cl["sic_basis"], cl["has_10k_unknown"]
        if cl["sic_basis"]:
            row["notes"].append(cl["sic_basis"])
        row.update(group=cl["group"], reasons=cl["reasons"], engine=cl["engine"], price=(VAL.val(I["price"]) if price_ok else None),
                   value=None, buy_price=None, strict_value=None, strict_buy_price=None, strict_answer=None, strict_reason=None,
                   latest_report=(I.get("filings") or {}).get("latest_10k") if isinstance(I.get("filings"), dict) else None)
        if R.get("status") == "OK" and cl["engine"] == "A":
            row["value"], row["buy_price"] = R["steps"].get("V"), R["steps"].get("buy_price")
        if price_ok and cl["group"] in (G_NC,) + ANSWER_GROUPS:
            sb = strict_block(I, row["price"])
            row.update(strict_value=sb["strict_value"], strict_buy_price=sb["buy_price"], strict_answer=sb["answer"], strict_reason=sb["reason"])
    except Exception as e:                      # ошибка КОДА: фиксируется, в тишине не теряется (п. 3.6)
        attempt.update(ok=False, error="%s: %s" % (type(e).__name__, e), trace=traceback.format_exc()[-1500:])
        row.update(calc_error=True, group=G_NC, reasons=[{"group": G_NC, "reason": "%s: %s" % (CALC_ERROR_REASON, attempt["error"])}], engine=None, price=None, value=None,
                   buy_price=None, strict_value=None, strict_buy_price=None, strict_answer=None, strict_reason=None, latest_report=None,
                   shares_check=None, shares_stop_before=None, eps_input=None, eps_warning=None)
    return row, I, attempt


def attach_returns(rows, books, D, E, benchmark):
    """пп. 4.4-4.5: R, G бумаги, G VOO и разница в п.п. в год. Нет adjClose -- «не определена» (группа не меняется)."""
    n = (_d(E) - _d(D)).days
    rv, why = total_return(books.get(BENCH) or {}, D, E)
    if rv is None:
        raise NamedRefusal("BENCHMARK_MISSING", "у %s нет adjClose на день D или E (%s): сравнивать не с чем" % (BENCH, why))
    gv = annualize(rv, n)
    ratio_v = exact_ratio(books.get(BENCH) or {}, D, E)
    for r in rows:
        ret, why = total_return(books.get(r["ticker"]) or {}, D, E)
        r["R"], r["return_undefined_reason"] = ret, why
        r["G"] = annualize(ret, n)
        r["diff_pp"] = None if r["G"] is None else (r["G"] - gv) * 100          # для показа; решения -- ниже, точно (п. 5 доработки)
        ratio = exact_ratio(books.get(r["ticker"]) or {}, D, E)
        r["beat"] = None if ratio is None else sign_of_annual_diff(ratio, ratio_v, n) > 0
        r["fail5"] = None if ratio is None else sign_of_annual_diff(ratio, ratio_v, n, FAIL_DIFF_PP / 100) < 0
    return {"R": rv, "G": gv, "days": n}


# ----------------------------------------------------------------------------- сводки (раздел 5), состояния и вывод (раздел 6)

def outperformed(diff_pp):
    """п. 4.5: «обогнала» -- строго больше нуля; «отстала» -- меньше или равна нулю."""
    return diff_pp > 0


def beat(row):
    """Бумага обогнала VOO (строго): точное решение из attach_returns; у строки без него (искусственные данные) -- точное сравнение записанного числа."""
    if row.get("beat") is not None:
        return row["beat"]
    return _frac(row["diff_pp"]) > 0


def worse_than_fail_line(row):
    """Разница строго меньше -5,00 п.п. в год (п. 6.3): точное решение из attach_returns, иначе точное сравнение записанного числа."""
    if row.get("fail5") is not None:
        return row["fail5"]
    return _frac(row["diff_pp"]) < FAIL_DIFF_PP


def group_stats(items, n_days, g_voo):
    """пп. 5.2, 5.4: по набору бумаг. Медиана и набор «поровну» -- только если бумаг с определённой доходностью не меньше 3."""
    defined = [x for x in items if x.get("diff_pp") is not None]
    out = {"count": len(items), "defined": len(defined), "tickers": [x["ticker"] for x in items],
           "outperformed": sum(1 for x in defined if beat(x)),
           "lagged": sum(1 for x in defined if not beat(x)), "median_diff_pp": None, "set_R": None, "set_G": None,
           "set_diff_pp": None, "stats_printed": False}
    if len(defined) >= MIN_PAPERS:
        out["median_diff_pp"] = statistics.median(x["diff_pp"] for x in defined)
        out["set_R"] = sum(x["R"] for x in defined) / len(defined)          # среднее R, затем в год (не среднее годовых)
        out["set_G"] = annualize(out["set_R"], n_days)
        out["set_diff_pp"] = (out["set_G"] - g_voo) * 100
        out["stats_printed"] = True
    return out


def date_summary(rows, n_days, g_voo):
    """пп. 5.2-5.3, 6.6: счётчики групп, статистики по основным и строгим ответам, упущенные."""
    s = {"counts": {g: sum(1 for r in rows if r["group"] == g) for g in GROUPS}, "main": {}, "strict": {},
         "calc_errors": sum(1 for r in rows if r.get("calc_error"))}          # ошибка кода -- отдельная графа, не «не рассчитано» по существу
    for g in ANSWER_GROUPS:
        s["main"][g] = group_stats([r for r in rows if r["group"] == g], n_days, g_voo)
    s["main"]["BUY+WAIT"] = group_stats([r for r in rows if r["group"] in (G_BUY, G_WAIT)], n_days, g_voo)
    srows = [r for r in rows if r["group"] in (G_NC,) + ANSWER_GROUPS and r.get("strict_answer")]
    s["strict_counts"] = {a: sum(1 for r in srows if r["strict_answer"] == a) for a in ANSWER_GROUPS + (UNDEF,)}
    for g in ANSWER_GROUPS:
        s["strict"][g] = group_stats([r for r in srows if r["strict_answer"] == g], n_days, g_voo)
    s["strict"]["BUY+WAIT"] = group_stats([r for r in srows if r["strict_answer"] in (G_BUY, G_WAIT)], n_days, g_voo)
    missed = [r for r in rows if r["group"] == G_DONT and r.get("diff_pp") is not None and beat(r)]
    s["missed"] = {"count": len(missed), "top3": [{"ticker": r["ticker"], "diff_pp": r["diff_pp"]} for r in
                                                   sorted(missed, key=lambda r: -r["diff_pp"])[:3]]}
    ms, ss = s["main"]["BUY+WAIT"], s["strict"]["BUY+WAIT"]
    s["rulers"] = {"main": {"papers": ms["count"], "lagged": ms["lagged"], "defined": ms["defined"]},
                   "strict": {"papers": ss["count"], "lagged": ss["lagged"], "defined": ss["defined"]},
                   "more_buy_wait": ("main" if ms["count"] > ss["count"] else "strict" if ss["count"] > ms["count"] else "equal")}
    return s


def date_state(rows):
    """п. 6.3 (порядок условий важен). n -- «покупать» и «ждать»; k -- у кого разница строго меньше -5,00 п.п. в год."""
    sel = [r for r in rows if r["group"] in (G_BUY, G_WAIT)]
    n = len(sel)
    k = sum(1 for r in sel if r.get("diff_pp") is not None and worse_than_fail_line(r))
    undefined = sum(1 for r in sel if r.get("diff_pp") is None)
    if n >= MIN_PAPERS and 2 * k > n:
        st = ST_FAIL
    elif undefined > 0:
        st = ST_INCOMPLETE
    elif n < MIN_PAPERS:
        st = ST_SILENT
    else:
        st = ST_OK
    return {"state": st, "n": n, "k": k, "undefined": undefined}


def overall_conclusion(states):
    """п. 6.4 (порядок условий важен)."""
    if ST_FAIL in states:
        return OV_FAIL
    if ST_INCOMPLETE in states:
        return OV_INCOMPLETE
    if all(s == ST_SILENT for s in states):
        return OV_SILENT_BOTH
    if ST_SILENT in states:
        return OV_ONE_SILENT
    return OV_OK


# ----------------------------------------------------------------------------- панель качества и исходы (раздел 7)

def _frac(x):
    return Fraction(repr(float(x)))


def margins_k3(c):
    """Операционные маржи по годам, вошедшим в К3 (те же условия, что у V.k3_operating_margin), точно, в Fraction. Новейший год первым."""
    out = []
    for o, r in zip(c["operating_income"][:5], c["revenue"][:5]):
        if V.num(o) and V.num(r) and r > 0:
            out.append(_frac(o) / _frac(r))
    return out


def median_exact(values):
    vs = sorted(values)
    n = len(vs)
    return vs[n // 2] if n % 2 else (vs[n // 2 - 1] + vs[n // 2]) / 2


SHORT_WHY = "не определено: мало истории"
MIN_YEARS_INDICATOR = 3      # К1-К3: нужны три года с числом (рабочий расчёт)
K_INPUTS = {"K1": ("operating_income", "assets", "current_liabilities"), "K2": ("revenue", "cost_of_revenue", "assets"), "K3": ("operating_income", "revenue")}


def is_absent(S, i):
    x = VAL.at(S.get("net_income"), i)                  # как в рабочем контексте: года без отчёта -- отказ ABSENT по чистой прибыли
    return V.is_ref(x) and x.get("refused") == "ABSENT"


def relabel_unread_as_short(panel, I, reports=None):
    """Рабочий расчёт пишет «мало истории», когда у К1-К3 меньше трёх лет с числом -- в том числе если отчёты БЫЛИ, а вход не прочитан (в рабочем контексте оба случая -- None).
    Здесь причина уточняется по входам: год с отчётом (не ABSENT), у которого хотя бы один вход -- отказ, считается непрочитанным. Числа не меняются, только слова причины."""
    if not isinstance(panel, dict):
        return
    S = I.get("series") or {}
    for k, keys in K_INPUTS.items():
        ind = panel.get(k)
        if not isinstance(ind, dict) or ind.get("why") != SHORT_WHY:
            continue
        def not_read(name, i):
            x = VAL.at(S.get(name), i)
            return V.is_ref(x) and x.get("refused") != "ABSENT"
        unread = sum(1 for i in range(5) if not is_absent(S, i) and any(not_read(x, i) for x in keys))
        if unread:
            ind["why"] = "не определено: вход не прочитан (лет с отчётом и непрочитанным входом: %d из 5; это не короткая история)" % unread
        else:
            have = sum(1 for i in range(5) if not any(V.is_ref(VAL.at(S.get(x), i)) for x in keys))
            ind["why"] = "%s (лет с числом по входам: %d из %d нужных%s%s)" % (
                SHORT_WHY, have, MIN_YEARS_INDICATOR, "; годовых отчётов найдено: %d" % reports if reports is not None else "",
                "; лет с числом достаточно, а причину рабочий расчёт не назвал" if have >= MIN_YEARS_INDICATOR else "")


def panel_for(ticker, facts, subs, book, exchange, source_errors):
    """п. 7.1: К1-К6 на PANEL_DATE по отчётам, поданным раньше этой даты (п. 3.3) + медиана операционной маржи по годам К3."""
    su = split_unknown_days(book, PANEL_DATE)
    attempt = {"ticker": ticker, "date": PANEL_DATE, "kind": "panel", "ok": True, "error": None}
    rec = {"ticker": ticker, "reports": None, "panel": None, "margin_median": None, "margins_years": 0, "why": None, "split_unknown": su}   # reports None = не удалось сосчитать (не 0)
    try:
        f = filter_facts(facts, PANEL_DATE)
        rec["reports"] = count_10k_reports(f)
        s = filter_submissions(subs, PANEL_DATE)
        I = G.build_inputs(ticker, PANEL_DATE, f, s, book_rows(book, PANEL_DATE) if book and not su else {}, exchange)
        _mark_exchange_not_requested(I, exchange)
        R = VAL.compute(I)
        rec["panel"] = (R.get("reference") or {}).get("panel")
        relabel_unread_as_short(rec["panel"], I, rec["reports"])
        if rec["panel"] is None:
            rec["why"] = "нет годовых отчётов, поданных раньше %s%s" % (PANEL_DATE, "; сбой источника: " + "; ".join(source_errors) if source_errors else "")
        else:
            ms = margins_k3(VAL._context(I))
            rec["margins_years"] = len(ms)
            if len(ms) >= 3:
                rec["margin_median"] = median_exact(ms)
    except Exception as e:
        attempt.update(ok=False, error="%s: %s" % (type(e).__name__, e), trace=traceback.format_exc()[-1500:])
        rec["why"] = "ошибка расчёта: %s" % attempt["error"]
    return rec, attempt


def flag_positive(values, what=None):
    """п. 7.2: «нет» -- хотя бы в одном году значение известно и не больше нуля; «да» -- известно и больше нуля во всех; иначе «не определено»
    (с причиной, если назван вход what: сколько лет из пяти не прочитано -- не определено без причины не печатается)."""
    if any(V.num(x) and x <= 0 for x in values):
        return NO
    if all(V.num(x) and x > 0 for x in values):
        return YES
    if what:
        return "%s: вход «%s» не прочитан за %d из %d лет" % (UNK, what, sum(1 for x in values if not V.num(x)), len(values))
    return UNK


def flag_margin(op5, rev5, median_2018):
    """п. 7.2: маржа сохранена: «да», если медиана пяти лет минус медиана на 2018 не меньше -5,00 п.п.; нужны маржи всех пяти лет и медиана."""
    if median_2018 is None or len(op5) != OUTCOME_PERIODS or len(rev5) != OUTCOME_PERIODS:
        return UNK, None
    if not all(V.num(o) and V.num(r) and r > 0 for o, r in zip(op5, rev5)):
        return UNK, None
    m5 = median_exact([_frac(o) / _frac(r) for o, r in zip(op5, rev5)])
    diff_pp = (m5 - median_2018) * 100
    return (YES if diff_pp >= MARGIN_KEEP_PP else NO), diff_pp


def outcome_ends(facts):
    """Концы годовых периодов в окне 7.2 (по чистой прибыли и выручке), новейший первым."""
    ends = set()
    for key in ("net_income", "revenue"):
        t = G.INPUT_TABLE[key]
        for tax, tag in t["tags"]:
            rows, _ = G.annual_rows(facts, tax, tag, t["unit"], t["kind"], END)
            ends.update(e for e in rows if OUTCOME_FROM <= e <= OUTCOME_TO)
    return sorted(ends, reverse=True)


def outcome_for(ticker, facts, median_2018):
    """п. 7.2: три признака исхода по отчётам, поданным раньше E (последняя версия значения)."""
    short = {"ticker": ticker, "periods": 0, "profit": "не определено: мало истории", "no_op_loss": "не определено: мало истории",
             "margin_kept": "не определено: мало истории", "margin_diff_pp": None}
    f = filter_facts(facts, END)
    if not isinstance(f, dict) or "facts" not in f:
        short.update(profit="не определено: нет данных", no_op_loss="не определено: нет данных", margin_kept="не определено: нет данных")
        return short
    ends = outcome_ends(f)
    short["periods"] = len(ends)
    if len(ends) < OUTCOME_PERIODS:
        w = "%s (периодов 2019–2023 найдено: %d из %d нужных)" % (SHORT_WHY, len(ends), OUTCOME_PERIODS)
        short.update(profit=w, no_op_loss=w, margin_kept=w)
        return short
    ends = ends[:OUTCOME_PERIODS]                  # пять новейших периодов окна (если их больше пяти -- толкование, см. отчёт)
    ni = VAL.vals(G.series(f, "net_income", ends, END))
    op = VAL.vals(G.series(f, "operating_income", ends, END))
    rv = VAL.vals(G.series(f, "revenue", ends, END))
    mk, d = flag_margin(op, rv, median_2018)
    if mk == UNK:
        if len(op) != OUTCOME_PERIODS or len(rv) != OUTCOME_PERIODS or not all(V.num(o) and V.num(r) and r > 0 for o, r in zip(op, rv)):
            bad_op, bad_rv = sum(1 for x in op if not V.num(x)), sum(1 for x in rv if not (V.num(x) and x > 0))
            mk = "%s: не прочитаны вход «операционная прибыль» (%d из %d лет) и вход «выручка» (%d из %d лет)" % (UNK, bad_op, len(op), bad_rv, len(rv))
        elif median_2018 is None:
            mk = "%s: нет медианы маржи на %s (К3 не определена)" % (UNK, PANEL_DATE)
    return {"ticker": ticker, "periods": len(ends), "ends": ends, "profit": flag_positive(ni, "чистая прибыль"),
            "no_op_loss": flag_positive(op, "операционная прибыль"), "margin_kept": mk,
            "margin_diff_pp": d, "net_income": ni, "op_income": op, "revenue": rv}


HEADLINES = (("K1", "К1 отдача на капитал, медиана", lambda p: p["K1"].get("median"), lambda p: p["K1"].get("why")),
             ("K2", "К2 валовая прибыль к активам, медиана", lambda p: p["K2"].get("median"), lambda p: p["K2"].get("why")),
             ("K3", "К3 наименьшая операционная маржа", lambda p: p["K3"].get("min"), lambda p: p["K3"].get("why")),
             ("K4", "К4 доля прибыли деньгами", lambda p: p["K4"].get("value"), lambda p: p["K4"].get("why")),
             ("K5", "К5 долг (лет потока; «чистого долга нет» -- словами)", lambda p: _k5_value(p["K5"]), lambda p: _k5_why(p["K5"])),
             ("K6", "К6 рост числа акций за 5 лет", lambda p: p["K6"].get("g5"), lambda p: "не определено: рост за 5 лет не определён"))


def _k5_value(k5):
    if k5.get("years") is not None:
        return k5["years"]
    if k5.get("undefined") or k5.get("cash_unread") or k5.get("flow_unread"):
        return None
    return k5["text"]


def _k5_why(k5):
    return k5.get("text")


def build_lists(panel_recs, outcomes):
    """пп. 7.3, 7.5: по каждому показателю три списка значений (три «да»; хотя бы одно «нет»; без «нет», но с «не определено») и отдельно -- компании
    с неопределённым показателем. Компании из п. 7.5 в списки не входят. Средние не печатаются."""
    excluded = []
    included = []
    for p in panel_recs:
        o = outcomes[p["ticker"]]
        if p["reports"] is None or p["reports"] < MIN_REPORTS_PANEL or o["periods"] < OUTCOME_PERIODS:
            excluded.append(p["ticker"])
        else:
            included.append(p)
    res = {"excluded_7_5": excluded, "indicators": {}}
    for key, title, val, why in HEADLINES:
        lists = {"all_yes": [], "any_no": [], "no_no_some_undefined": [], "indicator_undefined": []}
        for p in included:
            o = outcomes[p["ticker"]]
            if p["panel"] is None:
                lists["indicator_undefined"].append({"ticker": p["ticker"], "why": p["why"] or "нет данных"})
                continue
            v = val(p["panel"])
            if v is None:
                lists["indicator_undefined"].append({"ticker": p["ticker"], "why": why(p["panel"])})
                continue
            flags = [o["profit"], o["no_op_loss"], o["margin_kept"]]
            item = {"ticker": p["ticker"], "value": v}
            if all(x == YES for x in flags):
                lists["all_yes"].append(item)
            elif any(x == NO for x in flags):
                lists["any_no"].append(item)
            else:
                lists["no_no_some_undefined"].append(item)
        res["indicators"][key] = {"title": title, **lists}
    return res


# ----------------------------------------------------------------------------- источники (SEC, Tiingo)

class Fetched:
    def __init__(self, name, url, raw, error=None):
        self.name, self.url, self.raw, self.error = name, url, raw, error
        self.fetched_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        self.sha256 = _sha(raw) if raw is not None else None
        self.data = None
        if raw is not None and error is None:
            try:
                self.data = json.loads(raw.decode("utf-8"))
            except ValueError as e:
                self.error = "ответ не разобран как JSON: %s" % e


class RawSource:
    """Источник из сохранённых ответов запуска (папка с raw/ и fetch_manifest.json): сети нет, токенов не нужно. Время выгрузки и контрольные суммы
    берутся из описи; ответ, которого в папке нет, -- ошибка выгрузки с причиной (не пустой ответ и не подстановка)."""

    def __init__(self, folder):
        self.folder = folder
        mp = os.path.join(folder, "fetch_manifest.json")
        if not os.path.isfile(mp):
            raise NamedRefusal("RAW_MANIFEST_MISSING", "в %s нет fetch_manifest.json: воспроизводить нечего" % folder)
        with open(mp, encoding="utf-8") as fh:
            self.manifest = {f["name"]: f for f in json.load(fh).get("fetched", [])}
        self.log = []

    def fetch(self, kind, key):
        name = {"sec_facts": "sec_facts_%s", "sec_subs": "sec_subs_%s", "sec_subs_page": "sec_subs_page_%s", "sec_tickers": "sec_tickers",
                "tiingo_prices": "tiingo_prices_%s", "tiingo_meta": "tiingo_meta_%s"}[kind]
        name = name % key if "%s" in name else name
        rec, path = self.manifest.get(name), os.path.join(self.folder, "raw", name + ".json")
        if rec is None or not os.path.isfile(path):
            f = Fetched(name, "raw://" + name, None, rec["error"] if rec and rec.get("error") else "в сохранённых ответах нет %s" % name)
        else:
            with open(path, "rb") as fh:
                raw = fh.read()
            problem = (("RAW_NO_CHECKSUM: в описи нет контрольной суммы сохранённого ответа %s: подмену проверить нельзя, файл не используется" % name)
                       if not rec.get("sha256") else
                       ("RAW_CHECKSUM_MISMATCH: контрольная сумма сохранённого ответа %s не совпадает с описью: файл не используется" % name)
                       if _sha(raw) != rec["sha256"] else None)
            if problem and (name == "tiingo_prices_%s" % BENCH or name.startswith("sec_subs")):
                raise NamedRefusal(problem.split(":")[0], "прогон остановлен (бенчмарк или список подач): " + problem.split(": ", 1)[1])
            if problem:
                f = Fetched(name, rec.get("url") or "raw://" + name, None, problem)
            else:
                f = Fetched(name, rec.get("url") or "raw://" + name, raw, rec.get("error"))
        if rec and rec.get("fetched_at"):
            f.fetched_at = rec["fetched_at"]
        self.log.append(f)
        return f


RATE_LIMIT_EXTRA_SECONDS = 90
RATE_LIMIT_AGAIN = "лимит источника цен исчерпан повторно"


class LiveSource:
    """Живые источники. User-Agent SEC -- только из env SEC_USER_AGENT; токен Tiingo -- из env TIINGO_TOKEN (в журнал не попадает)."""

    def __init__(self, sec_ua=None, token=None, pause=0.25, tiingo_max=None, clock=None, sleep=None):
        self.sec_ua = sec_ua if sec_ua is not None else os.environ.get("SEC_USER_AGENT", "")
        self.token = token if token is not None else os.environ.get("TIINGO_TOKEN", "")
        if not self.sec_ua.strip():
            raise NamedRefusal("NO_SEC_USER_AGENT", "не задан env SEC_USER_AGENT (с контактным адресом, правило честного доступа SEC): выдумывать нельзя")
        if not self.token.strip():
            raise NamedRefusal("NO_TIINGO_TOKEN", "не задан env TIINGO_TOKEN")
        self.pause, self.log = pause, []
        self.tiingo_max, self.tiingo_calls = tiingo_max, 0       # лимит обращений к Tiingo: с лимитом -- одна попытка, без повторов при отказе
        self.clock, self.sleep = clock, sleep                    # подменяемые часы (-> datetime UTC) и сон (секунды); None -- настоящие
        self.rate_waits = []                                     # ожидания сброса часового предела источника цен: не больше одного за запуск

    def _now(self):
        return self.clock() if self.clock else dt.datetime.now(dt.timezone.utc)

    def _sleep(self, sec):
        (self.sleep or time.sleep)(sec)

    def _wait_for_price_limit(self, name):
        """Первый HTTP 429 Tiingo за запуск (обычный режим): ждать до начала следующего часа UTC плюс 90 секунд. Запись -- в self.rate_waits."""
        now = self._now()
        until = now.replace(minute=0, second=0, microsecond=0) + dt.timedelta(hours=1, seconds=RATE_LIMIT_EXTRA_SECONDS)
        print("лимит источника цен: жду до %s UTC" % until.strftime("%H:%M"), flush=True)
        self._sleep((until - now).total_seconds())
        self.rate_waits.append({"started": now.isoformat(timespec="seconds"), "ended": self._now().isoformat(timespec="seconds"),
                                "until": until.isoformat(timespec="seconds"), "request": name, "tiingo_request_number": self.tiingo_calls})

    def _get(self, name, url, headers, secret=None):
        err, raw = None, None
        tiingo = "api.tiingo.com" in url
        if tiingo and self.tiingo_max is not None and self.tiingo_calls >= self.tiingo_max:
            f = Fetched(name, url.replace(secret, "***") if secret else url, None, "лимит обращений к Tiingo (%d) исчерпан: запрос не отправлялся" % self.tiingo_max)
            self.log.append(f)
            return f
        attempts, i = (1 if (tiingo and self.tiingo_max is not None) else 3), 0
        while i < attempts:
            if tiingo:
                self.tiingo_calls += 1
            try:
                self._sleep(self.pause)
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=60) as r:
                    raw = r.read()
                err = None
                break
            except Exception as e:
                err = str(e)[:200].replace(secret or "\0", "***")
                if tiingo and self.tiingo_max is None and isinstance(e, urllib.error.HTTPError) and e.code == 429:
                    if self.rate_waits:                       # ожидание за запуск уже было: сбой запроса, второго ожидания нет, три попытки не тратятся
                        err = RATE_LIMIT_AGAIN
                        break
                    self._wait_for_price_limit(name)
                    continue                                  # тот же запрос; попытка не потрачена
                self._sleep(1 + i)
                i += 1
        shown = url.replace(secret, "***") if secret else url
        f = Fetched(name, shown, raw, err)
        self.log.append(f)
        return f

    def fetch(self, kind, key):
        if kind == "sec_facts":
            return self._get("sec_facts_%s" % key, "https://data.sec.gov/api/xbrl/companyfacts/CIK%010d.json" % int(key), {"User-Agent": self.sec_ua})
        if kind == "sec_subs":
            return self._get("sec_subs_%s" % key, "https://data.sec.gov/submissions/CIK%010d.json" % int(key), {"User-Agent": self.sec_ua})
        if kind == "sec_subs_page":
            return self._get("sec_subs_page_%s" % key, "https://data.sec.gov/submissions/%s" % key, {"User-Agent": self.sec_ua})
        if kind == "sec_tickers":
            return self._get("sec_tickers", "https://www.sec.gov/files/company_tickers.json", {"User-Agent": self.sec_ua})
        if kind == "tiingo_prices":
            url = "https://api.tiingo.com/tiingo/daily/%s/prices?startDate=%s&endDate=%s&token=%s" % (key, TIINGO_START, END, self.token)
            return self._get("tiingo_prices_%s" % key, url, {"User-Agent": "Consilium valuation history"}, self.token)
        if kind == "tiingo_meta":
            return self._get("tiingo_meta_%s" % key, "https://api.tiingo.com/tiingo/daily/%s?token=%s" % (key, self.token),
                             {"User-Agent": "Consilium valuation history"}, self.token)
        raise ValueError(kind)


def load_company(src, cik, tiingo, benchmark=False):
    """Все выгрузки по одной компании: -> dict(facts, subs, book, exchange, errors, fetched)."""
    out = {"facts": None, "subs": None, "book": None, "exchange": None, "errors": [], "fetched": []}

    def get(kind, key):
        f = src.fetch(kind, key)
        out["fetched"].append(f)
        if f.error or f.data is None:
            out["errors"].append("%s: %s" % (f.name, f.error or "пустой ответ"))
            return None
        return f.data
    out["facts"] = get("sec_facts", cik) if cik else None
    main = get("sec_subs", cik) if cik else None
    pages = []
    for p in ((main or {}).get("filings") or {}).get("files") or []:
        pages.append(get("sec_subs_page", p.get("name")))
    out["subs"] = merge_submission_pages(main, [p for p in pages if p is not None]) if main is not None else None
    bad = submissions_shape_problem(out["subs"])
    if bad:                                       # отказ по компании: список подач не используется, причина попадает в строки и в «Отклонения»
        out["errors"].append("sec_subs_%s: %s" % (cik, bad))
        out["subs"] = None
    prices = get("tiingo_prices", tiingo) if tiingo else None
    out["book"] = parse_prices(prices) if prices is not None else None
    # биржа нужна только для валюты цены: бенчмарку она не нужна, а компании без цены на D1, D2 и дату панели -- тоже (группа 1 и так без цены)
    need_exchange = bool(tiingo) and not benchmark and bool(out["book"]) and any(d in out["book"] for d in (D1, D2, PANEL_DATE))
    meta = get("tiingo_meta", tiingo) if need_exchange else None
    # None = биржа НЕ запрашивалась (не «пустая строка»); "" = запрошена, ответ без кода биржи
    out["exchange"] = ((meta or {}).get("exchangeCode") or "").strip() if need_exchange else None
    return out


# ----------------------------------------------------------------------------- запуск

def run_check(src, companies, tickers=TICKERS, out=None, extra_fetched=()):
    """Полный прогон: -> результат (JSON-вид), список выгрузок. companies: {тикер: {cik, tiingo, share_class}}.
    Сначала сохранить, потом считать (п. 3.6): если задана папка out, сырые ответы, время выгрузки и контрольные суммы пишутся на диск СРАЗУ после выгрузки,
    до assemble; любой сбой расчёта выгруженного не теряет."""
    data, fetched = {}, list(extra_fetched)
    for t in tickers:
        data[t] = load_company(src, companies[t]["cik"], companies[t]["tiingo"])
        fetched += data[t]["fetched"]
    voo = load_company(src, None, BENCH, benchmark=True)
    fetched += voo["fetched"]
    if out:
        write_raw(out, fetched)
    books = {t: data[t]["book"] or {} for t in tickers}
    books[BENCH] = voo["book"] or {}
    return assemble(data, books, voo["errors"], tickers), fetched


def assemble(data, books, bench_errors=(), tickers=TICKERS):
    attempts, inputs, dates = [], {}, {}
    for D in (D1, D2):
        rows = []
        for t in tickers:
            d = data[t]
            row, I, att = compute_cell(t, D, d["facts"], d["subs"], d["book"], d["exchange"], d["errors"])
            rows.append(row)
            attempts.append(att)
            inputs["%s_%s" % (t, D)] = I
        voo = attach_returns(rows, books, D, END, BENCH)
        dates[D] = {"rows": rows, "voo": voo, "summary": date_summary(rows, voo["days"], voo["G"]), "state": date_state(rows)}
    panel, outcomes = [], {}
    for t in tickers:
        d = data[t]
        rec, att = panel_for(t, d["facts"], d["subs"], d["book"], d["exchange"], d["errors"])
        panel.append(rec)
        attempts.append(att)
        try:
            outcomes[t] = outcome_for(t, d["facts"], rec["margin_median"])
        except Exception as e:                    # ошибка кода в исходе одной компании: именованная ошибка этой строки, остальные считаются
            err = "%s: %s" % (type(e).__name__, e)
            attempts.append({"ticker": t, "date": OUTCOME_TO, "kind": "outcome", "ok": False, "error": err, "trace": traceback.format_exc()[-1500:]})
            why = "не определено: %s" % CALC_ERROR_REASON
            outcomes[t] = {"ticker": t, "periods": 0, "profit": why, "no_op_loss": why, "margin_kept": why, "margin_diff_pp": None, "calc_error": True}
    states = [dates[D]["state"]["state"] for D in (D1, D2)]
    deviations = []
    for t in tickers:
        deviations += ["%s: %s" % (t, e) for e in data[t]["errors"]]
    deviations += ["%s: %s" % (BENCH, e) for e in bench_errors]
    deviations += ["%s на %s: %s" % (a["ticker"], a["date"], a["error"]) for a in attempts if not a["ok"]]
    for D in (D1, D2):
        for r in dates[D]["rows"]:
            if r.get("has_10k_unknown"):
                deviations.append("%s на %s: %s (группа 1, п. 4.3)" % (r["ticker"], D, NO_10K_UNKNOWN))
        for r in dates[D]["rows"]:
            if r.get("split_unknown"):
                deviations.append("%s на %s: %s (группа 1)" % (r["ticker"], D, SPLIT_UNKNOWN % r["split_unknown"]))
    for p in panel:                              # панель 31.12.2018: неизвестный splitFactor -- там же, где на D1 и D2
        if p.get("split_unknown"):
            deviations.append("%s на %s: %s (панель)" % (p["ticker"], PANEL_DATE, SPLIT_UNKNOWN % p["split_unknown"]))
    for r in dates[D1]["rows"]:                  # записи без даты подачи не используются, но считаются (по компании; от D не зависят)
        if r["undated"] and (r["undated"]["facts"] or r["undated"]["subs"]):
            deviations.append("%s: записей без даты подачи не использовано: показателей SEC %d, документов в списке подач %d" % (
                r["ticker"], r["undated"]["facts"], r["undated"]["subs"]))
    calc_errors = sum(1 for a in attempts if not a["ok"])
    return {"basis": {"sic": SIC_BASIS, "exchange": EXCHANGE_BASIS}, "locks": {"addendum1": addendum_state(), "addendum2": addendum2_state()},
            "calc_errors": calc_errors, "provisional": calc_errors > 0,
            "dates": dates, "overall": overall_conclusion(states), "states": states, "panel": panel, "outcomes": outcomes,
            "lists": build_lists(panel, outcomes), "attempts": attempts, "deviations": deviations, "_inputs": inputs}


# ----------------------------------------------------------------------------- отчёт для человека (пп. 5.1-5.5, 7.3, 8.1)

def ru(x, nd=2):
    return ("%.*f" % (nd, x)).replace(".", ",") if V.num(x) else "—"


def pc(x):
    return ru(x * 100) + " %" if V.num(x) else "не определена"


def pp(x):
    return ru(x) if V.num(x) else "не определена"


def _stats_line(name, st, n_days):
    if st["count"] == 0:
        return "- %s: бумаг нет" % name
    base = "- %s: бумаг %d (с определённой доходностью %d); обогнали VOO %d, отстали %d" % (name, st["count"], st["defined"], st["outperformed"], st["lagged"])
    if st["stats_printed"]:
        return base + "; медиана разницы %s п.п. (по %d бумагам); набор «поровну»: R %s, в год %s, разница с VOO %s п.п. (по %d бумагам)" % (
            pp(st["median_diff_pp"]), st["defined"], pc(st["set_R"]), pc(st["set_G"]), pp(st["set_diff_pp"]), st["defined"])
    return base + "; бумаг с определённой доходностью меньше %d -- медиана и набор не печатаются; бумаги: %s" % (MIN_PAPERS, ", ".join(st["tickers"]) or "—")


def list_value_text(key, v):
    """Значение показателя в списках п. 7.3. К5 -- годы потока, не доля: в процентах он выглядел как «484,94 %». Не число -- слова как есть."""
    if not V.num(v):
        return v
    return "%s лет потока" % ru(v) if key == "K5" else pc(v)


def rulers_winner_text(rulers):
    """п. 6.6: какая линейка дала больше бумаг в группах «покупать» и «ждать». 0 и 0 -- не «поровну», а «ни одна»."""
    if rulers["more_buy_wait"] == "equal" and not rulers["main"]["papers"] and not rulers["strict"]["papers"]:
        return "ни одна (в обеих линейках таких бумаг нет)"
    return {"main": "основная", "strict": "строгая", "equal": "поровну"}[rulers["more_buy_wait"]]


NO_BLOCK = "блок проверок не получен"
NOT_DEFINED = "не определено"         # слово для «не известно»; «нет» печатается прочерком, и только оно
FLAG_NOT_DEFINED = "не определён"      # признак 1.4 в третьем состоянии
NOT_RECORDED = "не записано"
STATE_NOT_RECORDED = "состояние проверки не записано в выходе расчёта"
RATIO_12 = "число акций расчёта / сумма по обложке"
RATIO_13 = "расчётная прибыль на акцию / напечатанная"


def ru_n(x, nd=2):
    """Число раздела: нечисло -- слово «не определено», не прочерк (прочерк раздела значит только «нет»). Общий ru таблиц п. 5.1 и раздела 6 не меняется."""
    return ru(x, nd) if V.num(x) else NOT_DEFINED


def _state_ru(st):
    return V.STATE_RU[st] if st in V.STATE_RU else STATE_NOT_RECORDED


def _cell_sc(sc, row):
    """Клетка -> словарь слов раздела «Проверки числа акций» из блока shares_check рабочего расчёта (своих проверок здесь нет, только чтение блока).
    Отсутствие не равно «нет»: «нет» -- прочерк; «не определено», «не записано», «не принято» -- словами."""
    if row.get("calc_error") or not isinstance(sc, dict):
        why = (row.get("reasons") or [{}])[0].get("reason") if row.get("calc_error") else NO_BLOCK
        return {"c12": "не выполнялась: " + (why or NO_BLOCK), "c13": "не выполнялась", "c14": FLAG_NOT_DEFINED, "early": NOT_DEFINED, "stop": why or NO_BLOCK}
    if sc.get("accepted") is not True:
        w = "дополнение 2 не принято" if sc.get("accepted") is False else "признак принятия дополнения 2 %s" % NOT_RECORDED
        return {"c12": "не выполнялась: " + w, "c13": "не выполнялась: " + w, "c14": FLAG_NOT_DEFINED, "early": NOT_DEFINED,
                "stop": "не определена: %s" % w}
    if not sc.get("applies"):
        why = row.get("shares_stop_before") or "причина остановки в выходе не записана"
        return {"c12": "не выполнялась", "c13": "не выполнялась", "c14": FLAG_NOT_DEFINED, "early": NOT_DEFINED, "stop": "остановлена до проверок: %s" % why}
    if sc.get("unread"):
        why = (sc.get("stop") or {}).get("reason") or "причина не записана"
        return {"c12": "не выполнена", "c13": "не выполнена", "c14": FLAG_NOT_DEFINED, "early": NOT_DEFINED,
                "stop": "остановлена проверкой 1.1 (число акций не прочитано): %s" % why}
    ck, ek, pf = sc.get("cover") or {}, sc.get("printed_eps") or {}, sc.get("proportion") or {}
    src = "источник: %s" % ({"instance": "экземпляр отчёта", "companyfacts_fallback": "сводные данные SEC"}.get(ck.get("source_kind"), "не назван"))
    doc = "документ %s, подан %s" % (ck.get("doc_accn") or "не назван", ck.get("doc_filed") or FILED_UNREAD)
    if ck.get("ratio") is not None:
        c12 = "%s: отношение (%s) %s; %s; %s" % (_state_ru(ck.get("state")), RATIO_12, ru_n(ck["ratio"], 4), doc, src)
    else:
        c12 = "%s: %s; %s; %s" % (_state_ru(ck.get("state")), (ck.get("refusal") or {}).get("reason") or ck.get("why_text") or "обложка не прочитана", doc, src)
    yrs = []
    for y in ek.get("years") or []:
        e = (y.get("end") or "?")[:4]
        if y.get("checked"):
            t = "%s, отношение (%s) %s; напечатанная %s в единице %s" % ("пройден" if y.get("ok") else "не пройден", RATIO_13, ru_n(y.get("ratio"), 4),
                                                                        ru_n(y.get("printed"), 4), y.get("printed_unit") or "не названа")
        else:
            t = "не проверен: %s" % (y.get("why") or "причина не записана")
        yrs.append("%s — %s" % (e, t))
    c13 = "%s (%s)" % (_state_ru(ek.get("state")), "; ".join(yrs) or "лет нет")
    fired = pf.get("fired")
    c14 = "сработал" if fired is True else "не сработал" if fired is False else "%s%s" % (FLAG_NOT_DEFINED, " (нет: %s)" % ", ".join(pf["undefined"]) if pf.get("undefined") else "")
    ew = sorted({(x.get("fy_end") or "?")[:4] for x in sc.get("early_unread") or []})
    stop = (sc.get("stop") or {}).get("reason")
    return {"c12": c12, "c13": c13, "c14": c14, "early": ("годы: " + ", ".join(ew)) if ew else "—", "stop": ("остановлен после проверок: %s" % stop) if stop else "—"}


def _lock_text(name, lk):
    if not isinstance(lk, dict) or not isinstance(lk.get("accepted"), bool):
        return "%s: не записано" % name
    return "%s: %s" % (name, "принято (sha256 %s)" % lk.get("sha256") if lk["accepted"] else "не принято")


def shares_section(res):
    """Раздел отчёта «Проверки числа акций (дополнение 2) по клеткам» (заявка #877, А.1): по клетке компания × дата -- 1.2, 1.3, признак 1.4,
    предупреждение об укороченной истории, остановка до проверок. Читает блок shares_check из строки; формат таблиц п. 5.1 и раздела 6 не меняет."""
    lk = res.get("locks") or {}
    L = ["## Проверки числа акций (дополнение 2) по клеткам", "",
         "Замок: %s; %s." % (_lock_text("дополнение 1", lk.get("addendum1")), _lock_text("дополнение 2", lk.get("addendum2"))),
         "Обложка и напечатанная прибыль на акцию -- только из 10-K, поданного строго раньше D (п. 3.3 порядка); нет подходящего документа -- «не выполнена».",
         "В столбцах «Укороченная история» и «Остановка» прочерк означает только «нет»; «не определено» и «не определена» -- нет данных, чтобы сказать «нет».", "",
         "| Компания | Дата | Проверка 1.2 (обложка) | Проверка 1.3 (напечатанная прибыль на акцию) | Признак 1.4 | Укороченная история | Остановка |", "|---|---|---|---|---|---|---|"]
    for D in (D1, D2):
        for r in res["dates"][D]["rows"]:
            c = _cell_sc(r.get("shares_check"), r)
            L.append("| %s | %s | %s |" % (r["ticker"], D, " | ".join(c[k].replace("|", "/").replace("\n", " ") for k in ("c12", "c13", "c14", "early", "stop"))))
    return L + [""]


def render_report(res, meta, probe=False):
    # решение архитектора (#760, п. 7): в пробе нет ни баннера, ни блока «ДЛЯ ОПЕРАТОРА» (это не отчёт проверки); заголовок называет пробу сам
    L = [] if probe else ["## ДЛЯ ОПЕРАТОРА",
         "- Что меняется: ничего в правилах — это отчёт исторической проверки правил оценки по заранее записанному порядку.",
         "- Тип: ЗАКОН (отчёт проверки; от вывода зависит, включать ли сообщения «покупать» в Telegram) — прочитать «Вывод» ниже.",
         "- Риск, если слить с ошибкой: неверный вывод повлияет на решение о сообщениях «покупать»; проверяют два внешних рецензента (п. 8.1).", ""]
    L += ["# REPORT — %s (редакция 4)" % ("проба формата на компаниях вне списка" if probe else "проверка правил оценки на истории"), "",
         "Основания данных: %s; %s." % (res["basis"]["sic"], res["basis"]["exchange"]), "",
         "## Вывод (раздел 6 порядка), простыми словами", ""]
    if res.get("provisional"):
        L += ["**%s** (попыток расчёта с ошибкой кода: %d)." % (PROVISIONAL, res["calc_errors"]), ""]
    L += ["**%s.**" % (res["overall"][:1].upper() + res["overall"][1:]), NOT_CONFIRMATION,
         TELEGRAM_RULE.get(res["overall"], TELEGRAM_OTHER), ""]
    for D, st in zip((D1, D2), res["states"]):
        s = res["dates"][D]["state"]
        L.append("- Дата %s: **%s** (бумаг с ответами «Покупать» и «Ждать»: %d; из них отстали от VOO больше чем на 5,00 п.п. в год: %d; без определённой доходности: %d)" % (
            D, STATE_RU[st], s["n"], s["k"], s["undefined"]))
    L += ["", "Две даты между собой не складываются" + ("" if probe else "; список из %d компаний составлен сегодня и состоит из выживших (пп. 1.2, 2.3)" % len(res["dates"][D1]["rows"])) + ".", ""]
    for D in (D1, D2):
        d = res["dates"][D]
        S, voo = d["summary"], d["voo"]
        L += ["## Дата %s (до конечной даты %s: %d дней)" % (D, END, voo["days"]), "",
              "VOO: R %s, в год %s. Источник цен: Tiingo (поля и их происхождение — в разделе «Поправки источника цен»)." % (pc(voo["R"]), pc(voo["G"])), "",
              "### Таблица всех %d компаний (п. 5.1)" % len(d["rows"]), "",
              "| Компания | Группа | Причины | Цена на D | Оценка | Цена покупки | Строгая оценка | Строгий ответ | R | G | G VOO | Разница, п.п. |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in d["rows"]:
            L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                r["ticker"], GROUP_RU[r["group"]] + (" [ошибка расчёта]" if r.get("calc_error") else ""),
                "; ".join(["%s: %s" % (GROUP_RU[x["group"]], x["reason"]) for x in r["reasons"]] + ["примечание: %s" % n for n in (r.get("notes") or [])]) or "—",
                ru(r["price"]), ru(r["value"]), ru(r["buy_price"]), ru(r["strict_value"]),
                (STRICT_RU[r["strict_answer"]] + (" (%s)" % r["strict_reason"] if r.get("strict_reason") else "")) if r.get("strict_answer") else "—",
                pc(r["R"]) if r["R"] is not None else "не определена (%s)" % r["return_undefined_reason"], pc(r["G"]), pc(voo["G"]), pp(r["diff_pp"])))
        L += ["", "### Сводка (п. 5.2)", "", "Число компаний по группам: " + "; ".join(
            "%s — %d%s" % (GROUP_RU[g], S["counts"][g], (" (из них ошибка расчёта: %d — отдельная графа, не содержательное «не рассчитано»)" % S["calc_errors"])
                           if g == G_NC else "") for g in GROUPS), ""]
        L += [_stats_line(GROUP_RU[g], S["main"][g], voo["days"]) for g in ANSWER_GROUPS]
        L += [_stats_line("Покупать + Ждать (для состояния даты)", S["main"]["BUY+WAIT"], voo["days"]), "",
              "**Строгая линейка** (отдельное сопоставление, вывода раздела 6 не меняет): " + "; ".join(
                  "%s — %d" % (STRICT_RU[a], S["strict_counts"][a]) for a in ANSWER_GROUPS + (UNDEF,))]
        L += [_stats_line("строго: " + GROUP_RU[g], S["strict"][g], voo["days"]) for g in ANSWER_GROUPS]
        L += [_stats_line("строго: Покупать + Ждать", S["strict"]["BUY+WAIT"], voo["days"]), "",
              "Только «Покупать» (п. 6.2, без вывода): " + _stats_line("Покупать", S["main"][G_BUY], voo["days"])[2:], "",
              "### Упущенные (п. 5.3)", "", "Компаний с ответом «Не покупать», которые обогнали VOO: %d. Три с наибольшей разницей: %s. Провалом не считаются (п. 6.5)." % (
                  S["missed"]["count"], ", ".join("%s (%s п.п.)" % (x["ticker"], pp(x["diff_pp"])) for x in S["missed"]["top3"]) or "—"), "",
              "### Две линейки (п. 6.6)", "",
              "Больше бумаг в группах «Покупать» и «Ждать» дала линейка: %s. Основная: бумаг %d, отстали от VOO %d из %d с определённой доходностью. "
              "Строгая: бумаг %d, отстали %d из %d. Вывод «какая линейка лучше» не делается: решение за оператором (п. 7.5 закона)." % (
                  rulers_winner_text(S["rulers"]),
                  S["rulers"]["main"]["papers"], S["rulers"]["main"]["lagged"], S["rulers"]["main"]["defined"],
                  S["rulers"]["strict"]["papers"], S["rulers"]["strict"]["lagged"], S["rulers"]["strict"]["defined"]), ""]
    L += shares_section(res)
    L += ["## Поправки источника цен (п. 4.4)", "",
          "- Поля ответа Tiingo, которые читает инструмент: `adjClose` (доходность считается по нему), `close` (цена на дату D), `splitFactor` (проверка: неизвестный коэффициент "
          "сплита — отдельная причина, не единица). Поле `divCash` не читается.",
          "- Инструмент поправки НЕ пересчитывает: берёт `adjClose` и `splitFactor` как отданы источником.",
          "- " + PRICE_METHOD_NOT_RECEIVED + " Сами поля и их значения — из ответов Tiingo (папка raw/, контрольные суммы в run_info.json).",
          "- Дата выгрузки цен: %s." % (meta.get("price_fetched") or "не записана"), "",
          "## Панель качества на %s и исходы 2019–2023 (раздел 7)" % PANEL_DATE, "",
          "| Компания | отчётов | К1 | К2 (последний / медиана) | К3 (мин / макс / лет с убытком) | К4 | К5 | К6 (за год / за 5 лет) | Предупреждения | Прибыльность | Без операционных убытков | Маржа сохранена |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for p in res["panel"]:
        o, P = res["outcomes"][p["ticker"]], p["panel"]
        if P is None:
            L.append("| %s | %s | %s | | | | | | | %s | %s | %s |" % (p["ticker"], "не определено" if p["reports"] is None else p["reports"], p["why"], o["profit"], o["no_op_loss"], o["margin_kept"]))
            continue
        k2l = (P["K2"].get("last") or {}).get("value")
        k2 = "%s / %s" % (pc(k2l), pc(P["K2"].get("median"))) if P["K2"].get("median") is not None else (P["K2"].get("why") or "не определено: причина не названа")
        L.append("| %s | %d | %s | %s | %s / %s / %s | %s | %s | %s / %s | %s | %s | %s | %s |" % (
            p["ticker"], p["reports"], pc(P["K1"].get("median")) if P["K1"].get("median") is not None else P["K1"].get("why"),
            k2, pc(P["K3"].get("min")), pc(P["K3"].get("max")),
            P["K3"].get("loss_years") if P["K3"].get("loss_years") is not None else P["K3"].get("why"),
            pc(P["K4"].get("value")) if P["K4"].get("value") is not None else P["K4"].get("why"), P["K5"]["text"],
            pc(P["K6"].get("last_year")), pc(P["K6"].get("g5")), "; ".join(P["warnings"] + (["в списки п. 7.3 не входит (п. 7.5)"] if p["ticker"] in res["lists"]["excluded_7_5"] and o["periods"] >= OUTCOME_PERIODS else [])) or "—",
            o["profit"], o["no_op_loss"], o["margin_kept"]))
    ex = res["lists"]["excluded_7_5"]
    L += ["", "Компаний вне списков и предположений (п. 7.5: нет трёх годовых отчётов на %s или пяти периодов в 2019–2023): %d (%s)." % (
        PANEL_DATE, len(ex), ", ".join(ex) or "—"), ""]
    for key, ind in res["lists"]["indicators"].items():
        fmt = lambda xs: ", ".join("%s %s" % (x["ticker"], list_value_text(key, x["value"])) for x in sorted(
            xs, key=lambda x: x["ticker"])) or "—"
        L += ["### %s" % ind["title"], "- у компаний с тремя «да»: %s" % fmt(ind["all_yes"]), "- у компаний хотя бы с одним «нет»: %s" % fmt(ind["any_no"]),
              "- без «нет», но с «не определено»: %s" % fmt(ind["no_no_some_undefined"]),
              "- показатель не определён: %s" % ("; ".join("%s (%s)" % (x["ticker"], x["why"]) for x in ind["indicator_undefined"]) or "—"), ""]
    L += ["### Предположения о порогах (п. 7.4) — получено после просмотра данных",
          "Код предположений о порогах не формулирует. Порогами закона они не становятся: порог можно утвердить только после проверки на заранее записанном наборе "
          "других компаний или других лет.", "", "## Воспроизводимость (п. 3.6)", "",
          "- Хеш коммита: %s; файл закрепления sha256: %s; таблица показателей sha256: %s (версия %s)" % (
              meta.get("commit") or NOT_RECORDED_PROBE if probe else meta.get("commit"), meta.get("pin_sha256") or NOT_RECORDED_PROBE if probe else meta.get("pin_sha256"),
              meta.get("table_sha256"), meta.get("table_version")),
          "- Время запуска: %s; Python %s; зависимости: %s" % (meta.get("started"), meta.get("python"), (
              ", ".join(meta.get("dependencies") or []) or NOT_RECORDED_PROBE) if probe else (", ".join(meta.get("dependencies") or []) or "только стандартная библиотека")),
          "- Выгрузок: %d (контрольные суммы -- в run_info.json, сами ответы -- в папке raw/)" % meta.get("fetch_count", 0)]
    for w in meta.get("price_limit_waits") or []:
        L.append("- Ожидание сброса часового предела источника цен: с %s до %s (UTC), на запросе %s (обращение к Tiingo № %s за запуск); тот же запрос повторён после ожидания. "
                 "Это не отклонение по п. 8.3: входы не меняются." % (w["started"], w["ended"], w["request"], w["tiingo_request_number"]))
    L += ["",
          "### Все попытки расчёта (в т. ч. с ошибкой)", "", "| Бумага | Дата | Вид | Результат |", "|---|---|---|---|"]
    L += ["| %s | %s | %s | %s |" % (a["ticker"], a["date"], a["kind"], "ок" if a["ok"] else "ОШИБКА: %s" % a["error"]) for a in res["attempts"]]
    L += ["", "## Команды", "", "```", "python3 tools/valuation_history.py --make-pin      # печатает файл закрепления (ничего не пишет)",
          "python3 tools/valuation_history.py run --out <папка запуска>", "python3 run_tests.py && python3 tools/mutation_probe.py   # в CONSILIUM_REPO_v4_2_83", "```", "",
          "## Отклонения (п. 8.3)", ""]
    L += (["- " + d for d in res["deviations"]] or ["- отклонений от порядка нет"]) + ["", "## Толкования исполнителя (порядок в этих местах молчит)", ""]
    L += ["- " + t for t in INTERPRETATIONS]
    return "\n".join(L) + "\n"


PRICE_METHOD_NOT_RECEIVED = "Описание метода поправок у источника не получено; используются поля adjClose, close, splitFactor как есть."
WATCHLIST_FILE = "config/watchlist.csv"


INTERPRETATIONS = (
    "Правило «поданы строго раньше D» (п. 3.3) реализовано фильтром входных данных перед вызовом рабочего расчёта; рабочие модули не менялись.",
    "Отраслевой код SIC берётся из сведений SEC на день выгрузки (истории кода SIC источник не даёт).",
    "Компании, у которых движок не выбран по другой причине (код SIC не определён, прибыль не прочитана, мало истории прибыли), отнесены к группе 4 «Не рассчитано» с причиной «движок не выбран».",
    "Порог «меньше 3 бумаг» (п. 5.4) применяется к числу бумаг с определённой доходностью: по ним получены медиана и набор «поровну».",
    "Если в окне 2019–2023 найдено больше пяти годовых периодов (52/53-недельные годы), берутся пять новейших.",
    "«Нет трёх поданных годовых отчётов» (п. 7.5) -- меньше трёх разных номеров документов 10-K, поданных раньше %s." % PANEL_DATE,
    "Строгий ответ: сначала проверяется строгая оценка, затем рост (в порядке перечисления в п. 4.6).",
    "Одно значение на показатель в списках п. 7.3: К1, К2 -- медиана; К3 -- наименьшая маржа; К4 -- значение; К5 -- число лет потока; К6 -- рост числа акций за 5 лет.",
)


# ----------------------------------------------------------------------------- вывод на диск и командная строка

def write_raw(out, fetched):
    """Сырые ответы и опись выгрузок (время, контрольные суммы) -> папка запуска. -> список записей описи."""
    os.makedirs(os.path.join(out, "raw"), exist_ok=True)
    files = []
    for f in fetched:
        if f.raw is not None:
            with open(os.path.join(out, "raw", f.name + ".json"), "wb") as fh:
                fh.write(f.raw)
        files.append({"name": f.name, "url": f.url, "fetched_at": f.fetched_at, "sha256": f.sha256, "error": f.error, "bytes": len(f.raw) if f.raw else 0})
    with open(os.path.join(out, "fetch_manifest.json"), "w", encoding="utf-8") as fh:
        json.dump({"fetched": files, "saved_before_calculation": True}, fh, ensure_ascii=False, indent=1)
    return files


def write_run(out, res, fetched, meta, probe=False):
    os.makedirs(os.path.join(out, "inputs"), exist_ok=True)
    files = write_raw(out, fetched)
    for k, I in res["_inputs"].items():
        with open(os.path.join(out, "inputs", k + ".json"), "w", encoding="utf-8") as fh:
            json.dump(VAL._canon(I), fh, ensure_ascii=False, indent=1)
    body = {k: v for k, v in res.items() if k != "_inputs"}
    meta = dict(meta, fetch_count=len(fetched))
    px = sorted(f.fetched_at for f in fetched if "tiingo" in (f.url or "").lower() or f.name.lower().startswith(("px", "tiingo", "price")))
    if px:
        meta["price_fetched"] = px[-1][:10]
    with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(VAL._canon(body), fh, ensure_ascii=False, indent=1)
    with open(os.path.join(out, "run_info.json"), "w", encoding="utf-8") as fh:
        json.dump({"meta": meta, "fetched": files}, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(out, "REPORT.md"), "w", encoding="utf-8") as fh:
        fh.write(render_report(body, meta, probe))


def rate_wait_meta(src):
    """Запись ожидания сброса предела источника цен для run_info.json: ключ есть только у живого источника (у сохранённых ответов сети не было)."""
    return {"price_limit_waits": list(src.rate_waits)} if hasattr(src, "rate_waits") else {}


def run_meta(git_fn, pin_path):
    from importlib import metadata
    deps = sorted("%s==%s" % (d.metadata["Name"], d.version) for d in metadata.distributions() if d.metadata["Name"])
    return {"commit": git_fn(["rev-parse", "HEAD"])[1], "pin_sha256": _file_sha(pin_path), "table_sha256": G.table_info()["sha256"],
            "table_version": G.TABLE_VERSION, "params": run_params(), "started": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "python": sys.version.split()[0], "dependencies": deps, "tool_sha256": _file_sha(os.path.abspath(__file__))}


def read_watchlist(root=ROOT):
    """Тикеры config/watchlist.csv (первый столбец, заголовок ticker). Файла нет -- отказ, не пустой список."""
    path = os.path.join(root, WATCHLIST_FILE)
    if not os.path.isfile(path):
        raise NamedRefusal("WATCHLIST_MISSING", "нет %s: проверить, что тикеры пробы вне списка, нельзя" % WATCHLIST_FILE)
    with open(path, encoding="utf-8") as fh:
        rows = [ln.split(",")[0].strip().upper() for ln in fh.read().splitlines()[1:] if ln.strip()]
    if not rows:
        raise NamedRefusal("WATCHLIST_MISSING", "%s пуст: проверить, что тикеры пробы вне списка, нельзя" % WATCHLIST_FILE)
    return set(rows)


def check_probe_tickers(tickers, root=ROOT):
    """Проба -- только для компаний, которых НЕТ в списке. Любой тикер из списка (и из порядка проверки) -- отказ."""
    ts = [t.strip().upper() for t in tickers if t and t.strip()]
    if not ts or len(set(ts)) != len(ts):
        raise NamedRefusal("SELFTEST_TICKERS", "нужен непустой список тикеров без повторов: --tickers A,B")
    inside = sorted((set(ts) & read_watchlist(root)) | (set(ts) & set(TICKERS)) | (set(ts) & {BENCH}))
    if inside:
        raise NamedRefusal("SELFTEST_IN_WATCHLIST", "тикеры из списка пробе недоступны (расчёт по списку -- только после закрепления): %s" % ", ".join(inside))
    return ts


def check_probe_out(out, root=ROOT):
    """Результаты пробы в mailbox/ не пишутся."""
    real, mb = os.path.realpath(out), os.path.realpath(os.path.join(root, "mailbox"))
    if real == mb or real.startswith(mb + os.sep):
        raise NamedRefusal("SELFTEST_OUT_IN_MAILBOX", "результаты пробы не пишутся в mailbox/: %s" % out)


def selftest(src, tickers, out, root=ROOT):
    """Полный путь (SEC, Tiingo, фильтр даты, расчёт, отчёт) на компаниях вне списка. Файл закрепления не нужен и ничего не обходит:
    команда run по-прежнему идёт только через check_lock."""
    ts = check_probe_tickers(tickers, root)
    check_probe_out(out, root)
    f = src.fetch("sec_tickers", "")
    if f.error or not isinstance(f.data, dict):
        raise NamedRefusal("SELFTEST_NO_SEC_TICKERS", "не удалось получить список тикеров SEC: %s" % (f.error or "пустой ответ"))
    cik = {str(v.get("ticker", "")).upper(): v.get("cik_str") for v in f.data.values() if isinstance(v, dict)}
    missing = [t for t in ts if not cik.get(t)]
    if missing:
        raise NamedRefusal("SELFTEST_NO_CIK", "в списке тикеров SEC нет: %s" % ", ".join(missing))
    companies = {t: {"cik": str(cik[t]), "tiingo": t, "share_class": ""} for t in ts}
    res, fetched = run_check(src, companies, ts, out=out, extra_fetched=[f])
    meta = {"commit": None, "pin_sha256": None, "table_sha256": G.table_info()["sha256"], "table_version": G.TABLE_VERSION,
            "started": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "python": sys.version.split()[0], "dependencies": [],
            "probe": True, "tickers": ts}
    meta.update(rate_wait_meta(src))
    write_run(out, res, fetched, meta, probe=True)
    return res


def make_source(a):
    """Источник по ключам: --from-raw -- сохранённые ответы (сеть и токены не нужны), иначе живые."""
    if a.from_raw:
        if os.path.realpath(a.from_raw) == os.path.realpath(a.out):
            raise NamedRefusal("RAW_OUT_SAME", "--out совпадает с --from-raw: сохранённые ответы нельзя перезаписывать")
        if a.tiingo_max is not None:
            raise NamedRefusal("RAW_WITH_LIMIT", "--tiingo-max не имеет смысла с --from-raw: сети нет")
        return RawSource(a.from_raw)
    return LiveSource(tiingo_max=a.tiingo_max)


def report_tail(a, src):
    """Печать после записи: число обращений к Tiingo (если живой источник) и, по ключу, REPORT.md целиком."""
    if getattr(src, "tiingo_max", None) is not None or hasattr(src, "tiingo_calls"):
        print("обращений к Tiingo: %d%s" % (src.tiingo_calls, " (предел %d)" % src.tiingo_max if src.tiingo_max is not None else ""))
    if a.print_report:
        with open(os.path.join(a.out, "REPORT.md"), encoding="utf-8") as fh:
            sys.stdout.write(fh.read())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mode", nargs="?", choices=["run", "selftest"], help="run -- исторический прогон (после закрепления); selftest -- проба формата вне списка")
    ap.add_argument("--tickers", help="только для selftest: тикеры вне config/watchlist.csv через запятую")
    ap.add_argument("--make-pin", action="store_true", help="напечатать содержимое будущего файла закрепления (ничего не пишет)")
    ap.add_argument("--out", help="папка запуска (исходные ответы, входы, результат, отчёт)")
    ap.add_argument("--print-report", action="store_true", help="после записи напечатать REPORT.md целиком в stdout")
    ap.add_argument("--from-raw", help="папка прошлого запуска: читать ответы SEC и Tiingo из её raw/ (сети нет; --out должна быть другой папкой)")
    ap.add_argument("--tiingo-max", type=int, help="предел обращений к Tiingo за запуск (одна попытка на обращение, без повторов; сверх предела запрос не уходит)")
    a = ap.parse_args(argv)
    try:
        if a.make_pin:
            print(make_pin())
            return 0
        if a.mode == "selftest":
            if not a.out or not a.tickers:
                ap.error("нужно: selftest --tickers A,B --out <папка>")
            ts = check_probe_tickers(a.tickers.split(","))      # ПЕРВОЙ: до env и до любой сети
            check_probe_out(a.out)
            src = make_source(a)
            res = selftest(src, ts, a.out)
            print("проба готова: %s (не проверка правил)" % a.out)
            report_tail(a, src)
            return 4 if res["deviations"] else 0
        if a.mode != "run" or not a.out or a.tickers:
            ap.error("нужно: run --out <папка> или --make-pin (--tickers -- только у selftest)")
        git_fn = git_runner(ROOT)
        pin, companies = check_lock(ROOT, git_fn, a.out)
        src = make_source(a)
        res, fetched = run_check(src, companies, out=a.out)
        write_run(a.out, res, fetched, dict(run_meta(git_fn, os.path.join(ROOT, PIN_FILE)), **rate_wait_meta(src)))
        print("готово: %s (вывод: %s)" % (a.out, res["overall"]))
        report_tail(a, src)
        return 4 if res["deviations"] else 0
    except NamedRefusal as e:
        print("ОТКАЗ %s: %s" % (e.code, e.reason), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
