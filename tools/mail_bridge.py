#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Почтовый мост архитектора (раунд 7). Каждые 2 часа читает Gmail оператора и
исполняет письма-команды архитектора. Безопасность: From == GMAIL_ADDRESS,
в теле строка 'AUTH: <MAIL_AUTH_TOKEN>'. КАЖДАЯ команда сначала пишется в
несмываемый journal/architect_commands.log (коммит), ПОТОМ исполняется.

Отбор писем: ТОЛЬКО точные теги в начале темы (parse_command), окно 7 дней, без опоры
на флаг «непрочитано» (оператор мог прочитать письмо вручную раньше запуска). Письма, не
являющиеся командами, не трогаются и не помечаются. Уже исполненные пропускаются по
Message-ID (он пишется в строку журнала; для старых строк без него — по (вид, тема, body_sha)).
Любой отказ исполнения авторизованной команды -> уведомление в Telegram и красный job (exit 1).

Команды (Subject):
  [CONSILIUM-TASK] <название>        → тело письма становится GitHub Issue для claude[bot]
  [CONSILIUM-MERGE] PR#<N>           → merge PR N; ОТКАЗ при путях оператора и при невыполнении условий
                                        автопилота КОД (merge_refusal)
  [CONSILIUM-FILE] <путь>            → тело (внутри ``` ```) коммитится файлом;
                                        DECISION_/PREREG_/MANDATE_ → только ветка+PR (замок оператора)
  [CONSILIUM-NOTIFY] <заголовок>     → лог, затем тело уходит оператору в Telegram

Secrets: GMAIL_ADDRESS, GMAIL_APP_PASSWORD, MAIL_AUTH_TOKEN; опц. CONSILIUM_PAT
(PAT оператора: issues от его имени — упоминание @claude гарантированно будит бота).
"""
import sys
sys.path.insert(0, __import__("os").path.dirname(__file__))
import base64, contextlib, datetime as dt, email, email.header, hashlib, imaplib, os, re, socket, subprocess, sys, threading, time
import autocommit
from autocommit import CallTimeout, run_limited
import llm_clients as L

LOG = "journal/architect_commands.log"
WINDOW_DAYS = 7
COMMAND_RE = re.compile(r"^\s*\[CONSILIUM-(TASK|MERGE|FILE|NOTIFY)\](.*)$", re.S)

class TaskListUnknown(RuntimeError):
    """Наличие карточки письма НЕ установлено (ошибка/неразобранный ответ перечня, нет времени COMMAND, предел
    страниц). TASK не исполняется, RESULT не пишется (повтор на следующем запуске), запуск красный + ALARM."""

class TaskListTruncated(TaskListUnknown):
    """Список карточек усечён пределом выборки: «метки нет» НЕИЗВЕСТНО, а не «не найдено». TASK не исполняется,
    RESULT не пишется (повтор на следующем запуске), запуск красный (issue #695)."""

class CommandFailed(Exception):
    """Авторизованная команда не исполнена (отказ или ошибка) -> красный job + уведомление."""

# Сбои самого GitHub (5xx, «Merge already in progress», push Internal Server Error): команда НЕ исполнена по
# не зависящей от неё причине -> RESULT не пишется, повтор на следующем запуске (issue #404).
TRANSIENT_RE = re.compile(
    r"HTTP 5\d\d\b|\b50[0-4]\b|Internal Server Error|Bad Gateway|Service Unavailable|Gateway Time-?out|"
    r"Merge already in progress|RPC failed|remote end hung up|unable to access .*(?:50\d|timed out|Could not resolve)|"
    r"Connection (?:reset|timed out)", re.I)
TRANSIENT = "GITHUB_TRANSIENT"
TASK_LIST_PER_PAGE = 100  # перечень карточек при повторе TASK: страниц не больше TASK_LIST_PAGES;
TASK_LIST_PAGES = 10      # полная последняя страница без метки -> TaskListTruncated
MAX_RETRIES = 3     # повторов ПОСЛЕ первой попытки; затем RESULT refused «исчерпаны повторы» + ACTION
# Старые COMMAND-строки (до #397) RESULT-строк не имеют и повторяться НЕ должны: повтор TASK создал бы дубль issue.
RETRY_SINCE = "2026-11-04T12:58:27Z"    # момент слияния #397 (строки RESULT) — UTC, ISO: сравнимо как строка
AUTO_LOG_PREFIX = "auto/bridge-log-"
STALE_PR_MINUTES = 30

def is_transient(text):
    """Текст ошибки -> True, если это сбой GitHub (повторяемый), а не отказ по существу."""
    return bool(TRANSIENT_RE.search(text or ""))

def parse_command(subject):
    """Точная тема команды -> (KIND, остаток темы) либо None. Подстрока в середине темы
    (напр. «[investzhadrayev-creator/consilium-code] ...» от GitHub) командой НЕ является."""
    m = COMMAND_RE.match(subject or "")
    return (m.group(1), m.group(2).strip()) if m else None

PROTECTED = (".github/", "tools/", "CONSILIUM_REPO", "mailbox/DECISION_",
             "mailbox/PREREG_", "mailbox/MANDATE_", "CODEOWNERS", "CLAUDE.md")

IMAP_TIMEOUT = 60        # сек на одну сетевую операцию IMAP (connect/recv); issue #695
MAIN_LIMIT = 20 * 60     # сек: общий сторож main() (успешный запуск 07:00Z шёл 9м49с; предел job в #694 — 30 мин)
WD_DIAG_TIMEOUT = 10     # сек на КАЖДЫЙ диагностический вызов сторожа (git/gh)
WD_NOTIFY_BUDGET = 30    # сек: Telegram-уведомление (llm_clients.notify: timeout=30)
WD_GRACE = 180           # сек между сторожем и faulthandler; обязан покрывать работу самого сторожа с запасом x2
_STAGE = ["старт"]       # текущий этап — для сторожа

@contextlib.contextmanager
def stage(name):
    """Этап запуска: имя -> _STAGE (сторож напечатает, где стоял) и строка со временем по выходу (в т.ч. по ошибке)."""
    prev, _STAGE[0] = _STAGE[0], name
    t0 = time.monotonic()
    try:
        yield
    finally:
        print(f"STAGE {name}: {time.monotonic() - t0:.1f}s", flush=True)
        _STAGE[0] = prev

def timeout_failure(failures, where, e):
    """CallTimeout -> именованная строка в журнал запуска + failures (красный запуск + ALARM). Единый путь:
    ни один `except Exception` не должен превращать истёкший предел в WARN/INFO/зелёный."""
    print(f"TIMEOUT [{where}]: {e}", flush=True)
    failures.append(f"{where}: {e}")

def sh(*cmd, inp=None, check=True):
    r = run_limited(cmd, capture_output=True, text=True, input=inp)
    if check and r.returncode != 0:
        raise RuntimeError(f"{cmd}: {r.stderr[:400]}")
    return r.stdout

def gh_env():
    e = dict(os.environ)
    pat = os.environ.get("CONSILIUM_PAT")
    if pat:
        e["GH_TOKEN"] = pat
    return e

def body_sha(raw, token=""):
    """Хэш для журнала и дедупа legacy-строк — РОВНО как в старом мосте: декодированное
    text/plain (без нормализации CRLF и unflow) -> удалить 'AUTH: <token>' -> .strip() -> 16 hex.
    Хэш не зависит от секрета (журнал публичный, тело TASK тоже). Пустой token (только тесты) —
    тело хэшируется без удаления."""
    if token:
        raw = raw.replace(f"AUTH: {token}", "")
    return hashlib.sha256(raw.strip().encode()).hexdigest()[:16]

def one_line(s):
    """Поле журнала -> одна физическая строка: \r, \n, табы и повторные пробелы -> один пробел.
    Свёрнутая (RFC 2047/5322 folding) тема раньше ломала строку журнала надвое (issue #229)."""
    return re.sub(r"\s+", " ", s or "").strip()

def log_command(kind, subject, raw, msgid="", token=""):
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    subject, msgid = one_line(subject), one_line(msgid)
    entry = f"{ts} | {kind} | {subject} | body_sha={body_sha(raw, token)} | msgid={msgid or 'НЕТ'}"
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(entry + "\n")
    if not autocommit.publish([LOG],
                              f"bridge: log architect command [{kind}]", author="consilium-bridge"):
        raise RuntimeError("лог команды не прошёл проверку — команда НЕ исполняется")
    print("logged:", entry)

def log_result(kind, subject, msgid, status, detail):
    """Строка RESULT в журнал (append-only): исход КАЖДОЙ команды (issue #196).
    `<ts> | RESULT | <kind> <subject> | ok|refused | <что сделано / причина> | msgid=<id>`.
    Не пишет body_sha -> в legacy-ключи дедупа не попадает. Не опубликован -> WARN, не падение."""
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    entry = (f"{ts} | RESULT | {one_line(kind)} {one_line(subject)} | {one_line(status)} | "
             f"{one_line(detail) or 'причина не названа'} | msgid={one_line(msgid) or 'НЕТ'}")
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(entry + "\n")
    if not autocommit.publish([LOG], f"bridge: result {kind}", author="consilium-bridge"):
        print(f"WARN: RESULT не опубликован: {entry}")
        return
    print("logged:", entry)

OWNER_LOGIN = "investzhadrayev-creator"
DIRECT_LABEL = "architect"
DIRECT_ID_RE = re.compile(r"msgid=issue-(\d+)\b")

def direct_task_lines(issues, known, now, owner=OWNER_LOGIN, days=WINDOW_DAYS):
    """Чистая функция: список issues (gh json) -> строки TASK-DIRECT для тех, которых нет в `known`
    (множество номеров). Берутся: автор == владелец, метка architect, created_at за `days` дней.
    Неразбираемая дата — не «наверное свежая»: issue пропускается и называется в skipped.
    -> (строки, [(номер, причина пропуска)])"""
    lines, skipped = [], []
    cut = now - dt.timedelta(days=days)
    for it in sorted(issues, key=lambda i: i.get("number", 0)):
        n = it.get("number")
        if (it.get("author") or {}).get("login") != owner:
            continue
        if DIRECT_LABEL not in [(l.get("name") if isinstance(l, dict) else l) for l in it.get("labels") or []]:
            continue
        try:
            created = dt.datetime.strptime(it["createdAt"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        except (KeyError, ValueError, TypeError):
            skipped.append((n, f"created_at не разобран: {it.get('createdAt')!r}"))
            continue
        if created < cut or n in known:
            continue
        lines.append(f"{it['createdAt']} | TASK-DIRECT | #{n} {one_line(it.get('title'))} | msgid=issue-{n}")
    return lines, skipped

def log_direct_tasks(now=None):
    """Задачи архитектора напрямую (issues с меткой architect от владельца за 7 дней) -> журнал.
    Дедуп по `issue-<n>` из origin/main ∪ рабочей копии. Недоступный gh/журнал — RuntimeError
    (named refusal), не «задач нет». -> число дописанных строк."""
    import json
    now = now or dt.datetime.now(dt.timezone.utc)
    out = sh("gh", "issue", "list", "--label", DIRECT_LABEL, "--author", OWNER_LOGIN, "--state", "all",
             "--limit", "100", "--json", "number,title,createdAt,author,labels")
    try:
        issues = json.loads(out or "[]")
    except ValueError as e:
        raise RuntimeError(f"gh issue list: ответ не разобран: {e}")
    if not isinstance(issues, list):
        raise RuntimeError("gh issue list: ответ не список")
    text = origin_journal_text()
    if os.path.exists(LOG):
        with open(LOG, encoding="utf-8") as f:
            text += "\n" + f.read()
    known = {int(x) for x in DIRECT_ID_RE.findall(text)}
    lines, skipped = direct_task_lines(issues, known, now)
    for n, why in skipped:
        print(f"WARN TASK-DIRECT #{n}: {why}")
    if not lines:
        return 0
    with open(LOG, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    if not autocommit.publish([LOG], "bridge: log architect command [TASK-DIRECT]", author="consilium-bridge"):
        raise RuntimeError("строки TASK-DIRECT не прошли проверку публикации")
    for ln in lines:
        print("logged:", ln)
    return len(lines)

def _decode_chunk(s, c):
    try:
        return s.decode(c or "utf-8", errors="replace")
    except LookupError:   # 'unknown-8bit' и т.п.: письмо с сырым 8-bit в заголовке не должно валить мост
        return s.decode("utf-8", errors="replace")

def decode_hdr(h):
    joined = "".join(_decode_chunk(s, c) if isinstance(s, bytes) else s
                     for s, c in email.header.decode_header(h or ""))
    return one_line(joined)   # unfold: свёрнутая тема -> одна строка (issue #229)

def parse_journal(text):
    """Текст журнала -> (Message-ID'ы, (вид, тема, body_sha) для старых строк без Message-ID)."""
    # msgid ищем по ВСЕМУ тексту: «разбитые» старые записи (тема с переводом строки) тоже считаются
    ids, legacy = set(re.findall(r"msgid=(<[^>]+>)", text or "")), set()
    for ln in (text or "").splitlines():
        parts = [p.strip() for p in ln.split(" | ")]
        if len(parts) < 4 or ln.startswith("#"):
            continue
        kv = dict(p.split("=", 1) for p in parts[3:] if "=" in p)
        if kv.get("body_sha"):
            legacy.add((parts[1], parts[2], kv["body_sha"]))
    return ids, legacy

def command_state(text, since=RETRY_SINCE):
    """Журнал -> {msgid: {"attempts": число COMMAND-строк, "result": статус последней RESULT | None,
    "first": ts первой COMMAND}} только для писем (msgid=<...>). Исполнение завершено ТОЛЬКО строкой RESULT."""
    st = {}
    for ln in dict.fromkeys((text or "").splitlines()):      # дубли строк (origin ∪ копия) считаем раз
        m = re.search(r"msgid=(<[^>]+>)\s*$", ln)
        parts = [p.strip() for p in ln.split(" | ")]
        if not m or len(parts) < 4 or ln.startswith("#"):
            continue
        e = st.setdefault(m.group(1), {"attempts": 0, "result": None, "first": None})
        if parts[1] == "RESULT":
            e["result"] = parts[3]
        elif parts[1] in ("TASK", "MERGE", "FILE", "NOTIFY"):
            e["attempts"] += 1
            e["first"] = e["first"] or parts[0]
    return st

def disposition(msgid, state, since=RETRY_SINCE):
    """-> "new" | "done" | "retry" | "exhausted". done: есть RESULT (ok/refused — не повторять) либо команда
    записана ДО RETRY_SINCE (старая, без RESULT-эпохи). retry: COMMAND есть, RESULT нет."""
    e = state.get(msgid)
    if not e or not e["attempts"]:
        return "new" if not e else "done"
    if e["result"] is not None or (e["first"] or "") < since:
        return "done"
    return "exhausted" if e["attempts"] > MAX_RETRIES else "retry"

def executed_keys(path=LOG):
    """Что уже исполнено: Message-ID из журнала + (вид, тема, body_sha) для старых строк без него."""
    if not os.path.exists(path):
        return set(), set()
    with open(path, encoding="utf-8") as f:
        return parse_journal(f.read())

def origin_journal_text():
    """Журнал из origin/main (не из рабочей копии): параллельный прогон мог закоммитить строку
    уже после нашего checkout (гонка 2026-11-01, PR#181 исполнен дважды). Не удалось получить —
    RuntimeError (команда не исполняется), а не «журнал пуст»."""
    sh("git", "fetch", "origin", "main")
    return sh("git", "show", f"origin/main:{LOG}")

def merged_journal(origin_text):
    """Журнал origin/main (снимок или свежее чтение) ∪ рабочая копия (своя свежая строка могла ещё не доехать
    до origin; локальный файл читается КАЖДЫЙ раз — без сети)."""
    local = ""
    if os.path.exists(LOG):
        with open(LOG, encoding="utf-8") as f:
            local = f.read()
    text = (origin_text or "") + "\n" + local
    return text

def decide(origin_text, msgid, kind, subject, raw, token):
    """Решение по письму из текста журнала origin/main (снимок или свежее чтение) ∪ рабочая копия
    (своя свежая строка могла ещё не доехать до origin; локальный файл читается КАЖДЫЙ раз — без сети).
    -> (disp, skip). skip: письмо уже исполнено (Message-ID или legacy-ключ) и это не «исчерпаны повторы»."""
    text = merged_journal(origin_text)
    ids, legacy = parse_journal(text)
    disp = disposition(msgid, command_state(text)) if msgid else "new"
    executed = (msgid and msgid in ids) or (kind, subject, body_sha(raw, token)) in legacy
    return disp, bool(disp != "retry" and executed and disp != "exhausted")

def stale_log_prs(prs, now, minutes=STALE_PR_MINUTES):
    """Открытые PR лога моста (ветка auto/bridge-log-*, из этого же репозитория) старше N минут."""
    out = []
    for p in prs or []:
        if not str(p.get("headRefName") or "").startswith(AUTO_LOG_PREFIX) or p.get("isCrossRepository"):
            continue
        try:
            created = dt.datetime.strptime(p["createdAt"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        except (KeyError, TypeError, ValueError):
            print(f"WARN: PR #{p.get('number')}: createdAt не разобран — не трогаю")   # неизвестно != устарело
            continue
        if now - created >= dt.timedelta(minutes=minutes):
            out.append(p)
    return out

def close_stale_log_prs(now=None):
    """Служебные PR лога моста, оставшиеся после неудачного push/проверки (#401): закрыть + удалить ветку.
    Это не контрольная плоскость. -> номера закрытых. Ошибка — WARN, не падение моста."""
    import json
    now = now or dt.datetime.now(dt.timezone.utc)
    raw = sh("gh", "pr", "list", "--state", "open", "--limit", "100",
             "--json", "number,headRefName,createdAt,isCrossRepository")
    closed = []
    for p in stale_log_prs(json.loads(raw) if (raw or "").strip() else [], now):
        n = str(p["number"])
        r = run_limited(["gh", "pr", "close", n, "--delete-branch", "--comment",
                            f"Мост: висячий служебный PR лога (ветка {p['headRefName']}) старше "
                            f"{STALE_PR_MINUTES} мин — закрыт и ветка удалена (issue #404)."],
                           capture_output=True, text=True)
        if r.returncode == 0:
            closed.append(n)
        else:
            print(f"WARN: не закрыл PR #{n}: {(r.stderr or '').strip()[:200]}")
    return closed

def body_parts(msg):
    """-> (сырой текст после снятия transfer-encoding (QP/base64) и charset, flowed, delsp)."""
    part = None
    if msg.is_multipart():
        for p in msg.walk():
            if p.get_content_type() == "text/plain" and not p.get_filename() \
                    and "attachment" not in str(p.get("Content-Disposition", "")).lower():
                part = p
                break
    else:
        part = msg
    if part is None:
        return "", False, False
    raw = part.get_payload(decode=True) or b""
    text = raw.decode(part.get_content_charset() or "utf-8", errors="replace")
    flowed = (part.get_param("format") or "").lower() == "flowed"
    delsp = (part.get_param("delsp") or "").lower() == "yes"
    return text, flowed, delsp

def body_text(msg):
    return body_parts(msg)[0]

def unflow(text, delsp=False):
    """RFC 3676: строка с хвостовым пробелом — мягкий перенос, склеить со следующей
    (delsp=yes: хвостовой пробел при склейке убрать). Space-stuffing снимается.
    Подпись «-- » не склеивается. Длинные строки не режутся и не теряются."""
    out, buf = [], ""
    for ln in text.split("\n"):
        if ln.startswith(" "):
            ln = ln[1:]
        if ln.endswith(" ") and ln.rstrip() != "--":
            buf += ln[:-1] if delsp else ln
            continue
        out.append(buf + ln)
        buf = ""
    if buf:
        out.append(buf)
    return "\n".join(out)

def normalize_body(text, flowed=False, delsp=False):
    """CRLF/CR -> LF, затем (если format=flowed) разворачивание мягких переносов."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return unflow(text, delsp) if flowed else text

def extract_fenced(body):
    """Содержимое между ПЕРВОЙ открывающей ``` и ПОСЛЕДНЕЙ строкой-закрытием ```
    (внутри файла могут быть свои ```-блоки). None — блока нет."""
    lines = body.split("\n")
    start = next((i for i, l in enumerate(lines) if l.startswith("```")), None)
    if start is None:
        return None
    end = next((i for i in range(len(lines) - 1, start, -1) if lines[i].strip() == "```"), None)
    if end is None:
        return None
    return "\n".join(lines[start + 1:end]) + "\n"

def repo_url():
    slug = os.environ.get("GITHUB_REPOSITORY") or ""
    return f"https://github.com/{slug}" if slug else ""

TASK_MARK = "<!-- consilium-bridge msgid="

def task_marker(msgid):
    return f"{TASK_MARK}{one_line(msgid)} -->" if one_line(msgid) else ""

def first_command_ts(msgid, path=LOG):
    """Время первой COMMAND-строки письма в рабочей копии журнала (после pull). None — строки нет (неизвестно)."""
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        e = command_state(f.read()).get(msgid)
    return (e or {}).get("first")

def _since_param(first_ts):
    """ts первой COMMAND минус 1 час -> ISO-8601 UTC для параметра since. Не разобрано — RuntimeError."""
    try:
        t = dt.datetime.strptime(first_ts, "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        raise TaskListUnknown(f"время первой COMMAND неизвестно или не разобрано ({first_ts!r}): окно перечня не определить, карточка не создаётся")
    return (t - dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

def _issues_page(since, page):
    import json
    slug = os.environ.get("GITHUB_REPOSITORY") or "{owner}/{repo}"
    r = run_limited(["gh", "api", f"repos/{slug}/issues?state=all&since={since}&per_page={TASK_LIST_PER_PAGE}&page={page}"],
                    capture_output=True, text=True, env=gh_env())
    if r.returncode != 0:
        raise TaskListUnknown(f"перечень карточек (стр. {page}): {(r.stderr or '').strip()[:300]}")
    try:
        items = json.loads(r.stdout or "[]")
    except ValueError as e:
        raise TaskListUnknown(f"перечень карточек (стр. {page}): ответ не разобран: {e}")
    if not isinstance(items, list):
        raise TaskListUnknown(f"перечень карточек (стр. {page}): ответ не список")
    return items

def find_task_issue(msgid, first_ts):
    """Повтор после «создано, но таймаут»: карточка с точной меткой письма в теле. Перечень
    GET /repos/{repo}/issues?state=all&since=<COMMAND-1ч>, ВСЕ страницы (не поиск: у поиска задержка индексации,
    «0 найдено» ничего не доказывает; перечень согласован сразу). Предел TASK_LIST_PAGES страниц достигнут полной
    страницей без совпадения — TaskListTruncated; ошибка/тайм-аут — исключение. PR из перечня пропускаются.
    Не найдена на полном перечне -> None. Найдена -> url."""
    mark = task_marker(msgid)
    if not mark:
        return None
    since = _since_param(first_ts)
    for page in range(1, TASK_LIST_PAGES + 1):
        items = _issues_page(since, page)
        for it in items:
            if "pull_request" not in it and mark in (it.get("body") or ""):
                return it.get("html_url") or it.get("url") or f"#{it.get('number')}"
        if len(items) < TASK_LIST_PER_PAGE:
            return None
    raise TaskListTruncated(f"перечень карточек усечён пределом {TASK_LIST_PAGES} страниц без совпадения — "
                            f"отсутствие карточки не доказано, карточка не создаётся")

def do_task(title, body, msgid="", retry=False, first_ts=None):
    if retry:
        found = find_task_issue(msgid, first_ts)
        if found:
            print(f"TASK: карточка этого письма уже есть ({found}) — дубль не создаю")
            return f"issue {found} (уже создан прежней попыткой, дубль не создан)"
    issue_body = body + "\n\n@claude Исполни задачу выше. Правила репозитория — в CLAUDE.md; append-only; именованные отказы; результат через PR."
    if task_marker(msgid):
        issue_body += "\n\n" + task_marker(msgid)
    out = run_limited(["gh", "issue", "create", "--title", title,
                          "--body", issue_body], capture_output=True, text=True, env=gh_env())
    print("issue:", out.stdout or out.stderr)
    if out.returncode != 0:
        raise CommandFailed(f"TASK: issue не создан: {out.stderr.strip()[:300]}")
    return f"issue {out.stdout.strip().splitlines()[-1] if out.stdout.strip() else '(url не получен)'}"

# Контрольная плоскость оператора (DECISION_2026-11-01_KOD_AUTOPILOT, п. 1а): РОВНО эти пути для MERGE.
# Запись на «/» или «_» — префикс (каталог / семейство файлов), остальное — точное имя файла.
MERGE_PROTECTED = (".github/", "CODEOWNERS", "CLAUDE.md",
                   "mailbox/DECISION_", "mailbox/PREREG_", "mailbox/MANDATE_",
                   "tools/validate_artifacts.py", "tools/autocommit.py", "tools/mail_bridge.py",
                   "tools/schedule_guard.py", "tools/llm_clients.py", "tools/daily_audit.py",
                   "tools/monthly_audit.py", "tools/audit_facts.py", "tools/calibrate_auditor.py")
# Заморозка перед субботней публикацией (п. 1в): пятница 00:00 UTC .. воскресенье 08:00 UTC.
FREEZE_PATHS = ("tools/floor1_card.py", "tools/panel_axes.py", "config/")
TESTS_CHECK = "suite"        # имя job в .github/workflows/tests.yml (workflow «suite» = тесты)
BOT_LOGINS = ("claude[bot]", "claude", "app/claude")
TYPE_CODE_RE = re.compile(r"^\s*[-*]?\s*Тип:\s*КОД\b", re.M)
TYPE_LAW_RE = re.compile(r"^\s*[-*]?\s*Тип:\s*ЗАКОН\b", re.M)

def _is_protected(path, protected):
    return any(path.startswith(p) if p.endswith(("/", "_")) else path == p for p in protected)

def in_freeze(now):
    """now — aware datetime. Пт 00:00 UTC (вкл.) .. вс 08:00 UTC (искл.)."""
    now = now.astimezone(dt.timezone.utc)
    wd = now.weekday()
    return wd in (4, 5) or (wd == 6 and now.hour < 8)

def _refuse_merge(n, reason):
    sh("gh", "pr", "comment", n, "--body", f"Мост отказал в merge: {reason}", check=False)
    L.notify(f"Мост отказал в merge PR #{n}: {reason[:200]}. "
             f"{repo_url()}/pull/{n}", L.ACTION)
    raise CommandFailed(f"MERGE REFUSED pr#{n}: {reason}")

def merge_refusal(pr, checks, now):
    """Чистая проверка условий (i)–(v) и путей. -> текст причины отказа либо None (можно сливать).
    Неизвестное (нет поля, нет check-runs, mergeable=UNKNOWN) — отказ, не «наверное можно»."""
    files = [f.get("path", "") for f in (pr.get("files") or [])]
    if not files:
        return "список файлов PR пуст или не получен"
    bad = [f for f in files if _is_protected(f, MERGE_PROTECTED)]
    if bad:
        return f"PR трогает защищённые пути ({', '.join(bad[:5])}). Требуется одобрение оператора в GitHub."
    au = pr.get("author") or {}
    if not (au.get("login") == "claude[bot]" or (au.get("login") in BOT_LOGINS and au.get("is_bot") is True)):
        return f"автор PR — {au.get('login')!r}, не claude[bot]"
    body = pr.get("body") or ""
    if TYPE_LAW_RE.search(body):
        return "в теле PR «Тип: ЗАКОН» — одобряет оператор"
    if not TYPE_CODE_RE.search(body):
        return "в теле PR нет строки «Тип: КОД»"
    runs = (checks or {}).get("check_runs") or []
    if not runs:
        return "тесты не запускались (у головного коммита нет check-runs)"
    if (checks or {}).get("total_count", len(runs)) > len(runs):
        return "список check-runs неполон — статус проверок неизвестен"
    if not any(r.get("name") == TESTS_CHECK for r in runs):
        return "тесты не запускались (среди check-runs нет workflow tests)"
    notok = [f"{r.get('name')}={r.get('status')}/{r.get('conclusion')}" for r in runs
             if not (r.get("status") == "completed" and r.get("conclusion") == "success")]
    if notok:
        return f"проверки не завершены или не успешны ({', '.join(notok[:5])})"
    # pr["mergeable"] — REST-значение: True / False / None (GitHub ещё не посчитал). Не GraphQL.
    if pr.get("mergeable") is False:
        return "конфликты: PR не сливается без конфликтов (REST mergeable=false)"
    if pr.get("mergeable") is not True:
        return "mergeable не вычислен GitHub (REST mergeable=null после повторов)"
    if in_freeze(now):
        frozen = [f for f in files if _is_protected(f, FREEZE_PATHS)]
        if frozen:
            return (f"заморозка перед субботней публикацией (пт 00:00 — вс 08:00 UTC): "
                    f"{', '.join(frozen[:5])}")
    return None

MERGEABLE_RETRIES = 4     # повторов после первого запроса, если REST отдал null
MERGEABLE_PAUSE = 5       # секунд между повторами (сам запрос запускает расчёт на стороне GitHub)

def rest_pr_state(n):
    """REST pulls/N -> (merged, mergeable). merged=True -> повторы не нужны. mergeable: True/False/None
    (null -> до MERGEABLE_RETRIES повторов с паузой; после них None — именованный отказ, не True)."""
    import json
    val = merged = None
    for attempt in range(MERGEABLE_RETRIES + 1):
        if attempt:
            time.sleep(MERGEABLE_PAUSE)
        d = json.loads(sh("gh", "api", f"repos/{{owner}}/{{repo}}/pulls/{n}") or "{}")
        merged, val = d.get("merged"), d.get("mergeable")
        if merged is True or val is not None:
            break
    return merged, val   # не-bool (мусор) отсекает merge_refusal: is not True -> отказ

def rest_mergeable(n):
    """Признак конфликтов из REST (не из GraphQL: `gh pr view --json mergeable` из Actions отдаёт UNKNOWN)."""
    return rest_pr_state(n)[1]

def do_merge(subject, body, now=None):
    m = re.search(r"PR#?(\d+)", subject)
    if not m:
        raise CommandFailed("MERGE: номер PR не найден в теме")
    n = m.group(1)
    import json
    merged, mergeable = rest_pr_state(n)
    if merged is True:   # повторная/параллельная команда: цель достигнута, это не ошибка
        print(f"MERGE pr#{n}: уже слит — ничего не делаю")
        return f"PR #{n} уже был слит"
    pr = json.loads(sh("gh", "pr", "view", n, "--json",
                       "files,author,body,title,headRefOid") or "{}")
    pr["mergeable"] = mergeable
    sha = pr.get("headRefOid") or ""
    checks = {}
    if sha:
        checks = json.loads(sh("gh", "api", f"repos/{{owner}}/{{repo}}/commits/{sha}/check-runs?per_page=100") or "{}")
    why = merge_refusal(pr, checks, now or dt.datetime.now(dt.timezone.utc))
    if why:
        _refuse_merge(n, why)
    title = pr.get("title") or f"PR #{n}"
    r = run_limited(["gh", "pr", "merge", n, "--squash", "--delete-branch",
                        "--match-head-commit", sha,
                        "--subject", f"[CONSILIUM-MERGE] {title} (#{n})",
                        "--body", "Слит мостом без оператора (DECISION_2026-11-01_KOD_AUTOPILOT)."],
                       capture_output=True, text=True)
    print(r.stdout)
    if r.returncode != 0:
        raise CommandFailed(f"MERGE pr#{n} не выполнен: {r.stderr.strip()[:300]}")
    L.notify(f"слит PR #{n}: {title}", L.INFO)
    return f"PR #{n} слит"

def operator_pr_body(content):
    """Тело PR моста начинается с блока «## ДЛЯ ОПЕРАТОРА» (CLAUDE.md, issue #92): блок берётся из
    первых строк файла архитектора. Нет блока в файле -> блок-отказ с причиной, не выдуманное резюме."""
    lines = content.replace("\r\n", "\n").split("\n")
    for i, ln in enumerate(lines[:40]):
        if ln.strip().upper() == "## ДЛЯ ОПЕРАТОРА":
            blk = [ln]
            for nxt in lines[i + 1:i + 12]:
                if nxt.lstrip().startswith("## "):
                    break
                blk.append(nxt)
            return "\n".join(blk).rstrip() + "\n\nФайл правил от архитектора. Merge — только оператор."
    return ("## ДЛЯ ОПЕРАТОРА\n- Что меняется: НЕ УКАЗАНО — в первых 40 строках файла архитектора нет блока "
            "«## ДЛЯ ОПЕРАТОРА».\n- Тип: НЕ УКАЗАН\n- Риск: НЕ УКАЗАН\n\n"
            "Файл правил от архитектора. Merge — только оператор.")

def do_file(subject, body):
    path = parse_command(subject)[1]
    content = extract_fenced(body)
    if content is None or not path or ".." in path:
        raise CommandFailed(f"FILE: нет содержимого в ``` ``` или плохой путь (path={path!r})")
    protected = any(path.startswith(p) for p in PROTECTED)
    if os.path.exists(path) and path.startswith("mailbox/"):
        msg = f"SKIP: файл уже на main: {path} (mailbox неизменяем; изменение — новым файлом с supersedes)"
        print(msg)
        return msg
    if protected:
        br = f"architect/{int(time.time())}"
        sh("git", "checkout", "-b", br)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    if not protected:
        if not autocommit.publish([path], f"architect via bridge: {path}", author="consilium-bridge"):
            raise CommandFailed(f"FILE {path}: публикация не прошла проверку")
        print(f"FILE published: {path}")
        return f"файл {path}"
    sh("git", "add", path)
    sh("git", "commit", "-m", f"architect via bridge: {path}")
    sh("git", "push", "-u", "origin", br)
    r = run_limited(["gh", "pr", "create", "--fill", "--title",
                        f"[ТРЕБУЕТ ОДОБРЕНИЯ ОПЕРАТОРА] {path}",
                        "--body", operator_pr_body(content)],
                       capture_output=True, text=True, env=dict(os.environ))
    sh("git", "checkout", "main")
    if r.returncode != 0:
        raise CommandFailed(f"FILE {path}: PR не создан: {r.stderr.strip()[:300]}")
    url = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    L.notify(f"PR «ТРЕБУЕТ ОДОБРЕНИЯ ОПЕРАТОРА»: {path} {url}", L.ACTION)
    print(f"FILE -> PR (protected): {path} {url}")
    return f"файл {path}: PR оператору {url or '(url не получен)'}"

def notify_level(title):
    """Тема [CONSILIUM-NOTIFY]: «!ACTION ...» / «!ALARM ...» -> уровень, иначе INFO.
    -> (уровень, тема без метки). Метка — отдельное слово: «!ACTIONS» меткой не является."""
    first, _, tail = title.strip().partition(" ")
    if first in ("!ACTION", "!ALARM"):
        return first[1:], tail.strip()
    return L.INFO, title

def do_notify(title, body):
    level, title = notify_level(title)
    text = (title + ("\n" + body if body else "")).strip() or "(пустое уведомление)"
    if not L.notify(text, level):
        raise CommandFailed("NOTIFY: Telegram не принял сообщение (нет секретов или ошибка отправки)")
    return f"уведомление отправлено ({level})"

ALL_MAIL = '"[Gmail]/All Mail"'

def _select_ok(M, box):
    """select readonly; True только при ответе OK (imaplib при отказе сервера возвращает 'NO', не бросает)."""
    try:
        typ, _ = M.select(box, readonly=True)
    except imaplib.IMAP4.error:
        return False
    return typ == "OK"

def open_mailbox(M):
    """Команды могут быть убраны из INBOX фильтром оператора -> читаем «All Mail».
    1) "[Gmail]/All Mail"; 2) папка с атрибутом \\All из LIST (другой язык интерфейса);
    3) откат на INBOX с WARN. -> имя выбранной папки. Только readonly."""
    if _select_ok(M, ALL_MAIL):
        return ALL_MAIL
    try:
        typ, boxes = M.list()
    except imaplib.IMAP4.error:
        typ, boxes = "NO", []
    for raw in (boxes or []) if typ == "OK" else []:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        m = re.match(r'\((?P<attrs>[^)]*)\)\s+(?:"[^"]*"|NIL)\s+(?P<name>.+)$', line)
        if m and "\\All" in m.group("attrs").split():
            name = m.group("name").strip()
            if not name.startswith('"'):
                name = '"' + name + '"'
            if _select_ok(M, name):
                return name
    print(f"WARN: не удалось выбрать {ALL_MAIL} и папку с атрибутом \\All; откат на INBOX "
          "(команды, убранные фильтром из входящих, не будут видны)")
    if not _select_ok(M, "INBOX"):
        raise CommandFailed("IMAP: не удалось выбрать ни All Mail, ни INBOX")
    return "INBOX"

HDR_FIELDS = "(BODY.PEEK[HEADER.FIELDS (SUBJECT FROM MESSAGE-ID)])"
HDR_BATCH = 100          # номеров писем в одном пакетном запросе заголовков

def _fetch_headers(M, chunk):
    """Пакетный запрос заголовков -> {номер(bytes): bytes заголовка}. PEEK: флаги не меняются."""
    _, md = M.fetch(b",".join(chunk), HDR_FIELDS)
    got = {}
    for item in md or []:
        if isinstance(item, tuple) and item[0]:
            got[item[0].split()[0]] = item[1]
    return got

def recent_commands(M, days=WINDOW_DAYS, stats=None):
    """Письма за N дней с тегом в теме. Флаг UNSEEN не используется; PEEK — флаги не меняются.
    IMAP SUBJECT — подстрока, поэтому точный отбор делается на клиенте (parse_command).
    Issue #695: сначала ТОЛЬКО заголовки (пакетами), тело целиком — лениво, через full_message(), и только
    для писем-команд, которые по журналу ещё не исполнены. Письмо, чей заголовок не вернулся, грузится
    целиком как раньше (неизвестное не отбрасывается молча). stats: found / commands / bodies."""
    stats = stats if stats is not None else {}
    since = (dt.date.today() - dt.timedelta(days=days)).strftime("%d-%b-%Y")
    _, data = M.search(None, f'(SINCE {since} SUBJECT "[CONSILIUM-")')
    nums = data[0].split()
    stats.update(found=len(nums), commands=0, bodies=0)

    def loader(i):
        def load():
            stats["bodies"] += 1
            _, md = M.fetch(i, "(BODY.PEEK[])")
            return email.message_from_bytes(md[0][1])
        return load

    found = []
    for k in range(0, len(nums), HDR_BATCH):
        chunk = nums[k:k + HDR_BATCH]
        got = _fetch_headers(M, chunk)
        for i in chunk:
            if i in got:
                msg = email.message_from_bytes(got[i])
                msg._bridge_load_body = loader(i)
            else:
                msg = loader(i)()         # заголовок не вернулся: полный разбор, а не молчаливый пропуск
                print(f"WARN: IMAP не вернул заголовок письма {i!r} — загружено целиком", flush=True)
            subject = decode_hdr(msg["Subject"])
            if parse_command(subject):
                found.append((msg, subject))
    stats["commands"] = len(found)
    return found

def full_message(msg):
    """Письмо целиком: для заголовочного — ленивая загрузка тела (PEEK); полное письмо возвращается как есть."""
    load = getattr(msg, "_bridge_load_body", None)
    return load() if load else msg

def skip_by_msgid(origin_text, msgid):
    """Письмо уже исполнено по Message-ID (тело для решения не нужно). Те же правила, что в decide()."""
    if not msgid:
        return False
    text = merged_journal(origin_text)
    return msgid in parse_journal(text)[0] and disposition(msgid, command_state(text)) not in ("retry", "exhausted")

def _hard_exit(code):
    """Жёсткий выход из потока-сторожа (sys.exit в не-главном потоке процесс не завершает). Отдельная
    функция, чтобы тест мог подменить её и не убить прогон тестов."""
    sys.stdout.flush(); sys.stderr.flush()
    os._exit(code)

def _main_thread_stack():
    import traceback
    fr = sys._current_frames().get(threading.main_thread().ident)
    return "".join(traceback.format_stack(fr)) if fr else "(стек главного потока недоступен)"

def _unfinished_state():
    """Что мог оставить прерванный запуск: текущая ветка и открытые PR лога моста. Каждый вызов ограничен
    WD_DIAG_TIMEOUT; не определилось — названо словами, не молчанием."""
    parts = []
    try:
        r = run_limited(["git", "branch", "--show-current"], timeout=WD_DIAG_TIMEOUT, capture_output=True, text=True)
        br = (r.stdout or "").strip()
        parts.append(f"ветка={br or '(detached/пусто)'}" + ("" if br in ("main", "") else " — НЕ main, лог мог остаться на ветке"))
    except Exception as e:
        parts.append(f"ветка не определена: {str(e)[:80]}")
    try:
        r = run_limited(["gh", "pr", "list", "--state", "open", "--limit", "50", "--json", "number,headRefName"],
                        timeout=WD_DIAG_TIMEOUT, capture_output=True, text=True)
        import json
        open_prs = [f"#{p['number']} {p['headRefName']}" for p in json.loads(r.stdout or "[]")
                    if str(p.get("headRefName", "")).startswith(AUTO_LOG_PREFIX)]
        parts.append("открытые PR лога: " + (", ".join(open_prs) or "нет"))
    except Exception as e:
        parts.append(f"PR лога не определены: {str(e)[:80]}")
    return "; ".join(parts)

def _watchdog_fire(limit):
    """main() не уложился в предел: назвать, на чём стоит, ALARM, выход с ошибкой (код 2)."""
    stack = _main_thread_stack()
    where = _STAGE[0]
    left = _unfinished_state()
    print(f"WATCHDOG: main() не завершился за {limit}s — процесс завершается с ошибкой.\n"
          f"Этап: {where}\nМогло остаться незавершённым: {left}\nСтоит здесь:\n{stack}", flush=True)
    try:
        L.notify(f"Мост завис: main() не завершился за {limit}s и снят сторожем. Этап: {where}. "
                 f"Незавершённое: {left[:300]}. Где стоял: {stack.strip().splitlines()[-2:]}", L.ALARM)
    except Exception as e:
        print(f"WARN: ALARM сторожа не отправлен: {e!r}", flush=True)
    _hard_exit(2)

def main():
    """Сторож: _run() дольше MAIN_LIMIT -> печать стека, ALARM, exit 2. Второй рубеж — faulthandler
    (C-поток, срабатывает и при зависании самого сторожа/уведомления/завершения интерпретера)."""
    import faulthandler
    limit = MAIN_LIMIT
    timer = threading.Timer(limit, _watchdog_fire, (limit,))
    timer.daemon = True
    timer.start()
    faulthandler.dump_traceback_later(limit + WD_GRACE, exit=True)
    try:
        _run()
    except CallTimeout as e:   # вызов без ответа вне try-блоков _run: именованный отказ, не голая трассировка
        print(f"TIMEOUT (нет перехвата выше): {e}", flush=True)
        try:
            L.notify(f"Мост: вызов не вернулся за предел времени: {str(e)[:200]}", L.ALARM)
        finally:
            sys.exit(1)
    finally:
        timer.cancel()
        faulthandler.cancel_dump_traceback_later()

def _run():
    t_run = time.monotonic()
    addr = os.environ["GMAIL_ADDRESS"]; pwd = os.environ["GMAIL_APP_PASSWORD"]
    token = os.environ.get("MAIL_AUTH_TOKEN", "")
    sh("git", "config", "user.name", "consilium-bridge")
    sh("git", "config", "user.email", "actions@github.com")
    failures = []
    imap_stats, M = {}, None
    try:   # прямые задачи архитектора не зависят от почты: ошибка IMAP ниже их не отменяет
        with stage("TASK-DIRECT"):
            sh("git", "checkout", "main", check=False)
            sh("git", "pull", "--rebase", check=False)
            print(f"bridge: TASK-DIRECT дописано строк: {log_direct_tasks()}")
    except CallTimeout as e:
        timeout_failure(failures, "TASK-DIRECT: журнал прямых задач не обновлён (предел времени)", e)
    except Exception as e:
        print(f"TASK-DIRECT FAILED: {e}")
        failures.append(f"TASK-DIRECT: журнал прямых задач не обновлён ({e})")
    try:   # служебная уборка не зависит ни от почты, ни от TASK-DIRECT и красным job не делает
        with stage("уборка висячих PR лога"):
            closed = close_stale_log_prs()
        print(f"bridge: закрыто висячих PR лога моста: {len(closed)} {closed or ''}".rstrip())
    except CallTimeout as e:   # уборка красным не делает, но ЗАВИСАНИЕ вызова молчанием не бывает
        timeout_failure(failures, "уборка PR лога (предел времени)", e)
    except Exception as e:
        print(f"WARN: уборка висячих PR лога не выполнена: {e}")
    try:
        with stage("IMAP"):
            M = imaplib.IMAP4_SSL("imap.gmail.com", timeout=IMAP_TIMEOUT)   # открыт до конца цикла: тела — лениво
            M.login(addr, pwd); box = open_mailbox(M)
            print(f"bridge: mailbox {box}")
            cands = recent_commands(M, stats=imap_stats)
    except (socket.timeout, TimeoutError) as e:   # IMAP молчит дольше IMAP_TIMEOUT на одной операции
        print(f"TIMEOUT: IMAP не ответил за {IMAP_TIMEOUT}s: {e!r}")
        failures.append(f"IMAP: нет ответа за {IMAP_TIMEOUT}s — почта не прочитана, команды не разобраны")
        cands = []
    print(f"bridge: IMAP: найдено поиском {imap_stats.get('found', 0)} писем, команд {len(cands)}", flush=True)
    print(f"bridge: {len(cands)} command-subject message(s) in last {WINDOW_DAYS}d", flush=True)
    snap, snap_err = None, ""    # ОДНО чтение журнала origin перед циклом: по нему решается SKIP (журнал только дописывается)
    if cands:
        try:
            with stage("снимок журнала origin"):
                snap = origin_journal_text()
        except CallTimeout as e:
            print(f"TIMEOUT [снимок журнала origin]: {e}", flush=True)
            snap_err = f"предел времени: {e}"
        except Exception as e:
            snap_err = str(e)
    with stage("цикл по письмам"):
        for msg, subject in cands:
            kind, rest = parse_command(subject)
            sender = decode_hdr(msg["From"])
            msgid = (msg["Message-ID"] or "").strip()
            if snap is None:
                print(f"JOURNAL UNREADABLE, command skipped [{kind}] {subject}: {snap_err}")
                failures.append(f"{kind} {subject}: журнал origin/main не прочитан ({snap_err})")
                continue
            if skip_by_msgid(snap, msgid):    # решение по Message-ID: тело не грузится
                print(f"SKIP (уже исполнено) {kind} {msgid}")
                continue
            try:
                msg = full_message(msg)
            except Exception as e:            # IMAP-сбой/таймаут при загрузке тела: именованный отказ, цикл идёт дальше
                print(f"IMAP BODY FAILED, command skipped [{kind}] {subject}: {e!r}", flush=True)
                failures.append(f"{kind} {subject}: тело письма не загружено ({e!r}), повтор на следующем запуске")
                continue
            raw, flowed, delsp = body_parts(msg)
            disp, skip = decide(snap, msgid, kind, subject, raw, token)
            if skip:
                print(f"SKIP (уже исполнено) {kind} {msgid or '(без Message-ID)'}")
                continue
            if disp == "retry":      # COMMAND есть, RESULT нет: исполнение не завершено -> повтор (issue #404)
                print(f"RETRY (нет RESULT) {kind} {msgid}")
            if addr.lower() not in sender.lower():
                print(f"REJECT (from={sender}): {subject}"); continue
            body = normalize_body(raw, flowed, delsp)
            if token and f"AUTH: {token}" not in body:
                print(f"REJECT (no auth token): {subject}"); continue
            body = body.replace(f"AUTH: {token}", "").strip() if token else body.strip()
            try:
                sh("git", "checkout", "main", check=False)
                sh("git", "pull", "--rebase", check=False)   # лог пишется поверх свежего main
                # Письмо по снимку НЕ исполнено: непосредственно перед исполнением — СВЕЖИЙ origin и повторная проверка
                # (параллельный прогон мог исполнить его после снимка). «Исполняется только по свежему журналу».
                disp, skip = decide(origin_journal_text(), msgid, kind, subject, raw, token)
            except CallTimeout as e:
                timeout_failure(failures, f"{kind} {subject} (подготовка/свежий журнал)", e)
                continue
            except Exception as e:
                print(f"JOURNAL UNREADABLE, command skipped [{kind}] {subject}: {e}")
                failures.append(f"{kind} {subject}: журнал origin/main не прочитан ({e})")
                continue
            if skip:
                print(f"SKIP (уже исполнено, по свежему журналу) {kind} {msgid or '(без Message-ID)'}")
                continue
            if disp == "exhausted":
                reason = f"исчерпаны повторы ({MAX_RETRIES}): RESULT так и не получен — {TRANSIENT} или обрыв прогона"
                try:
                    log_result(kind, subject, msgid, "refused", reason)
                except CallTimeout as e:
                    timeout_failure(failures, f"{kind} {subject}: RESULT (исчерпаны повторы) не записан (предел времени)", e)
                except Exception as le:
                    print(f"WARN: RESULT (исчерпаны повторы) не записан: {le}")
                try:
                    L.notify(f"Мост: команда {kind} «{subject[:80]}» не исполнена: {reason}. "
                             f"Повтор — новым письмом.", L.ACTION)
                except Exception as ne:   # сбой Telegram не прерывает цикл: строка в журнал и в failures
                    print(f"NOTIFY FAILED [EXHAUSTED {kind}]: {ne}", flush=True)
                    failures.append(f"{kind} {subject}: уведомление EXHAUSTED не доставлено ({ne})")
                print(f"EXHAUSTED {kind} {msgid}: {reason}")
                continue
            try:
                log_command(kind, subject, raw, msgid, token)  # след ДО исполнения
            except CallTimeout as e:   # исход публикации лога неизвестен: не WARN/INFO, красный; команда НЕ исполняется
                timeout_failure(failures, f"{kind} {subject}: лог команды (предел времени), команда не исполнена", e)
                _back_to_main(failures)
                continue
            except Exception as e:
                _back_to_main(failures)
                if is_transient(str(e)):   # push/PR лога упал на стороне GitHub: команда не исполнена, строки в main нет
                    print(f"INFO {TRANSIENT}: лог команды не записан, повтор на следующем запуске [{kind}] {subject}: {e}")
                    continue
                print(f"LOG FAILED, command skipped [{kind}] {subject}: {e}")
                failures.append(f"{kind} {subject}: лог не записан ({e})")
                continue
            try:
                with stage(f"команда {kind}"):
                    result = {"TASK": lambda: do_task(rest or "Задача архитектора", body, msgid, disp == "retry", first_command_ts(msgid)),
                              "MERGE": lambda: do_merge(subject, body),
                              "FILE": lambda: do_file(subject, body),
                              "NOTIFY": lambda: do_notify(rest, body)}[kind]()
                if isinstance(result, str) and result.startswith("SKIP"):
                    log_result(kind, subject, msgid, "refused", result)
                else:
                    log_result(kind, subject, msgid, "ok",
                               result if isinstance(result, str) else "исполнитель не вернул описание результата")
            except CallTimeout as e:   # вызов завис: исход неизвестен -> RESULT НЕ пишем (ни ok, ни refused), повтор по журналу
                timeout_failure(failures, f"{kind} {subject} (RESULT не записан, повтор на следующем запуске)", e)
                _back_to_main(failures)
            except TaskListUnknown as e:   # «карточки нет» не доказано (усечение/ошибка перечня): не создавать, RESULT не писать, красный
                print(f"TASK-LIST-UNKNOWN [{kind}] {subject}: {e} — RESULT не записан, повтор на следующем запуске", flush=True)
                failures.append(f"{kind} {subject}: {e} (RESULT не записан, повтор на следующем запуске)")
                _back_to_main(failures)
            except Exception as e:
                _back_to_main(failures)
                if is_transient(str(e)):   # RESULT НЕ пишем: его отсутствие и есть сигнал повтора; job не красный
                    print(f"INFO {TRANSIENT}: [{kind}] {subject}: {e} — повтор на следующем запуске")
                    continue
                print(f"EXEC ERROR [{kind}] {subject}: {e}")
                failures.append(f"{kind} {subject}: {e}")
                try:
                    log_result(kind, subject, msgid, "refused", str(e))
                except CallTimeout as te:   # RESULT refused не записан из-за зависания: красный уже есть, строка именованная
                    print(f"TIMEOUT [RESULT refused {kind}]: {te} — RESULT не записан, повтор на следующем запуске", flush=True)
                    failures.append(f"{kind} {subject}: RESULT (refused) не записан: {te}")
                except Exception as le:
                    print(f"WARN: RESULT (refused) не записан: {le}")
    print(f"bridge: IMAP: найдено {imap_stats.get('found', 0)}, команд {imap_stats.get('commands', 0)}, "
          f"тел загружено {imap_stats.get('bodies', 0)}", flush=True)
    if M is not None:
        try:
            M.logout()
        except Exception as e:
            print(f"WARN: IMAP logout: {e!r}", flush=True)
    print(f"STAGE весь запуск: {time.monotonic() - t_run:.1f}s", flush=True)
    if failures:
        L.notify(f"Мост: не исполнено {len(failures)} команд(ы): " + "; ".join(f[:120] for f in failures[:3]), L.ALARM)
        sys.exit(1)

def _back_to_main(failures):
    """Вернуться на main после сбоя; зависание самого возврата — тоже красное, не молчание."""
    try:
        sh("git", "checkout", "main", check=False)
    except CallTimeout as e:
        timeout_failure(failures, "возврат на main", e)

if __name__ == "__main__":
    main()
