# TECHI MT5 gateway image `techi-mt5` (ADR-0016 Rev. 2 Proposed; D-60). DEMO accounts only.
#
# tini (PID 1) -> techi-mt5-supervisor -> Xvfb (-nolisten tcp) -> wine terminal64.exe /portable
#                                      -> Windows CPython 3.14 running maq_mt5_gateway.cli
#
# Built from the variant that passed P1 on the target VM (12/12 under cap_drop ALL,
# no-new-privileges, read-only root, default seccomp/AppArmor) and the Grype critical gate:
#   * Ubuntu 26.04 + WineHQ **devel 11.21** (one 64-bit WoW64 package; no i386 libraries). Wine 11.0
#     stable trips MetaQuotes' "debugger found" check in mt5setup.exe; 11.21 with the Windows 11
#     profile installs and runs (D-60 Amendment 1). Pinned exactly; changed only by a rebuild;
#   * placeholders for Wine features MT5 does not use (camera, scanner, ALSA plugins): these pull
#     in curl, ffmpeg, poppler and libtiff, i.e. nearly every Critical finding;
#   * Wine's runtime libraries for display and fonts installed explicitly (without them
#     explorer.exe /desktop respawns until the pid limit);
#   * Windows CPython 3.14.10 embeddable (SHA-256 from python.org) and the locked win_amd64
#     wheels (docker/mt5/requirements-win.txt, generated from uv.lock, --require-hashes).
# The MT5 terminal is NOT in the image: the operator installs it into the prefix volume with the
# `mt5-install` one-shot (techi-mt5-install). No credential or token is in the image.
#
#   docker buildx build --platform linux/amd64 -f docker/mt5/Dockerfile -t techi-mt5:<tag> .
ARG PYTHON_IMAGE=python:3.13-slim-trixie@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90
ARG BASE_IMAGE=ubuntu:resolute-20261024.1@sha256:6a06111c3b0a8600feadb270aec771dc239bf407b25625f93f44ab00e11f4d3c

# --- stage 1: Windows CPython + locked win_amd64 wheels + the gateway sources
FROM ${PYTHON_IMAGE} AS winpython
ARG WINPY_URL=https://www.python.org/ftp/python/3.14.10/python-3.14.10-embed-amd64.zip
ARG WINPY_SHA256=90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159
COPY docker/mt5/requirements-win.txt /tmp/requirements-win.txt
RUN set -eux; \
    python - "$WINPY_URL" "$WINPY_SHA256" <<'PY'
import hashlib, sys, urllib.request, zipfile
url, want = sys.argv[1], sys.argv[2]
data = urllib.request.urlopen(url, timeout=120).read()
got = hashlib.sha256(data).hexdigest()
if got != want:
    sys.exit(f"python embeddable SHA-256 mismatch: {got}")
open("/tmp/winpy.zip", "wb").write(data)
zipfile.ZipFile("/tmp/winpy.zip").extractall("/winpython")
PY
RUN set -eux; \
    pip download --no-deps --only-binary=:all: --platform win_amd64 --python-version 3.14 \
      --implementation cp --abi cp314 --abi abi3 --abi none --require-hashes \
      -r /tmp/requirements-win.txt -d /wheels; \
    mkdir -p /winpython/Lib/site-packages; \
    python - <<'PY'
import pathlib, zipfile
site = pathlib.Path("/winpython/Lib/site-packages")
for wheel in sorted(pathlib.Path("/wheels").glob("*.whl")):
    zipfile.ZipFile(wheel).extractall(site)
pth = next(pathlib.Path("/winpython").glob("python3*._pth"))
pth.write_text(pth.read_text().replace("#import site", "import site") + "Lib\\site-packages\n")
PY
COPY packages/maq-core/src/maq_core /winpython/Lib/site-packages/maq_core
COPY packages/maq-brokers/src/maq_brokers /winpython/Lib/site-packages/maq_brokers
COPY services/mt5-gateway/src/maq_mt5_gateway /winpython/Lib/site-packages/maq_mt5_gateway

# --- stage 2: Ubuntu 26.04 + pinned WineHQ (signed repo, key fingerprint checked) + Xvfb + tini
FROM ${BASE_IMAGE}
ARG WINE_VERSION=11.21~resolute-1
ARG WINEHQ_SIGNER_SHA256=d965d646defe94b3dfba6d5b4406900ac6c81065428bf9d9303ad7a72ee8d1b8
ARG WINEHQ_SIGNER_FPR=D43F640145369C51D786DDEA76F1A20FF987672F
ARG MAQ_BUILD_COMMIT=unknown
LABEL org.opencontainers.image.title="techi-mt5" \
      org.opencontainers.image.revision="${MAQ_BUILD_COMMIT}" \
      org.opencontainers.image.description="TECHI MT5 gateway under Wine (DEMO only, read-only, writes locked)"
# The PUBLIC WineHQ repository key (.asc, so the **/*.key secret rule of .dockerignore stays strict)
COPY docker/mt5/winehq-archive.asc /tmp/winehq.key
RUN set -eux; \
    echo "$WINEHQ_SIGNER_SHA256  /tmp/winehq.key" | sha256sum -c -; \
    for pkg in libgphoto2-6t64 libgphoto2-port12t64 libsane1 libasound2-plugins; do \
      d=/tmp/dummy/$pkg; mkdir -p $d/DEBIAN; \
      printf 'Package: %s\nVersion: 99:0-techi1\nArchitecture: all\nMulti-Arch: foreign\nMaintainer: TECHI <noreply@invalid>\nDescription: TECHI placeholder: Wine feature not used by MT5 (camera/scanner/ALSA plugins)\n' "$pkg" > $d/DEBIAN/control; \
      dpkg-deb --build --root-owner-group $d /tmp/dummy/$pkg.deb >/dev/null; \
    done; \
    dpkg -i /tmp/dummy/*.deb; rm -rf /tmp/dummy; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates gnupg xvfb xauth tini procps; \
    apt-get install -y --no-install-recommends libfontconfig1 fontconfig libfreetype6 libxfixes3 libxcursor1 \
      libxi6 libxrandr2 libxrender1 libxinerama1 libxcomposite1 libxxf86vm1 libdbus-1-3 libpng16-16t64 libgnutls30t64; \
    test "$(gpg --show-keys --with-colons /tmp/winehq.key | awk -F: '/^fpr/{print $10; exit}')" = "$WINEHQ_SIGNER_FPR"; \
    install -d -m 0755 /etc/apt/keyrings; \
    gpg --dearmor -o /etc/apt/keyrings/winehq-archive.gpg /tmp/winehq.key; \
    echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/winehq-archive.gpg] https://dl.winehq.org/wine-builds/ubuntu/ resolute main" \
      > /etc/apt/sources.list.d/winehq.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends "winehq-devel=$WINE_VERSION" "wine-devel=$WINE_VERSION"; \
    apt-get purge -y gnupg; apt-get autoremove -y; \
    rm -rf /var/lib/apt/lists/* /tmp/winehq.key; \
    useradd -u 10003 -U -M -d /var/lib/techi-mt5 -s /usr/sbin/nologin techi-mt5; \
    wine --version
COPY --from=winpython /winpython /opt/winpython
COPY --chmod=0555 docker/mt5/techi-mt5-supervisor docker/mt5/techi-mt5-install docker/mt5/techi-mt5-healthcheck /usr/local/bin/
ENV WINEPREFIX=/var/lib/techi-mt5/prefix WINEARCH=win64 WINEDEBUG=-all DISPLAY=:99 \
    WINEDLLOVERRIDES="mscoree=d;mshtml=d" XDG_RUNTIME_DIR=/tmp/xdg \
    PYTHONDONTWRITEBYTECODE=1 HOME=/var/lib/techi-mt5
USER 10003:10003
HEALTHCHECK --interval=30s --timeout=10s --start-period=180s --retries=4 \
  CMD ["/usr/local/bin/techi-mt5-healthcheck"]
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/usr/local/bin/techi-mt5-supervisor"]
