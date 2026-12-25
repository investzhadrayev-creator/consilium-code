# Как power.py, но (1) набор -- только компании, у которых все условия 3-6 считались хотя бы в один день до END (иначе сообщение невозможно);
# (2) пары «компания + месяц её сообщения» исключены из случайных дней; (3) скученность: сообщения одного месяца тянутся блоками.
import sys,os; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import _paths
B=_paths.out_dir()+'/'
from signals import *
import random
H=252; V=json.load(open(B+'V3.json')); M=json.load(open(B+'messages3.json'))
sig={(t,x['d'][:7]) for t,l in M.items() for x in l}
EV=[]
for t in UNI:
    if t in KNOWN: continue
    r=run(t)
    if 'err' in r: continue
    if any(x['d']<=END and all(x[k] is not None for k in('c3','c4','c5','c6')) for x in r['recs']): EV.append(t)
json.dump(EV,open(B+'EV.json','w')); print('набор для сравнения:',len(EV),'компаний')
def adj(t):
    r=list(csv.DictReader(open(f'{P}/{t}.csv'))); return [x['date'] for x in r],np.array([float(x['adjClose']) for x in r])
vd,va=adj('VOO'); vi={d:i for i,d in enumerate(vd)}; n=len(vd); RET=np.full((len(EV),n),np.nan)
for a,t in enumerate(EV):
    d,c=adj(t)
    for i,x in enumerate(d):
        if x in vi and i>=504 and i+1+H<len(d) and vi[x]+1+H<n and (t,x[:7]) not in sig: RET[a,vi[x]]=c[i+1+H]/c[i+1]-1
MK=np.full(n,np.nan); MK[:n-1-H]=va[1+H:]/va[1:n-H]-1
ok=[i for i in range(n) if not np.isnan(MK[i]) and (~np.isnan(RET[:,i])).sum()>=30]
MED={i:np.nanmedian(RET[:,i]) for i in ok}; bym=collections.defaultdict(list)
for i in ok: bym[vd[i][:7]].append(i)
months=[d[:7] for _,d in V]; assert all(m in bym for m in months)
rng=random.Random(24122026); av={i:np.flatnonzero(~np.isnan(RET[:,i])) for i in ok}
S=[np.array([(lambda i:(lambda a:(RET[a,i],MK[i],MED[i]))(rng.choice(av[i])))(rng.choice(bym[m])) for m in months]) for _ in range(3000)]
w=np.array([(s[:,0]>s[:,1]).mean() for s in S]); l=np.array([(s[:,0]<=-.30).mean() for s in S])
print('случайный день: обгоняют фонд %.1f (5–95%%: %.0f–%.0f), теряют 30%%+ %.1f (%.0f–%.0f), к фонду типично %+.1f, в среднем %+.1f'%(w.mean()*100,*np.percentile(w,[5,95])*100,l.mean()*100,*np.percentile(l,[5,95])*100,np.mean([np.median(s[:,0]-s[:,1]) for s in S])*100,np.mean([(s[:,0]-s[:,1]).mean() for s in S])*100))
B=round(w.mean(),2)
for b in(0,.05,.10):
    g=bd=0
    for s in S:
        x=s[:,0]+b; win=(x>s[:,1]).mean(); df=np.median(x-s[:,2]); ls=(x<=-.30).mean()
        g+=win>=.5 and df>=.05 and ls<=.20; bd+=win<=B or df<=0 or ls>.20
    print('польза %2d: хорошо %.0f, неясно %.0f, плохо %.0f'%(b*100,g/30,100-g/30-bd/30,bd/30))
