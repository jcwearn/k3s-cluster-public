# Tailscale Operator

The **Tailscale Kubernetes Operator** makes any Service reachable
on your Tailnet without exposing it to the open Internet.

* **Version:** `1.82.0`
* **Auth:** OAuth client ID/secret injected from `tailscale-oauth` secret.
* **Mode:** `allowAllNamespaces=true` so *any* workload can opt-in
  by adding `tailscale.com/expose: "true"` plus an optional
  `tailscale.com/hostname`.

Example (Envoy Gateway proxy):

```yaml
annotations:
  tailscale.com/expose: "true"
  tailscale.com/hostname: "k3s-gateway"
```

Apps do not get their own tailnet hostname. Until December 2026 several did
(paperless, immich, ntfy, jellyfin, mkdocs, mazanoke, it-tools), which served
plain HTTP protected only by WireGuard's classical X25519 and bypassed the
gateway's SSO. Every app is reached at `https://<app>.${DOMAIN}` instead, where
the TLS handshake is post-quantum hybrid (`X25519MLKEM768`). The remaining
exposures are the gateway, the Funnel ingresses (`flux-webhook`,
`tailscale-webhook`) and `loki-push`, which the Proxmox hosts push to over
the LAN under an ACL that admits only `tag:host` on `tcp:3500`.

## Exit Node

A Tailscale **Connector** advertises the cluster as an exit node so
remote clients can route all traffic through the homelab.

### High availability

There are **three Connectors, one pinned to each node** by its own ProxyClass
`nodeSelector`, so a device's name says where it runs:

| Tailnet device | Connector | Node |
|---|---|---|
| `k3s-exit-node-1` | `exit-node-k3s-01` | k3s-01 |
| `k3s-exit-node-2` | `exit-node-k3s-02` | k3s-02 |
| `k3s-exit-node-3` | `exit-node-k3s-03` | k3s-03 |

All three advertise the same subnet routes, and Tailscale fails the routes over
when the primary goes offline. A pinned pod never moves: while its node is down
or drained, that router is offline and the other two carry the routes. One
unpinned replica was not enough -- a StatefulSet pod on an unreachable node is
never replaced, so when a node died the route blackholed until it came back
(ten hours on 2026-10-10). Exit nodes do not fail over; a client selects one by
name.

The three ProxyClasses share their DNS settings through
`proxyclass-dns-patch.yaml`. A new Connector device's routes and exit node
must be approved by hand in the Tailscale admin console; the tailnet has no
`autoApprovers` for these.

### DNS (`proxyclass-dns-patch.yaml`)

The Connector pods use a custom `ProxyClass` with CoreDNS first and two public
resolvers behind it. containerboot fetches its state Secret from
`kubernetes.default.svc` by name, so the pod cannot boot without a resolver
that answers `cluster.local`: a public-only list put the subnet router in
CrashLoopBackOff on 2026-09-19. The public entries let a running exit node
re-reach `controlplane.tailscale.com` through a CoreDNS outage.

```yaml
dnsPolicy: "None"
dnsConfig:
  nameservers:
    - "10.43.0.10"
    - "9.9.9.9"
    - "1.1.1.1"
  searches:
    - "tailscale.svc.cluster.local"
    - "svc.cluster.local"
    - "cluster.local"
  options:
    - name: ndots
      value: "5"
    - name: timeout
      value: "2"
    - name: attempts
      value: "2"
```

| Setting | Why |
|---|---|
| `dnsPolicy: None` | The list below replaces the pod's inherited resolv.conf |
| CoreDNS, then two public resolvers | CoreDNS for `kubernetes.default.svc` at boot; the public ones as a fallback. glibc honours at most three (`MAXNS`) |
| Search domains + `ndots: 5` | So the short cluster names containerboot uses resolve |
| `timeout: 2`, `attempts: 2` | Fail over to the next resolver quickly rather than hanging on one |

#### Tailnet clients must not resolve through this pod

By default, a device that selects an exit node sends its DNS to that exit node's resolver,
even with a global nameserver set and **Override DNS servers** on. Here that resolver is
CoreDNS, whose split-horizon rewrite answers `*.${DOMAIN}` with the `envoy-proxy`
ClusterIP. A remote device cannot reach that address, so the name resolves and the
connection times out. Other names still reach NextDNS, by way of the UDM, so they are
logged against `UDM-Pro` rather than the device.

The fix is in the Tailscale admin console, under **DNS → Global nameservers → NextDNS**:
**Use with exit node** is on (2026-12-04). Devices then query NextDNS directly on every
exit node, get the public CNAME for `*.${DOMAIN}`, and appear under their own names in
the NextDNS logs. Check from a device with an exit node selected:

```bash
dscacheutil -q host -a name ntfy.<domain>            # a 100.x tailnet address, not 10.43.x
curl -sL -H 'Accept: application/json' https://test.nextdns.io   # deviceName is this device
```
