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

Uses CloudNativePG with vector extensions enabled:
* `vchord` - Vector similarity search for image embeddings
* `earthdistance` - Geographic distance calculations

---

## Database backups

`immich-database` is backed up nightly at 02:45 to Cloudflare R2 with continuous WAL archiving —
see [Postgres Backups](../infrastructure/postgres-backups.md).

Restoring it requires pinning the **same** `cloudnative-vectorchord` image. A recovery bootstrap
replays the data directory rather than running `initdb`, so `postInitApplicationSQL` never fires:
`vchord` returns with the data and needs binaries that match it. Restored onto a stock postgres
image, the cluster will not start.

This covers the database only. The photo and video library on NFS is **not** backed up.

---

> **TODO** – Document library backup strategy, storage sizing, and ML model configuration.
