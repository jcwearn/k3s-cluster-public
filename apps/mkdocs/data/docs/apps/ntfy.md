# ntfy

Lightweight pub/sub push-notification broker.

| Kind | Image |
|---|---|
| Deployment | `binwiederhier/ntfy:v2.11.0` |

* Users, tokens and topic ACLs live in `/var/lib/ntfy/user.db` on the
  `ntfy-auth-pvc` volume and are managed with the `ntfy` CLI inside the pod.
  The default access is `deny-all`.
* Ingress `ntfy.${DOMAIN}` with WebSocket support enabled.

## Publishing tokens

Each publisher has its own non-admin user with write-only access to one topic,
so a leaked token can post to that topic and nothing else:

| User | Topic | Consumer | Bitwarden key |
|---|---|---|---|
| `alertmanager` | `alertmanager` | alertmanager-ntfy bridge | `ntfy.ntfy-secrets.NTFY_TOKEN` |
| `medic` | `medic` | alert-agent | `alert-agent.alert-agent-notify.NTFY_TOKEN` |
| `ansible` | `hypervisor-upgrades` | upgrade-hypervisor CronJobs | `ansible.ansible-secrets.ntfy-token` |
| `proxmox` | `proxmox` | Proxmox webhook target `ntfy` (Datacenter → Notifications; token in its `ntfy_token` secret) | none, set in the Proxmox UI |
| `homeassistant` | `tailscale` | Home Assistant's Tailscale webhook automation (`rest_command.ntfy_tailscale`); retired once tailscale-webhook is verified | none, `ntfy_token` in homeassistant-config's SOPS file |
| `tailscale-webhook` | `tailscale` | [tailscale-webhook](tailscale-webhook.md) receiver | `tailscale-webhook.tailscale-webhook-secrets.NTFY_TOKEN` |

Do not mint new publishing tokens on the admin user; it holds none.

To rotate a token without printing it:

```bash
kubectl -n ntfy exec deploy/ntfy-deployment -- ntfy token add --label=<user>-<date> <user> 2>&1 \
  | grep -o 'tk_[A-Za-z0-9]*' | tr -d '\n' | pbcopy
```

Paste it into Bitwarden under the key above, force-sync the ExternalSecret,
confirm a delivery, then remove the old token (`ntfy token list <user>` shows
the labels).
