"""Part 1d. Confirmation power and the G4 bar. Formulas re-typed from metrics.expected_max_sharpe/deflated_sharpe and method3.power."""
import json, math, sys
from statistics import NormalDist
N = NormalDist(); g = 0.5772156649015329; lvl = 0.05*6/(math.pi**2*4); z = N.inv_cdf(1-lvl)
out = {"level_claim2": lvl, "z": z}
out["normal"] = {y: {"ratio80": round((z+N.inv_cdf(.8))/math.sqrt(y),2), **{f"finds_{s}": round(100*N.cdf(s*math.sqrt(y)-z)) for s in (.7,1.,1.5)}} for y in (1.5,1.9,3.1,22.3)}
def student_sf(t, df):   # numeric integral
    c = math.exp(math.lgamma((df+1)/2)-math.lgamma(df/2))/math.sqrt(df*math.pi); n=4000; b=t+400; h=(b-t)/n if False else None
    # substitution x = t + u/(1-u)
    s=0.
    for i in range(n):
        u=(i+.5)/n; x=t+u/(1-u); s+=c*(1+x*x/df)**(-(df+1)/2)/(1-u)**2
    return s/n
def crit(level, df):
    a,b=0.,60.
    for _ in range(50):
        m=(a+b)/2; a,b=(m,b) if student_sf(m,df)>level else (a,m)
    return b
def power(S, sessions, level): # repository formula: batch-means t
    df=max(8,math.isqrt(sessions))-1; h=crit(level,df); return N.cdf((S/math.sqrt(252)*math.sqrt(sessions)-h)/math.sqrt(1+h*h/(2*df)))
def need(sessions, level):
    a,b=0.,20.
    for _ in range(50):
        m=(a+b)/2; a,b=(m,b) if power(m,sessions,level)<.8 else (a,m)
    return b
out["repository_formula"] = {f"{y}y": {"ratio80": round(need(round(y*252),lvl),2), **{f"finds_{s}": round(100*power(s,round(y*252),lvl)) for s in (.7,1.,1.5)}} for y in (1.5,1.548,1.9,3.1,22.3)}
def g4(years, n, spread):
    e=(1-g)*N.inv_cdf(1-1/n)+g*N.inv_cdf(1-1/(n*math.e)); bar=spread/math.sqrt(252)*e; T=round(years*252); a,b=bar,2.
    f=lambda sr: N.cdf((sr-bar)*math.sqrt(T-1)/math.sqrt(1+(3-1)/4*sr*sr))
    for _ in range(60):
        m=(a+b)/2; a,b=(m,b) if f(m)<.95 else (a,m)
    return round(b*math.sqrt(252),2), round(bar*math.sqrt(252),2)
out["G4"] = {f"N={n}": {y: {"spread1.28": g4(y,n,1.28)[0], "chance": g4(y,n,1/math.sqrt(y))[0]} for y in (5.7,7.7,13.6,20,30,36,200)} for n in (4814,4681)}
out["G4_floor_infinite_history_N4814"] = g4(7.7,4814,1.28)[1]
json.dump(out, open(sys.argv[1],"w"), indent=1); print(json.dumps(out, indent=1))
