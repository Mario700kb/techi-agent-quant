#!/bin/sh
# Isolated MetaEditor compile (no network, no account). usage: /compile.sh <path under MQL5, e.g. Experts/X.mq5>
mkdir -p -m 0700 "$XDG_RUNTIME_DIR"
Xvfb :99 -nolisten tcp -screen 0 1024x768x24 >/dev/null 2>&1 & XV=$!
sleep 1
REL=$(echo "$1" | sed 's#/#\\#g')
cd "$WINEPREFIX/drive_c/Program Files/MetaTrader 5" || exit 2
rm -f "$WINEPREFIX/drive_c/compile.log"
timeout 600 wine MetaEditor64.exe /portable "/compile:MQL5\\$REL" "/log:C:\\compile.log" >/dev/null 2>&1
echo "metaeditor rc=$? (MetaEditor returns 1 on a successful single-file compile)" > /var/lib/techi-mt5/out/compile.rc
iconv -f UTF-16LE -t UTF-8 "$WINEPREFIX/drive_c/compile.log" > /var/lib/techi-mt5/out/compile.log 2>/dev/null
EX5="MQL5/$(echo "$1" | sed 's/\.mq5$/.ex5/')"
if [ -f "$EX5" ]; then sha256sum "$EX5" > /var/lib/techi-mt5/out/ex5.sha256; cp "$EX5" /var/lib/techi-mt5/out/; else echo "no ex5" > /var/lib/techi-mt5/out/ex5.sha256; fi
wineserver -k 2>/dev/null; kill $XV 2>/dev/null; exit 0
