"""A6 timezone probe 2 (read-only, original row order). For each EU transition Sunday: the source-time segments
around the step, price continuity and whether the repeated October hour duplicates ticks. For every first Friday:
tick counts per source minute 07:25-07:40 and 08:25-08:40 (NFP 08:30 New York is the independent reference)."""
import glob, io, json, sys, zipfile
from datetime import date, timedelta

ROOT = sys.argv[1]


def last_sun(y, m):
    d = (date(y, m + 1, 1) if m < 12 else date(y + 1, 1, 1)) - timedelta(days=1)
    while d.weekday() != 6: d -= timedelta(days=1)
    return d


def first_fri(y, m):
    d = date(y, m, 1)
    while d.weekday() != 4: d += timedelta(days=1)
    return d


out = {"transitions": [], "nfp": []}
for zpath in sorted(glob.glob(f"{ROOT}/histdata/XAUUSD/*/original/*.zip")):
    part = zpath.split("/")[-3]; y, m = int(part[:4]), int(part[5:7])
    z = zipfile.ZipFile(zpath); member = [n for n in z.namelist() if n.lower().endswith(".csv")][0]
    sun = last_sun(y, m).strftime("%Y%m%d") if m in (3, 10) else None
    fri = first_fri(y, m).strftime("%Y%m%d")
    seq = []; nfp_counts: dict[str, int] = {}
    for line in io.TextIOWrapper(z.open(member), encoding="ascii"):
        t = line[:18]
        if sun and t[:8] == sun:
            f = line.strip().split(","); seq.append((t, float(f[1]), float(f[2])))
        if t[:8] == fri:
            hm = t[9:13]
            if "0725" <= hm <= "0740" or "0825" <= hm <= "0840":
                nfp_counts[hm] = nfp_counts.get(hm, 0) + 1
    out["nfp"].append({"partition": part, "friday": fri, "counts": nfp_counts})
    if not sun: continue
    rec = {"partition": part, "sunday": sun, "ticks": len(seq), "first": seq[0][0] if seq else None,
           "last": seq[-1][0] if seq else None}
    # segments split at backward steps; forward gaps >= 30 min
    segs = [[]]
    gaps = []
    for i, x in enumerate(seq):
        if i and x[0] < seq[i - 1][0]: segs.append([])
        if i and x[0] > seq[i - 1][0]:
            a, b = seq[i - 1][0], x[0]
            sa = int(a[9:11]) * 3600 + int(a[11:13]) * 60 + int(a[13:15]); sb = int(b[9:11]) * 3600 + int(b[11:13]) * 60 + int(b[13:15])
            if sb - sa >= 1800: gaps.append({"from": a, "to": b, "before_bid": seq[i - 1][1], "after_bid": x[1]})
        segs[-1].append(x)
    rec["gaps"] = gaps
    rec["segments"] = [{"first": s[0][0], "last": s[-1][0], "ticks": len(s), "first_bid": s[0][1], "last_bid": s[-1][1]} for s in segs if s]
    if len(segs) == 2:
        s1, s2 = segs
        hour = s2[0][0][9:11]
        a = [x for x in s1 if x[0][9:11] == hour]; b = [x for x in s2 if x[0][9:11] == hour]
        sa = set(a); dup = sum(1 for x in b if x in sa)
        rec["repeated_hour"] = {"hour": hour, "seg1_ticks": len(a), "seg2_ticks": len(b), "identical_ticks": dup,
                                "seg1_bid_at_hour_start": a[0][1] if a else None, "seg1_bid_at_end": s1[-1][1],
                                "seg2_first_bid": s2[0][1],
                                "seg1_bid_range_in_hour": [min(x[1] for x in a), max(x[1] for x in a)] if a else None,
                                "seg2_bid_range_in_hour": [min(x[1] for x in b), max(x[1] for x in b)] if b else None}
    out["transitions"].append(rec)
    print(part, file=sys.stderr, flush=True)
json.dump(out, sys.stdout)
