"""Extract the authorized window from the M5 export; stops at the first row at or after 'to'."""
import hashlib, json, sys
from datetime import datetime, UTC
from maq_api.factory.timezone import to_utc
auth = json.load(open(sys.argv[1])); src, out = sys.argv[2], sys.argv[3]
lo = datetime.fromisoformat(auth["from"].replace("Z", "+00:00")); hi = datetime.fromisoformat(auth["to"].replace("Z", "+00:00"))
rows, stopped = [], None
with open(src, encoding="utf-8") as fh:
    for line in fh:
        if line.startswith("#") or line.startswith("time,"):
            continue
        stamp = line.split(",", 1)[0]
        utc = to_utc("gmt2_gmt3_us_dst", datetime.strptime(stamp, "%Y.%m.%d %H:%M:%S")).replace(tzinfo=UTC)
        if utc >= hi:
            stopped = utc.isoformat(); break          # nothing at or after 'to' is parsed
        if utc < lo:
            continue
        f = line.rstrip("\n").split(",")
        rows.append([utc.isoformat().replace("+00:00", "Z"), float(f[1]), float(f[2]), float(f[3]), float(f[4]), float(f[5])])
assert all(r[0] < auth["to"] for r in rows) and rows[0][0] >= auth["from"]
body = {"instrument": auth["instrument"], "timeframe": "M5", "authorization_ref": auth["ref"], "rows": rows}
blob = json.dumps(body, separators=(",", ":")).encode()
open(out, "wb").write(blob)
print(json.dumps({"rows": len(rows), "first": rows[0][0], "last": rows[-1][0], "stopped_before": stopped, "sha256": hashlib.sha256(blob).hexdigest()}))
