#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Публикация данных автоматикой БЕЗ обхода замка main (DECISION 2026-10-18).
Каждый автокоммит идёт так: своя ветка auto/* → PR → встроенная проверка
validate_artifacts.py (BASE=main) → squash-merge стандартным токеном Actions.
Main защищён ruleset без исключений для автоматики; данные (journal/, Reports/,
mailbox/ данные) не принадлежат CODEOWNERS, поэтому merge не требует оператора.
Провал проверки → PR остаётся открытым, issue [RED], выход 1 — ничего не сливается.
CLI: python3 tools/autocommit.py "<сообщение>" <путь> [<путь> ...]"""
import os, re, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

CALL_TIMEOUT = 180       # сек на ОДИН внешний вызов (git/gh); дольше — именованный отказ CallTimeout (issue #695)
VALIDATE_TIMEOUT = 300   # сек на validate_artifacts.py
SLOW_CALL = 5            # сек: внешний вызов дольше — отдельная строка SLOW-CALL в журнал (issue #695, п. 3)

class CallTimeout(RuntimeError):
    """Внешний вызов не вернулся за предел времени. Не «ошибка команды» и не «пусто»: вызывающий обязан
    сделать запуск красным и НЕ писать RESULT ok (повтор — по журналу)."""

def run_limited(cmd, timeout=None, **kw):
    """subprocess.run с обязательным пределом. Истёк -> строка в журнал запуска (какой вызов, сколько ждал)
    и CallTimeout. Процесс убивает сам subprocess.run."""
    timeout = CALL_TIMEOUT if timeout is None else timeout
    what = " ".join(str(c) for c in cmd)[:200]
    t0 = time.monotonic()
    try:
        return subprocess.run(cmd, timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        print(f"TIMEOUT: вызов не завершился за {timeout}s и убит: {what}", flush=True)
        raise CallTimeout(f"TIMEOUT {timeout}s: {what}")
    finally:
        spent = time.monotonic() - t0
        if spent > SLOW_CALL:   # без этой строки причину медленных запусков не найти
            print(f"SLOW-CALL: {spent:.1f}s {what}", flush=True)

def sh(*cmd, check=True, env=None):
    r = run_limited(cmd, capture_output=True, text=True, env=env)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)}: {r.stderr.strip()[:500]}")
    return r.stdout.strip()

def publish(paths, message, author="consilium-auto"):
    sh("git", "config", "user.name", author)
    sh("git", "config", "user.email", "actions@github.com")
    sh("git", "add", "--", *paths)
    if not sh("git", "diff", "--cached", "--name-only"):
        print("autocommit: изменений нет —", message)
        return True
    slug = re.sub(r"[^a-z0-9]+", "-", message.lower())[:40].strip("-") or "data"
    branch = f"auto/{slug}-{int(time.time())}"
    sh("git", "checkout", "-b", branch)
    sh("git", "commit", "-m", message)
    sh("git", "push", "-u", "origin", branch)
    sh("git", "fetch", "origin", "main")
    base = sh("git", "merge-base", "origin/main", "HEAD")
    env = dict(os.environ, BASE=base, HEAD="HEAD")
    v = run_limited([sys.executable, "tools/validate_artifacts.py"], timeout=VALIDATE_TIMEOUT,
                    capture_output=True, text=True, env=env)
    print(v.stdout)
    sh("gh", "pr", "create", "--base", "main", "--head", branch,
       "--title", f"[auto] {message}",
       "--body", "Автокоммит данных. Встроенная проверка:\n```\n"
                 + (v.stdout[-3000:] or "(пусто)") + "\n```")
    if v.returncode != 0:
        sh("gh", "issue", "create", "--title", f"[RED] Автокоммит не прошёл проверку: {message}",
           "--body", f"Ветка {branch} не слита. Вывод валидатора:\n```\n{v.stdout[-3000:]}\n```",
           check=False)
        sh("git", "checkout", "main", check=False)
        print("autocommit: ПРОВЕРКА ПРОВАЛЕНА — PR оставлен открытым")
        try:
            import llm_clients
            llm_clients.notify(f"[RED] Автокоммит не прошёл проверку: {message} (ветка {branch})", llm_clients.ALARM)
        except Exception as e:  # уведомление не должно маскировать отказ
            print("WARN: notify failed:", repr(e)[:200])
        return False
    for attempt in range(3):
        r = run_limited(["gh", "pr", "merge", branch, "--squash", "--delete-branch"],
                        capture_output=True, text=True)
        if r.returncode == 0:
            break
        print(f"autocommit: merge попытка {attempt + 1}: {r.stderr.strip()[:300]}")
        time.sleep(15)
    else:
        sh("git", "checkout", "main", check=False)
        raise RuntimeError(f"autocommit: не удалось слить {branch}")
    sh("git", "checkout", "main")
    sh("git", "pull", "--ff-only", "origin", "main", check=False)
    print("autocommit: слито —", message)
    return True

def publish_named(paths, message, author="consilium-auto"):
    """publish для всех вызывающих, кроме моста: CallTimeout -> именованный отказ + ALARM + False
    (вызывающий и так превращает False в «НЕ опубликован» и код выхода 1), а не голая трассировка.
    Ветка/PR могли остаться открытыми — это названо в строке. Мост вызывает publish напрямую:
    ему таймаут нужен как исключение (RESULT не писать)."""
    try:
        return publish(paths, message, author=author)
    except CallTimeout as e:
        print(f"TIMEOUT: публикация «{message}» не завершена: {e}. Ветка auto/* и PR могли остаться "
              f"открытыми, локально — checkout на ней; результат НЕ опубликован.", flush=True)
        try:
            import llm_clients
            llm_clients.notify(f"Автокоммит «{message}»: вызов не вернулся за предел времени ({str(e)[:160]}). "
                               f"Результат не опубликован.", llm_clients.ALARM)
        except Exception as ne:  # уведомление не должно маскировать отказ
            print("WARN: notify failed:", repr(ne)[:200])
        return False

def publish_or_exit(paths, message, author="consilium-auto"):
    """Зелёный job при неопубликованном результате запрещён: False -> код выхода 1."""
    if not publish_named(paths, message, author=author):
        print("autocommit: результат НЕ опубликован -> exit 1")
        sys.exit(1)

if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("usage: autocommit.py <message> <path> [<path>...]")
    sys.exit(0 if publish_named(sys.argv[2:], sys.argv[1]) else 1)
