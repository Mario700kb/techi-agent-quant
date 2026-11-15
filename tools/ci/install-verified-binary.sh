#!/usr/bin/env bash
# Download a release archive over HTTPS, verify its pinned SHA-256, extract one binary.
# Fails closed: any download, checksum or extraction error stops the job (set -euo pipefail).
#
#   install-verified-binary.sh <https-url> <sha256> <binary-name> <dest-dir>
#
# Phase 3.2a / M1 (ADR-0015 §16): binaries are pinned by SHA-256, never by a mutable tag or an
# installer script fetched at run time.
set -euo pipefail

url="$1"; expected="$2"; name="$3"; dest="$4"

case "$url" in https://github.com/*/releases/download/*) ;; *)
  echo "refusing non-GitHub-release URL: $url" >&2; exit 1;; esac
if ! [[ "$expected" =~ ^[0-9a-f]{64}$ ]]; then
  echo "expected SHA-256 must be 64 lowercase hex characters" >&2; exit 1
fi
case "$name" in */*|..*|"") echo "invalid binary name: $name" >&2; exit 1;; esac

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
archive="$work/archive.tar.gz"
curl --fail --silent --show-error --location --proto '=https' --tlsv1.2 \
  --retry 3 --max-time 300 -o "$archive" "$url"
echo "$expected  $archive" | sha256sum --check --strict -
tar -xzf "$archive" -C "$work" "$name"
install -d "$dest"
install -m 0755 "$work/$name" "$dest/$name"
echo "installed $name (sha256 $expected) into $dest"
