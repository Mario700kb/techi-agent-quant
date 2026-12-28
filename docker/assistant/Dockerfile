# The global AI assistant's Claude Code container (OD-59; docs/phase-3/AI_ASSISTANT.md, section 2).
#
#   docker build -f docker/assistant/Dockerfile -t techi-assistant:local .
#
# The official program as Anthropic publishes it, unmodified: the binary of one release, checked against the SHA-256 of the release's
# manifest. The manifest's signature (key 31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE) was checked when the two sums were written here;
# a new version is a new pair of sums, checked again. The program never updates itself in the container.
# It holds no sign-in, key or TECHI data: the operator signs in with `claude auth login` in the running container.
ARG PYTHON_IMAGE=python:3.13-slim-trixie@sha256:7249d5587b78209a006dc4a3b5340678f84ea729239193aa559962cd8c1fce50
FROM ${PYTHON_IMAGE}
# the same security fixes and the same removal of Perl as in docker/api/Dockerfile
ARG DEBIAN_SECURITY_SNAPSHOT=20261212T000000Z
RUN mv /etc/apt/sources.list.d/debian.sources /tmp/debian.sources \
 && echo "deb [check-valid-until=no] http://snapshot.debian.org/archive/debian-security/${DEBIAN_SECURITY_SNAPSHOT} trixie-security main" \
      > /etc/apt/sources.list.d/snapshot.list \
 && apt-get -o Acquire::Retries=3 update \
 && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 install -y --only-upgrade --no-install-recommends \
      libc6=2.41-12+deb13u6 libc-bin=2.41-12+deb13u6 \
      openssl=3.5.10-1~deb13u1 libssl3t64=3.5.10-1~deb13u1 openssl-provider-legacy=3.5.10-1~deb13u1 \
 && rm -rf /etc/apt/sources.list.d/snapshot.list /var/lib/apt/lists/* /var/cache/apt/archives/* /var/log/apt /var/log/dpkg.log \
 && mv /tmp/debian.sources /etc/apt/sources.list.d/debian.sources
# Nothing at run time uses Perl; only Debian's package scripts do, and no package is installed after this line. The package
# is removed, not waived (GOVERNANCE: no waiver for a Critical finding; CVE-2026-151128 / -151129, no Debian fix on 2026-12-17).
RUN dpkg --purge --force-remove-essential --force-depends perl-base \
 && ! command -v perl
ARG TARGETARCH
ARG CLAUDE_VERSION=2.1.352
ARG CLAUDE_SHA256_AMD64=8bc94a846d365351c589c3e249b3c15de0f4fa7b17e32b903ad137d9cfdfa2fa
ARG CLAUDE_SHA256_ARM64=c8cb45c2b0d99c8ff8c8d5c82bee3164a367da500de74635afb656278edf8588
RUN set -eu; case "${TARGETARCH}" in amd64) p=linux-x64; s=${CLAUDE_SHA256_AMD64} ;; arm64) p=linux-arm64; s=${CLAUDE_SHA256_ARM64} ;; *) exit 1 ;; esac; \
    python -c "import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], '/usr/local/bin/claude')" \
      "https://downloads.claude.ai/claude-code-releases/${CLAUDE_VERSION}/${p}/claude"; \
    echo "${s}  /usr/local/bin/claude" | sha256sum -c -; chmod 0555 /usr/local/bin/claude; \
    useradd --uid 10004 --user-group --no-create-home --home-dir /var/lib/claude --shell /usr/sbin/nologin assistant; \
    install -d -o 10004 -g 10004 -m 0700 /var/lib/claude
COPY --chmod=0555 docker/assistant/runner.py /opt/assistant/runner.py
ARG MAQ_BUILD_COMMIT=unknown
ARG MAQ_BUILD_BRANCH=unknown
LABEL org.opencontainers.image.title="techi-assistant" \
      org.opencontainers.image.revision="${MAQ_BUILD_COMMIT}" \
      org.techi.claude-code.version="${CLAUDE_VERSION}"
# the same folders and switches for `docker exec -it techi-assistant claude auth login`
ENV HOME=/var/lib/claude CLAUDE_CONFIG_DIR=/var/lib/claude/.claude DISABLE_UPDATES=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 PYTHONDONTWRITEBYTECODE=1
USER 10004:10004
WORKDIR /var/lib/claude
HEALTHCHECK --interval=60s --timeout=5s --start-period=10s CMD ["python", "-I", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8790/livez', timeout=3)"]
ENTRYPOINT ["python", "-I", "/opt/assistant/runner.py"]
