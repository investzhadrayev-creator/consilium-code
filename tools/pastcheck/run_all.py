#!/usr/bin/env python3
"""Повтор проверки на прошлом одной командой:  python3 -I tools/pastcheck/run_all.py --out КАТАЛОГ
Порядок как в архиве 24.12.2026: signals (через count3) -> power4 -> verdict -> final; затем независимый пересчёт recount -> recount_returns.
Пишет в КАТАЛОГ: messages3.json, V3.json, G3.json, EV.json, returns_main.json, RESULT.txt (вывод final.py), RECOUNT.txt.
Логики расчёта здесь нет: только запуск и сохранение вывода; любой ненулевой код возврата останавливает повтор."""
import os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _paths
def step(script, out, extra=(), save=None):
    r = subprocess.run([sys.executable, '-I', _paths.HERE + '/' + script, '--out', out, *extra], capture_output=True, text=True)
    sys.stdout.write(f'--- {script} {" ".join(extra)} -> код {r.returncode}\n' + r.stdout + r.stderr)
    if save: open(f'{out}/{save}', 'w').write(r.stdout)
    if r.returncode: sys.exit(f'СТОП: {script} вернул код {r.returncode}; дальше не идём')
def export_messages(out):
    """messages.json: все сообщения из messages3.json (первые и повторные, как посчитал signals.py), без пересчёта.
    in_output: попадает в вывод (первое, день не позже 2025-12-16, компания не из семи известных) -- та же выборка, что V3.json."""
    import json
    M = json.load(open(out + '/messages3.json')); V = {tuple(z) for z in json.load(open(out + '/V3.json'))}
    rows = [dict(t=t, d=x['d'], kind=x['kind'], quarter=x['pe'], price=x['px'], in_output=(t, x['d']) in V)
            for t, l in sorted(M.items()) for x in l]
    json.dump(rows, open(out + '/messages.json', 'w'), ensure_ascii=False, indent=0)
    print('messages.json:', len(rows), 'сообщений, в выводе', sum(r['in_output'] for r in rows))
if __name__ == '__main__':
    out = _paths.out_dir()
    for s in ('count3.py', 'power4.py', 'verdict.py'): step(s, out)
    step('final.py', out, save='RESULT.txt'); export_messages(out)
    rc = out + '/recount'
    step('recount.py', rc, save='RECOUNT.txt'); step('recount_returns.py', rc, ('--real',), save='RECOUNT_RETURNS.txt')
