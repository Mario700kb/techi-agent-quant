"""Part 1a, second reading: the paper's TEXT gives 17:00 for up days and 19:00 for down days, its TABLES the reverse. Averages over both legs, and by daily sd. Synthetic only."""
import json, sys, numpy as np
rng=np.random.default_rng(811); D=2850; W=250; out={}
w=np.array([.5,.6,.6,.6,.6,.6,.6,.7,1.,1.1,1.1,1.,1.,1.1,1.5,1.7,1.7,1.5,1.2,1.,.8,.7,.6,.5]); shapes={"flat":np.full(24,1/np.sqrt(24)),"peak":w/np.sqrt((w**2).sum())}
for name,sh in shapes.items():
    acc={"tables":[[],[]],"text":[[],[]]}
    for _ in range(200):
        n=D+W; h=np.zeros(n); e=rng.normal(size=n)
        for i in range(1,n): h[i]=.97*h[i-1]+.12*e[i]
        v=np.exp(h); v/=np.sqrt(np.mean(v**2)); r=rng.normal(size=(n,24))*sh*v[:,None]*100; d=r.sum(1)
        for i in range(W,n):
            x=d[i-W:i]; m,s=x.mean(),x.std()
            if d[i]>m+2*s: acc["tables"][0].append(r[i,19:].sum()); acc["text"][0].append(r[i,17:].sum())
            elif d[i]<m-2*s: acc["tables"][1].append(-r[i,17:].sum()); acc["text"][1].append(-r[i,19:].sum())
    for k,(u,dn) in acc.items():
        u,dn=np.array(u),np.array(dn); b=np.r_[u,dn]
        out[f"{name}/{k} hours"]={"up_bp":round(u.mean(),1),"up_win":round(100*(u>0).mean(),1),"down_bp":round(dn.mean(),1),"down_win":round(100*(dn>0).mean(),1),"both_bp":round(b.mean(),1),"both_win":round(100*(b>0).mean(),1)}
out["published"]={"up_bp":70,"up_win":86,"down_bp":105,"down_win":72,"both_bp":round((59*70+74*105)/133,1),"both_win":round(100*(51+53)/133,1)}
json.dump(out,open(sys.argv[1],"w"),indent=1); [print(k,v) for k,v in out.items()]
