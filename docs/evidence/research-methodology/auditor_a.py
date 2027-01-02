# run from the repository root with: uv run --no-sync python <this file>
import sys; sys.path[:0] = ['.']
import math, numpy as np
from statistics import NormalDist
from maq_markets.backtest.metrics import expected_max_sharpe as ems
from maq_api.research.trial_ledger import _dsr, selection_variance
P=NormalDist(); rng=np.random.default_rng(1)
def need(N,T,power=.5,tau2=0.):
    v=tau2+1/T; lo,hi=0,2.
    # observed sr at which DSR = .95 (normal moments)
    for _ in range(80):
        m=(lo+hi)/2
        if _dsr(m,N,v,T,0,3)>=.95: hi=m
        else: lo=m
    crit=hi
    # true sr with given power; se ~ sqrt((1+sr^2/2)/T)
    s=crit
    for _ in range(50): s=crit+P.inv_cdf(power)*math.sqrt((1+s*s/2)/T)
    return crit*math.sqrt(T)*1., s*math.sqrt(252)
N=4814
z=ems(N,1.)
print('Emax',z,'z crit',z+1.645)
for name,T in (('7.7y',1940),('5.73y',1444),('390',390)):
    c,s5=need(N,T); _,s8=need(N,T,.8)
    p=1-P.cdf(z+1.6449)
    bz=P.inv_cdf(1-.05/N)
    yr=T/252
    print(name,'t_crit %.2f SR50 %.2f SR80 %.2f'%(c,s5,s8),'bonf SR50 %.2f SR80 %.2f'%(bz/yr**.5,(bz+.8416)/yr**.5),'single %.2f %.2f'%(1.645/yr**.5,(1.645+.8416)/yr**.5))
p=1-P.cdf(z+1.6449); print('per trial p',p,'family',1-(1-p)**N)
# MC of independent family maximum, 4e6 families by order statistic
u=rng.random(4_000_000); 
from math import log
# P(max>c): compare u**(1/N) > Phi(c)
print('MC family FPR', np.mean(np.log(u)/N > math.log1p(-p)))
# tau2
for tau in (0,.02,.03,.05,.0966):
    print('tau daily',tau,'yearly',round(tau*252**.5,2),'SR50 at 7.7y %.2f'%need(N,1940,.5,tau*tau)[1],' at 20y %.2f'%need(N,5040,.5,tau*tau)[1],'floor %.2f'%(z*tau*252**.5), 'bar390 %.2f'%need(N,390,.5,tau*tau)[1])
# losers raise the bar
T=480
base=rng.normal(0,1/math.sqrt(T),4000)
los=rng.normal(-2.5/252**.5,1/math.sqrt(T),814)
for n,x in (('4,814 zero skill',np.concatenate([base,rng.normal(0,1/math.sqrt(T),814)])),('4,000 zero + 814 clear losers (true yearly -2.5)',np.concatenate([base,los]))):
    v=selection_variance(list(map(float,x)),[T]*len(x),1940); print(n,'tau2 yearly sd %.2f'%(v['tau2']**.5*252**.5),'SR50 %.2f'%need(N,1940,.5,v['tau2'])[1])
# units without T
x=rng.normal(0,1/math.sqrt(T),4814)
v=selection_variance(list(map(float,x)),[None]*4374+[T]*440,1940);print('zero skill, 4374 without T: SR50 %.2f'%need(N,1940,.5,v['tau2'])[1])
# heavy tails with N=20 (per-trial p large enough to measure)
n20=20; T=390
def fpr(draw,reps=400000,chunk=5000):
    h=0
    v=1/T;bar=ems(n20,v)
    for _ in range(reps//chunk):
        x=draw((chunk,T)); m=x.mean(1,keepdims=True); d=x-m; sd=x.std(1,ddof=1); s2=(d**2).mean(1)
        sk=(d**3).mean(1)/s2**1.5; ku=(d**4).mean(1)/s2**2; sr=m[:,0]/sd
        den=1-sk*sr+(ku-1)/4*sr*sr
        h+=np.sum((sr-bar)*math.sqrt(T-1)/np.sqrt(np.maximum(den,1e-9))>1.6449)
    q=h/reps; return q,1-(1-q)**n20
print('N=20 theory',1-P.cdf(ems(20,1.)+1.6449), 1-(P.cdf(ems(20,1.)+1.6449))**20)
print(' normal',fpr(lambda s:rng.normal(size=s)))
print(' t3',fpr(lambda s:rng.standard_t(3,size=s)))
def trade(s):
    u=rng.random(s); return np.where(u<.3,np.where(rng.random(s)<1/3,2.,-1.),0.)
print(' sparse +2R/-1R',fpr(trade))
# correlated near-identical variants: N=4800 in clusters of 100 rho
for rho in (0,.5,.8,.95):
    K=48;M=100;mx=[]
    for _ in range(1500):
        g=rng.normal(size=(K,1));e=rng.normal(size=(K,M));mx.append((rho**.5*g+(1-rho)**.5*e).max())
    mx=np.array(mx);print('rho',rho,'E max %.2f'%mx.mean(),'95%% point %.2f'%np.quantile(mx,.95),'effective N (Emax) ~',next(n for n in range(2,6000,5) if ems(n,1.)>=mx.mean()-.005))
# V protocol power
for N_ in (4649,4814,2,1):
  for s in (.5,.8,1,1.5,2):
    T=390; v=1/T; bar=ems(N_,v) if N_>1 else 0
    x=rng.normal(s/252**.5,1,(40000,T)); sr=x.mean(1)/x.std(1,ddof=1)
    print('V G4 N',N_,'SR',s,'pass %.4f'%np.mean((sr-bar)*math.sqrt(T-1)>1.6449))
al=.05*6/(math.pi**2*4);zc=P.inv_cdf(1-al);print('alpha k=2',al,[ (s,round(P.cdf(s*(390/252)**.5-zc),3)) for s in (.5,.8,1,1.5,2)])
print('single test 7.7y power',[(s,round(P.cdf(s*7.7**.5-1.645),3)) for s in (.5,.8,1)],'G4 N_sel 7.7y',[(s,round(P.cdf(s*7.7**.5-5.32),5)) for s in (.5,.8,1,2)])
