#!/bin/sh
# Dev dashboard: npm ci only when package-lock.json changed, then Vite (HMR) on 0.0.0.0:5173.
set -e
sum=$(sha256sum package-lock.json | cut -c1-64)
if [ "$(cat node_modules/.lock-sha 2>/dev/null)" != "$sum" ]; then
  npm ci --ignore-scripts --no-audit --no-fund
  echo "$sum" > node_modules/.lock-sha
fi
exec npx vite --host 0.0.0.0 --port 5173 --strictPort
