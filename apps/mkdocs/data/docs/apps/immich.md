# Immich

[Immich](https://immich.app/) is a **self-hosted photo and video backup solution** directly from your mobile phone. It's a high-performance, privacy-focused alternative to Google Photos.

| Setting            | Value                              |
|--------------------|------------------------------------|
| **URL**            | `https://immich.${DOMAIN}`         |
| **Chart**          | `immich` v0.10.1                   |
| **Image**          | `immich/immich:v2.2.3`             |
| **Database**       | PostgreSQL (CloudNativePG)         |
| **Storage**        | PVCs `immich-library`, `immich-cache` |
| **Ingress class**  | `nginx` (TLS via cert-manager)     |
| **Namespace**      | `immich`                            |

## Sign-in

Pocket ID (apps/pocket-id) through Immich's own OAuth. The settings live in Immich's database
(**Administration → Settings → Authentication Settings**), not in this repo, so the client secret
never passes through Git.

| Setting | Value |
|---|---|
| Issuer URL | `https://auth.${DOMAIN}` |
| Client | `immich` in Pocket ID, restricted to the `immich-users` group |
| Scope | `openid email profile` |
| Auto Register | off: Pocket ID only signs in accounts linked from **Account Settings → OAuth** |
| Auto Launch | on |
| Password Authentication | off |
| Mobile Redirect URI Override | off |

The Pocket ID client's callback URLs are `https://immich.${DOMAIN}/auth/login`,
`https://immich.${DOMAIN}/user-settings` and `app.immich:///oauth-callback` (the mobile app).

**Break-glass** (Pocket ID down): turn password login back on from the server CLI, then sign in
with the account's password:

```bash
kubectl -n immich exec deploy/immich-server -- immich-admin enable-password-login
```

The mobile app occasionally stalls on its first request after returning from the browser, and the
sign-in fails. That is a stale connection in the app, not the server. Retrying signs in.

## Architecture

* **Main controller** - Handles API requests, file uploads, and metadata management
* **Machine learning** - Optional ML service for face recognition, object detection, and smart search
* **Valkey** - Redis-compatible cache layer for improved performance
* **PostgreSQL** - Database with vector extensions (vchord) for similarity search

## Features

* **Mobile apps** - Native iOS and Android apps for automatic backup
* **Face recognition** - AI-powered face detection and grouping
* **Smart search** - Search by objects, people, or location
* **Map view** - Visualize photos by location on an interactive map
* **Shared albums** - Collaborate with family and friends
* **Video support** - Full video playback and transcoding

## Storage

The library is stored in a persistent volume claim (`immich-library`) mounted at the library path. Ensure adequate storage for your photo/video collection.

The server also mounts `immich-cache` (5Gi) at `/cache`. Immich v4 reserves it for data it downloads and can fetch again, such as reverse-geocoding data. v4.0.0 does not use it yet; it is mounted now so later releases find it in place.

## Database

`immich-database` is a CloudNativePG cluster with 2 instances (primary plus a streaming replica) on
`ghcr.io/tensorchord/cloudnative-vectorchord:18.6-1.1.1`, digest-pinned in
`apps/immich/postgresql.yaml`:

| Component | Version |
|---|---|
| PostgreSQL | 18.6 |
| VectorChord (`vchord`) | 1.1.1 |
| pgvector (`vector`) | 0.8.6 |

It moved from PostgreSQL 16 / VectorChord 0.4.3 on 2026-12-19. The plan, timings and findings are
in `docs/plans/immich-postgres-18/` in this repo.

Extensions:

* `vchord` - Vector similarity search for image embeddings; indexes `clip_index` (on
  `smart_search`) and `face_index` (on `face_search`) are `vchordrq`
* `vector` - pgvector, which `vchord` builds on
* `earthdistance` - Geographic distance calculations

### Updating VectorChord

Every change of the image's VectorChord or pgvector version needs this by hand. At startup
immich-server tries to update `vchord` itself, but the extensions are owned by `postgres` and the
`immich` role cannot alter them, so the server refuses to start.

1. `flux suspend helmrelease immich -n immich`, then scale `deploy/immich-server` to 0.
2. Merge the `imageName` change. CNPG rolls the replica, switches over, then rolls the old primary.
   Avoid the 02:45 UTC backup window.
3. As `postgres` on the primary, in the `immich` database:

    ```sql
    ALTER EXTENSION vector UPDATE;
    ALTER EXTENSION vchord UPDATE;
    REINDEX INDEX clip_index;
    REINDEX INDEX face_index;
    ```

    Until the reindex, every vector search fails with `bad version number; after upgrading
    VectorChord, please use REINDEX to rebuild the index`.
4. `flux resume helmrelease immich -n immich`, then scale `deploy/immich-server` back to 1 by hand.
   The HelmRelease has no `driftDetection`, so a resume with unchanged values leaves it at 0.

VectorChord 1.x needs `vchordrq.probes` set for an index scan. Immich sets it per query; a vector
query run by hand needs `SET vchordrq.probes = 1;` first, or it fails with
`need 1 probes, but 0 probes provided`.

---

## Database backups

`immich-database` is backed up nightly at 02:45 UTC to Cloudflare R2 with continuous WAL archiving —
see [Postgres Backups](../infrastructure/postgres-backups.md).

Restoring it requires pinning the **same** `cloudnative-vectorchord` image. A recovery bootstrap
replays the data directory rather than running `initdb`, so `postInitApplicationSQL` never fires:
`vchord` returns with the data and needs binaries that match it. Restored onto a stock postgres
image, the cluster will not start.

The image and the archive (`serverName` under ObjectStore `immich-database-backups`) go together,
and point-in-time recovery does not cross the PostgreSQL 16 → 18 upgrade:

| Restore point | Image | `serverName` |
|---|---|---|
| Before 2026-12-19 16:14 UTC (last backup `20261219T161401`) | `16.15-1.1.1@sha256:f5a17fa05faf25e81304ee95e9f920d8ae077ac4a4ef0a1251e09c7197cbb236` | `immich-database` |
| From 2026-12-19 16:22 UTC | `18.6-1.1.1`, as in `postgresql.yaml` | `immich-database-pg18` |

The PG16 archive has no Kubernetes `Backup` objects any more (see below), but the data is in the
bucket. Nothing prunes it now, so it is deleted by hand once the PG18 archive covers the 30-day
retention, on or after 2027-01-18.

### Next major upgrade

Use CNPG's in-place upgrade, as in the plan above:

* A higher major in `imageName` triggers it. CNPG stops both instances, runs `pg_upgrade --link`
  in a Job, then re-clones the replica. Expect about 3 minutes of database downtime.
* `pg_upgrade` gives a new system ID and restarts at timeline 1, so set a new plugin `serverName`
  (for example `immich-database-pg19`) **in the same commit** as the image. Otherwise the new
  cluster's WAL lands beside, and can overwrite, the old archive. Update the restore comment in
  `postgresql.yaml` and the table above.
* Take an on-demand Backup before and after, and `ANALYZE` the `immich` database once it is up.
* When the barman sidecar first syncs against the new, empty prefix, it deletes every Kubernetes
  `Backup` object of the cluster. Only the objects go, not the data. Record the last backupId before
  merging.
* Delete the old prefix once the new archive covers the 30-day retention.

This covers the database only. The photo and video library on NFS is **not** backed up.

---

> **TODO** – Document library backup strategy, storage sizing, and ML model configuration.
