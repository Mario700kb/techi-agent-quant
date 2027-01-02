# run from the repository root with: uv run --no-sync python <this file>
import sys; sys.path[:0] = ['.']
import math, numpy as np
from statistics import NormalDist
from research_engine import factors
from maq_api.research import qualification as Q
P=NormalDist(); rng=np.random.default_rng(2)
# 1. classify(): adequate n_eff, a real useful effect, 2 spans x 12 factors x 3 horizons
def world(edge,sd,n,cost,reps=1500):
    c={}
    hi=0
    for _ in range(reps):
        sp={}
        for s in 'AB':
            rows=[]
            for f in range(12):
                for h in (1,2,3):
                    mu=edge if f==0 else 0.
                    se=sd/math.sqrt(n); m=rng.normal(mu,se); p=1-P.cdf(m/se)
                    fo=sum(rng.normal(mu,se*2)>0 for _ in range(4))
                    rows.append(dict(factor=f'f{f}',h=h,p=p,edge=m,edge_ci_low=m-1.96*se,net_combined_stress=m-cost,folds_positive=fo,n_eff=float(n)))
            sp[s]=rows
        r=factors.classify(sp,dict(bh_q=.10,min_n_eff=100,nominal_alpha=.05))['factors']['f0']['class']; c[r]=c.get(r,0)+1
    return {k:round(v/reps,2) for k,v in c.items()}
for n in (100,300,1000): print('n_eff',n,'true gross .10, stressed cost .05 (net +.05 ATR), sd 1:',world(.10,1.,n,.05))
# 2. gate chain: trades +1.2R/-1R, 0.25% risk
def gate(net_sr,ntr,cost,reps=1500,risk=.0025):
    sd=1.1; mu=net_sr*sd/math.sqrt(ntr); p=(mu+1)/2.2
    res=dict(g12=0,g3=0,dev=0,rob=0,both=0,v=0,all=0,stress=0)
    def run(n,extra):
        x=np.where(rng.random((reps,n))<p,1.2,-1.); return x
    def judge(x,c_extra):
        n=x.shape[1]; y=x-c_extra
        eq=10000*np.cumprod(1+risk*y,1); eq=np.concatenate([np.full((reps,1),10000.),eq],1)
        net=eq[:,-1]-10000; dd=(np.maximum.accumulate(eq,1)-eq).max(1)
        # random benchmark: same count, mean -(cost+extra), sd the same; p95 of 200 approx normal, on the constant-size USD scale
        base=10000*risk
        b95=base*(-(cost+c_extra)*n+1.645*sd*math.sqrt(n))
        g1=net>0; g2=net>b95; g3=dd/Q.BALANCE<=.10; 
        return g1,g2,g3,np.full(reps,n>=Q.G5_MIN_TRADES)
    def stage(years,g5=True):
        n=int(round(ntr*years)); x=run(n,0); a=judge(x,0); s=judge(x,cost)
        ok=a[0]&a[1]&a[2]&s[0]&s[1]&s[2]
        if g5: ok&=a[3]
        return ok,a,s
    d,da,ds=stage(1.73); r,ra,rs=stage(4.0); v1,_,_=stage(282/252,False); v2,_,_=stage(108/252,False)
    return dict(dev=d.mean(),rob=r.mean(),both=(d&r).mean(),dev_G2base=da[1].mean(),dev_G1stress=ds[0].mean(),rob_G3=ra[2].mean(),V_windows=(v1&v2).mean(),chain=(d&r&v1&v2).mean())
for cost in (.03,.08):
  for ntr in (60,250):
    for s in (0,.5,.8,1.,2.):
        g=gate(s,ntr,cost); print('cost',cost,'n/yr',ntr,'SR',s,'meanR %.3f'%(s*1.1/math.sqrt(ntr)),{k:round(float(v),3) for k,v in g.items()})
# 3. three-way rule vs 'everything but GO is NO-GO'
se=(.052+.025)/3.92
for mu in (0,.02,.03,.05): print('M15 SE %.4f true net %.2f: single one-sided power %.2f'%(se,mu,P.cdf(mu/se-1.96)))
