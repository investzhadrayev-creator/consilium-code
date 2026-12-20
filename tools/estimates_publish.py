#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Публикация снимков ожиданий аналитиков в ЗАКРЫТОЕ хранилище consilium-data (условия Alpha Vantage: данные не для других).

    python3 tools/estimates_publish.py --as-of YYYY-MM-DD --out-dir Reports/estimates_snapshots

Данные поставщика в этом (открытом) хранилище не публикуются никак: ни PR, ни коммит, ни артефакт.
Путь: проверка каталога дня -> клон investzhadrayev-creator/consilium-data по HTTPS (токен DATA_REPO_TOKEN передаётся
переменными окружения GIT_CONFIG_* процессу git: в argv, .git/config, `git remote -v`, файлах и сообщениях его нет)
во временный каталог -> копия <out-dir>/<as-of>/ в estimates_snapshots/<as-of>/ -> коммит и push в main закрытого хранилища.
Append-only: день уже есть -> ничего не делается (код 0); существующие файлы не перезаписываются.

Проверка перед публикацией (любой провал = ничего не публикуется, код 1):
  * DATA_REPO_TOKEN не задан -> именованный отказ;
  * ключ ALPHAVANTAGE_KEY не задан -> проверить нечего -> отказ (отсутствие проверки не равно «чисто»);
  * значение ключа ИЛИ значение DATA_REPO_TOKEN (сырое и URL-кодированное) найдено в любом файле каталога дня;
  * в файле есть apikey= с чем-либо, кроме REDACTED;
  * каталога дня нет / он пуст / в нём нет MANIFEST.json / есть не-.json файл.
Коды: 0 опубликовано (или день уже был); 1 отказ проверки или публикации.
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
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

KEY_ENV = "ALPHAVANTAGE_KEY"
TOKEN_ENV = "DATA_REPO_TOKEN"
DATA_REPO = "investzhadrayev-creator/consilium-data"
DATA_URL = "https://github.com/%s.git" % DATA_REPO
DEST = "estimates_snapshots"
APIKEY_RE = re.compile(r"apikey=([^&\s\"']*)", re.I)


def _forms(v):
    return {v, urllib.parse.quote(v, safe=""), urllib.parse.quote_plus(v)}


def check_day_dir(day_dir, key, token=None):
    """-> список именованных отказов; пусто = проверка пройдена. token — значение DATA_REPO_TOKEN (тоже не должно быть в файлах)."""
    if not key:
        return ["%s не задан: проверить, что ключа нет в файлах, нечем -- публикация запрещена" % KEY_ENV]
    if not os.path.isdir(day_dir):
        return ["нет каталога дня %s" % day_dir]
    names = sorted(os.listdir(day_dir))
    problems = []
    if "MANIFEST.json" not in names:
        problems.append("в %s нет MANIFEST.json" % day_dir)
    needles = _forms(key) | (_forms(token) if token else set())
    for n in names:
        path = os.path.join(day_dir, n)
        if not n.endswith(".json") or not os.path.isfile(path):
            problems.append("недопустимый файл в каталоге дня: %s" % n)
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        if any(x in text for x in needles):
            problems.append("значение ключа или токена найдено в файле %s" % n)     # само значение в сообщение не пишем
        for m in APIKEY_RE.finditer(text):
            if m.group(1) != "REDACTED":
                problems.append("apikey= без REDACTED в файле %s" % n)
                break
    return problems


def scrub(text, secret):
    """Убрать значение секрета (и его base64, как он ходит в заголовке) из текста перед выводом."""
    text = text or ""
    if secret:
        for v in {secret, base64.b64encode(("x-access-token:%s" % secret).encode()).decode(), urllib.parse.quote(secret, safe="")}:
            text = text.replace(v, "***")
    return text


def run_git(args, cwd, token, runner=subprocess.run):
    """git с токеном ТОЛЬКО в окружении процесса (http.extraheader через GIT_CONFIG_*): ни в argv, ни в конфиге клона.
    -> (код, вывод с вычищенным токеном)."""
    basic = base64.b64encode(("x-access-token:%s" % token).encode()).decode()
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.extraheader",
               GIT_CONFIG_VALUE_0="Authorization: basic %s" % basic)
    try:
        r = runner(["git"] + list(args), cwd=cwd, env=env, capture_output=True, text=True)
    except OSError as e:
        return 127, "git: %s" % type(e).__name__
    return r.returncode, scrub((r.stdout or "") + (r.stderr or ""), token)


def publish_to_data_repo(as_of, day_dir, token, git=run_git, out=print):
    """Клон закрытого хранилища -> копия дня -> коммит -> push в main. -> код выхода (0 опубликовано / день уже был)."""
    tmp = tempfile.mkdtemp(prefix="consilium-data-")
    try:
        clone = os.path.join(tmp, "repo")
        rc, log = git(["clone", "--quiet", "--depth", "1", DATA_URL, clone], tmp, token)
        if rc != 0:
            out("ОТКАЗ: клон закрытого хранилища %s не удался (код %s): %s" % (DATA_REPO, rc, log.strip()[:300]))
            return 1
        dest = os.path.join(clone, DEST, as_of)
        if os.path.exists(dest):                       # append-only: существующее не трогаем
            out("день %s уже есть в %s: ничего не делаю" % (as_of, DATA_REPO))
            return 0
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copytree(day_dir, dest)
        for cmd in (["add", "--", "%s/%s" % (DEST, as_of)],
                    ["-c", "user.name=consilium-snapshot", "-c", "user.email=consilium-snapshot@users.noreply.github.com",
                     "commit", "--quiet", "-m", "estimates snapshot %s" % as_of],
                    ["push", "--quiet", "origin", "HEAD:main"]):
            rc, log = git(cmd, clone, token)
            if rc != 0:
                out("ОТКАЗ: git %s не удался (код %s): %s" % (cmd[-1] if cmd[0] != "-c" else "commit", rc, log.strip()[:300]))
                return 1
        out("опубликовано в %s: %s/%s" % (DATA_REPO, DEST, as_of))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def publish(as_of, out_dir, key, token=None, git=run_git, out=print):
    """-> код выхода."""
    if not token:
        out("ОТКАЗ: %s не задан -- публикация в закрытое хранилище невозможна, ничего не публикуется" % TOKEN_ENV)
        return 1
    day_dir = os.path.join(out_dir, as_of)
    problems = check_day_dir(day_dir, key, token)
    if problems:
        for p in problems:
            out("ОТКАЗ проверки перед публикацией: %s" % p)
        out("ничего не публикуется")
        return 1
    return publish_to_data_repo(as_of, day_dir, token, git, out)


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
