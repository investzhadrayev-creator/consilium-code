#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Публикация снимков ожиданий аналитиков: проверка «ключа нет в файлах» -> тот же путь, что у daily_report.

    python3 tools/estimates_publish.py --as-of YYYY-MM-DD --out-dir Reports/estimates_snapshots

Путь публикации = tools/autocommit.py: publish_or_exit -> publish_named -> publish (ветка auto/* -> PR ->
validate_artifacts.py -> squash-merge токеном Actions). Прямых коммитов в main нет. В PR попадает только
<out-dir>/<as-of>/ (autocommit добавляет ровно переданный путь).

Проверка перед публикацией (любой провал = ничего не публикуется, код 1):
  * ключ ALPHAVANTAGE_KEY не задан -> проверить нечего -> отказ (отсутствие проверки не равно «чисто»);
  * значение ключа (в сыром и URL-кодированном виде) найдено в любом файле каталога дня;
  * в файле есть apikey= с чем-либо, кроме REDACTED;
  * каталога дня нет / он пуст / в нём нет MANIFEST.json / есть не-.json файл.
Коды: 0 опубликовано; 1 отказ проверки или публикации.
"""
import argparse
import os
import re
import sys
import urllib.parse

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

KEY_ENV = "ALPHAVANTAGE_KEY"
APIKEY_RE = re.compile(r"apikey=([^&\s\"']*)", re.I)


def check_day_dir(day_dir, key):
    """-> список именованных отказов; пусто = проверка пройдена."""
    if not key:
        return ["%s не задан: проверить, что ключа нет в файлах, нечем -- публикация запрещена" % KEY_ENV]
    if not os.path.isdir(day_dir):
        return ["нет каталога дня %s" % day_dir]
    names = sorted(os.listdir(day_dir))
    problems = []
    if "MANIFEST.json" not in names:
        problems.append("в %s нет MANIFEST.json" % day_dir)
    needles = {key, urllib.parse.quote(key, safe=""), urllib.parse.quote_plus(key)}
    for n in names:
        path = os.path.join(day_dir, n)
        if not n.endswith(".json") or not os.path.isfile(path):
            problems.append("недопустимый файл в каталоге дня: %s" % n)
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        if any(x in text for x in needles):
            problems.append("значение ключа найдено в файле %s" % n)     # само значение в сообщение не пишем
        for m in APIKEY_RE.finditer(text):
            if m.group(1) != "REDACTED":
                problems.append("apikey= без REDACTED в файле %s" % n)
                break
    return problems


def publish(as_of, out_dir, key, publisher=None, out=print):
    """-> код выхода. publisher(paths, message, author) -- по умолчанию autocommit.publish_or_exit."""
    day_dir = os.path.join(out_dir, as_of)
    problems = check_day_dir(day_dir, key)
    if problems:
        for p in problems:
            out("ОТКАЗ проверки перед публикацией: %s" % p)
        out("ничего не публикуется")
        return 1
    if publisher is None:
        import autocommit
        publisher = autocommit.publish_or_exit
    try:
        publisher([day_dir], "estimates snapshot %s" % as_of, author="consilium-snapshot")
    except SystemExit as e:          # publish_or_exit: результат не опубликован -> код выхода 1
        return e.code if isinstance(e.code, int) and e.code else 1
    return 0


def main(argv=None, **kw):
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", a.as_of):
        print("--as-of должен быть YYYY-MM-DD")
        return 2
    return publish(a.as_of, a.out_dir, os.environ.get(KEY_ENV), **kw)


if __name__ == "__main__":
    sys.exit(main())
