#!/usr/bin/env python3
"""Итог проверки на прошлом по условиям, утверждённым Аскаром. БЕЗ файла APPROVED.txt (дословный ответ Аскара и время) на настоящих
сообщениях не запускается. Режим --selftest считает то же на случайных днях."""
import sys,os; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import _paths
from signals import *
import random
H=252; A=_paths.HERE+'/'   # A: APPROVED.txt лежит рядом с кодом; B -- каталог --out, задаётся в main
TH=dict(win_good=.50,win_bad=.42,diff_good=.05,diff_bad=0.0,loss=-.30,loss_max=.20)     # зафиксировано 24.12.2026 до расчёта доходности
def adj(t):
    r=list(csv.DictReader(open(f'{P}/{t}.csv'))); return [x['date'] for x in r],np.array([float(x['adjClose']) for x in r])
VDt,VA=adj('VOO'); VIx={d:i for i,d in enumerate(VDt)}; C={}
def ret(t,d,h=H):
    """покупка по закрытию следующего торгового дня после d, продажа через h торговых дней; с дивидендами. Нет данных -- None"""
    if t not in C: a=adj(t); C[t]=({x:i for i,x in enumerate(a[0])},a[1])
    ix,c=C[t]; i=ix.get(d)
    if i is None or i+1+h>=len(c): return None
    return c[i+1+h]/c[i+1]-1
def mret(d,h=H):
    i=VIx.get(d); return None if i is None or i+1+h>=len(VA) else VA[i+1+h]/VA[i+1]-1
def uni_median(d,uni,h=H):
    v=[r for r in (ret(t,d,h) for t in uni) if r is not None]; return float(np.median(v)) if len(v)>=30 else None
def judge(rows):
    """rows: [(тикер, день)] -> показатели и исход"""
    x=[(t,d,ret(t,d),mret(d),uni_median(d,UNIV)) for t,d in rows]; miss=[(t,d) for t,d,*r in x if None in r]; x=[r for r in x if None not in r]
    a=np.array([r[2:] for r in x]); win=float((a[:,0]>a[:,1]).mean()); diff=float(np.median(a[:,0]-a[:,2])); loss=float((a[:,0]<=TH['loss']).mean())
    good=win>=TH['win_good'] and diff>=TH['diff_good'] and loss<=TH['loss_max']
    bad=win<=TH['win_bad'] or diff<=TH['diff_bad'] or loss>TH['loss_max']
    return dict(n=len(x),miss=miss,win=round(win,3),diff=round(diff,4),loss=round(loss,3),outcome='хорошо' if good else 'плохо' if bad else 'неясно')
if __name__=='__main__':
    B=_paths.out_dir()+'/'; UNIV=json.load(open(B+'EV.json'))
    if '--selftest' in sys.argv:
        rng=random.Random(1); V=json.load(open(B+'V3.json')); days=[d for d in VDt if '2019-10-01'<=d<='2025-12-16']
        for k in range(3): print('случайный набор',judge([(rng.choice(UNIV),rng.choice(days)) for _ in range(len(V))]))
        # ручная сверка одной пары: цена покупки/продажи печатается
        t,d='KO','2023-01-03'; ix,c=(lambda a:({x:i for i,x in enumerate(a[0])},a[1]))(adj(t)); i=ix[d]; print(t,d,'купили',adj(t)[0][i+1],'продали',adj(t)[0][i+1+H],round(ret(t,d),4),round(mret(d),4)); sys.exit()
    if not os.path.exists(A+'APPROVED.txt'): sys.exit('ОТКАЗ: нет APPROVED.txt -- условия не утверждены, доходность сообщений не считается')
    print(judge(json.load(open(B+'V3.json'))))
