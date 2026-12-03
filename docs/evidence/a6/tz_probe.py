"""A6 timezone probe (read-only). Streams every HistData original in original row order and records, in SOURCE time:
backward steps, repeated timestamps, the weekday daily break, weekly open/close, the largest gaps and the busiest
minute around the US NFP release (first Friday, independent public schedule 08:30 New York time)."""
import glob, io, json, sys, zipfile
from datetime import date, timedelta

ROOT = sys.argv[1]
_days: dict[str, int] = {}


def secs(t: str) -> float:
    d = t[:8]
    if d not in _days:
        _days[d] = date(int(d[:4]), int(d[4:6]), int(d[6:8])).toordinal()
    return _days[d] * 86400 + int(t[9:11]) * 3600 + int(t[11:13]) * 60 + int(t[13:15]) + int(t[15:18]) / 1000


def fmt(s: float) -> str:
    d = date.fromordinal(int(s // 86400)); r = s - int(s // 86400) * 86400
    return f"{d.isoformat()} {int(r // 3600):02d}:{int(r % 3600 // 60):02d}:{r % 60:06.3f}"


out = []
for zpath in sorted(glob.glob(f"{ROOT}/histdata/XAUUSD/*/original/*.zip")):
    part = zpath.split("/")[-3]
    z = zipfile.ZipFile(zpath)
    member = [n for n in z.namelist() if n.lower().endswith(".csv")][0]
    prev = None; prev_t = None; rows = 0; back = []; repeated = 0; gaps = []
    minute_ticks: dict[str, int] = {}
    first = last = None
    for line in io.TextIOWrapper(z.open(member), encoding="ascii"):
        t = line[:18]; rows += 1
        s = secs(t)
        if first is None: first = t
        last = t
        minute_ticks[t[:13]] = minute_ticks.get(t[:13], 0) + 1
        if prev is not None:
            dt = s - prev
            if dt < 0: back.append({"row": rows, "prev": prev_t, "this": t, "seconds": round(dt, 3)})
            elif dt == 0: repeated += 1
            elif dt >= 1800: gaps.append((prev, s, dt))
        prev = s; prev_t = t
    weekly = []; daily = []
    for a, b, dt in gaps:
        rec = {"from": fmt(a), "to": fmt(b), "minutes": round(dt / 60, 1),
               "from_weekday": date.fromordinal(int(a // 86400)).strftime("%a"),
               "to_weekday": date.fromordinal(int(b // 86400)).strftime("%a")}
        (weekly if dt >= 24 * 3600 else daily).append(rec)
    # NFP: first Friday of the month; busiest source minute between 05:00 and 13:00 source time
    y, m = int(part[:4]), int(part[5:7])
    d = date(y, m, 1)
    while d.weekday() != 4: d += timedelta(days=1)
    key = d.strftime("%Y%m%d")
    window = {k: v for k, v in minute_ticks.items() if k.startswith(key) and "05" <= k[9:11] < "13"}
    nfp = max(window.items(), key=lambda kv: kv[1]) if window else None
    out.append({"partition": part, "rows": rows, "first": first, "last": last, "backward": back,
                "repeated_timestamps": repeated, "weekly_gaps": weekly, "daily_gaps": daily,
                "nfp_first_friday": key, "nfp_busiest_minute": nfp and {"minute": nfp[0], "ticks": nfp[1]}})
    print(part, rows, len(back), file=sys.stderr, flush=True)
json.dump(out, sys.stdout)
