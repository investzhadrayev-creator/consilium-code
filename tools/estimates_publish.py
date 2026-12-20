#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Публикация снимков ожиданий аналитиков в ЗАКРЫТОЕ хранилище consilium-data (условия Alpha Vantage:
бесплатное использование только личное, данные не должны быть доступны другим людям).

    python3 tools/estimates_publish.py --as-of YYYY-MM-DD --out-dir Reports/estimates_snapshots

В ЭТО (открытое) хранилище ничего не пишется: ни коммитов, ни PR, ни autocommit. Путь:
  1. проверка каталога дня (ключа нет в файлах, токена нет в файлах, есть MANIFEST.json, только .json);
  2. клон https://github.com/<DATA_REPO>.git во ВРЕМЕННЫЙ каталог; токен передаётся заголовком через
     переменные окружения git (GIT_CONFIG_*): его нет в URL, `git remote -v`, .git/config, аргументах
     процесса, файлах, сообщениях и журнале (любой вывод git вычищается от токена);
  3. <out-dir>/<as-of>/ -> estimates_snapshots/<as-of>/ в клоне; append-only: день уже есть -> ничего не
     делаем (код 0); существующие файлы не перезаписываются и не удаляются (в индексе допустимы только
     добавления под estimates_snapshots/<as-of>/);
  4. коммит и push прямо в main закрытого хранилища (правил и PR там нет).
Коды: 0 опубликовано / день уже там; 1 отказ проверки или публикации.
"""
import argparse
import base64
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse

sys.dont_write_bytecode = True

KEY_ENV = "ALPHAVANTAGE_KEY"
TOKEN_ENV = "DATA_REPO_TOKEN"
DATA_REPO = "investzhadrayev-creator/consilium-data"
DATA_URL = "https://github.com/%s.git" % DATA_REPO
DEST = "estimates_snapshots"
APIKEY_RE = re.compile(r"apikey=([^&\s\"']*)", re.I)


def secret_forms(value):
    """Все виды, в которых значение могло бы попасть в файл или вывод: сырое, URL-кодированное, base64 (Basic)."""
    if not value:
        return set()
    return {value, urllib.parse.quote(value, safe=""), urllib.parse.quote_plus(value),
            base64.b64encode(value.encode()).decode(),
            base64.b64encode(("x-access-token:" + value).encode()).decode()}


def scrub(text, token):
    for x in sorted(secret_forms(token), key=len, reverse=True):
        text = text.replace(x, "***")
    return text


def check_day_dir(day_dir, key, token):
    """-> список именованных отказов; пусто = проверка пройдена."""
    problems = []
    if not key:
        problems.append("%s не задан: проверить, что ключа нет в файлах, нечем -- публикация запрещена" % KEY_ENV)
    if not token:
        problems.append("%s не задан: в закрытое хранилище %s писать нечем -- публикация запрещена"
                        % (TOKEN_ENV, DATA_REPO))
    if problems:
        return problems
    if not os.path.isdir(day_dir):
        return ["нет каталога дня %s" % day_dir]
    names = sorted(os.listdir(day_dir))
    if "MANIFEST.json" not in names:
        problems.append("в %s нет MANIFEST.json" % day_dir)
    needles = {"ключ Alpha Vantage": secret_forms(key), TOKEN_ENV: secret_forms(token)}
    for n in names:
        path = os.path.join(day_dir, n)
        if not n.endswith(".json") or not os.path.isfile(path):
            problems.append("недопустимый файл в каталоге дня: %s" % n)
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        for what, forms in needles.items():
            if any(x in text for x in forms):
                problems.append("значение %s найдено в файле %s" % (what, n))   # само значение не пишем
        for m in APIKEY_RE.finditer(text):
            if m.group(1) != "REDACTED":
                problems.append("apikey= без REDACTED в файле %s" % n)
                break
    return problems


def _git(args, cwd, token, runner):
    """-> (rc, stdout, stderr), всё вычищено от токена. Токен — только в окружении (заголовок), не в аргументах."""
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader",
                "GIT_CONFIG_VALUE_0": "Authorization: Basic " +
                base64.b64encode(("x-access-token:" + token).encode()).decode()})
    rc, out, err = runner(["git"] + list(args), cwd, env)
    return rc, scrub(out or "", token), scrub(err or "", token)


def _run(cmd, cwd, env):
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", "%s: %s" % (type(e).__name__, e)
    return r.returncode, r.stdout, r.stderr


def publish(as_of, out_dir, key, token, repo_url=DATA_URL, runner=_run, out=print, on_clone=None):
    """-> код выхода. runner(cmd, cwd, env) -> (rc, out, err); repo_url/runner подменяются в тестах."""
    day_dir = os.path.join(out_dir, as_of)
    problems = check_day_dir(day_dir, key, token)
    if problems:
        for p in problems:
            out("ОТКАЗ проверки перед публикацией: %s" % scrub(p, token))
        out("ничего не публикуется")
        return 1

    def git(args, cwd):
        return _git(args, cwd, token, runner)

    def fail(what, rc, err):
        out("ОТКАЗ публикации в %s: %s (код %s): %s" % (DATA_REPO, what, rc, scrub(err, token).strip()[:300]))
        out("ничего не опубликовано")
        return 1

    rel = "%s/%s" % (DEST, as_of)
    with tempfile.TemporaryDirectory(prefix="consilium-data-") as tmp:
        clone = os.path.join(tmp, "repo")
        rc, _, err = git(["clone", "--quiet", "--depth", "1", "--branch", "main", repo_url, clone], tmp)
        if rc != 0:
            return fail("клон", rc, err)
        for attempt in range(3):
            if os.path.exists(os.path.join(clone, rel)):          # append-only: день уже есть -> не трогаем
                out("день %s уже есть в %s: ничего не делаем" % (as_of, DATA_REPO))
                return 0
            os.makedirs(os.path.join(clone, DEST), exist_ok=True)
            shutil.copytree(day_dir, os.path.join(clone, rel))
            rc, _, err = git(["add", "--", rel], clone)
            if rc != 0:
                return fail("git add", rc, err)
            rc, names, err = git(["diff", "--cached", "--name-status"], clone)
            lines = [l for l in names.splitlines() if l.strip()]
            if rc != 0 or not lines or any(not (l.startswith("A\t%s/" % rel)) for l in lines):
                return fail("в индексе не только добавления под %s/" % rel, rc, err or "\n".join(lines)[:200])
            rc, _, err = git(["-c", "user.name=consilium-snapshot", "-c", "user.email=consilium-snapshot@users.noreply.github.com",
                              "commit", "--quiet", "-m", "estimates snapshot %s" % as_of], clone)
            if rc != 0:
                return fail("git commit", rc, err)
            rc, _, err = git(["push", "--quiet", "origin", "HEAD:main"], clone)
            if rc == 0:
                if on_clone:
                    on_clone(clone)
                out("опубликовано в %s: %s/ (файлов: %d)" % (DATA_REPO, rel, len(lines)))
                return 0
            if attempt == 2:
                return fail("git push", rc, err)
            # основной ветки коснулся кто-то ещё: откат своего коммита, свежая версия, повтор (день могли записать до нас)
            for a in (["reset", "--hard", "--quiet", "HEAD~1"], ["pull", "--quiet", "--ff-only", "origin", "main"]):
                rc2, _, err2 = git(a, clone)
                if rc2 != 0:
                    return fail("git " + a[0], rc2, err2)
    return 1


def main(argv=None, **kw):
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", a.as_of):
        print("--as-of должен быть YYYY-MM-DD")
        return 2
    return publish(a.as_of, a.out_dir, os.environ.get(KEY_ENV), os.environ.get(TOKEN_ENV), **kw)


if __name__ == "__main__":
    sys.exit(main())
