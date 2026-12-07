"""Deterministic interval extraction of an MT5 M5 export (operator authorization 2026-12-07, H9 derivative).

Interval = broker server days 2019-01-10 .. 2020-12-01 inclusive: the days strictly between the two zero-spread regimes
declared by techi-bar-spread-regimes/1 (regime 1 to_server_day 2019-01-09, regime 2 from_server_day 2020-12-02; rule
fixed in commit bff9490 before any evaluation). Same method as the 2026-12-04 IS derivative (boundary-first): rows are
copied byte for byte (line endings included) (no OHLC, spread or indicator value is changed, nothing is interpolated); only the header's
requested_from / first_bar / requested_to / last_bar lines are set to the kept rows; nothing after the end boundary is
read beyond its 19-byte timestamp. The source is opened read-only; output only after the whole scan passed."""
import os, sys
from datetime import datetime, timedelta
SRC, OUT = sys.argv[1], sys.argv[2]
START = datetime(2019, 1, 10, 0, 0)       # server time, inclusive (bar open)
END = datetime(2020, 12, 2, 0, 0)         # server time, exclusive (bar must END at or before)
STEP = timedelta(minutes=5)
fd = os.open(SRC, os.O_RDONLY)
def read_exact(n):
    out = b""
    while len(out) < n:
        b = os.read(fd, n - len(out))
        if not b: return out
        out += b
    return out
def read_line_rest():
    out = bytearray()
    while True:
        b = os.read(fd, 1)
        if not b or b == b"\n": return bytes(out)
        out += b
header, rows = [], []
while True:
    first = read_exact(1)
    if first.isdigit(): break
    header.append((first + read_line_rest()).decode())  # line ending kept exactly
pending, prev, first_kept, last_kept, skipped = first, None, None, None, 0
stopped_at = None
while True:
    ts_raw = pending + read_exact(19 - len(pending)); pending = b""
    if len(ts_raw) < 19: stopped_at = "eof"; break
    ts = datetime.strptime(ts_raw.decode(), "%Y.%m.%d %H:%M:%S")
    if prev is not None and ts <= prev:
        os.close(fd); sys.exit("REFUSED: times not strictly increasing; nothing written")
    if ts + STEP > END: stopped_at = "boundary"; break
    rest = read_line_rest()
    if ts >= START:
        rows.append(ts_raw + rest)  # the row's bytes exactly, line ending included
        first_kept = first_kept or ts; last_kept = ts
    else:
        skipped += 1
    prev = ts
    nxt = read_exact(1)
    if not nxt: stopped_at = "eof"; break
    pending = nxt
os.close(fd)
if stopped_at != "boundary": sys.exit("REFUSED: the end boundary was not reached; nothing written")
fmt = lambda d: d.strftime("%Y.%m.%d %H:%M:%S")
repl = {"# requested_from=": first_kept, "# first_bar=": first_kept, "# requested_to=": last_kept, "# last_bar=": last_kept}
out_header = []
for line in header:
    for k, v in repl.items():
        if line.startswith(k): line = k + fmt(v) + ("\r" if line.endswith("\r") else "")
    out_header.append(line)
fd_out = os.open(OUT, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
os.write(fd_out, ("\n".join(out_header) + "\n").encode() + b"\n".join(rows) + b"\n"); os.close(fd_out)
print("rows skipped before start:", skipped, "rows kept:", len(rows), "first:", fmt(first_kept), "last:", fmt(last_kept))
