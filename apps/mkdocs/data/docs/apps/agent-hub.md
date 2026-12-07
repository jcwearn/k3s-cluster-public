# agent-hub

[agent-hub](https://github.com/jcwearn/agent-hub) is a **workbench for Claude
Code sessions** against the repos Renovate tracks. Each thread will get its own
session pod and workspace, with plan approval, permission prompts and
guardrails enforced outside the sandbox.

| Setting            | Value                                     |
|--------------------|-------------------------------------------|
| **URL**            | `https://agents.${DOMAIN}`                |
| **Image**          | `ghcr.io/jcwearn/agent-hub`               |
| **Database**       | PostgreSQL 16 (CloudNative-PG)            |
| **Storage**        | Per-thread workspaces on `truenas-nfs-sandbox` (from Phase 2) |
| **Ingress**        | Envoy Gateway HTTPRoute, Pocket ID sign-in |
| **Namespace**      | `agent-hub`                               |

The design and phase plan are in `docs/plans/agent-hub/` in the agent-hub repo.

## Status

Phase 1: the controller and UI are live. Threads can be created, listed and
renamed; no agent is attached yet. Session pods, their RBAC and the Claude
token arrive with Phase 2.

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
