#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Запросы инвестора из Telegram обычными словами (issue #577; закон 06.12.2026 §2.2-2.4, §5).

    python3 tools/investor_inbox.py --once

Один вызов: getUpdates бота инвестора -> разбор правилами (БЕЗ ИИ) -> действия -> подтверждение.
Подтверждение = следующий getUpdates с offset = последний обработанный update_id + 1; состояния в
репозитории нет. Обработанным считается сообщение, с которым всё решено (ответ ушёл или запуск
сделан). Не обработанное остаётся в Telegram и будет прочитано снова (но не старше 6 часов).

Код выхода и журнал (issue #926): ненулевой выход ВСЕГДА сопровождается строкой в журнале запуска
(что делали, к какому адресу без секретов, код ответа или тип ошибки) и ALARM в технический канал.
Сбой ЧТЕНИЯ запросов (таймаут, обрыв, 429/5xx, нечитаемый ответ, нет поля result) не бывает зелёным:
первое чтение повторяется внутри запуска (до READ_TRIES попыток с паузой). Помогло — строка «чтение удалось
с N-й попытки: <причина первых сбоев>» и обычная работа. Не помогло — названная строка, ALARM в технический
канал и код 1. Сбой, который повтор не лечит (401/403/404/409, не наш формат ответа), — сразу код 1, без повтора.
Ветки «сбой чтения -> код 0» нет: иначе долгая недоступность давала бы зелёные запуски без тревоги, а запросы
пропадали бы молча через 24 часа (Telegram столько их хранит).
Смещение: апдейт подтверждается только вторым getUpdates(offset = последний обработанный id + 1),
после обработки. Сбой до подтверждения -> повторное чтение (не потеря); подтверждено -> не вернётся
(нет повторной обработки). Подтверждение повторяется до 3 раз; если не прошло — код 1 и строка
про возможный повтор.

Секреты: TELEGRAM_INVESTOR_BOT_TOKEN, TELEGRAM_INVESTOR_CHAT_ID (канал инвестора, см.
investor_channel.py), TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID (технический канал, notify()).
Для запуска analyst.yml нужен `gh` с правом actions:write (GH_TOKEN) — подключает заявка с расписанием.

Инвестору — простой русский, без кодов, без слов про GitHub/заявки/сбои. Всё техническое — только
в технический канал (notify). Нет секрета / Telegram не ответил / gh вернул ошибку — именованная
причина в технический канал (ALARM); запуск, который не удался, инвестору «принятым» не выдаётся.
"""
import csv
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import llm_clients as L        # noqa: E402
import investor_channel as IC  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WATCHLIST = os.path.join(ROOT, "config", "watchlist.csv")
BASE_DIR = os.path.join(ROOT, "Reports", "base")

MAX_LAUNCHES = 3            # запусков analyst.yml за один вызов --once
MAX_AGE_SEC = 6 * 3600      # старше — не исполняем
FRESH_DAYS = 60             # отчёт моложе — отдаём готовый; старше — ещё и просим архитектора о новом
# Первая дата новых правил оценки: заявка #1416, mailbox/DECISION_2026-12-30_REPORT_VERDICT_AND_OLD_RULES.md
# (файла решения в этом дереве на момент правки нет — дата взята из текста заявки #1433). Отчёт старше этой
# даты сделан по отменённым правилам: «покупать / не покупать» и цена покупки в нём не действуют.
NEW_RULES_DATE = dt.date(2026, 12, 28)
OLD_RULES_LINE = ("Этот отчёт сделан по старым правилам: ответ «покупать / не покупать» и цена покупки "
                  "в нём не действуют.")
OLD_RULES_MARK = "по старым правилам"
ARCHITECT_LINE = "Новый отчёт готовит архитектор, запрос передан."
QUESTION_MAX = 300

# ---------------------------------------------------------------- разбор (чистая функция)
_TOK = re.compile(r"[A-Za-zА-Яа-яЁё0-9]+")
WORDLIKE = {"FOUR"}         # тикер совпадает с обычным английским словом -> только ЗАГЛАВНЫМИ

HELP_RE = re.compile(r"\b(помощь|справка|что ты умеешь|что умеешь|что ты можешь|help|start)\b")
ADD_RE = re.compile(r"\b(добав\w*|add)\b")
REFRESH_RE = re.compile(r"\b(обнов\w*|пересчита\w*|пересчет\w*|refresh|update|recalc\w*|recompute)\b")
SITUATION_RE = re.compile(
    r"\b(что случилось|что произошло|что происходит|что с|что со|"
    r"почему (упал\w*|упало|выросл\w*|вырос|растет|падает|падают|растут|рухнул\w*|подешевел\w*|подорожал\w*)|"
    r"what happened|what s going on|what is going on|what s up with|what is up with|"
    r"why (did|is|has|are)\b)")
DEEP_RE = re.compile(r"\b(отчет\w*|разбор\w*|анализ\w*|deep|report\w*|analysis|analy[sz]e)\b")
LIST_RE = re.compile(r"\b(список|списк\w*|списо\w*|какие компании|все компании|всех компаний|"
                     r"watch ?list|list|companies)\b")

_FILLER_PREFIX = ("добав", "обнов", "пересчит", "пересчет", "отчет", "разбор", "глубок", "потенциал",
                  "наблюден", "мониторин", "компани", "показ", "упал", "вырос", "случил", "произош")
_FILLER = set("""покажи дай дайте хочу я мне по про о об и в на для из список списка акции акция акцию
пожалуйста пж плиз please show me the a of on for to deep report analysis add company stock what happened
why did is with что с со почему нужно надо можно ты тикер тикера новую новая еще ещё напиши запрос about
my has are s up going""".split())


def _norm(text):
    return " ".join(m.lower().replace("ё", "е") for m in _TOK.findall(text or ""))


_SUFFIX = {"corporation", "corp", "inc", "incorporated", "company", "co", "ltd", "limited", "holdings",
           "holding", "plc", "group", "the", "sa", "ag", "nv", "class", "a", "b", "c"}


def _alias(name):
    words = [w for w in _norm(name).split() if w not in _SUFFIX]
    return " ".join(words)


def _find_companies(text, tickers, names):
    """Множество найденных тикеров списка: по тикеру и по названию (целые слова)."""
    found = set()
    raw_tokens = _TOK.findall(text or "")
    tset = {t.upper() for t in tickers}
    for tok in raw_tokens:
        up = tok.upper()
        if up in tset and (up not in WORDLIKE or tok == up):
            found.add(up)
    padded = " " + _norm(text) + " "
    for t, name in (names or {}).items():
        t = t.upper()
        if t not in tset:
            continue
        for cand in (_norm(name), _alias(name)):
            if cand and (" " + cand + " ") in padded:
                found.add(t)
    return found


def _leftover(text):
    """Что осталось от запроса, когда убраны служебные слова: кандидат в «название компании»."""
    out = []
    for tok in _TOK.findall(text or ""):
        n = tok.lower().replace("ё", "е")
        if n in _FILLER or n.startswith(_FILLER_PREFIX):
            continue
        out.append(tok)
    return out


def _display(tokens):
    s = " ".join(tokens)[:40]
    if len(tokens) == 1 and s.isascii() and len(s) <= 5:
        return s.upper()
    return s


def parse(text, tickers, names):
    """Намерение запроса. Возвращает {intent, ticker, company, reason}.
    intent: list|deep|situation|refresh|add|help|unknown. ticker — из списка наблюдения или None.
    company — как назвал инвестор то, чего в списке нет. reason: 'many' (две компании) |
    'no_company' (нужна компания, не названа) | None."""
    raw = (text or "").strip()
    n = " " + _norm(raw) + " "
    out = {"intent": "unknown", "ticker": None, "company": None, "reason": None}
    if raw.lower().startswith(("/start", "/help")) or HELP_RE.search(n):
        out["intent"] = "help"
        return out
    if ADD_RE.search(n):
        intent = "add"
    elif REFRESH_RE.search(n):
        intent = "refresh"
    elif SITUATION_RE.search(n):
        intent = "situation"
    elif DEEP_RE.search(n):
        intent = "deep"
    elif LIST_RE.search(n):
        out["intent"] = "list"
        return out
    else:
        return out
    found = _find_companies(raw, tickers, names)
    if len(found) > 1:
        out["reason"] = "many"
        return out
    out["intent"] = intent
    if found:
        out["ticker"] = next(iter(found))
        return out
    rest = _leftover(raw)
    if rest and len(rest) <= 3:
        out["company"] = _display(rest)
        return out
    if intent != "add" and LIST_RE.search(n):
        out["intent"] = "list"          # «покажи отчёты по компаниям из списка» — это про список
        return out
    out["reason"] = "no_company"
    return out


# ---------------------------------------------------------------- данные репозитория
def read_watchlist(path=WATCHLIST):
    """Компании наблюдения (role == watch). Бенчмарк (VOO) — не компания списка."""
    with open(path, encoding="utf-8", newline="") as f:
        return [r["ticker"].strip().upper() for r in csv.DictReader(f) if r.get("role", "").strip() == "watch"]


_DEEP_NAME = re.compile(r"^(?P<t>[A-Z0-9.]+)_(?P<d>\d{4}-\d{2}-\d{2})_(?P<h>\d{4})_deep\.md$")


def scan_reports(base=BASE_DIR):
    """{тикер: (дата, имя файла)} — самый новый глубокий отчёт, ПО ИМЕНАМ ФАЙЛОВ."""
    res = {}
    if not os.path.isdir(base):
        return res
    for t in sorted(os.listdir(base)):
        d = os.path.join(base, t)
        if not os.path.isdir(d):
            continue
        best = None
        for fn in os.listdir(d):
            m = _DEEP_NAME.match(fn)
            if m and m.group("t") == t:
                key = (m.group("d"), m.group("h"), fn)
                if best is None or key > best:
                    best = key
        if best:
            res[t] = (dt.date.fromisoformat(best[0]), best[2])
    return res


_TITLE = re.compile(r"^Глубокий отчёт:\s*(?P<n>.+?)\s*\((?P<t>[A-Z0-9.]+)\)")


def names_from_reports(reports, base=BASE_DIR):
    """Названия компаний — из заголовка самого нового глубокого отчёта (без сети и не из памяти).
    Готового реестра «тикер -> название» в репозитории нет; у компаний без отчёта названия нет,
    они распознаются только по тикеру."""
    names = {}
    for t, (_d, fn) in reports.items():
        try:
            with open(os.path.join(base, t, fn), encoding="utf-8") as f:
                m = _TITLE.match(f.readline())
        except OSError:
            continue
        if m and m.group("t") == t:
            names[t] = m.group("n")
    return names


# ---------------------------------------------------------------- планирование (чистое, без сети)
HELP_TEXT = ("Я понимаю запросы обычными словами. Например:\n"
             "• «список компаний» — что у меня на наблюдении;\n"
             "• «покажи отчёт по NVDA» — ссылка на последний отчёт;\n"
             "• «что случилось с AMZN» — короткий разбор ситуации.\n"
             "Ещё: «обнови отчёт по ORCL» — передам архитектору просьбу о новом отчёте, "
             "и «добавь компанию X».")
FAIL_TEXT = "Не получилось принять запрос, попробуй позже."
QUEUE_TEXT = "Очередь занята, повтори через 15 минут."
STALE_TEXT = "Запрос устарел, повтори."
NOTEXT_TEXT = "Понимаю только текст."


def _ru_date(d):
    return d.strftime("%d.%m.%Y")


def _label(t, names):
    n = (names or {}).get(t)
    return "%s (%s)" % (n, t) if n else t


def plan(p, text, ctx):
    """Список действий для разобранного запроса p. ctx: tickers, names, reports, today, link_base.
    Действия: {"do":"reply","text"} | {"do":"notify","text","level"} |
    {"do":"launch","ticker","kind","question","ok_reply"} (при отказе запуска — FAIL_TEXT, решает исполнитель)."""
    intent, t, ctx_names = p["intent"], p["ticker"], ctx.get("names") or {}
    reply = lambda s: [{"do": "reply", "text": s}]  # noqa: E731
    if intent == "help":
        return reply(HELP_TEXT)
    if intent == "unknown" or p.get("reason"):
        if p.get("reason") == "many":
            return reply("В запросе несколько компаний. Назови одну, например: «отчёт по NVDA».")
        if p.get("reason") == "no_company":
            return reply("По какой компании? Назови одну, например: «%s NVDA»." %
                         {"deep": "отчёт по", "situation": "что с", "refresh": "обнови отчёт по",
                          "add": "добавь"}.get(intent, "отчёт по"))
        return reply("Не понял запрос.\n" + HELP_TEXT)
    if intent == "list":
        return reply(_list_text(ctx))
    if intent == "add":
        if t:
            return reply("%s уже в списке наблюдения." % _label(t, ctx_names))
        c = p["company"]
        return [{"do": "reply", "text": "Принято: %s. Новая компания добавляется после пробной проверки; "
                                        "передал руководителю проекта." % c},
                {"do": "notify", "text": "инвестор просит добавить компанию: %s" % c, "level": L.ACTION}]
    # deep / situation / refresh
    if not t:
        c = p["company"]
        return reply("%s нет в списке наблюдения. Чтобы добавить, напиши: добавь %s" % (c, c))
    q = re.sub(r"\s+", " ", text).strip()[:QUESTION_MAX]
    lab = _label(t, ctx_names)
    if intent in ("deep", "refresh"):                 # kind=deep из бота не запускается никогда
        return _report_actions(intent, t, lab, ctx)
    return [{"do": "launch", "ticker": t, "kind": "situation", "question": q,
             "ok_reply": "Принято, разбираюсь, что с %s, пришлю сюда через несколько минут." % lab}]


def _report_actions(intent, t, lab, ctx):
    """«отчёт по X» / «обнови отчёт по X»: ссылка на последний отчёт (если есть) и, когда нужен новый,
    просьба архитектору. Запуска analyst.yml здесь нет."""
    rep = (ctx.get("reports") or {}).get(t)
    age = (ctx["today"] - rep[0]).days if rep else None
    fresh = rep is not None and 0 <= age < FRESH_DAYS
    need_new = intent == "refresh" or not fresh
    base = ctx.get("link_base")
    link = "%s/%s/%s" % (base, t, rep[1]) if rep and base else None
    lines, out = [], []
    if rep:
        lines.append("Отчёт по %s от %s: %s" % (lab, _ru_date(rep[0]), link or "ссылку сейчас дать не могу"))
        if not link:
            out.append({"do": "notify", "text": "нет адреса отчётов (REPORTS_BASE_URL/GITHUB_REPOSITORY); "
                        "ссылка инвестору не дана", "level": L.ALARM})
        if rep[0] < NEW_RULES_DATE:
            lines.append(OLD_RULES_LINE)
    else:
        lines.append("Отчёта по %s пока нет." % lab)
    if need_new:
        lines.append(ARCHITECT_LINE)
        out.append({"do": "notify", "text": "инвестор просит отчёт по %s" % t, "level": L.ACTION})
    else:
        lines.append("Чтобы запросить новый, напиши: обнови отчёт по %s" % t)
    return [{"do": "reply", "text": "\n".join(lines)}] + out


def _list_text(ctx):
    names, reps, base = ctx.get("names") or {}, ctx.get("reports") or {}, ctx.get("link_base")
    lines = ["Компании на наблюдении:"]
    for t in ctx["tickers"]:
        r = reps.get(t)
        what = "отчёта ещё нет"
        if r:
            what = "отчёт от " + _ru_date(r[0]) + (" (%s)" % OLD_RULES_MARK if r[0] < NEW_RULES_DATE else "")
        lines.append("• %s — %s" % (_label(t, names), what))
    lines.append("Все отчёты: %s" % ("%s/INDEX.md" % base if base else "ссылку сейчас дать не могу"))
    return "\n".join(lines)


# ---------------------------------------------------------------- исполнение
def gh_launch(ticker, kind, question):
    """Запуск analyst.yml. Возвращает None при успехе, иначе — причина (для технического канала)."""
    cmd = ["gh", "workflow", "run", "analyst.yml", "-f", "ticker=" + ticker, "-f", "kind=" + kind,
           "-f", "question=" + question, "-f", "delivery=full"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    except Exception as e:
        return "gh не запустился: %s" % repr(e)[:150]
    if r.returncode != 0:
        return "gh вернул код %d: %s" % (r.returncode, (r.stderr or r.stdout or "").strip()[:150])
    return None


def process_update(upd, ctx, io, launches):
    """Один апдейт. launches — одноэлементный список-счётчик. Возвращает True, если апдейт обработан
    (можно подтверждать), False — оставить в Telegram до следующего вызова."""
    uid = upd.get("update_id")
    msg = upd.get("message")
    if not isinstance(msg, dict):
        return True                                   # не сообщение: отвечать некому
    chat = (msg.get("chat") or {}).get("id")
    if str(chat) != str(ctx["own_chat"]):
        io["notify"]("запрос из чужого чата (update_id %s)" % uid, L.ALARM)   # без текста сообщения
        return True
    date = msg.get("date")
    if not isinstance(date, (int, float)):
        io["notify"]("у сообщения нет даты (update_id %s); возраст не проверить, запрос не исполнен" % uid, L.ALARM)
        return io["send"](FAIL_TEXT)
    if ctx["now"].timestamp() - date > MAX_AGE_SEC:
        return io["send"](STALE_TEXT)
    text = msg.get("text")
    if not isinstance(text, str) or not text.strip():
        return io["send"](NOTEXT_TEXT)
    p = parse(text, ctx["tickers"], ctx["names"])
    for a in plan(p, text, ctx):                      # plan() даёт не больше одного запуска на сообщение
        if a["do"] == "notify":
            io["notify"](a["text"], a["level"])
        elif a["do"] == "reply":
            if not io["send"](a["text"]):
                return False
        elif a["do"] == "launch":
            if launches[0] >= MAX_LAUNCHES:
                return io["send"](QUEUE_TEXT)
            launches[0] += 1
            why = io["launch"](a["ticker"], a["kind"], a["question"])
            if why:
                io["notify"]("запрос инвестора не запущен (%s %s): %s" % (a["ticker"], a["kind"], why), L.ALARM)
                return io["send"](FAIL_TEXT)
            if not io["send"](a["ok_reply"]):
                return True                           # запуск сделан: повторять нельзя
    return True


ACK_TRIES = 3
READ_TRIES = 3                  # попыток первого чтения; пауза 5 с, 10 с -> с запасом в timeout-minutes: 5
READ_PAUSE = 5
GETUPDATES_ADDR = "https://api.telegram.org/bot***/getUpdates"      # адрес БЕЗ токена — только для журнала


class ReadError(Exception):
    """Telegram ответил, но не тем, чего ждём. transient: повтор может помочь (429/5xx)."""
    def __init__(self, text, transient):
        super().__init__(text)
        self.transient = transient


def _read_failure(e):
    """(текст без секретов, transient) для исключения при чтении запросов. Неизвестный тип — НЕ transient:
    неназванную причину молча в «код 0» не превращаем."""
    if isinstance(e, ReadError):
        return str(e), e.transient
    if isinstance(e, urllib.error.HTTPError):
        return "HTTP %d" % e.code, e.code == 429 or e.code >= 500
    if isinstance(e, json.JSONDecodeError):
        return "ответ пустой или не JSON", True
    if isinstance(e, OSError):                                         # URLError, таймаут, обрыв, DNS
        return "сеть: %s %s" % (type(e).__name__, str(getattr(e, "reason", e))[:100]), True
    return "ошибка %s: %s" % (type(e).__name__, str(e)[:100]), False


def _bad_updates(updates):
    """Причина, по которой список апдейтов нельзя разбирать, или None."""
    if not isinstance(updates, list):
        return "result не список (%s)" % type(updates).__name__
    for u in updates:
        if not isinstance(u, dict) or isinstance(u.get("update_id"), bool) or not isinstance(u.get("update_id"), int):
            return "апдейт без целого update_id"
    return None


def _log(io, text):
    print(io["scrub"](text), flush=True)


def run_once(ctx, io, get_updates):
    """get_updates(offset|None) -> список апдейтов; бросает исключение при отказе Telegram.
    Возвращает код выхода: 0 — всё разобрано, 1 — были отказы (в том числе чтение не удалось). Каждый ненулевой выход печатает причину."""
    sleep = io.get("sleep", time.sleep)
    updates, early = None, []
    for attempt in range(1, READ_TRIES + 1):
        try:
            updates = get_updates(None)
            break
        except Exception as e:
            why, transient = _read_failure(e)
            if not transient:
                msg = ("не удалось прочитать запросы инвестора (getUpdates, %s): %s; повтор не поможет, нужна "
                       "проверка секрета/бота" % (GETUPDATES_ADDR, why))
                io["notify"](msg, L.ALARM)
                return 1
            early.append(why)
            if attempt < READ_TRIES:
                sleep(READ_PAUSE * attempt)
    else:
        msg = ("не удалось прочитать запросы инвестора (getUpdates, %s) за %d попытки: %s; запросы остались в "
               "Telegram (хранит 24 ч), но сбой не проходит — нужна проверка сети/бота"
               % (GETUPDATES_ADDR, READ_TRIES, "; ".join(early)))
        io["notify"](msg, L.ALARM)
        return 1
    if early:
        _log(io, "чтение удалось с %d-й попытки: %s" % (len(early) + 1, "; ".join(early)))
    bad = _bad_updates(updates)
    if bad:
        msg = "ответ Telegram на getUpdates не разобран: %s; ничего не обработано и не подтверждено" % bad
        io["notify"](msg, L.ALARM)
        return 1
    launches, last, ok = [0], None, True
    for upd in sorted(updates, key=lambda u: u["update_id"]):
        try:
            done = process_update(upd, ctx, io, launches)
        except Exception as e:                        # не роняем запуск: уже обработанные надо подтвердить
            msg = ("запрос инвестора (update_id %s) не обработан из-за внутренней ошибки %s: %s; "
                   "не подтверждён, будет прочитан снова (через 6 часов получит ответ «устарел»)"
                   % (upd["update_id"], type(e).__name__, str(e)[:150]))
            io["notify"](msg, L.ALARM)
            done = False
        if not done:
            if ok:
                _log(io, "запросы инвестора: update_id %s не обработан (ответ инвестору не ушёл или "
                         "внутренняя ошибка; причина — в тревоге технического канала); остаётся в Telegram "
                         "и будет прочитан снова, остальные после него ждут" % upd["update_id"])
            ok = False
            break                                     # дальше только после этого — порядок важен
        last = upd["update_id"]
    if last is not None:
        sleep = io.get("sleep", time.sleep)
        why = None
        for i in range(ACK_TRIES):
            try:
                get_updates(last + 1)                 # подтверждение; ответ не используем
                why = None
                break
            except Exception as e:
                why = _read_failure(e)[0]
                if i + 1 < ACK_TRIES:
                    sleep(2 * (i + 1))
        if why:
            msg = ("не удалось подтвердить обработку запросов инвестора до update_id %s (getUpdates, %s, "
                   "%d попытки): %s; при следующем запуске они будут прочитаны снова — возможен повтор "
                   "ответа или запуска отчёта" % (last, GETUPDATES_ADDR, ACK_TRIES, why))
            io["notify"](msg, L.ALARM)
            return 1
    return 0 if ok else 1


def _telegram_get_updates(token):
    def get(offset):
        body = {"timeout": 0, "allowed_updates": ["message"]}
        if offset is not None:
            body["offset"] = offset
        j = L._post("https://api.telegram.org/bot%s/getUpdates" % token, {}, body, timeout=30)
        if not isinstance(j, dict):
            raise ReadError("ответ не объект JSON", True)
        if not j.get("ok"):
            code = j.get("error_code")
            transient = isinstance(code, int) and (code == 429 or code >= 500)
            raise ReadError("Telegram ответил ok=false, код %s: %s" % (code, str(j.get("description"))[:100]),
                            transient)
        if "result" not in j:                         # пустой список — норма; отсутствие поля — нет
            raise ReadError("в ответе нет поля result", True)
        return j["result"]
    return get


def link_base_from_env(env=os.environ):
    base = env.get("REPORTS_BASE_URL") or ""
    if not base and env.get("GITHUB_REPOSITORY"):
        base = "https://github.com/%s/blob/main/Reports/base" % env["GITHUB_REPOSITORY"]
    return base.rstrip("/") or None


def _make_scrub(env):
    """Из текста журнала уходят токены и идентификатор чата (все секреты, что видит этот запуск).
    Чисто числовой секрет (идентификатор чата) заменяется только как отдельное число: внутри более
    длинного числа (update_id, номер запуска) он не трогается."""
    plain, numeric = set(), set()
    for name in (IC.TOKEN_ENV, IC.CHAT_ENV, "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GH_TOKEN"):
        v = env.get(name) or ""
        for cand in {v, v.lstrip("-")}:
            if not cand:
                continue
            (numeric if cand.isdigit() else plain).add(cand)
    num_res = [re.compile(r"(?<!\d)" + re.escape(v) + r"(?!\d)") for v in sorted(numeric, key=len, reverse=True)]

    def scrub(text):
        text = L._scrub(text, "")
        for v in sorted(plain, key=len, reverse=True):
            text = text.replace(v, "***")
        for rx in num_res:
            text = rx.sub("***", text)
        return text
    return scrub


def main(argv=None, now=None, get_updates=None, launch=None, send=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv != ["--once"]:
        print("использование: python3 tools/investor_inbox.py --once")
        return 2
    token = os.environ.get(IC.TOKEN_ENV) or ""
    chat = os.environ.get(IC.CHAT_ENV) or ""
    scrub = _make_scrub(os.environ)

    def notify(text, level=L.INFO):
        text = scrub(text)                            # и в журнал, и в технический канал — без секретов
        print("[%s] запросы инвестора: %s" % (level, text), flush=True)   # журнал не молчит
        return L.notify(text, level)

    step = "проверка секретов"
    try:
        missing = [n for n, v in ((IC.TOKEN_ENV, token), (IC.CHAT_ENV, chat)) if not v]
        if missing:
            notify("не задан секрет " + ", ".join(missing) + "; запросы не читаются", L.ALARM)
            return 1
        step = "чтение config/watchlist.csv"
        try:
            tickers = read_watchlist()
        except Exception as e:
            notify("не прочитан config/watchlist.csv: %s" % repr(e)[:150], L.ALARM)
            return 1
        step = "поиск глубоких отчётов в Reports/base"
        reports = scan_reports()
        ctx = {"tickers": tickers, "reports": reports, "names": names_from_reports(reports),
               "today": (now or dt.datetime.now(dt.timezone.utc)).date(),
               "now": now or dt.datetime.now(dt.timezone.utc),
               "link_base": link_base_from_env(), "own_chat": chat}
        io = {"send": send or IC.send_investor, "notify": notify, "launch": launch or gh_launch,
              "scrub": scrub}
        step = "чтение и обработка запросов"
        return run_once(ctx, io, get_updates or _telegram_get_updates(token))
    except Exception as e:                            # последний рубеж: причина названа, не голый traceback
        notify("необработанная ошибка на шаге «%s»: %s: %s" % (step, type(e).__name__, str(e)[:150]), L.ALARM)
        return 1


if __name__ == "__main__":
    sys.exit(main())
