# Local backup image (Phase 3.2a / M6). pg_dump of the SAME PostgreSQL major as the server.
#
# The base image is passed in and has NO default: it must be the verified, digest-pinned
# postgres:18.7-bookworm image (M0-D4, D-48). Without it the build fails closed.
#   docker compose --profile backup build backup
#
# 3.2a scope: a custom-format dump to a local directory. Encryption (age) and off-site upload
# are 3.2b (CLOUD_OPERATIONS §5) and need their own approvals.
ARG POSTGRES_IMAGE
FROM ${POSTGRES_IMAGE}
COPY --chmod=0555 docker/backup/backup.sh /usr/local/bin/techi-backup
COPY --chmod=0555 docker/backup/restore.sh /usr/local/bin/techi-restore
USER postgres
ENTRYPOINT ["/usr/local/bin/techi-backup"]
