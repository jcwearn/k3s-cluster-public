# JobSync

[JobSync](https://github.com/Gsync/jobsync) is a self-hosted job search
tracker: applications, resumes, contacts, interviews, and AI job matching. Its
built-in MCP server lets an agent log jobs and save match scores directly, which
is the reason it is here. Pair it with the JobSpy MCP server, which runs locally
on the workstation (see below), and Claude Code can search the job boards, score
what it finds and log it in one session.

| Setting / Resource | Value |
|--------------------|-------|
| **URL**            | `https://jobs.${DOMAIN}` (tailnet and LAN only) |
| **MCP endpoint**   | `https://jobs.${DOMAIN}/api/mcp` (streamable HTTP, bearer token) |
| **Image**          | `ghcr.io/gsync/jobsync` |
| **Namespace**      | `jobsync` |
| **Database**       | CNPG cluster `jobsync-database` (2 instances), backed up to R2 |
| **Files**          | PVC `jobsync-data` (2Gi, NFS): uploaded resumes |

### Manifests

* **Deployment**: one replica, `strategy: Recreate`, because every boot applies
  pending migrations. It runs as the image's `nextjs` user (1001) with a
  read-only root filesystem.
* **CNPG cluster**: the Pocket ID reference shape (`apps/pocket-id`). JobSync
  1.2.1 removed SQLite, so Postgres is required.
* **HTTPRoutes**: `jobsync` (`/`, behind Pocket ID) and `jobsync-api`
  (`/api/mcp`, `/api/v1`, no SSO). See Access below.
* **NetworkPolicy**: only Envoy reaches the app, and the database admits only
  the app, its peer, Prometheus and the operator. Egress is open for job
  discovery (Greenhouse, Lever, Ashby), AI providers and the release check.
* **Secrets**: `jobsync` (`AUTH_SECRET`, `ENCRYPTION_KEY`), `jobsync-sso`
  (Pocket ID client secret) and `postgres-backup-r2`.

### Access

JobSync's signup page is open to anyone who can reach it, and there is no
setting to close it. The browser UI is therefore behind a gateway
SecurityPolicy: Pocket ID client `jobsync`, group `jobsync-users`. JobSync has no
proxy-login support, so after Pocket ID you sign in to JobSync with its own
account.

The MCP and REST paths sit on a second HTTPRoute without the SecurityPolicy,
because a non-browser client cannot follow an OIDC redirect. JobSync
authenticates every request on them with an access token (401 without one).

Nothing here is public. claude.ai custom connectors would need the endpoint on
the internet (Tailscale Funnel) plus an OAuth layer, because they cannot send a
static bearer header. Neither is set up.

If Pocket ID is down, the UI is unreachable through the gateway. Break-glass:

```bash
kubectl port-forward -n jobsync svc/jobsync 3737:3737   # then http://localhost:3737
```

### MCP access tokens

**Create or rotate** a token:

1. Open `https://jobs.${DOMAIN}` → **Settings → Access Tokens → Generate**. Name
   it after the client (e.g. "Claude Code") and pick an expiry. The token is
   shown once.
2. Store it in the keychain:
   `security add-generic-password -U -s jobsync-mcp -a "$USER" -w` (it prompts).
3. Reconnect Claude Code (below), then revoke the old token on the same page.

**Connect Claude Code** (re-run after a rotation):

```bash
claude mcp remove --scope user jobsync 2>/dev/null
claude mcp add --scope user --transport http jobsync https://jobs.${DOMAIN}/api/mcp \
  --header "Authorization: Bearer $(security find-generic-password -s jobsync-mcp -w)"
claude mcp list   # jobsync should show Connected
```

Tools include `add_job`, `add_jobs_batch`, `find_job`, `list_jobs`,
`update_job`, `save_match_result`, `save_match_results_batch`, `review_resume`,
`save_resume_review` and the Question Bank tools. JobSync's own AI features
(in-app chat, automations) need a provider key under **Settings → AI Settings**.
The MCP tools do not: the agent does the scoring and saves it with
`save_match_result`.

### JobSpy MCP (local, not on the cluster)

The scraper runs on the workstation over stdio. Nothing else needs it, so a
cluster deployment would only add an image to maintain. It uses
[chinpeerapat/jobspy-mcp-server](https://github.com/chinpeerapat/jobspy-mcp-server)
at a pinned commit:

```bash
claude mcp add --scope user jobspy -e JOBSPY_PROXIES= -- \
  uvx --from git+https://github.com/chinpeerapat/jobspy-mcp-server@2bda2ba43ebd1dc5d4b1eb3e765e910fe77f8218 jobspy-mcp-server
```

`JOBSPY_PROXIES` takes a comma-separated proxy list if the boards start blocking
the home IP. To upgrade, re-run with a newer commit.

### Backups

* **Database**: continuous WAL archiving plus a nightly base backup at 03:15
  UTC to the shared R2 bucket, kept 30 days. Restore to any point in time as
  described in [Postgres backups](../infrastructure/postgres-backups.md).
* **Resumes**: files on the `jobsync-data` NFS volume, covered by the TrueNAS
  dataset snapshots.
* **App-level export**: **Settings → Backup** downloads everything as one zip,
  which a fresh instance can import. It is worth taking before a major upgrade.

### Upgrades

Renovate bumps the image. The Deployment does not use the image's
`/app/docker-entrypoint.sh`, which starts as root, chowns `/data` and drops to
`nextjs` with `su`. None of that is allowed under the restricted Pod Security
profile. `apps/jobsync/data/entrypoint.sh` runs the same boot steps as the
unprivileged user instead. **On every bump, diff upstream's
`docker-entrypoint.sh` against it** and carry over any new step. Also read the
release notes for database changes: upstream plans to require the `pgvector`
extension.
