#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Часть A+B пакета доказательств гейта (ROUND10, #501). Только чтение: git, gh, validate_artifacts.
Печатает markdown в stdout. Перезапуск: python3 tools/gate_evidence.py > /tmp/evidence.md
Правило проекта: не получилось достать -> строка «НЕ ПОЛУЧЕНО: причина», а не пусто и не догадка.
"""
import csv, json, os, re, subprocess, sys

CARDS = ["2026-10-31", "2026-11-07", "2026-11-14", "2026-11-21", "2026-11-28", "2026-12-05"]
WIN_FROM, WIN_TO = "2026-11-14", "2026-12-05"
DEC_FROM, DEC_TO = "2026-10-28", "2026-12-05"


def run(*cmd, env=None):  # env=None -> наследуем
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    except OSError as e:
        return 127, "", repr(e)
    return r.returncode, r.stdout, r.stderr


def git(*a):
    # время коммитов — в UTC (в истории смешаны +05:00 и Z), формат ISO
    rc, o, e = run("git", "-c", "log.date=iso-strict-local", *a, env=dict(os.environ, TZ="UTC"))
    return o.strip() if rc == 0 else f"НЕ ПОЛУЧЕНО: git {' '.join(a)}: rc={rc} {e.strip()[:150]}"


def gh_json(*a):
    rc, o, e = run("gh", *a)
    if rc != 0:
        return None, f"НЕ ПОЛУЧЕНО: gh {' '.join(a)[:90]}: rc={rc} {e.strip()[:150]}"
    try:
        return json.loads(o), None
    except ValueError as ex:
        return None, f"НЕ ПОЛУЧЕНО: gh ответ не JSON: {ex!r}"


def read(p):
    try:
        return open(p, encoding="utf-8").read()
    except OSError as e:
        return None


def fence(t):
    return "```\n" + t.rstrip("\n") + "\n```"


def section(path, start_re, stop_re):
    """Дословный кусок файла: от строки start_re до строки stop_re (не включая)."""
    t = read(path)
    if t is None:
        return f"НЕ ПОЛУЧЕНО: нет файла {path}"
    out, on = [], False
    for ln in t.splitlines():
        if not on and re.search(start_re, ln):
            on = True
        elif on and stop_re and re.search(stop_re, ln):
            break
        if on:
            out.append(ln)
    return "\n".join(out) if out else f"НЕ ПОЛУЧЕНО: в {path} не найдено {start_re!r}"


def part_a():
    print("# ЧАСТЬ A — правила (дословно, извлечено кодом)\n")
    print("### A1. PREREG_2026-10-11_EXPERIMENT_v2.md — «Гейт» и «Классы сбоев»\n")
    print(fence(section("mailbox/PREREG_2026-10-11_EXPERIMENT_v2.md", r"^## Гейт", r"^## Экзамен NFLX")))
    print("\n### A2. DECISION_2026-10-11_ROUND7_REBOOT.md — Definition of Done (а–ж)\n")
    print(fence(section("mailbox/DECISION_2026-10-11_ROUND7_REBOOT.md", r"^Проект объявляется FINISHED", r"^## Порядок работ")))
    print("\n### A3. DECISION_2026-10-28_FLOOR1_COVERAGE.md — п. 2 «Порог гейта» (+ п. 3 «Заморозка»)\n")
    print(fence(section("mailbox/DECISION_2026-10-28_FLOOR1_COVERAGE.md", r"^## 2\. Порог гейта", r"^## 4\.")))


def pr_of(subject):
    m = re.search(r"\(#(\d+)\)\s*$", subject)
    return m.group(1) if m else None


def prinfo(n):
    d, err = gh_json("pr", "view", n, "--json", "mergedAt,mergedBy,author,createdAt")
    if d is None:
        return err
    return (f"PR #{n}: author={d['author']['login']}, merged_by={(d['mergedBy'] or {}).get('login')}, "
            f"createdAt={d['createdAt']}, mergedAt={d['mergedAt']}")


def b1(runs):
    print("\n## B1. Карточки этажа 1 и панель\n")
    rows = list(csv.DictReader(open("journal/PANEL_LOG.csv", encoding="utf-8")))
    for d in CARDS:
        print(f"### {d}\n")
        t = read(f"Reports/floor1/FLOOR1_{d}.md")
        if t is None:
            print(f"НЕ ПОЛУЧЕНО: нет Reports/floor1/FLOOR1_{d}.md\n")
            continue
        want = ("Покрытие (А)", "Покрытие (Б), применимое", "Покрытие (Б) без новых классов", "Порог гейта")
        for w in want:
            hit = [l for l in t.splitlines() if w in l]
            print(("- " + hit[0]) if hit else f"- «{w}»: строки в файле НЕТ (формат карточки на эту дату её не содержит)")
        pr = [r for r in rows if r["week_end"] == d]
        print(f"- PANEL_LOG: строк на дату = {len(pr)}")
        for r in pr:
            print("  - `" + ",".join(r.values()) + "`")
        c = git("log", "--diff-filter=A", "--format=%h %cd %an | %s", "--", f"Reports/floor1/FLOOR1_{d}.md")
        print(f"- коммит карточки (добавление файла): {c}")
        m = re.match(r"\w+ (\S+) ", c)
        if m and runs is not None:
            ct = m.group(1)
            prior = [x for x in runs if x["createdAt"] <= ct]
            if prior:
                x = max(prior, key=lambda y: y["createdAt"])
                print(f"- запуск panel-weekly (эвристика: последний по created_at ≤ времени коммита карточки): "
                      f"run id={x['databaseId']}, event={x['event']}, created_at={x['createdAt']}, conclusion={x['conclusion']}")
            else:
                print("- запуск panel-weekly: НЕ ПОЛУЧЕНО (в выборке gh нет запуска раньше коммита; история могла быть обрезана)")
        n = pr_of(c.split("|", 1)[-1].strip()) if "|" in c else None
        if n:
            print(f"- {prinfo(n)}")
        print()


def b2():
    print("\n## B2. tools/validate_artifacts.py на текущем main\n")
    head = git("rev-parse", "HEAD")
    base = git("rev-list", "-1", "--before=2026-11-14T00:00:00Z", "HEAD")
    env = dict(os.environ, BASE=base)
    rc, o, e = run(sys.executable, "-I", "tools/validate_artifacts.py", env=env)
    print(f"HEAD={head}, BASE={base} (последний коммит до 2026-11-14), код выхода={rc}\n")
    print(fence((o + (("\nstderr:\n" + e) if e.strip() else "")).strip() or "(пустой вывод)"))


def b3():
    print("\n## B3. mailbox/DECISION_* с датой в имени " + f"{DEC_FROM}..{DEC_TO}\n")
    files = sorted(f for f in os.listdir("mailbox") if f.startswith("DECISION_"))
    for f in files:
        m = re.match(r"DECISION_(\d{4}-\d\d-\d\d)_", f)
        if not m or not (DEC_FROM <= m.group(1) <= DEC_TO):
            continue
        p = "mailbox/" + f
        print(f"### {f}\n")
        log = git("log", "--format=%h %cd %an | %s", "--", p)
        print("- git log файла (все коммиты):\n" + fence(log))
        add = git("log", "--diff-filter=A", "--format=%s", "--", p).splitlines()
        n = pr_of(add[-1]) if add else None
        print(f"- слияние: {prinfo(n) if n else 'НЕ ПОЛУЧЕНО: номер PR не найден в теме коммита'}")
        t = read(p) or ""
        hits = [l.strip() for l in t.splitlines() if re.search(r"as_of|вступа|вступит|действу|с \d\d\.\d\d|начина(я|ет)|проспектив|задним|ретро", l, re.I)]
        print("- строки о сроке вступления/ретро (поиск по as_of|вступ|действу|проспектив|задним|ретро):")
        print(fence("\n".join(hits[:8])) if hits else "  НЕ НАЙДЕНО: ни одной такой строки")
    print("\n### Карточки Reports/floor1/ — правились ли существующие файлы (git log --name-status, с 2026-10-28)\n")
    print(fence(git("log", "--since=2026-10-28", "--format=%h %cd %an | %s", "--name-status", "--", "Reports/floor1/")))
    print("\nСтатус `A` = файл добавлен; `M` = существующий файл изменён (пересчёт); `D` = удалён.")
    mod = git("log", "--since=2026-10-28", "--diff-filter=MD", "--format=%h", "--name-only", "--", "Reports/floor1/")
    print("Изменённые/удалённые файлы Reports/floor1/ с 2026-10-28: " + (mod if mod else "нет (ни одного M/D)"))


def b4():
    print("\n## B4. Экзамен NFLX-FY2019\n")
    for p in ("tools/guards/cash_decay.py", "Reports/exam/NFLX_FY2019_2026-11-01.md", "Reports/exam/CASH_DECAY_CONTROLS_2026-11-01.md",
              "mailbox/PREREG_2026-11-01_K4_NFLX_CASH_DECAY.md"):
        print(f"- первый коммит {p}: {git('log', '--diff-filter=A', '--format=%h %cd %an | %s', '--', p)}")
    print("- (время — committer date squash-коммита; более раннее время = раньше в истории main)")
    t = read("Reports/exam/NFLX_FY2019_2026-11-01.md")
    print("\nВердикт (строки со словом ВЕРДИКТ):")
    print(fence("\n".join(l for l in (t or "").splitlines() if "ВЕРДИКТ" in l) or "НЕ НАЙДЕНО"))
    c = read("Reports/exam/CASH_DECAY_CONTROLS_2026-11-01.md") or ""
    print("Итог контролей (первые 8 строк файла + строка «ДОЛЯ ЛОЖНЫХ RED»):")
    print(fence("\n".join(c.splitlines()[:8])))


def b5():
    print("\n## B5. Досье NFLX / UBER / RDDT\n")
    pick = {"NFLX": "NFLX_2020-02-15_machine_v2.md", "UBER": "UBER_2026-11-02_machine.md", "RDDT": "RDDT_2026-11-02_machine.md"}
    brief = {"NFLX": "NFLX_2020-02-15_brief_v2.md", "UBER": "UBER_2026-11-02_brief.md", "RDDT": "RDDT_2026-11-02_brief.md"}
    for k, f in pick.items():
        t = read("Reports/dossiers/" + f)
        print(f"### {k} — {f}\n")
        if t is None:
            print("НЕ ПОЛУЧЕНО: файла нет\n")
            continue
        for h in ("(а) Провенанс", "(б) Факты", "(в) Сторожа", "(г) Сценарная", "(д) ЧТО ДОЛЖНО", "(е) Время"):
            print(f"- раздел «{h}»: {'найден' if re.search(r'^## ' + re.escape(h), t, re.M) else 'НЕ НАЙДЕН'}")
        g = section("Reports/dossiers/" + f, r"^## \(г\)", r"^## \(д\)")
        print(f"- VOO в (г): {'да' if 'VOO' in g else 'НЕТ'}; QQQ в (г): {'да' if 'QQQ' in g else 'НЕТ'}")
        print(f"- basis-check в (а): {'да' if re.search('basis', section('Reports/dossiers/' + f, r'^## \(а\)', r'^## \(б\)'), re.I) else 'НЕТ'}")
        print(f"- «ОПРОВЕРГНЕТ» в (д): {'да' if 'ОПРОВЕРГНЕТ' in section('Reports/dossiers/' + f, r'^## \(д\)', r'^## \(е\)') else 'НЕТ'}")
        print("- раздел (в) Сторожа, заголовки/вердикты (строки с «:» или «|» до 12 шт.):")
        sv = section("Reports/dossiers/" + f, r"^## \(в\)", r"^## \(г\)").splitlines()[:14]
        print(fence("\n".join(sv)))
        print("- раздел (е) Время машины — дословно:")
        print(fence(section("Reports/dossiers/" + f, r"^## \(е\)", None)[:900]))
        b = read("Reports/dossiers/" + brief[k])
        if b:
            ln = [l for l in b.splitlines() if re.search(r"отказов из", l)]
            print("- brief, «отказов из M полей»: " + (ln[0] if ln else "строка НЕ НАЙДЕНА"))
        print()


def b6():
    print("\n## B6. Goldens / suite на main\n")
    d, err = gh_json("run", "list", "--workflow", "tests.yml", "--branch", "main", "--limit", "5",
                     "--json", "databaseId,headSha,conclusion,createdAt,event")
    print(err or fence(json.dumps(d, ensure_ascii=False, indent=1)))
    print(f"HEAD main сейчас: {git('rev-parse', 'HEAD')}")
    if d:
        rid = str(d[0]["databaseId"])
        rc, o, e = run("gh", "run", "view", rid, "--log")
        if rc != 0:
            print(f"НЕ ПОЛУЧЕНО: лог run {rid}: rc={rc} {e.strip()[:150]}")
        else:
            ln = [l for l in o.splitlines() if "TestGoldens" in l]
            print(f"Строки TestGoldens из лога run {rid} (первые 25 из {len(ln)}):")
            print(fence("\n".join(ln[:25])) if ln else "строк TestGoldens в логе НЕТ")
    t = read("tools/../.github/workflows/tests.yml") or ""
    print("Триггеры tests.yml (строки on:/paths): ")
    print(fence("\n".join(t.splitlines()[:14])))


def b7():
    print("\n## B7. PR, слитые " + f"{WIN_FROM}..{WIN_TO}\n")
    d, err = gh_json("pr", "list", "--state", "merged", "--search", f"merged:{WIN_FROM}..{WIN_TO}", "--limit", "500",
                     "--json", "number,mergedBy,mergedAt,author,title,files")
    if d is None:
        print(err)
        return
    auto = [p for p in d if p["author"]["login"] == "app/github-actions"]
    other = [p for p in d if p not in auto]
    print(f"Всего слито: {len(d)}; автокоммиты github-actions (автор=слиявший=github-actions): {len(auto)}; остальные: {len(other)}.")
    print("Различить «слил мост» и «слил сам автоконвейер» по полям GitHub нельзя (оба = github-actions); "
          "ниже — все PR, автор которых НЕ автокоммит, с merged_by.\n")
    print("| PR | merged_at | author | merged_by | файлы | заголовок |\n|---|---|---|---|---|---|")
    for p in sorted(other, key=lambda x: x["mergedAt"]):
        fs = ", ".join(f["path"] for f in p["files"][:6]) + (" …" if len(p["files"]) > 6 else "")
        print(f"| #{p['number']} | {p['mergedAt']} | {p['author']['login']} | {(p['mergedBy'] or {}).get('login')} | {fs} | {p['title'][:70]} |")
    h = [p for p in d if (p["mergedBy"] or {}).get("login") not in ("app/github-actions", None)]
    print(f"\nPR, слитые человеком (merged_by ≠ github-actions): {len(h)}: " + ", ".join(f"#{p['number']}({p['mergedBy']['login']})" for p in h))


def b8():
    import datetime as dt
    print("\n## B8. Сбои и перезапуск с 2026-11-14\n")
    print("Способ: отдельный запрос по каждому статусу сбоя (чтобы лимит выборки не прятал старые сбои), затем для каждого сбоя — "
          "первый success того же workflow после него (окно 3 суток).\n")
    for wf in ("mail_bridge.yml", "panel_weekly.yml"):
        print(f"### {wf}\n")
        fails = []
        for st in ("failure", "timed_out", "cancelled", "startup_failure"):
            d, err = gh_json("run", "list", "--workflow", wf, "--status", st, "--limit", "200", "--created", ">=2026-11-14",
                             "--json", "databaseId,event,createdAt,conclusion")
            if d is None:
                print(err)
                continue
            print(f"- status={st}: {len(d)}")
            fails += d
        for x in sorted(fails, key=lambda y: y["createdAt"]):
            t0 = dt.datetime.strptime(x["createdAt"], "%Y-%m-%dT%H:%M:%SZ")
            rng = f"{x['createdAt']}..{(t0 + dt.timedelta(days=3)).strftime('%Y-%m-%dT%H:%M:%SZ')}"
            n, err = gh_json("run", "list", "--workflow", wf, "--status", "success", "--limit", "500", "--created", rng,
                             "--json", "databaseId,event,createdAt")
            nxt = min((y for y in (n or []) if y["createdAt"] > x["createdAt"]), key=lambda y: y["createdAt"], default=None)
            print(f"- СБОЙ run {x['databaseId']} {x['event']} {x['createdAt']} conclusion={x['conclusion']}; следующий success: "
                  + (f"run {nxt['databaseId']} {nxt['event']} {nxt['createdAt']}" if nxt else (err or "НЕТ в окне 3 суток")))
        if not fails:
            print("- сбоев (failure/timed_out/cancelled/startup_failure) с 2026-11-14 в ответе GitHub: 0")
        print()
    print("Примечание: GitHub хранит историю запусков ограниченно; если сбой выпал из хранения, здесь его не видно — это «не найдено», а не «не было».")


def main():
    part_a()
    print("\n\n# ЧАСТЬ B — доказательства (извлечено `tools/gate_evidence.py`; HEAD=" + git("rev-parse", "HEAD") + ")")
    runs, err = gh_json("run", "list", "--workflow", "panel_weekly.yml", "--limit", "200", "--json", "databaseId,event,createdAt,conclusion")
    if err:
        print(err)
    b1(runs); b2(); b3(); b4(); b5(); b6(); b7(); b8()


if __name__ == "__main__":
    main()
