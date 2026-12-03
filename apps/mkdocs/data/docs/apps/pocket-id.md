# Pocket ID

[Pocket ID](https://pocket-id.org/) is the cluster's **single sign-on provider**: a passkey-only
OpenID Connect server. Every sensitive app signs in through it.

| Setting | Value |
|---|---|
| **URL** | `https://auth.${DOMAIN}` |
| **Image** | `ghcr.io/pocket-id/pocket-id` (distroless) |
| **Database** | PostgreSQL (CloudNative-PG), barman backups to R2 |
| **Namespace** | `pocket-id` |

The owner is the admin. Clients and groups are created by hand in Pocket ID's admin UI, never by
automation; each client is restricted to one group.

## Who signs in how

| App | Method | Pocket ID client | Group | If Pocket ID is down |
|---|---|---|---|---|
| medic (alert-agent) | gateway SecurityPolicy | `medic` | `medic-admins` | port-forward to the controller |
| Prometheus, Alertmanager | gateway SecurityPolicy | `monitoring` | `monitoring-users` | API server service proxy (`kubectl get --raw .../proxy/...`) |
| Grafana | native OIDC (generic OAuth) | `grafana` | `monitoring-users` | admin account over basic auth on the API |
| Paperless-ngx | native OIDC (allauth) | `paperless` | `paperless-users` | Django admin at `/admin/`; the API keeps its tokens |
| Immich | native OIDC (admin UI) | `immich` | `immich-users` | `immich-admin enable-password-login` |
| JobSync | gateway SecurityPolicy on the UI; `/api/mcp` and `/api/v1` bypass it and take JobSync tokens | `jobsync` | `jobsync-users` | port-forward, own login |
| Calibre-Web | gateway + `X-Auth-User` header | `calibre-web` | `ebooks-users` | port-forward, own password |
| Shelfmark | gateway (own auth off) | `calibre-web` | `ebooks-users` | port-forward, no login |
| Headlamp | gateway, then token login | `tools` | `tools-users` | port-forward, token login |
| Homepage | gateway SecurityPolicy | `tools` | `tools-users` | port-forward |
| Stirling-PDF | gateway (own login off) | `tools` | `tools-users` | port-forward |
| Proxmox UI | OpenID realm `pocket-id` (Ansible) | `proxmox` | `proxmox-admins` | `root@pam` |

Left on their own logins: ntfy and Jellyfin (native clients),
Home Assistant, TrueNAS and UniFi. Each app's page has the details.

**If Pocket ID is down, every gateway-protected app is unreachable through the gateway.** The
break-glass column is the way in.

## Adding an app

**Choose one method.** Use native OIDC if the app has it, a gateway SecurityPolicy if it has no
login of its own, and the gateway plus a trusted header if it accepts a remote-user header. Never put
gateway SSO in front of an app that does its own OIDC.

**Gateway SecurityPolicy.** Copy `apps/alert-agent/securitypolicy.yaml`:

- Envoy encrypts its token cookies, so the JWT provider reads the ID token from
  `oidc.forwardIDToken.header` via `jwt.providers[].extractFrom.headers`.
- Pin the issuer and audience.
- Authorization is deny by default, with an allow rule on the `groups` claim.
- Check field names with `kubectl explain securitypolicy.spec...`, not the docs.

**Close the bypass paths.** An app behind the gateway must have a ClusterIP Service: no kube-vip
IP, no `tailscale.com/expose`. If it trusts a header, add an ingress NetworkPolicy that admits only
`envoy-gateway-system`.

**Callbacks.** The redirect path must sit under the HTTPRoute's match. Register the exact callback
and logout URLs in Pocket ID.

**Reaching the issuer.** Pods reach `auth.${DOMAIN}` through the CoreDNS rewrite to envoy-proxy, so
every new hostname needs its own rewrite line. A pod with its own resolver cannot use the rewrite
(Shelfmark's gluetun is one), and neither can a host outside the cluster. The Proxmox hosts use an
`/etc/hosts` entry pointing at the gateway's LAN VIP instead.

**Matching existing accounts.** A native-OIDC app that keys users by login can clash with an
existing local account. Grafana's "User sync failed" was the Pocket ID username matching the admin
login; map the login to the email claim. Where the app supports it, link the existing account from
its profile page rather than auto-creating one.

**Client secrets never pass through an agent.**

1. Add an ExternalSecret for the client secret and open the PR as a draft.
2. The owner pastes the real value into Bitwarden Secrets Manager (`.claude/skills/add-secret/SKILL.md`).
3. After it syncs, verify the key's length without printing it.

Apps configured in their own admin UI (Immich, Calibre-Web's proxy auth) never store the secret in
Git at all.

## New hostnames and DNS caching

A hostname looked up before external-dns creates it is negative-cached for about 30 minutes at
the tailnet resolver. To work around it, run `tailscale set --accept-dns=false` briefly.
