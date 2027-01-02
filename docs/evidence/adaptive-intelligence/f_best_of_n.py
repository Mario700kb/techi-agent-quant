"""Part 1f. Expected best t of N without skill, and the 5 % point."""
import json, sys, numpy as np
from statistics import NormalDist
N=NormalDist(); x=np.linspace(-8,10,180001); F=np.array([N.cdf(v) for v in x[::20]]); F=np.interp(x,x[::20],F); out={}
for n in (13,672,3604,24500): 
    G=np.exp(n*np.log(np.maximum(F,1e-300))); m=float(np.sum((x[1:]+x[:-1])/2*np.diff(G))); out[n]={"E_best":round(m,2),"p5":round(N.inv_cdf(.95**(1/n)),2),"SR_1_2_3y":[round(m/np.sqrt(y),1) for y in (1,2,3)]}
json.dump(out,open(sys.argv[1],"w"),indent=1); print(json.dumps(out))
