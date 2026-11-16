# TECHI edge (proxy) image — G-7 / D-59. The official, digest-pinned Caddy image with ONE change:
# zlib is upgraded to the Alpine-signed fixed build (CVE-2026-4738, Critical, fixed in 1.4-r0).
# Caddy is a static Go binary and does not link zlib; only apk does. Nothing else is added or
# removed, and the official ENTRYPOINT/CMD/labels are kept. compose.yaml runs it as 10002:10002.
#
# CADDY_IMAGE has NO default: compose.yaml passes the one Caddy pin (TestImagePinsHaveOneSource),
# so the build fails closed without it. ZLIB_VERSION is exact: if Alpine moves on, the build fails
# instead of silently installing something else.
#
# Remove this file and go back to the plain official image when an upstream Caddy rebuild with
# zlib >= 1.4-r0 passes the Grype gate (G7_REMEDIATION_REVIEW §7).
ARG CADDY_IMAGE
FROM ${CADDY_IMAGE}
ARG ZLIB_VERSION=1.4-r0
RUN apk add --no-cache --upgrade "zlib=${ZLIB_VERSION}" \
 && apk info -v | grep -qx "zlib-${ZLIB_VERSION}"
