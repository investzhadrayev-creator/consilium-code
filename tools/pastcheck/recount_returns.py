#!/usr/bin/env python3
"""Доходность после сообщений (своя программа, чужие расчёты не читались).

  python3 -I returns.py --selftest       придуманные цены с заранее известным ответом
  python3 -I returns.py --random 5000 1  случайные дни набора (число, зерно), дни сообщений исключены
  python3 -I returns.py --real           настоящие первые сообщения -> таблица и returns_final.json

Покупка — adjClose следующего торгового дня после d (сдвиг 1); продажа — через 252 торговых дня
после покупки (справочно 756). VOO и набор (universe_final.json) — в те же даты.
"""
import csv
import json
import os
import random
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) + '/Reports/prices_long'   # корень хранилища -- от файла
if '--out' not in sys.argv or sys.argv.index('--out') + 1 >= len(sys.argv):
    sys.exit('ОТКАЗ: не задан --out <каталог>')
HERE = os.path.abspath(sys.argv[sys.argv.index('--out') + 1])
os.makedirs(HERE, exist_ok=True)
SEVEN = {'GOOG', 'META', 'NVDA', 'MU', 'EFX', 'INTU', 'DUOL'}
WATCH = set('''ADBE AMZN ASML ASTS AVGO CBRS CELH COST DASH DLO DUOL EAT FOUR GOOG IONQ ISRG LLY MA MCO MELI
META MP MSFT NBIS NFLX NVDA NVO OKLO ORCL OSCR PLTR RDDT RKLB SHOP SMR SNPS SOFI SPCX SPGI TXRH UBER'''.split())
DAY0, DAY1 = '2019-09-01', '2025-12-16'


class Prices:
    def __init__(self, data=None):
        self.data, self.cache, self.memo = data, {}, {}

    def get(self, t):
        if t not in self.cache:
            if self.data is not None:
                ds, px = self.data[t]
            else:
                with open(f'{ROOT}/{t}.csv', newline='') as f:
                    rows = list(csv.DictReader(f))
                ds, px = [r['date'] for r in rows], [float(r['adjClose']) for r in rows]
            self.cache[t] = (ds, px, {d: i for i, d in enumerate(ds)})
        return self.cache[t]

    def between(self, t, d1, d2):
        _, px, ix = self.get(t)
        if d1 not in ix or d2 not in ix:
            return None
        return px[ix[d2]] / px[ix[d1]] - 1

    def universe_median(self, universe, d1, d2):
        k = (d1, d2)
        if k not in self.memo:
            self.memo[k] = float(np.median([x for x in (self.between(c, d1, d2) for c in universe) if x is not None]))
        return self.memo[k]


def rows(P, msgs, universe, hold=252, shift=1):
    """[(тикер, день, доходность, VOO, медиана набора, покупка, продажа)], сколько без истёкшего срока"""
    out, late = [], 0
    for t, d in msgs:
        ds, px, ix = P.get(t)
        b = ix[d] + shift
        s = b + hold
        if s >= len(ds):
            late += 1
            continue
        v = P.between('VOO', ds[b], ds[s])
        if v is None:
            raise SystemExit(f'нет цены VOO на {ds[b]} или {ds[s]} ({t})')
        out.append((t, d, px[s] / px[b] - 1, v, P.universe_median(universe, ds[b], ds[s]), ds[b], ds[s]))
    return out, late


def stats(rs):
    r, v, u = (np.array([x[k] for x in rs]) for k in (2, 3, 4))
    return dict(n=len(rs), beat=float((r > v).mean()), vs_set=float(np.median(r - u)),
                loss30=float((r <= -0.30 + 1e-12).mean()), med=float(np.median(r)), mean=float(r.mean()),
                vs_voo=float(np.median(r - v)))


def line(name, rs, late=0):
    if not rs:
        print(f'{name:44} n=0 (срок не прошёл: {late})')
        return
    s = stats(rs)
    print(f"{name:44} n={s['n']:4d} обогн.VOO={s['beat']*100:5.1f}% к набору={s['vs_set']*100:+6.1f} "
          f"потеря30={s['loss30']*100:5.1f}% медиана={s['med']*100:+6.1f} среднее={s['mean']*100:+6.1f} "
          f"к VOO={s['vs_voo']*100:+6.1f}" + (f' (срок не прошёл: {late})' if late else ''))


def selftest():
    days = [f'{i:05d}' for i in range(1100)]

    def at(changes):
        p, cur = [], 100.0
        for i in range(1100):
            cur = changes.get(i, cur)
            p.append(cur)
        return p
    P = Prices({'VOO': (days, at({263: 110.0})),                     # +10 % ровно в день продажи 11+252
                'A': (days, at({10: 50.0, 11: 80.0, 263: 100.0})),   # сигнал 10, покупка 80, продажа 100: +25 %
                'B': (days, at({263: 70.0})),                        # -30 %
                'C': (days, at({})),                                 # 0 %
                'D': (days, at({263: 105.0}))})                      # +5 %
    U = ['A', 'B', 'C', 'D']
    rs, late = rows(P, [(t, days[10]) for t in U] + [('A', days[1000])], U)
    s = stats(rs)
    # медиана набора (25, -30, 0, 5) = 2,5; разницы 22,5; -32,5; -2,5; 2,5 -> медиана 0
    assert late == 1 and s['n'] == 4 and s['beat'] == 0.25 and s['loss30'] == 0.25
    assert abs(s['vs_set']) < 1e-12 and abs(s['med'] - 0.025) < 1e-12 and abs(s['mean']) < 1e-12
    assert abs(rs[0][2] - 0.25) < 1e-12 and abs(rows(P, [('A', days[10])], U, shift=0)[0][0][2] - 0.6) < 1e-9
    print('selftest: верно')


def real(P, msgs, universe):
    first = [(m['t'], m['d']) for m in msgs if m['kind'] == 'первое']
    main_ = [x for x in first if x[0] not in SEVEN]
    groups = [('основная часть (без семи)', main_),
              ('  список наблюдения', [x for x in main_ if x[0] in WATCH]),
              ('  остальные', [x for x in main_ if x[0] not in WATCH]),
              ('семь компаний', [x for x in first if x[0] in SEVEN])]
    for hold in (252, 756):
        print(f'--- держать {hold} дней')
        for name, g in groups:
            line(name, *rows(P, g, universe, hold))
    print('--- по годам сообщения, 252 дня, основная часть')
    for y in range(2019, 2026):
        line(f'  {y}', *rows(P, [x for x in main_ if x[1][:4] == str(y)], universe))
    print('--- устойчивость, основная часть')
    for name, shift, hold in [('покупка в день сообщения', 0, 252), ('покупка через 5 дней', 5, 252),
                              ('держать 189', 1, 189), ('держать 315', 1, 315)]:
        line('  ' + name, *rows(P, main_, universe, hold, shift))
    line('  с ENOV 2021-12-01', *rows(P, main_ + [('ENOV', '2021-12-01')], universe))
    out = []
    for t, d, r, v, u, b, s in rows(P, first, universe)[0]:
        out.append({'t': t, 'd': d, 'ret': round(r, 6), 'voo': round(v, 6), 'set_median': round(u, 6),
                    'buy': b, 'sell': s, 'seven': t in SEVEN, 'watch': t in WATCH})
    json.dump(out, open(f'{HERE}/returns_final.json', 'w'), ensure_ascii=False, indent=0)
    print('записано', len(out))


def main():
    if '--selftest' in sys.argv:
        return selftest()
    P = Prices()
    universe = json.load(open(f'{HERE}/universe_final.json'))
    msgs = json.load(open(f'{HERE}/messages_final.json'))
    if '--random' in sys.argv:
        k = sys.argv.index('--random')
        n, seed = int(sys.argv[k + 1]), int(sys.argv[k + 2])
        used = {(m['t'], m['d']) for m in msgs}
        pool = [(t, d) for t in universe for d in P.get(t)[0] if DAY0 <= d <= DAY1 and (t, d) not in used]
        pick = random.Random(seed).sample(pool, n)
        for hold in (252, 756):
            line(f'случайные дни, зерно {seed}, {hold} дн.', *rows(P, pick, universe, hold))
        return None
    if '--real' in sys.argv:
        return real(P, msgs, universe)
    raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
