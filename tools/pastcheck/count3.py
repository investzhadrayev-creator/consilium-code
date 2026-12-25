import sys,os; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import _paths
B=_paths.out_dir()+'/'
from signals import *
res={t:run(t) for t in UNI}; ok={t:r for t,r in res.items() if 'err' not in r}
M={t:messages(r,full) for t,r in ok.items()}; C={t:messages(r,ctrl) for t,r in ok.items()}
F=[(t,x) for t in ok for x in M[t] if x['kind']=='первое' and x['d']<=END]; RP=[(t,x) for t in ok for x in M[t] if x['kind']!='первое' and x['d']<=END]
G0=[(t,x) for t in ok for x in C[t] if x['kind']=='первое' and x['d']<=END]
near=lambda t,d: any(tt==t and abs((D(x['d'])-D(d)).days)<=365 for tt,x in F)
G=[(t,x) for t,x in G0 if not near(t,x['d'])]
print('компаний',len(ok)); print('первых',len(F),'у компаний',len({t for t,_ in F}),'| повторов',len(RP),'| после',END,sum(x['kind']=='первое' and x['d']>END for t in ok for x in M[t]))
V=[(t,x) for t,x in F if t not in KNOWN]
print('для вывода (без семи)',len(V),'компаний',len({t for t,_ in V}),'| семь',len(F)-len(V),'| из списка',sum(t in LIST for t,_ in F),'не из списка',sum(t not in LIST for t,_ in F),'| из списка без семи',sum(t in LIST for t,_ in V))
print('группа сравнения всего',len(G0),'без пересечения за год',len(G),'без семи',sum(t not in KNOWN for t,_ in G))
q=lambda d:d[:4]+'H'+('1' if d[5:7]<'07' else '2')
a=collections.Counter(q(x['d']) for _,x in V); b=collections.Counter(q(x['d']) for t,x in G if t not in KNOWN)
print('полугодия: сообщения / сравнение',{k:(a[k],b[k]) for k in sorted(set(a)|set(b))}); print('сообщений в полугодиях без сравнения',sum(a[k] for k in a if not b[k]))
w=collections.Counter(x['d'][:7] for _,x in F); mm=sorted(w); 
best=max(((sum(v for k,v in w.items() if y<=k<f'{int(y[:4])+1}{y[4:]}'),y) for y in mm)); print('самые плотные 12 месяцев',best)
cy=[(t,x['d']) for t,x in F if t in CYC]; print('цикличные',len(cy),collections.Counter(t for t,_ in cy))
for y in('2024','2025','2026'):
    print(y,'список: первые',sum(x['kind']=='первое' and x['d'][:4]==y for t in LIST if t in M for x in M[t]),'повторы',sum(x['kind']!='первое' and x['d'][:4]==y for t in LIST if t in M for x in M[t]))
p2=[(t,x) for t in LIST+['AMD','EFX','INTU','MU'] if t in M for x in M[t] if x['d']<=END]; print('часть 2 первых',sum(x['kind']=='первое' for _,x in p2),'компаний',len({t for t,_ in p2}),'пар',len({(t,x['pe']) for t,x in p2}))
print('история меньше пяти лет',sum(x['nh']<1200 for _,x in F),'из',len(F),'| срок 3 года есть у',sum(x['d']<='2023-12-15' for _,x in F))
no=[t for t in LIST if t not in ok or not any(all(x[k] is not None for k in('c3','c4','c5','c6')) for x in ok[t]['recs'])]; print('непроверяемых из списка',len(no),no)
for t in sorted(KNOWN): print(t,[(x['d'],x['kind'][0],round(x['px'],2)) for x in M[t]])
for t,d in(('GOOG','2025-02-26'),('GOOG','2025-03-28'),('NVDA','2025-04-03')):
    for x in M[t]:
        if x['d']==d: print(t,d,{k:(round(v,3) if isinstance(v,float) else v) for k,v in x.items() if k not in('i',)})
print('сообщений, где у последнего квартала нет даты релиза',sum(not x['rel'] for _,x in F),[(t,x['d']) for t,x in F if not x['rel']][:12])
json.dump({t:M[t] for t in ok},open(B+'messages3.json','w'),ensure_ascii=False); json.dump([(t,x['d']) for t,x in V],open(B+'V3.json','w')); json.dump([(t,x['d']) for t,x in G if t not in KNOWN],open(B+'G3.json','w'))
