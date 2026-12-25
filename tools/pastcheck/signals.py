#!/usr/bin/env python3
"""Сообщения «цена упала, а показатели не ухудшились» на прошлых данных. ТОЛЬКО число и даты сообщений:
доходность после сообщения здесь не считается и не выводится (условия ещё не утверждены)."""
import json,glob,os,csv,datetime as dt,collections,sys
import numpy as np
HERE=os.path.dirname(os.path.abspath(__file__)); REPO=os.path.dirname(os.path.dirname(HERE))   # корень хранилища -- от файла
def out_dir():
    """Каталог выхода -- только аргументом --out; без него отказ (не подставляем умолчание)."""
    if '--out' not in sys.argv or sys.argv.index('--out')+1>=len(sys.argv): sys.exit('ОТКАЗ: не задан --out <каталог>')
    o=os.path.abspath(sys.argv[sys.argv.index('--out')+1]); os.makedirs(o,exist_ok=True); return o+'/'
R=REPO+'/Reports'; Q=R+'/quarterly_long_v2'; P=R+'/prices_long'; RL=R+'/releases_long'
LIST="ADBE AMZN ASML ASTS AVGO CBRS CELH COST DASH DLO DUOL EAT FOUR GOOG IONQ ISRG LLY MA MCO MELI META MP MSFT NBIS NFLX NVDA NVO OKLO ORCL OSCR PLTR RDDT RKLB SHOP SMR SNPS SOFI SPCX SPGI TXRH UBER".split()
PAR=dict(dd=.15,m=.10,rel=.10,win=252,mon=21,hist_y=5,hist_min=504,growth=.10,margin=.01,repeat=.10,stale=200)
D=lambda s: dt.date.fromisoformat(s)
def prices(t):
    f=f'{P}/{t}.csv'
    if not os.path.exists(f): return None
    rows=list(csv.DictReader(open(f)))
    d=[r['date'] for r in rows]; c=np.array([float(r['close']) for r in rows]); s=np.array([float(r['splitFactor']) for r in rows])
    # цена в сегодняшней базе акций: делим на произведение всех ПОЗДНЕЙШИХ сплитов
    after=np.ones(len(s)); k=1.0
    for i in range(len(s)-1,-1,-1): after[i]=k; k*=s[i]
    return d,c/after
def fund(t):
    f=f'{Q}/{t}_2026-12-19.json'
    if not os.path.exists(f): return None
    d=json.load(open(f)); qs=[q for q in d['quarters'] if isinstance(q.get('period_end'),str)]
    qs.sort(key=lambda q:q['period_end']); return qs
RD=R+'/release_dates'
def rel_all(t):
    """по кварталу -- все подачи о результатах (время приёма SEC, UTC). Поправки 8-K/A не берутся."""
    out=collections.defaultdict(list); f=f'{RL}/{t}_releases_2026-12-19.json'; g=f'{RD}/{t}_2026-12-24.json'
    if os.path.exists(f):
        for r in json.load(open(f))['releases']:
            pe,a=r.get('period_end'),r.get('acceptance_datetime')
            if isinstance(pe,str) and isinstance(a,str) and not r.get('amendment'): out[pe].append(a)
    elif os.path.exists(g):
        for q in json.load(open(g))['quarters']:
            for a in [q.get('first_acceptance_datetime')]+[o.get('acceptance_datetime') for o in q.get('other_filings') or [] if o.get('form')=='8-K']:
                if isinstance(a,str): out[q['period_end']].append(a)
    return out
def rel_dates(t,filed):
    """когда рынок узнал ПОЛНЫЕ цифры квартала: последняя подача о результатах не позже отчёта (первая бывает предварительной:
    у Tesla 02.01.2025 -- только число машин, результаты 29.01.2025). filed: квартал -> день отчёта 10-Q/10-K.
    Подача до закрытия торгов (20:00 UTC) известна уже на закрытии того же дня, поэтому сдвигается на день назад:
    дальше действует общее правило «известно, если день < текущего»."""
    out={}
    for pe,l in rel_all(t).items():
        F=filed.get(pe); c=[a for a in l if F is None or a[:10]<=F]
        if not c: continue
        a=max(c); d=D(a[:10])
        if a[11:16]<'20:00': d-=dt.timedelta(days=1)
        out[pe]=d.isoformat()
    return out
def val(q,k):
    """ПЕРВОЕ опубликованное значение (first_value есть только там, где цифру потом пересмотрели) и день первой публикации.
    Первое значение неоднозначно -- нет значения. Число акций -- всегда value: оно приведено к сегодняшней базе сплитов."""
    x=q['fields'].get(k) or {}
    if 'value' not in x: return None,None
    if k in('shares_diluted','eps_diluted'): return x['value'],x.get('first_filed')
    if 'first_value_refusal' in x: return None,x.get('first_filed')
    return x.get('first_value',x['value']),x.get('first_filed')
def last(q,k):
    x=q['fields'].get(k) or {}; return x.get('value')
def quarters(t):
    """список кварталов: день, с которого цифры известны, и первые опубликованные значения. Строки сетки без единого из трёх чисел --
    не кварталы (дубль 30.08/31.08.2018 у Micron рвал историю). Показатели на день считает metrics() -- только по известным кварталам."""
    qs=fund(t)
    if not qs: return None
    filed={}
    for q in qs:
        ff=[x for x in (val(q,k)[1] for k in('revenue','operating_income','ocf')) if isinstance(x,str)]
        if ff: filed[q['period_end']]=max(ff)
    qs=[q for q in qs if q['period_end'] in filed]; rd=rel_dates(t,filed); out=[]
    for q in qs:
        pe=q['period_end']; k=filed[pe]; a=rd.get(pe)
        out.append(dict(pe=pe,known=min(k,a) if a else k,rel=bool(a),sh=None,sh_src=None,rev=val(q,'revenue')[0],op=val(q,'operating_income')[0],cf=val(q,'ocf')[0]))
    shares(t,qs,out)
    return out
def metrics(K):
    """K -- кварталы, известные на этот день, по порядку. Последний -- текущий."""
    o=dict(pe=K[-1]['pe'],rel=K[-1]['rel'],sh=None,g=None,m1=None,m0=None,ocf=None,oi=None)
    def chain(n):
        w=K[-n:]; return w if len(w)==n and all(75<=(D(y['pe'])-D(x['pe'])).days<=125 for x,y in zip(w,w[1:])) else None
    tot=lambda w,k: None if any(x[k] is None for x in w) else sum(x[k] for x in w)
    w=chain(5)
    if w and w[-1]['rev'] is not None and w[0]['rev'] and w[0]['rev']>0: o['g']=w[-1]['rev']/w[0]['rev']-1
    w=chain(4)
    if w:
        o['oi'],o['ocf']=tot(w,'op'),tot(w,'cf'); r=tot(w,'rev')
        if o['oi'] is not None and r and r>0: o['m1']=o['oi']/r
    w=chain(8)
    if w:
        p,r=tot(w[:4],'op'),tot(w[:4],'rev')
        if p is not None and r and r>0: o['m0']=p/r
    for q in K[-1:-4:-1]:
        if q['sh']: o['sh']=q['sh']; break
    return o
def shares(t,qs,out):
    """число акций в сегодняшней базе. Источник 1 -- среднее разводнённое из отчёта. Источник 2, только если первого нет, --
    чистая прибыль / прибыль на акцию того же квартала (|прибыль на акцию| >= 0,05); база сплита проверяется по следующему
    известному кварталу: берётся множитель 1 или произведение позднейших сплитов, расхождение не больше 25 %, иначе -- нет.
    Квартал без обоих -- число предыдущего квартала, не старше двух кварталов."""
    p=prices_split(t); nxt=None; raw=[None]*len(qs); src=[None]*len(qs)
    for i in range(len(qs)-1,-1,-1):
        s=val(qs[i],'shares_diluted')[0]
        if s and nxt and not .5<=s/nxt<=2: s=None                      # скачок больше чем вдвое: не верим
        if s: raw[i]=s; src[i]='отчёт'
        else:
            ni,e=last(qs[i],'net_income'),last(qs[i],'eps_diluted')
            if ni and e and abs(e)>=.05 and ni*e>0 and nxt:
                k=1.0
                for d,f in p:
                    if d>qs[i]['period_end']: k*=f
                c=[x for x in(ni/e,ni/e*k) if .8<=x/nxt<=1.25]
                if c: raw[i]=min(c,key=lambda x:abs(np.log(x/nxt))); src[i]='прибыль/на акцию'
        if raw[i]: nxt=raw[i]
    for i,o in enumerate(out): o['sh']=raw[i]; o['sh_src']=src[i]
def prices_split(t):
    f=f'{P}/{t}.csv'
    return [(r['date'],float(r['splitFactor'])) for r in csv.DictReader(open(f)) if float(r['splitFactor'])!=1] if os.path.exists(f) else []
VD,VP=prices('VOO'); VI={d:i for i,d in enumerate(VD)}
def run(t,par=PAR,start='2019-09-01'):
    p=prices(t); qs=quarters(t)
    if p is None or qs is None: return dict(t=t,err='нет цен' if p is None else 'нет показателей')
    d,c=p; n=len(d); qk=[q for q in qs if q['known']]
    qk.sort(key=lambda q:(q['known'],q['pe']))
    cur=None; ptr=0; K=[]; mult=np.full(n,np.nan); recs=[]; W=par['win']
    for i in range(n):
        while ptr<len(qk) and qk[ptr]['known']<d[i]:          # известно со СЛЕДУЮЩЕГО торгового дня
            K=sorted(K+[qk[ptr]],key=lambda q:q['pe']); cur=metrics(K); ptr+=1
        if cur and (D(d[i])-D(cur['pe'])).days<=par['stale'] and cur['oi'] and cur['oi']>0 and cur['sh']:
            mult[i]=c[i]*cur['sh']/cur['oi']
        if i<W or d[i] not in VI or VI[d[i]]<W: continue
        v=VI[d[i]]
        dd=1-c[i]/c[i-W+1:i+1].max(); vdd=1-VP[v]/VP[v-W+1:v+1].max()
        m=1-c[i]/c[i-par['mon']]; vm=1-VP[v]/VP[v-par['mon']]
        A=dd>=par['dd']; B=m>=par['m']
        c1=A or B; c2=(A and dd-vdd>=par['rel']) or (B and m-vm>=par['rel'])
        if d[i]<start or not c1: continue
        h=mult[max(0,i-252*par['hist_y']):i]; h=h[~np.isnan(h)]
        c3=None if (np.isnan(mult[i]) or len(h)<par['hist_min']) else bool(mult[i]<np.median(h))
        fresh=cur is not None and (D(d[i])-D(cur['pe'])).days<=par['stale']
        neg=bool(fresh and cur['oi'] is not None and cur['oi']<=0)
        c4=None if not fresh or cur['g'] is None else cur['g']>=par['growth']
        c5=None if not fresh or cur['m1'] is None or cur['m0'] is None else cur['m1']-cur['m0']>=-par['margin']
        c6=None if not fresh or cur['ocf'] is None else cur['ocf']>0
        recs.append(dict(i=i,d=d[i],px=float(c[i]),dd=float(dd),vdd=float(vdd),m=float(m),vm=float(vm),c1=True,c2=bool(c2),c3=c3,neg=neg,c4=c4,c5=c5,c6=c6,
            pe=cur['pe'] if cur else None,rel=cur['rel'] if cur else False,g=cur['g'] if cur else None,m1=cur['m1'] if cur else None,m0=cur['m0'] if cur else None,
            mult=None if np.isnan(mult[i]) else float(mult[i]),med=float(np.median(h)) if len(h) else None,nh=int(len(h))))
    return dict(t=t,recs=recs,d=d,c=c)
def messages(r,test,par=PAR):
    """первое сообщение -> повтор на 10 % ниже предыдущего; история закрывается новым годовым максимумом или через 12 месяцев"""
    out=[]; last=None; c=r['c']; W=par['win']
    for x in r['recs']:
        if not test(x): continue
        i=x['i']
        if last is not None:
            newhigh=any(c[j]>=c[max(0,j-W+1):j+1].max() for j in range(last+1,i+1))
            if newhigh or i-last>252: last=None
        if last is None: out.append(dict(x,kind='первое')); last=i
        elif c[i]<=c[last]*(1-par['repeat']): out.append(dict(x,kind='повтор')); last=i
    return out
price=lambda x:x['c1'] and x['c2']
full=lambda x:price(x) and x['c3'] is True and x['c4'] is True and x['c5'] is True and x['c6'] is True

UNI=sorted({os.path.basename(p)[:-4] for p in glob.glob(P+'/*.csv')}-{'VOO','SPY','GOOGL','LC','WBD','QSP'})
END='2025-12-16'
KNOWN={'GOOG','META','NVDA','MU','EFX','INTU','DUOL'}
CYC={'MU','INTC','QCOM','NXPI','FCX','SCCO','CLF','MP'}
# группа сравнения: те же условия цены 1-3, показатели посчитать можно, хотя бы один порог из 4-6 не пройден
ctrl=lambda x: price(x) and x['c3'] is True and all(x[k] is not None for k in('c4','c5','c6')) and not (x['c4'] and x['c5'] and x['c6'])
