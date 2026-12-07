# agent-hub

[agent-hub](https://github.com/jcwearn/agent-hub) is a **workbench for Claude
Code sessions** against the repos Renovate tracks. Each thread gets its own
session pod and workspace; plan approval and the guardrails enforced outside
the sandbox arrive in later phases.

| Setting            | Value                                     |
|--------------------|-------------------------------------------|
| **URL**            | `https://agents.${DOMAIN}`                |
| **Image**          | `ghcr.io/jcwearn/agent-hub`, sessions `ghcr.io/jcwearn/agent-hub-session` |
| **Database**       | PostgreSQL 16 (CloudNative-PG)            |
| **Storage**        | Per-thread workspaces on `truenas-nfs-sandbox` |
| **Ingress**        | Envoy Gateway HTTPRoute, Pocket ID sign-in |
| **Namespace**      | `agent-hub`                               |

The design and phase plan are in `docs/plans/agent-hub/` in the agent-hub repo.

## Status

Phase 2: each thread chats with a Claude Code agent running in its own session
pod. The agent can't open PRs yet: the GitHub App's credentials and the
guardrails around them arrive with Phase 3.

## Sessions

The controller (service account `agent-hub`, `rbac.yaml`) creates a bare pod,
a token Secret and a `thread-<id>` PVC per thread, in this namespace only. A
session stops after 15 minutes idle (`SESSION_IDLE`); at the cap of 10
(`SESSION_CAP`) the longest-idle session is evicted. A workspace PVC is
deleted 30 days after its thread was last active (`PVC_RETENTION`).

Session pods run as `agent-hub-session`, which has no bindings and no mounted
token. Their NetworkPolicy allows only DNS, the controller's session port and
HTTPS to the internet.

## Claude token

Bitwarden `agent-hub.agent-hub-claude.CLAUDE_CODE_OAUTH_TOKEN`, from
`claude setup-token`, mounted only into the controller. Session pods reach
Anthropic through the controller's credential proxy with a per-session token,
so the real one never enters them. To rotate: replace the value in Bitwarden,
force-sync the ExternalSecret (see `/add-secret`) and update
`CLAUDE_TOKEN_ISSUED` in `deployment.yaml`. The proxy picks up the new file
without a restart; `agent_hub_claude_token_age_seconds` tracks its age.

## Access

Envoy signs the browser in against Pocket ID (client `agent-hub`, group
`agent-hub-admins`) and passes the signed-in email to the controller in
`X-Auth-Email`. The controller admits only the emails in `ALLOWED_USERS`
(Bitwarden `agent-hub.agent-hub-sso.ALLOWED_USERS`) and refuses everything but
its health checks if that is unset. If Pocket ID is down, the break-glass is a
port-forward to the controller.

## Database

CNPG cluster `agent-hub-database`, two instances, WAL archived continuously
to R2 with a nightly base backup at 03:30 UTC. Migrations run in the
Deployment's `migrate` init container, from the same image.
