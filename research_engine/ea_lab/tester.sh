#!/bin/sh
# IRE-6: headless MT5 Strategy Tester run under Wine (no network, no account, no login).
# usage: /ro/tester.sh <seconds>   (the package tester.ini must be at C:\ire6\tester.ini in the prefix)
# Writes only to /var/lib/techi-mt5/out; the caller copies the native files (logs, reports, tester agents).
OUT=/var/lib/techi-mt5/out
LIMIT=${1:-600}
mkdir -p -m 0700 "$XDG_RUNTIME_DIR"
Xvfb :99 -nolisten tcp -screen 0 1024x768x24 >/dev/null 2>&1 & XV=$!
sleep 1
cd "$WINEPREFIX/drive_c/Program Files/MetaTrader 5" || exit 2
START=$(date -u +%Y-%m-%dT%H:%M:%SZ)
timeout "$LIMIT" wine terminal64.exe /portable "/config:C:\\ire6\\tester.ini" >"$OUT/wine.out" 2>&1
RC=$?
echo "terminal rc=$RC (124 = killed at the ${LIMIT}s limit) start=$START end=$(date -u +%Y-%m-%dT%H:%M:%SZ)" >"$OUT/run.rc"
wineserver -k 2>/dev/null
kill $XV 2>/dev/null
exit 0
