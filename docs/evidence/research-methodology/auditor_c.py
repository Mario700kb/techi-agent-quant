# run from the repository root with: uv run --no-sync python <this file>
import sys; sys.path[:0] = ['.']
import numpy as np
from statistics import NormalDist
from maq_markets.backtest.metrics import expected_max_sharpe as ems
from research_engine import factors
P=NormalDist()
for n in (203,203+757,4814): print(n,ems(n,1.),(ems(n,1.)+1.645)/7.7**.5)
print('DSR equal to 5% family', P.cdf(P.inv_cdf(1-.05/4814)-ems(4814,1.)))
r=dict(h=3,p=.07,edge=.15,edge_ci_low=-.05,net_combined_stress=.10,folds_positive=3,n_eff=100.)
mk=lambda:[dict(r,factor='planted')]+[dict(r,factor=f'x{i}',p=.5,edge=0.) for i in range(11)]
print(factors.classify({'A':mk(),'B':mk()},factors.PROTOCOL if hasattr(factors,'PROTOCOL') else dict(bh_q=.1,min_n_eff=100,nominal_alpha=.05))['factors']['planted'])
rng=np.random.default_rng(3)
for e,c in ((.07,.03),(.10,.05)):
  k=0
  for _ in range(4000):
    sp={}
    for s in 'AB':
      m=rng.normal(e,.1); sp[s]=[dict(factor='f0',h=3,p=1-P.cdf(m/.1),edge=m,edge_ci_low=m-.196,net_combined_stress=m-c,folds_positive=3,n_eff=100.)]+[dict(factor='x',h=3,p=.5,edge=0,edge_ci_low=-.1,net_combined_stress=-.1,folds_positive=2,n_eff=100.)]*35
    k+=factors.classify(sp,dict(bh_q=.1,min_n_eff=100,nominal_alpha=.05))['factors']['f0']['class']=='REJECTED'
  print('one horizon, n_eff 100, edge',e,'stress cost',c,'REJECTED',k/4000)
for n,t,g in ((-.1416,-2.05,-.0836),(-.1597,-1.77,-.0932)):
  se=n/t; print('se',se,'net CI',n-1.96*se,n+1.96*se,'gross upper',g+1.96*se)
print([round(P.cdf(s*2**.5-1.96),3) for s in (1,1.5,2)])
