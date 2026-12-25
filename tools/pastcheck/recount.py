#!/usr/bin/env python3
"""Независимый пересчёт сообщений «цена упала, показатели держатся».

Написано с нуля по conditions_v4.md и правилам задания; чужие расчёты не читались.
Доходность после сообщений здесь не считается.

  python3 -I recount.py            -> messages_final.json, universe_final.json, сводка
  python3 -I recount.py --variants -> как меняется список при других прочтениях правил
"""
import csv
import glob
import json
import os
import sys
from bisect import bisect_right
from datetime import date, timedelta

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE)) + '/Reports'   # корень хранилища -- от файла
if '--out' not in sys.argv or sys.argv.index('--out') + 1 >= len(sys.argv):
    sys.exit('ОТКАЗ: не задан --out <каталог>')
OUT = os.path.abspath(sys.argv[sys.argv.index('--out') + 1])
os.makedirs(OUT, exist_ok=True)
EXCLUDED = {'VOO', 'SPY', 'GOOGL', 'LC', 'WBD', 'QSP'}
SEVEN = {'GOOG', 'META', 'NVDA', 'MU', 'EFX', 'INTU', 'DUOL'}
DAY0, DAY1 = '2019-09-01', '2025-12-16'
# Убрано после сверки, до расчёта доходности: число акций до обратного сплита и разделения 04.2022
# (124–141 млн) на другой базе, чем после (47–54 млн), поэтому обычная цена посчитана неверно.
DROP_MESSAGES = {'ENOV'}
YEAR, MONTH, MED_WIN, MED_MIN = 252, 21, 1260, 504
EPS = 1e-12
REPORT_FIELDS = ('revenue', 'operating_income', 'ocf')

# Прочтения правил, которые текст задания не определяет однозначно.
BASE = dict(
    need_all_three=False,   # квартал без одного из трёх чисел: день отчёта = max по имеющимся
    release_date='utc',     # дата подачи: 'utc' (день принятия по UTC) или 'filed'
    use_amendments=False,   # 8-K/A
    next_ref='available',   # «следующий квартал» для акций: ближайший с числом | 'immediate' сразу следующий
    eps_no_ref_ok=False,    # чистая прибыль/EPS без следующего квартала для сверки
    split_try=True,         # пробовать неприведённую базу сплита
    voo_peak='own',         # падение VOO: от своего максимума за то же окно | 'stock' от дня максимума акции
    close_after=252,        # история закрыта, если прошло >= столько торговых дней
    stub_days=0,            # кварталы ближе стольких дней друг к другу считать одним (0 — буквально)
    drop_empty_q=True,      # строки сетки без единого из трёх чисел не считать кварталами
)


def load_prices(t):
    ds, close, adj, sf = [], [], [], []
    with open(f'{ROOT}/prices_long/{t}.csv', newline='') as f:
        for r in csv.DictReader(f):
            ds.append(r['date'])
            close.append(float(r['close']))
            adj.append(float(r['adjClose']))
            sf.append(float(r['splitFactor']))
    close, sf = np.array(close), np.array(sf)
    assert ds == sorted(set(ds)), t
    assert (close > 0).all() and (sf > 0).all(), t
    # цена дня i делится на все сплиты, случившиеся ПОСЛЕ дня i
    later = np.ones(len(sf))
    later[:-1] = np.cumprod(sf[::-1])[::-1][1:]
    splits = [(d, s) for d, s in zip(ds, sf) if s != 1.0]
    return ds, close / later, np.array(adj), splits


def load_releases(t):
    """[(period_end, acceptance UTC, filed, amendment)]"""
    p = f'{ROOT}/releases_long/{t}_releases_2026-12-19.json'
    out = []
    if os.path.exists(p):
        for r in json.load(open(p))['releases']:
            if isinstance(r['period_end'], str):
                out.append((r['period_end'], r['acceptance_datetime'], r['filed'],
                            bool(r.get('amendment')) or r['form'] != '8-K'))
        return out
    p = f'{ROOT}/release_dates/{t}_2026-12-24.json'
    for q in json.load(open(p))['quarters']:
        out.append((q['period_end'], q['first_acceptance_datetime'], q['first_filed'], False))
        for o in q['other_filings']:
            out.append((q['period_end'], o['acceptance_datetime'], o['filed'], o['form'] != '8-K'))
    return out


def first_published(cell):
    if not cell or 'value' not in cell or 'first_value_refusal' in cell:
        return None
    v = cell.get('first_value', cell['value'])
    return None if v is None else float(v)


def latest(cell):
    if not cell or cell.get('value') is None:
        return None
    return float(cell['value'])


def next_day(d):
    return (date.fromisoformat(d) + timedelta(days=1)).isoformat()


class Company:
    def __init__(self, t, o):
        self.t, self.o = t, o
        self.dates, self.px, _, self.splits = load_prices(t)
        self.load_quarters()
        self.prepare_shares()
        self.fundamentals()

    # ---------- отчёты ----------
    def load_quarters(self):
        o = self.o
        rel = {}
        for pe, acc, filed, amend in load_releases(self.t):
            if amend and not o['use_amendments']:
                continue
            rel.setdefault(pe, []).append((acc, filed))
        raw = json.load(open(f'{ROOT}/quarterly_long_v2/{self.t}_2026-12-19.json'))['quarters']
        qs = []
        for q in raw:
            if not q['period_end']:
                continue
            f = q['fields']
            filed = [f.get(n, {}).get('first_filed') for n in REPORT_FIELDS]
            have = [x for x in filed if x]
            if not have or (o['need_all_three'] and len(have) < 3):
                rep = None
            else:
                rep = max(have)
            known = None
            if rep:
                known = next_day(rep)
                cand = [(a, d) for a, d in rel.get(q['period_end'], [])
                        if (a[:10] if o['release_date'] == 'utc' else d) <= rep]
                if cand:
                    acc = max(cand)[0]
                    d = acc[:10] if acc[11:19] < '20:00:00' else next_day(acc[:10])
                    known = min(known, d)
            qs.append(dict(pe=q['period_end'], pd=date.fromisoformat(q['period_end']), known=known,
                           rev=first_published(f.get('revenue')),
                           op=first_published(f.get('operating_income')),
                           ocf=first_published(f.get('ocf')),
                           ni=first_published(f.get('net_income')),
                           eps=latest(f.get('eps_diluted')),
                           sh=latest(f.get('shares_diluted'))))
        qs.sort(key=lambda q: q['pe'])
        if o['drop_empty_q']:
            qs = [q for q in qs if q['known']]
        if o['stub_days']:
            keep = []
            full = lambda q: sum(q[k] is not None for k in ('rev', 'op', 'ocf', 'ni', 'eps', 'sh'))
            for q in qs:
                if keep and (q['pd'] - keep[-1]['pd']).days <= o['stub_days']:
                    if full(q) > full(keep[-1]):
                        keep[-1] = q
                else:
                    keep.append(q)
            qs = keep
        self.q = qs

    # ---------- число акций ----------
    def prepare_shares(self):
        """Проверка числа акций по следующему кварталу — чистка данных, а не взгляд в будущее цены."""
        o, qs = self.o, self.q
        for i, q in enumerate(qs):
            ref = None
            for nx in qs[i + 1:]:
                if nx['sh'] and nx['sh'] > 0:
                    ref = nx['sh']
                    break
                if o['next_ref'] == 'immediate':
                    break
            q['own'], q['how'] = None, None
            s = q['sh']
            if s is not None and s > 0 and (ref is None or 0.5 <= s / ref <= 2):
                q['own'], q['how'] = s, 'отчёт'
                continue
            ni, eps = q['ni'], q['eps']
            if ni is None or eps is None or abs(eps) < 0.05 - EPS or ni / eps <= 0:
                continue
            s = ni / eps
            if ref is None:
                if o['eps_no_ref_ok']:
                    q['own'], q['how'] = s, 'прибыль/EPS без сверки'
                continue
            cands = [1.0]
            if o['split_try']:
                fs = [f for d, f in self.splits if d > q['pe']]
                cands += [float(np.prod(fs[k:])) for k in range(len(fs))]
            best = min(cands, key=lambda f: abs(s * f / ref - 1))
            if abs(s / ref - 1) <= 0.25:
                best = 1.0
            if abs(s * best / ref - 1) <= 0.25:
                q['own'], q['how'] = s * best, 'прибыль/EPS' + ('' if best == 1 else f' x{best:g}')

    # ---------- показатели на каждый день ----------
    def fundamentals(self):
        n = len(self.dates)
        self.mult = np.full(n, np.nan)
        self.c4 = [None] * n
        self.c5 = [None] * n
        self.c6 = [None] * n
        self.info = [None] * n
        cache = {}
        for i, d in enumerate(self.dates):
            K = tuple(j for j, q in enumerate(self.q) if q['known'] and q['known'] <= d)
            if not K:
                continue
            if (date.fromisoformat(d) - self.q[K[-1]]['pd']).days > 200:
                continue
            if K not in cache:
                cache[K] = self.metrics([self.q[j] for j in K])
            m = cache[K]
            if m['op4'] is not None and m['op4'] > 0 and m['sh'] is not None:
                self.mult[i] = self.px[i] * m['sh'] / m['op4']
            self.c4[i], self.c5[i], self.c6[i], self.info[i] = m['c4'], m['c5'], m['c6'], m

    @staticmethod
    def chain(q, k):
        """последние k известных кварталов, если соседние отстоят на 75–125 дней"""
        if len(q) < k:
            return None
        w = q[-k:]
        ok = all(75 <= (b['pd'] - a['pd']).days <= 125 for a, b in zip(w, w[1:]))
        return w if ok else None

    def metrics(self, q):
        def total(w, key):
            v = [x[key] for x in w]
            return None if any(x is None for x in v) else sum(v)
        r = dict(op4=None, sh=None, how=None, c4=None, c5=None, c6=None, cur=q[-1]['pe'],
                 growth=None, m1=None, m0=None, ocf4=None)
        w4, w5, w8 = self.chain(q, 4), self.chain(q, 5), self.chain(q, 8)
        if w4:
            r['op4'], r['ocf4'] = total(w4, 'op'), total(w4, 'ocf')
            if r['ocf4'] is not None:
                r['c6'] = r['ocf4'] > 0
        if w5 and w5[0]['rev'] is not None and w5[-1]['rev'] is not None and w5[0]['rev'] > 0:
            r['growth'] = w5[-1]['rev'] / w5[0]['rev'] - 1
            r['c4'] = r['growth'] >= 0.10 - EPS
        if w8:
            o1, o0 = total(w8[4:], 'op'), total(w8[:4], 'op')
            v1, v0 = total(w8[4:], 'rev'), total(w8[:4], 'rev')
            if None not in (o1, o0, v1, v0) and v1 > 0 and v0 > 0:
                r['m1'], r['m0'] = o1 / v1, o0 / v0
                r['c5'] = r['m1'] - r['m0'] >= -0.01 - EPS
        for back in range(3):               # сам квартал, затем не старше двух предыдущих
            if len(q) > back and q[-1 - back]['own'] is not None:
                r['sh'], r['how'] = q[-1 - back]['own'], f"{q[-1 - back]['how']} (-{back})"
                break
        return r

    # ---------- условия ----------
    def price_conditions(self, voo_d, voo_p):
        n = len(self.dates)
        p = self.px
        v = np.array([voo_p[bisect_right(voo_d, d) - 1] if voo_d[0] <= d else np.nan for d in self.dates])
        self.c1, self.c2 = np.zeros(n, bool), np.zeros(n, bool)
        self.newmax = np.zeros(n, bool)
        for i in range(n):
            a = max(0, i - YEAR + 1)
            if i - a > 0:
                self.newmax[i] = p[i] > p[a:i].max()
            w = p[a:i + 1]
            dd = p[i] / w.max() - 1
            vd = v[i] / (v[a:i + 1].max() if self.o['voo_peak'] == 'own' else v[a + int(w.argmax())]) - 1
            hi = dd <= -0.15 + EPS
            ok = hi and vd - dd >= 0.10 - EPS
            if i >= MONTH:
                md, mv = p[i] / p[i - MONTH] - 1, v[i] / v[i - MONTH] - 1
                mo = md <= -0.10 + EPS
                ok = ok or (mo and mv - md >= 0.10 - EPS)
                hi = hi or mo
            self.c1[i], self.c2[i] = hi, ok

    def run(self, voo_d, voo_p):
        self.price_conditions(voo_d, voo_p)
        msgs, last, last_p, closed = [], None, None, True
        self.computable = False
        for i, d in enumerate(self.dates):
            if d < DAY0 or d > DAY1:
                continue
            if last is not None and not closed:
                if self.newmax[i] or i - last >= self.o['close_after']:
                    closed = True
            if not self.c1[i]:
                continue
            if np.isnan(self.mult[i]):
                continue
            h = self.mult[max(0, i - MED_WIN):i]
            h = h[~np.isnan(h)]
            if len(h) < MED_MIN or None in (self.c4[i], self.c5[i], self.c6[i]):
                continue
            self.computable = True
            med = float(np.median(h))
            if not (self.c2[i] and self.mult[i] < med and self.c4[i] and self.c5[i] and self.c6[i]):
                continue
            if closed:
                kind = 'первое'
            elif self.px[i] <= 0.9 * last_p * (1 + EPS):
                kind = 'повтор'
            else:
                continue
            msgs.append(dict(t=self.t, d=d, kind=kind, pe=round(float(self.mult[i]), 4),
                             _med=med, _info=self.info[i], _i=i))
            last, last_p, closed = i, self.px[i], False
        return msgs


def tickers():
    ps = {os.path.basename(f)[:-4] for f in glob.glob(f'{ROOT}/prices_long/*.csv')}
    qs = {os.path.basename(f)[:-len('_2026-12-19.json')] for f in glob.glob(f'{ROOT}/quarterly_long_v2/*_2026-12-19.json')}
    return sorted((ps & qs) - EXCLUDED)


def compute(**kw):
    o = {**BASE, **kw}
    voo_d, voo_p, _, _ = load_prices('VOO')
    msgs, uni = [], []
    for t in tickers():
        c = Company(t, o)
        msgs += c.run(voo_d, voo_p)
        if c.computable:
            uni.append(t)
    return msgs, uni


def summary(msgs, uni):
    first = [m for m in msgs if m['kind'] == 'первое']
    main = [m for m in first if m['t'] not in SEVEN]
    return dict(первых=len(first), повторных=len(msgs) - len(first), первых_без_семи=len(main),
                компаний=len({m['t'] for m in main}), набор=len([t for t in uni if t not in SEVEN]))


def main():
    msgs, uni = compute()
    print('компаний на входе', len(tickers()))
    print(summary(msgs, uni))
    if '--variants' in sys.argv:
        key = lambda ms: {(m['t'], m['d'], m['kind']) for m in ms if m['kind'] == 'первое' and m['t'] not in SEVEN}
        b = key(msgs)
        for name, kw in [
            ('квартал известен только при всех трёх числах', dict(need_all_three=True)),
            ('дата подачи filed вместо UTC-дня', dict(release_date='filed')),
            ('с поправками 8-K/A', dict(use_amendments=True)),
            ('сверка акций только с непосредственно следующим кварталом', dict(next_ref='immediate')),
            ('прибыль/EPS без сверки допускается', dict(eps_no_ref_ok=True)),
            ('не пробовать неприведённый сплит', dict(split_try=False)),
            ('VOO от дня максимума акции', dict(voo_peak='stock')),
            ('закрытие истории после 253-го дня', dict(close_after=253)),
            ('слить дубли кварталов до 10 дней', dict(stub_days=10)),
            ('пустые строки сетки — тоже кварталы', dict(drop_empty_q=False)),
        ]:
            m2, u2 = compute(**kw)
            k2 = key(m2)
            print('\n*', name, summary(m2, u2))
            print('   ушли', sorted(x[:2] for x in b - k2)[:14], '\n   пришли', sorted(x[:2] for x in k2 - b)[:14],
                  '\n   набор: ушли', sorted(set(uni) - set(u2)), 'пришли', sorted(set(u2) - set(uni)))
        return
    msgs = [m for m in msgs if m['t'] not in DROP_MESSAGES]
    print('без', sorted(DROP_MESSAGES), summary(msgs, uni))
    clean = [{k: m[k] for k in ('t', 'd', 'kind', 'pe')} for m in sorted(msgs, key=lambda m: (m['d'], m['t']))]
    json.dump(clean, open(f'{OUT}/messages_final.json', 'w'), ensure_ascii=False, indent=0)
    json.dump([t for t in uni if t not in SEVEN], open(f'{OUT}/universe_final.json', 'w'))


if __name__ == '__main__':
    main()
