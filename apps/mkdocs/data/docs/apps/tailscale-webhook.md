# Tailscale webhook

Receives [Tailscale webhooks](https://tailscale.com/kb/1213/webhooks), verifies
their signature and forwards each event's message to ntfy's `tailscale` topic.

| Setting / Resource | Value |
|--------------------|-------|
| **Public URL**     | `https://tailscale-webhook.<tailnet>.ts.net/` (Tailscale Funnel) |
| **Image**          | `python:3.15-alpine` (standard library only) |
| **Replicas**       | 1 (stateless) |
| **Namespace**      | `tailscale-webhook` |
| **Secrets**        | `tailscale-webhook-secrets` (ExternalSecret, Bitwarden) |

## Path

Tailscale's sender is on the public internet, and the domain's hostnames are
tailnet-only, so the receiver is published with Funnel (a `tailscale`-class
Ingress with `tailscale.com/funnel: "true"`, like `flux-system/flux-webhook`).
Funnel exposes this one Service.

The receiver posts to `https://ntfy.${DOMAIN}/tailscale` through the Envoy
gateway (CoreDNS rewrites the name in-cluster), so the ntfy token travels over
TLS. It authenticates as the ntfy user `tailscale-webhook`, which is
write-only on `tailscale`.

## Signature check

Tailscale sends `Tailscale-Webhook-Signature: t=<unix>,v1=<hex>`, where `v1` is
HMAC-SHA256 over `"<t>.<raw body>"` keyed with the endpoint secret. The
receiver answers:

| Request | Status | Logged outcome |
|---|---|---|
| Valid signature, `t` within 5 minutes of now, delivered | 200 | `ok` |
| No header | 401 | `missing_signature` |
| Unparseable header | 401 | `malformed_signature` |
| No `v1` matches | 401 | `bad_signature` |
| `t` more than 5 minutes off | 401 | `stale` |
| Body over 64 KiB | 413 | `too_large` |
| ntfy refused or unreachable | 502 | `ntfy_error` (Tailscale retries) |

Logs carry the outcome and event types, never the secret or token:

```bash
kubectl -n tailscale-webhook logs deploy/tailscale-webhook --tail=20
```

The script is `apps/tailscale-webhook/data/receiver.py`; its tests are in
`apps/tailscale-webhook/tests/` and run in CI (`Script tests`).

## Testing

* Tailscale admin console → Settings → Webhooks → the endpoint → **Send test
  event**. A push titled "Tailscale" should arrive and the log should show
  `outcome=ok types=test`.
* An unsigned request from outside the tailnet must get 401:
  `curl -i -X POST -d '[]' https://tailscale-webhook.<tailnet>.ts.net/`

## Rotating the secrets

* **Webhook secret:** Tailscale admin → Webhooks → the endpoint → rotate
  secret. Paste it into Bitwarden (`tailscale-webhook.tailscale-webhook-secrets.WEBHOOK_SECRET`)
  and force-sync; Reloader restarts the pod. Events signed with the new
  secret are rejected until the pod restarts, and Tailscale retries them.
* **ntfy token:** see [ntfy → Publishing tokens](ntfy.md#publishing-tokens);
  the Bitwarden key is `tailscale-webhook.tailscale-webhook-secrets.NTFY_TOKEN`.

```bash
kubectl -n tailscale-webhook annotate externalsecret tailscale-webhook-secrets \
  force-sync=$(date +%s) --overwrite
```
