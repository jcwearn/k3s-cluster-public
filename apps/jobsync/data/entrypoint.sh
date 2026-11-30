#!/bin/sh
# Replaces the image's /app/docker-entrypoint.sh so the pod can run as the
# image's nextjs user (1001) under the restricted Pod Security profile. The
# upstream script starts as root, chowns /data and drops privileges with su,
# none of which restricted allows; fsGroup on the pod does the chown's job.
#
# Same boot steps as upstream v1.2.2, in the same order. Left out on purpose:
#   - the SQLite guard: this instance has only ever run on Postgres.
#   - AUTH_SECRET generation: it comes from the jobsync Secret.
# On every image bump, diff upstream's docker-entrypoint.sh against this file.
set -e

cd /app

# A no-op here (no BUNDLED_DATABASE_URL is set), kept so a future upstream
# change to URL resolution still applies.
RESOLVED_DATABASE_URL="$(node scripts/dist/resolve-db-url.js)"
export DATABASE_URL="$RESOLVED_DATABASE_URL"

node scripts/dist/wait-for-db.js
node scripts/dist/migrate-deploy.js

# HOSTNAME is the pod name in Kubernetes; Next's standalone server binds to it.
# No braced variables in this file: apps/*/data/ goes through Flux substitution.
HOSTNAME=0.0.0.0 PORT=3737 exec node server.js
