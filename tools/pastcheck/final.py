#!/usr/bin/env python3
"""Итоговые таблицы. Разрезы заданы ДО расчёта доходности (24.12.2026, после «Да» Аскара) и совпадают с обещанными в conditions_v4.md:
вывод; список/остальные; семь известных; цикличные; группа сравнения (справочно); 3 года (справочно); с условием 7; с конкурентами; по годам."""
import sys,os; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import _paths
import verdict as Z
from signals import *
A=_paths.HERE+'/'; B=_paths.out_dir()+'/'   # A: пропуска рядом с кодом; B: --out
if not os.path.exists(A+'APPROVED.txt') or not os.path.exists(A+'RECOUNT_OK.txt'): sys.exit('ОТКАЗ: нет утверждения или независимого пересчёта')
UNIV=json.load(open(B+'EV.json')); Z.UNIV=UNIV; M=json.load(open(B+'messages3.json'))
F=[(t,x) for t,l in M.items() for x in l if x['kind']=='первое' and x['d']<=END]; V=[(t,x) for t,x in F if t not in KNOWN]
assert sorted((t,x['d']) for t,x in V)==sorted(map(tuple,json.load(open(B+'V3.json'))))
CACHE={}
def med(d,h):
    if (d,h) not in CACHE: CACHE[d,h]=Z.uni_median(d,UNIV,h)
    return CACHE[d,h]
def rows(L,h=Z.H):
    o=[];miss=[]
    for t,x in L:
        d=x['d'] if isinstance(x,dict) else x; r=(Z.ret(t,d,h),Z.mret(d,h),med(d,h))
        (miss if None in r else o).append((t,d)+r)
    return o,miss
def line(name,L,h=Z.H,judge=False):
    o,miss=rows(L,h)
    if not o: print(f'{name}: нет данных'); return
    a=np.array([r[2:] for r in o]); ex=a[:,0]-a[:,1]; un=a[:,0]-a[:,2]
    win=(ex>0).mean(); diff=np.median(un); loss=(a[:,0]<=-.30).mean(); oc=''
    if judge:
        T=Z.TH; oc=' => '+('ХОРОШО' if win>=T['win_good'] and diff>=T['diff_good'] and loss<=T['loss_max'] else 'ПЛОХО' if win<=T['win_bad'] or diff<=T['diff_bad'] or loss>T['loss_max'] else 'НЕЯСНО')
    print(f'{name}: n={len(o)} (нет данных {len(miss)}) | обогнали фонд {win*100:.1f} из 100 ({int((ex>0).sum())}) | лучше типичной компании на {diff*100:+.1f} п. | потеряли 30%+ {loss*100:.1f} из 100 ({int((a[:,0]<=-.30).sum())}) | своя доходность: середина {np.median(a[:,0])*100:+.1f}%, среднее {a[:,0].mean()*100:+.1f}% | к фонду: середина {np.median(ex)*100:+.1f}, среднее {ex.mean()*100:+.1f}{oc}')
    return o
print('=== ВЫВОД'); O=line('все 12 месяцев',V,judge=True)
print('=== ПОРОЗНЬ'); line('список Аскара',[z for z in V if z[0] in LIST]); line('остальные',[z for z in V if z[0] not in LIST])
print('=== СЕМЬ ИЗВЕСТНЫХ'); K=[z for z in F if z[0] in KNOWN]; line('вместе',K)
for t in sorted(KNOWN): line('  '+t,[z for z in K if z[0]==t])
print('=== ЦИКЛИЧНЫЕ (внутри вывода)'); line('цикличные',[z for z in V if z[0] in CYC]); line('без цикличных',[z for z in V if z[0] not in CYC])
print('=== СПРАВОЧНО: упали так же, показатель ниже порога'); line('группа сравнения',[tuple(z) for z in json.load(open(B+'G3.json'))])
print('=== СПРАВОЧНО: 3 года'); line('вывод, 3 года',V,756)
print('=== ПО ГОДАМ СООБЩЕНИЯ')
for y in range(2019,2026): line(str(y),[z for z in V if z[1]['d'][:4]==str(y)])
print('=== КОНКУРЕНТЫ (список Аскара, вывод)')
C=_paths.ROOT
pe={c['ticker']:[p['ticker'] for p in c['peers']] for c in json.load(open(C+'/Reports/peers/run7/PEERS_2026-12-18_v3.json'))['companies']}
for l in open(C+'/config/peers_override.csv'):
    if l.startswith('#') or l.startswith('ticker'): continue
    a=l.split(',')
    if len(a)>3 and a[3]: pe[a[0]]=a[3].split(';')
PX={}
def fall(t,d):
    if t not in PX: p=prices(t); PX[t]=({x:i for i,x in enumerate(p[0])},p[1]) if p else None
    if not PX[t]: return None
    ix,c=PX[t]; i=ix.get(d)
    return None if i is None or i<252 else (1-c[i]/c[i-251:i+1].max(),1-c[i]/c[i-21])
def stronger(t,x):
    v=[y for y in (fall(p,x['d']) for p in pe.get(t,[])) if y]
    if len(v)<2: return None
    a,b=np.median([y[0] for y in v]),np.median([y[1] for y in v]); return bool((x['dd']>=.15 and x['dd']>a) or (x['m']>=.10 and x['m']>b))
W=[z for z in V if z[0] in LIST]; line('сильнее конкурентов',[z for z in W if stronger(*z) is True]); line('слабее конкурентов (отпали бы)',[z for z in W if stronger(*z) is False])
g=_paths.GUIDANCE
if os.path.exists(g):
    print('=== С УСЛОВИЕМ 7 (24 компании)'); FL={(a['t'],a['d']):a['flag'] for a in json.load(open(g))}
    P2=[z for z in F if (z[0],z[1]['d']) in FL]
    for nm,S in(('без семи известных',[z for z in P2 if z[0] not in KNOWN]),('вместе с ними',P2)):
        for fl in('не понижен','понижен','сравнить не с чем'): line(f'{nm}: {fl}',[z for z in S if FL[z[0],z[1]['d']]==fl])
json.dump(O,open(B+'returns_main.json','w'))
