# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

This is a GitOps-managed Kubernetes homelab running on a 3-node k3s cluster. FluxCD continuously reconciles Git manifests to cluster state. All configuration is declarative - changes are made by editing YAML files and pushing to Git.

The k3s nodes are **virtual machines**, one per Proxmox VE host (`k3s-01/02/03` on `pve-01/02/03`, VMIDs 100/201/301). Storage is local LVM-thin with no shared storage, so hypervisor work means draining the node and shutting the VM down rather than migrating it. The hardware is three Beelink SER8s; they are the hypervisors, not the k3s nodes.

## Repository Structure

```
clusters/prod/           # Flux entrypoint - defines what gets deployed
  ├── infrastructure.yaml # Infrastructure Kustomization definitions
  └── apps.yaml          # Apps Kustomization (depends on all infrastructure)

infrastructure/          # Cluster infrastructure components
  ├── alloy/             # Log collectors (pod logs, node journals, events → Loki)
  ├── cert-manager/      # TLS certificate automation (Let's Encrypt + Cloudflare)
  ├── cloudnative-pg/    # PostgreSQL operator
  ├── coredns/           # DNS server configuration
  ├── csi-driver-nfs/    # NFS CSI driver + StorageClasses
  ├── descheduler/       # Pod eviction for even node utilization
  ├── envoy-gateway/     # Gateway API ingress (Envoy proxy)
  ├── external-dns/      # DNS record sync to Cloudflare
  ├── external-secrets/  # External Secrets Operator (Bitwarden Secrets Manager)
  ├── flux-operator/     # Flux Operator + FluxInstance + webhook receiver
  ├── kube-vip/          # HA virtual IP for control plane + LoadBalancer
  ├── loki/              # Log store (single-binary Loki, 30-day retention)
  ├── prometheus/        # Monitoring stack (kube-prometheus-stack + TrueNAS/Proxmox monitoring)
  ├── reloader/          # Auto-restart on ConfigMap/Secret changes
  ├── system-upgrade-controller/ # Declarative k3s node upgrades
  └── tailscale-operator/ # Private VPN network overlay

apps/                    # User-facing applications
  ├── agent-hub/         # Claude Code workbench (threads, sessions)
  ├── alert-agent/       # Alert triage agent (Claude Code)
  ├── ansible/           # Ansible Runner CronJobs (infra automation)
  ├── ebooks/            # E-book library (Calibre-Web + Calibre)
  ├── headlamp/          # Kubernetes dashboard
  ├── hivemind/          # Party game (one snake, everybody steers)
  ├── homepage/          # Dashboard
  ├── immich/            # Photo management
  ├── it-tools/          # Developer utilities
  ├── jellyfin/          # Media server
  ├── jobsync/           # Job search tracker (JobSync + MCP)
  ├── mazanoke/          # Image compression
  ├── mkdocs/            # Documentation site
  ├── ntfy/              # Push notifications
  ├── paperless-ngx/     # Document management
  ├── pocket-id/         # SSO provider (passkey OIDC)
  ├── renovate/          # Dependency update bot (CronJob)
  ├── stirling-pdf/      # PDF tools
  ├── tailscale-webhook/ # Tailscale webhooks → ntfy
  ├── wikipedia/         # Offline English Wikipedia (Kiwix) with nightly refresh
  └── external/          # Ingress for non-K8s services
      ├── homeassistant/ # Home automation
      ├── proxmox/       # Hypervisor UI
      ├── truenas/       # NAS management UI
      └── unifi/         # Network controller

```

## Key Technologies

- **k3s**: Lightweight Kubernetes on 3-node HA cluster
- **FluxCD**: GitOps reconciliation (10-minute intervals)
- **External Secrets + Bitwarden Secrets Manager**: Secrets synced from Bitwarden (`externalsecret.yaml`); nothing secret is in git
- **kube-vip**: Floating VIP for HA control plane + LoadBalancer IPs
- **Helm**: Most components deployed via HelmRelease resources

## Deployment Patterns

### Infrastructure (Helm-based)
Components in `infrastructure/` typically include:
- `namespace.yaml` - Namespace definition
- `helmrepository.yaml` - Helm chart source
- `helmrelease.yaml` - HelmRelease with values
- `kustomization.yaml` - Lists resources to include
- `externalsecret.yaml` - Secrets synced from Bitwarden (when needed)

Every HelmRelease **must** include a `resources:` block in its values. The correct key path varies by chart (check `helm show values`) — common patterns are top-level `resources:`, `controller.resources:`, or `operatorConfig.resources:`.

Every HelmRelease also sets `upgrade.strategy.name: RetryOnFailure`. Without it, one failed upgrade -- say a DaemonSet rollout that times out because a node is down -- leaves the release `Stalled` until someone runs `flux reconcile helmrelease --force`, and every Kustomization that depends on it stalls with it. With it, helm-controller retries the upgrade every 5m (`retryInterval`) without rolling back, so the release converges once the node returns. A genuinely broken chart stays failed and `FluxReconciliationFailure` keeps reporting it. Do not use `upgrade.remediation.retries` for this: it rolls back between attempts, which churns pods and runs older operators against CRDs a rollback never reverts.

### Applications (Kustomize-based)
Apps in `apps/` typically include standard K8s manifests:
- `namespace.yaml`, `deployment.yaml` or `statefulset.yaml`
- `service.yaml`, `httproute.yaml`, `pvc.yaml`
- `configmap.yaml`, `externalsecret.yaml`

Every container and initContainer in a Deployment/StatefulSet/CronJob **must** include a `resources:` block with both `requests` and `limits`.

### Applications (Helm-based)
Some apps (immich) use Helm instead of raw manifests. These combine HelmRepository + HelmRelease into a single `helm.yaml` file alongside `namespace.yaml` and `kustomization.yaml`.

Every `helm.yaml` HelmRelease **must** include a `resources:` block in its values (same rules as infrastructure above).

### External Services
Apps in `apps/external/` proxy traffic to services running outside the cluster:
- **HTTP backends** (e.g., homeassistant): `service.yaml` (headless Service + EndpointSlice) + `httproute.yaml`
- **HTTPS backends** (e.g., proxmox, truenas, unifi): `backend.yaml` (Backend CRD with `insecureSkipVerify` + `alpnProtocols: ["http/1.1"]`) + `httproute.yaml` + `backend-traffic-policy.yaml`
- `namespace.yaml` - Namespace for the service
- `kustomization.yaml` - Lists resources to include

Current external services: homeassistant, proxmox, truenas, unifi.

## Reconciliation Order

Defined in `clusters/prod/infrastructure.yaml` and `clusters/prod/apps.yaml`:

1. cert-manager → cert-manager-issuer, external-secrets → external-secrets-store
2. external-dns, envoy-gateway → envoy-gateway-config, kube-vip, prometheus, reloader, csi-driver-nfs, cloudnative-pg, coredns, flux-operator → flux-notifications, system-upgrade-controller, loki → alloy
3. tailscale-operator → tailscale-connector
4. **apps** (depends on: cert-manager-issuer, external-dns, envoy-gateway-config, prometheus, tailscale-connector, csi-driver-nfs, cloudnative-pg)

## Working with Secrets

No secret is in git, not even encrypted. Values live in **Bitwarden Secrets Manager**
(organization "Homelab", project `k3s-cluster`), and External Secrets Operator syncs
them into Kubernetes through `ClusterSecretStore/bitwarden`, using a read-only machine
account (`k3s-eso`). Each Secret is an `externalsecret.yaml` naming its Bitwarden keys:

- `<namespace>.<secret>.<key>` for a value used once
- `shared.<name>.<key>` for one credential used in several namespaces, so a rotation is
  a single edit

**The user sets every value in the Bitwarden web UI**; the agent writes the
ExternalSecret and never sees or handles a value. Use `/add-secret`. A Flux Kustomization
that holds ExternalSecrets must depend on `external-secrets-store`.

In an agent-hub session, ask for new values with the `request_secret` tool, after pushing
the ExternalSecret to your branch and opening a draft PR. It raises a secret card, and
the answer comes later as a message: leave draft only after **Created**, and after the
merge confirm the ExternalSecret is `SecretSynced`. `/add-secret` has the details.

To change a value: edit it in Bitwarden, then force a sync:
```bash
kubectl -n <ns> annotate externalsecret <name> force-sync=$(date +%s) --overwrite
```

**Exception: the Cloudflare credentials are not edited in Bitwarden.** The external-dns and
cert-manager `cf-api-token`, every `postgres-backup-r2`, and the two credential keys of
`kube-system/k3s-etcd-s3` read from `ClusterSecretStore/bitwarden-cloudflare` (project
`k3s-cluster-cloudflare`), which `jcwearn/cloudflare-infra` writes in the same OpenTofu apply that
mints the tokens. A hand edit there is overwritten by the next apply. To rotate them, follow
"Rotating the cluster tokens" in that repo's README and CLAUDE.md: a PR bumps
`terraform_data.cluster_token_rotation`, the user merges it, and then, here, force-sync those 8
ExternalSecrets immediately (until they sync, the consumers hold revoked tokens) and verify the
result: external-dns logs a clean sync, `cmctl renew -n envoy-gateway-system wildcard-cert` reaches
a new Ready revision, CNPG `ContinuousArchiving` is True, and an S3 `ETCDSnapshotFile` is
`readyToUse`.

The only secret created by hand is the access token, `external-secrets/bitwarden-access-token`
(plus, on a fresh cluster only, Flux's `flux-system/flux-github-app`, before ESO is running).
Its bootstrap and rotation are documented in `apps/mkdocs/data/docs/infrastructure/external-secrets.md`.
`bitwarden-canary` and the `ExternalSecretNotSynced` / `ClusterSecretStoreNotReady` alerts
catch a broken store before a rotation silently fails to land.

The repo used SOPS + age until December 2026 (`docs/plans/post-quantum-sops/`). Old
`*.sops.yaml` ciphertext remains in git history and in the public mirror's history; every
credential it held has been rotated, except a few accepted as risk (listed under "Not rotated"
in that plan's `plan.md`).

## Common Tasks (Skills)

Claude Code skills are available for common cluster operations. Use them by typing the command in the chat.

### Scaffolding & Editing
- `/add-app <name>` - Scaffold a new application (namespace, deployment, service, HTTPRoute, PVC, kustomization)
- `/add-external-service <name>` - Scaffold an external service proxy (HTTPRoute + Backend CRD for HTTPS backends)
- `/add-infra <name>` - Scaffold a Helm-based infrastructure component (HelmRepository + HelmRelease)
- `/edit <name> [description]` - Edit an existing app, infrastructure component, or external service
- `/add-secret <namespace>/<name>` - Add or change a secret (ExternalSecret + Bitwarden)

### Operations (requires cluster access)
- `/status` - Cluster health overview (nodes, Flux, pods, certs, PVCs, resource usage)
- `/reconcile-flux [name]` - Force Flux reconciliation
- `/troubleshoot <resource-type> <namespace> [name]` - Diagnose cluster issues (pods, Flux, Helm, services, PVCs, certs, HTTPRoutes)
- `/verify-deployment <pr-number | app-name>` - Verify a change is deployed through the GitOps pipeline
- `/review-upgrade <pr-number>` - Review a k3s or Flux upgrade PR (`needs-careful-review`) before merging: pre-checks, ordering, verdict, post-merge watch

### Validating changes locally

```bash
# Render one overlay the way Flux applies it (kustomize build, plus strict
# ${VAR} substitution on the paths that have it)
scripts/render.sh apps/homepage

# Render every overlay into a directory; what CI lints and schema-checks
scripts/render-all.sh /tmp/rendered

# Check Flux reconciliation status
flux get kustomizations
flux get helmreleases -A
```

Enable the repo's git hooks once per clone with `git config core.hooksPath .githooks`. The
pre-commit hook renders the overlays a commit touches, refuses a plaintext `Secret`, and refuses a
literal private address or `.ts.net` name; the commit-msg hook applies that last rule to the message.
An optional gitignored `.publicgate-local` (one exact string per line: the real domain, the real
tailnet) makes both hooks catch the values a regex cannot know.

CI (`.github/workflows/validate.yaml`) runs, on that rendering: `kubeconform -strict` with the
CRD schemas, `kube-linter` with the checks in `.kube-linter.yaml`, and
`scripts/check-image-digests.sh`; plus `yamllint` (`.yamllint`) over every tracked file. A
permanent exception to a kube-linter check carries an `ignore-check.kube-linter.io/<check>`
annotation with the reason; an image that cannot yet be digest-pinned is listed in
`.ci/image-pin-allowlist`. Pull requests also get a rendered diff against the base branch in
the job summary -- read it, it is what actually changes on the cluster.

## Network Configuration

- **Domain**: `${DOMAIN}` (Cloudflare DNS)
- **Ingress**: Envoy Gateway (Gateway API) — all HTTPRoutes attach to `main-gateway` in `envoy-gateway-system`
- **LoadBalancer IPs**: `${LAN_PREFIX}.x` range via kube-vip annotations (Envoy proxy: `${LAN_PREFIX}.5`)
- **Tailscale exposure**: Do not add `tailscale.com/expose` to an app's Service. Apps are reached at `https://<app>.${DOMAIN}` through Envoy, whose TLS is post-quantum hybrid and where the Pocket ID SecurityPolicies apply; a direct tailnet hostname is plain HTTP inside WireGuard (classical X25519 only) and skips SSO. The exceptions are the gateway itself (`k3s-gateway`), Funnel ingresses, and `loki-push` (hosts on the LAN, ACL-scoped)
- **Default TLS**: Wildcard cert at `envoy-gateway-system/wildcard-tls` — configured on the Gateway, not on individual routes
- **DNS**: Gateway annotation provides CNAME target (`k3s-gateway.${TAILNET}`) for all HTTPRoutes via external-dns
- **Apex domain**: `${DOMAIN}` uses a `DNSEndpoint` CRD with an A record (Cloudflare CNAME flattening doesn't work with external-dns ownership TXT records)
- **Split-horizon DNS**: Every `*.${DOMAIN}` HTTPRoute hostname must have a corresponding `rewrite name` entry in `infrastructure/coredns/coredns-custom.yaml` so in-cluster pods resolve to the Envoy proxy internally

## Variable Substitution

This repo is mirrored publicly, so the domain, the LAN prefixes and the tailnet name are not
written literally in any manifest. They live in a Secret synced from Bitwarden (`cluster-vars` in
`flux-system`, defined in `infrastructure/cluster-vars/`) and Flux resolves them at reconcile
time via `postBuild.substituteFrom`.

| Variable | Meaning |
| --- | --- |
| `${DOMAIN}` | Apex domain |
| `${TAILNET}` | Tailnet name |
| `${LAN_PREFIX}` | First three octets of the cluster LAN — use as `${LAN_PREFIX}.26` |
| `${MGMT_PREFIX}` | First three octets of the management LAN |
| `${R2_ENDPOINT}` | Cloudflare R2 S3 endpoint (embeds the account ID) |

Rules when editing:

- **Never write the domain, a `${LAN_PREFIX}.x` address, the tailnet or the Cloudflare account ID
  literally.** Use the variable. `.github/workflows/validate.yaml` cannot catch a literal — only a human review can.
- **Substitution only reaches the kustomize build output.** It applies to manifests and to
  anything pulled in by a `configMapGenerator` — all `apps/*/data/`, plus
  `infrastructure/prometheus/data/`. It does not reach `.github/`, `.claude/`,
  `README.md`, `CLAUDE.md` or `docs/`.
- **A braced `${...}` that is not one of the five above will be replaced with an empty string,
  silently.** If a file needs a literal `${FOO}` — a shell variable in a doc, a regex capture
  group in an exporter config — escape it as `$${FOO}`. A literal `$$` must be written `$$$$`.
  Bare `$FOO` is left alone and needs no escaping.
- **Paths with substitution enabled are listed in `clusters/prod/`.** Adding `postBuild` to a
  new path means auditing that path for braced references first.

Before merging a change to a substituted path, confirm the render is unchanged:

```bash
scripts/render.sh <path>
```

`--strict` fails on a variable that would blank, but it cannot see a `$$` that would collapse.
Diffing the rendered output against the previous commit's is the check that catches everything --
CI posts exactly that diff in the pull request's job summary.

**Commit messages are published too.** `.github/workflows/publish.yaml` replays them onto the
public mirror verbatim, so do not name hostnames, addresses or the tailnet in a commit message —
there is no substitution step for those. `.claude/` and `docs/plans/` are excluded from the
mirror by `.publicignore` and may reference real values freely.

## Storage

Default storage class is `truenas-nfs-rwx`, provisioned by `csi-driver-nfs`
(`nfs.csi.k8s.io`) against the TrueNAS NFS server (`${LAN_PREFIX}.200`). The six
StorageClasses are plain manifests in `infrastructure/csi-driver-nfs/`, not chart output,
because a StorageClass's `provisioner` and `parameters` are immutable.

**When editing those manifests, keep the `$$` in `subDir`.** That path has `postBuild`
substitution enabled, so an unescaped `${...}` is silently replaced with an empty string and
every volume in the cluster collapses onto one directory named `--`. Neither CI nor
`flux envsubst --strict` catches it -- render the file and read `subDir` by eye.

## MkDocs Documentation

When adding a new app, infrastructure component, or external service, add a corresponding documentation page:

1. **Create the markdown file** at `apps/mkdocs/data/docs/<section>/<name>.md` (section is `apps`, `infrastructure`, or `misc`)
2. **Add it to the configMapGenerator** in `apps/mkdocs/kustomization.yaml` under the matching ConfigMap (`mkdocs-apps`, `mkdocs-infra`, or `mkdocs-misc`)
3. **Add a row to the section's index** at `apps/mkdocs/data/docs/<section>/index.md`
4. **Add a nav entry** in `apps/mkdocs/data/mkdocs.yml`

If adding an entirely new section, also create a new ConfigMap in the configMapGenerator and mount it in `apps/mkdocs/deployment.yaml`.

## Keeping Listings in Sync

When adding a new app, infrastructure component, or external service, update the directory tree listings in **all three files** so they stay consistent:

1. **`README.md`** — the `Repository Structure` tree
2. **`CLAUDE.md`** — the `Repository Structure` tree
3. **`apps/mkdocs/data/docs/index.md`** — the `Repository layout` tree and the relevant table (Workloads or Core add-ons)

Insert entries alphabetically, matching the format already used in each file. The `/add-app`, `/add-infra`, and `/add-external-service` skills include this as a post-creation step.

## Renovate

Automated dependency updates via Renovate CronJob. Configuration in `renovate.json`. Creates PRs for Helm chart and container image updates, grouped by directory (apps, infrastructure, flux-system).
