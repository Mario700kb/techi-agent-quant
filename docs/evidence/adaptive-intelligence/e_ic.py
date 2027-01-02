"""Part 1e. IC arithmetic, with and without the right to stay out, and the loss through fitted weights. Synthetic only."""
import json, math, sys, numpy as np
from statistics import NormalDist
N=NormalDist(); rng=np.random.default_rng(85); phi=lambda x: math.exp(-x*x/2)/math.sqrt(2*math.pi)
def always(ic, sd, c, per_year): m=ic*sd*math.sqrt(2/math.pi); return {"gross":round(m,2),"net":round(m-c,2),"SR":round((m-c)/sd*math.sqrt(per_year),2)}
def thresholded(ic, sd, c, per_year):
    a=ic*sd; k=c/a; p=2*N.cdf(-k); 
    if p<1e-12: return {"share_pct":0,"SR":0}
    net=a*phi(k)*2/p-c; n=per_year*p; return {"share_pct":round(100*p,2),"trades_year":round(n),"net":round(net,2),"SR":round(net/sd*math.sqrt(n),2)}
out={"ic":{}}
for ic in (.03,.05,.08,.10,.13):
    out["ic"][ic]={"1h always, 23 a day":always(ic,20,2.1,23*252),"1h only when forecast > cost":thresholded(ic,20,2.1,23*252),"1d always":always(ic,100,2.1,252),"1d only when forecast > cost":thresholded(ic,100,2.1,252)}
be=2.1/20/math.sqrt(2/math.pi); out["breakeven_1h"]={"IC":round(be,3),"hit_pct":round(100*(.5+math.asin(be)/math.pi),1)}
out["IC_to_pay_2.1bp"]={"H1 sd22":round(2.1/22/math.sqrt(2/math.pi),3),"H4 sd45":round(2.1/45/math.sqrt(2/math.pi),3)}
K,rho,ic=10,.2,.02; C=(1-rho)*np.eye(K)+rho; b=np.linalg.solve(C,np.full(K,ic)); best=math.sqrt(float(np.full(K,ic)@b)); L=np.linalg.cholesky(C)
def skill(w): return float(w@np.full(K,ic)/math.sqrt(w@C@w)) if np.any(w) else 0.
res={}
for n in (925,3000,10000,33000):
    f,s,sh=[],[],[]
    for _ in range(1500 if n<=3000 else 400):
        X=rng.normal(size=(n,K))@L.T; y=X@b+rng.normal(size=n)*math.sqrt(1-best**2); w=np.linalg.lstsq(X,y,rcond=None)[0]; f.append(skill(w)); c=X.T@y/n; s.append(skill(np.sign(c)))
        r=np.linalg.solve(X.T@X/n+1.0*np.eye(K)*K*(1-best**2)/n/ (best**2/K) /K, X.T@y/n); sh.append(skill(r))
    res[n]={"fitted":round(np.mean(f),4),"signs_from_data":round(np.mean(s),4),"ridge":round(np.mean(sh),4)}
out["fitting"]={"best":round(best,4),"equal_known_signs":round(skill(np.ones(K)),4),"one_signal":ic,**res}
json.dump(out,open(sys.argv[1],"w"),indent=1,default=str); print(json.dumps(out,indent=1,default=str))
