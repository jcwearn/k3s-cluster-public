# Application Workloads

This section covers every service the cluster actually **runs** or
**proxies** for day-to-day use.  Think of it as the “user-facing” half
of the stack.

| App | Purpose | Docs |
|-----|---------|------|
| **agent-hub** | Workbench for Claude Code sessions against my repos; threads only until sessions land. | [Read more](agent-hub.md) |
| **alert-agent** | Alert triage agent: diagnoses every new alert with Claude; fixes or opens PRs in later phases. | [Read more](alert-agent.md) |
| **Ansible** | Automated server updates via CronJob-driven Ansible playbooks. | [Read more](ansible.md) |
| **Home Assistant** | Home-automation hub (runs off-cluster, proxied via Ingress). | [Read more](homeassistant.md) |
| **Homepage** | Service dashboard & link hub. | [Read more](homepage.md) |
| **Immich** | Self-hosted photo and video backup solution with AI features. | [Read more](immich.md) |
| **It-Tools** | IT Tools is a collection of tools for IT professionals | [Read more](it-tools.md) |
| **JobSync** | Job search tracker; agents log and score jobs through its MCP endpoint. | [Read more](jobsync.md) |
| **UniFi Controller** | Manages network gear; exposed securely through the cluster. | [Read more](unifi.md) |
| **Headlamp** | Extensible K8s web UI (replaces archived kubernetes-dashboard). | [Read more](headlamp.md) |
| **Mazanoke** | Self-hosted image optimizer / converter | [Read more](mazanoke.md) |
| **MkDocs** | Generates this documentation site (built by CI). | [Read more](mkdocs.md) |
| **ntfy** | Lightweight push-notification broker (Web + WebSocket). | [Read more](ntfy.md) |
| **Paperless-ngx** | Document management system with OCR, tagging, and full-text search. | [Read more](paperless-ngx.md) |
| **Pocket ID** | Passkey-only OIDC provider; single sign-on for the sensitive apps. | [Read more](pocket-id.md) |
| **Renovate** | Cron-driven bot that keeps Helm charts & images up to date. | [Read more](renovate.md) |
| **Stirling Pdf** | A privacy-first, self-hosted PDF toolbox | [Read more](stirling-pdf.md) |
| **Tailscale webhook** | Verifies Tailscale webhook signatures and forwards events to ntfy (via Funnel). | [Read more](tailscale-webhook.md) |
| **Ebooks** | Self-hosted ebook management stack (Shelfmark + Calibre-Web + VPN). | [Read more](ebooks.md) |
| **hivemind** | Party game: one snake steered by the whole room, over server-sent events. | [Read more](hivemind.md) |
| **Wikipedia** | Offline English Wikipedia served by Kiwix, with a nightly check for a newer release. | [Read more](wikipedia.md) |
| **World Clock** | Multi-timezone clock dashboard with hypothetical-time conversion for wedding planning. | [Read more](world-clock.md) |

---

## Deployment style

* **Namespaces:** Each app lives in its own namespace for tidy RBAC and
  resource quotas.
* **Kustomize layers:** Manifests are grouped under  
  `clusters/prod/apps/` with a top-level `kustomization.yaml`.
* **Ingress:** All public URLs use Envoy Gateway HTTPRoutes,
  secured by the wildcard `${DOMAIN}` certificate on the shared
  Gateway (issued by cert-manager).
* **Tailscale exposure:** None per app. Tailnet clients reach every app
  at `https://<app>.${DOMAIN}` through the gateway (`k3s-gateway`), so
  traffic gets the gateway's TLS and SSO.

> **Next steps:** Flesh out each app page with environment variables,
> PV sizes, backup schedules, upgrade notes, and dashboards.