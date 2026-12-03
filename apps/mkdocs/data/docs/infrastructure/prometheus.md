# kube-prometheus-stack

*Comprehensive monitoring, alerting, and visualization for Kubernetes - deployed with **Helm** and managed by **FluxCD**.*

---

## Helm release at-a-glance

| Setting                | Value                                                                                                    |
| ---------------------- | -------------------------------------------------------------------------------------------------------- |
| **Chart**              | `kube-prometheus-stack`                                                                                  |
| **Version**            | `88.3.0`                                                                                                 |
| **Repository**         | `prometheus-community`                                                                                   |
| **URL**                | [https://prometheus-community.github.io/helm-charts](https://prometheus-community.github.io/helm-charts) |
| **HelmRelease**        | `prometheus/kube-prometheus-stack`                                                                       |
| **Reconcile interval** | Every 10 minutes                                                                                         |
| **CRDs**               | Installed (`Create`) and replaced on upgrade (`CreateReplace`)                                           |
| **Namespace**          | `prometheus` (created automatically)                                                                     |

<details>
<summary>HelmRelease source YAML</summary>

```yaml
apiVersion: source.toolkit.fluxcd.io/v1
kind: HelmRepository
metadata:
  name: prometheus-community
  namespace: flux-system
spec:
  url: https://prometheus-community.github.io/helm-charts
---
apiVersion: helm.toolkit.fluxcd.io/v2
kind: HelmRelease
metadata:
  name: kube-prometheus-stack
  namespace: prometheus
spec:
  chart:
    spec:
      chart: kube-prometheus-stack
      version: 88.3.0
      sourceRef:
        kind: HelmRepository
        name: prometheus-community
        namespace: flux-system
  install:
    createNamespace: true
    crds: Create
  upgrade:
    crds: CreateReplace
  # …valuesFrom & values trimmed for brevity
```

</details>

---

## Prometheus

* **Service** - `ClusterIP` only. From outside the cluster the way in is `prometheus.${DOMAIN}`,
  behind a Pocket ID sign-in (`securitypolicy.yaml`, group `monitoring-users`); Prometheus has no
  auth of its own. In-cluster clients use the Service directly.
* **Scripted queries** - through the API server's service proxy, not the hostname (which now
  redirects to the sign-in):
  `kubectl get --raw '/api/v1/namespaces/prometheus/services/kube-prometheus-stack-prometheus:9090/proxy/api/v1/query?query=up'`.
* **Ingress** - `prometheus.${DOMAIN}`, `alerts.${DOMAIN}` and `grafana.${DOMAIN}` are served by
  **Envoy Gateway** via `infrastructure/prometheus/httproute.yaml`. Every `ingress:` block in the
  HelmRelease is `enabled: false`; the chart's own Ingress support is not used.
* **Retention & storage** - 30 days, on a 60 GiB PVC per replica from the `truenas-nfs-monitoring`
  StorageClass. See [Storage](#storage) below.
* **Replicas** - two, required to run on different nodes. See [Availability](#availability).

### Availability

Prometheus and Alertmanager each run two replicas with `podAntiAffinity: hard`, so losing any one
node leaves at least one of each running. Until 2026-10-06 each was a single pod, and both were on
k3s-03 when a power cut kept that node down for 25 minutes. Nothing evaluated or sent an alert in that
time; only the external [dead man's switch](#dead-mans-switch) paged.

* **Alerts** - each Prometheus replica evaluates rules and sends alerts to both Alertmanagers. The
  operator drops the `prometheus_replica` label from alerts, so the duplicates are identical. The
  Alertmanagers form a cluster that shares silences and the notification log, so you get one ntfy
  message per alert.
* **Queries** - each replica keeps its own TSDB, so their histories differ: each has its own gaps, and
  a newly created replica starts empty and fills over the 30-day retention. To stop panels changing
  between refreshes, each client sticks to one replica. The Service has `sessionAffinity: ClientIP`,
  which covers Grafana and the LoadBalancer. `backend-traffic-policy.yaml` hashes on source IP for
  `prometheus.${DOMAIN}`. If a dashboard looks short on history, the other replica may have it:
  `prometheus_tsdb_lowest_timestamp_seconds` shows how far back each one goes.
* **Pods on a dead node** stay `Terminating` and are not replaced until the node returns. The other
  replica carries on without them; this is the reason for running two.

### What a node outage looks like

Measured in a drill on 2026-10-13: the k3s-02 VM was shut down cleanly with `qm shutdown 201` and
pve-02's healthcheck timer stopped, then both were started again 20 minutes later. Times are from
the shutdown.

| After | Signal | Path |
| --- | --- | --- |
| 0:40 | k3s-02 `NotReady` | — |
| ~3:30 | "pve-02 is DOWN" (the timer, standing in for a dead host) | healthchecks.io → Slack (and email) |
| 5:40 | Pods on k3s-02 marked `Terminating`; Deployments replaced within 20 s | — |
| 6:00 | `ProxmoxVMDown` qemu/201, `AlertmanagerClusterDown` | Alertmanager → Slack + ntfy |
| 10:45 | `TargetDown` per namespace, `KubernetesDaemonsetRolloutStuck` | Alertmanager → Slack + ntfy |
| 16:00 | `KubeletInstanceUnreachable`, `KubeNodeNotReady`, `KubeNodeUnreachable` | Alertmanager → Slack + ntfy |
| 19:40 | k3s-02 `Ready` again after `qm start 201`; every pod `Running` by 24:30 | — |

`ProxmoxVMDown` is the earliest in-cluster signal that names the cause. `AlertmanagerClusterDown`
resolves on its own once the surviving Alertmanager drops its dead peer. `TargetDown` for an app
namespace means its database is on the dead node (below).

What did **not** survive the node, until it came back:

* **The CloudNativePG databases.** Each is a single instance, and all four were on k3s-02, so
  immich, job-track, n8n and paperless-ngx lost their database for the whole outage. paperless
  crash-loops after 60 s of no database.
* **StatefulSet pods**, `open-webui-0` among them (chat timed out), and the per-service Tailscale
  proxies. `*.${DOMAIN}` hostnames go through Envoy's own proxy and kept working; only a service's
  direct tailnet name was lost.
* **Flux health checks.** The `apps` Kustomization waits on paperless and times out after 5
  minutes, which pends `FluxReconciliationStalled`. Run `flux reconcile kustomization apps -n
  flux-system` once the node is back rather than waiting for the interval.

The NAS subnet route stayed up throughout, but k3s-02's Connector was a standby at the time; the
drill did not exercise failover of the primary.

### Service

```yaml
service:
  type: ClusterIP
  sessionAffinity: ClientIP
ingress:
  enabled: false
```

---

## Alertmanager

|                  | Value                                                   |
| ---------------- | ------------------------------------------------------- |
| **Ingress host** | `alerts.${DOMAIN}`                                      |
| **Access**       | `ClusterIP`; Pocket ID sign-in on the ingress host (`monitoring-users`). Scripted: `/api/v1/namespaces/prometheus/services/kube-prometheus-stack-alertmanager:9093/proxy/api/v2/...` via `kubectl get --raw` |
| **Receivers**    | `null`, `ntfy` (all alerts), `slack` (all alerts), `healthcheck` (Watchdog → Healthchecks.io) |

The **ntfy** receiver posts to the side-car service `alertmanager-ntfy-svc` (port 4081). Credentials are injected via the secret `prometheus-secrets`, synced from Bitwarden:

```yaml
valuesFrom:
  - name: prometheus-secrets
    valuesKey: NTFY_USERNAME
    targetPath: alertmanager.config.receivers[1].webhook_configs[0].http_config.basic_auth.username
  - name: prometheus-secrets
    valuesKey: NTFY_PASSWORD
    targetPath: alertmanager.config.receivers[1].webhook_configs[0].http_config.basic_auth.password
```

A small volume mounts `/passwords/alertmanager-ntfy-password` inside the Alertmanager container for compatibility with scripts or templates that need the password on disk.

### Dead man's switch

Because ntfy is self-hosted on the same cluster, a cluster-wide outage would also take down the alerting path — meaning you'd get no notification that monitoring is gone. A **dead man's switch** closes this gap by using an external service to detect silence.

**How it works:** Prometheus ships a built-in `Watchdog` alert that is *always* firing. Alertmanager routes it to the `healthcheck` receiver, which pings a [Healthchecks.io](https://healthchecks.io) endpoint every **5 minutes**. If pings stop arriving (cluster down, Alertmanager crashed, etc.), Healthchecks.io sends an email after the grace period expires.

**Route configuration:**

```yaml
routes:
  - receiver: healthcheck
    matchers:
      - alertname = "Watchdog"
    group_wait: 0s
    group_interval: 1m
    repeat_interval: 5m
```

* `group_wait: 0s` — send immediately, no batching.
* `group_interval: 1m` — recheck every minute.
* `repeat_interval: 5m` — re-ping at least every 5 minutes.

**Secret injection:** The ping URL is stored in `prometheus-secrets` (synced from Bitwarden) and injected into the HelmRelease values:

```yaml
valuesFrom:
  - name: prometheus-secrets
    valuesKey: HEALTHCHECK_PING_URL
    targetPath: alertmanager.config.receivers[2].webhook_configs[0].url
```

**Healthchecks.io check settings:**

| Setting    | Value  |
| ---------- | ------ |
| **Period** | 5 min  |
| **Grace**  | 5 min  |

With these settings, an email fires roughly **10 minutes** after the cluster stops pinging (5 min period + 5 min grace).

**Testing:** Scale down Alertmanager (`kubectl -n prometheus scale statefulset alertmanager-kube-prometheus-stack-alertmanager --replicas=0`), then wait ~10 minutes for the Healthchecks.io email. Scale back up afterward.

---

## Grafana

* **Ingress** - `grafana.${DOMAIN}`, via the Envoy Gateway HTTPRoute rather than the chart's Ingress.
* **Sign-in** - Pocket ID, through Grafana's own generic OAuth (client `grafana`, secret from Bitwarden through
  `grafana-oidc-externalsecret.yaml`). Members of `monitoring-users` get Admin; the password form is
  off and the login page redirects straight to Pocket ID.
* **Break-glass** - the admin account from `prometheus-secrets` (`GRAFANA_ADMIN_USER` /
  `GRAFANA_ADMIN_PASSWORD`) still works over basic auth on the HTTP API. For the UI, set
  `auth.disable_login_form` back to `false` in `helm.yaml`.
* **Prune** - set to `true`, so only your hand-picked dashboards are kept; built-in example dashboards are removed on every sync.

> **Tip:** add dashboards via `ConfigMap` or `GrafanaDashboard` CRDs - they will survive chart upgrades.

---

## Disabled components & rules

This cluster runs **k3s**, so several Kubernetes control-plane exporters and rule groups are unnecessary and disabled:

* `kubeControllerManager`, `kubeProxy`, `kubeScheduler`
* Corresponding default rule groups for alerting/recording

---

## Storage

All three stateful components claim from `truenas-nfs-monitoring`, a dedicated NFS share:

| Component | Size | Holds |
|---|---|---|
| Prometheus | 60 GiB × 2 replicas | the TSDB, one per replica |
| Grafana | 5 GiB | SQLite — preferences, annotations, API keys (dashboards come from ConfigMaps) |
| Alertmanager | 2 GiB × 2 replicas | silences and the notification log |

Until 2026-08-20 all three ran on `emptyDir`. Alerts were unaffected, since they evaluate over recent
windows, but everything cumulative was lost on each pod restart — which is how a capacity question
during the follow-up #3 investigation turned out to be unanswerable.

### Why NFS, given upstream says not to

Prometheus is explicit: *"Non-POSIX compliant filesystems are not supported for Prometheus' local
storage as unrecoverable corruptions may happen. NFS filesystems (including AWS's EFS) are not
supported."* This runs on NFS anyway, deliberately:

- k3s here was bootstrapped with `--disable local-storage`, so there is no local provisioner. The
  supported alternatives all **pin Prometheus to one node**, meaning monitoring goes down during
  exactly the node maintenance when it is most wanted.
- The blast radius is bounded. The TSDB is derived data — the worst case is deleting a corrupt volume
  and losing history, not losing something irreplaceable.
- The `k8s-nfs-monitoring` dataset keeps hourly snapshots for 24 hours, so a volume deleted by
  mistake can be restored from `.zfs/snapshot` for a day.

The mitigation is the mount options, and it is the reason for a separate StorageClass:
**`nfsvers=4.1` provides integrated file locking**, which is the specific weakness behind the warning.
`mountOptions` can only be set per StorageClass, so this could not be done on the shared
`truenas-nfs-rwx` without affecting every volume in the cluster.

Confirm the options actually took effect — a silent fallback to v3 would defeat the whole point:

```bash
ssh -n <k3s node> 'mount | grep k8s-nfs-monitoring'   # expect vers=4.1, hard
```

### Sizing

From the upstream formula, `retention_seconds × samples_per_second × bytes_per_sample`, against
measured ingest of ~7,355 samples/sec over ~278k active series at 1–2 bytes/sample: **18–36 GiB for
30 days**. The 60 GiB volume leaves headroom, and `retentionSize: 50GiB` makes Prometheus prune
before the volume fills rather than discovering the limit the hard way.

### Watching for trouble

Given the NFS decision, TSDB health is worth an occasional look:

```promql
prometheus_tsdb_wal_corruptions_total     # the signal that matters; should stay 0
prometheus_tsdb_compactions_failed_total
```

### The share itself

The dataset and NFS export are **not** managed here — they live in
[`jcwearn/truenas-infra`](https://github.com/jcwearn/truenas-infra) (`k8s-nfs.tf`). The dataset key
there and `parameters.share` in `infrastructure/csi-driver-nfs/storageclass-monitoring.yaml` are a contract kept
in step by hand, not generated from each other. Changing one without the other leaves the PVCs
`Pending` with no obvious cause.

## Custom Prometheus rules

File `additionalPrometheusRulesMap.pod-not-healthy` adds a rule group that surfaces the most common pod-level issues:

| Alert                             | Purpose                                | Firing threshold   |
| --------------------------------- | -------------------------------------- | ------------------ |
| `KubernetesPodNotHealthy`         | Pod stuck in `Pending/Unknown/Failed`  | > 0 pods for 1 min |
| `KubernetesDaemonsetRolloutStuck` | Not all DaemonSet pods scheduled/ready | 10 min             |
| `ContainerHighCpuUtilization`     | CPU > 80 % of request                  | 2 min              |
| `ContainerHighMemoryUsage`        | Memory > 80 % of limit                 | 2 min              |
| `KubernetesContainerOomKiller`    | Container OOMKilled ≥ 1 in 10 min      | immediate          |
| `KubernetesPodCrashLooping`       | > 3 restarts in 1 min                  | 2 min              |

Feel free to extend this map with service-specific rules - Flux will pick them up automatically.

---

## Access summary

| Component        | URL                            | Auth                             |
| ---------------- | ------------------------------ | -------------------------------- |
| **Grafana**      | `https://grafana.${DOMAIN}`    | Pocket ID (`monitoring-users`) |
| **Prometheus**   | `https://prometheus.${DOMAIN}` | (none)                           |
| **Alertmanager** | `https://alerts.${DOMAIN}`     | (none)                           |

All three UIs are additionally reachable inside the Tailnet via the service hostnames declared in the `tailscale.com/hostname` annotations.

---

## Secret management

`prometheus-secrets` is an ExternalSecret (`externalsecret.yaml`) synced from Bitwarden Secrets Manager, and Helm reads it through `valuesFrom`. To change a credential, edit it in Bitwarden and force a sync (see [External Secrets](external-secrets.md)); helm-controller picks up the changed values on its next reconcile - no commit and no manual `helm upgrade`.

---

## Upgrading the stack

1. Bump `spec.chart.spec.version` in `helm.yaml`.
2. Commit & push.
3. Flux will reconcile within 10 minutes and apply CRDs with `CreateReplace`.

> **Heads-up:** major chart upgrades may introduce breaking changes - consult the [chart CHANGELOG](https://github.com/prometheus-community/helm-charts/tree/main/charts/kube-prometheus-stack#changelog) first.

---

## Further reading

* **Chart docs:** [https://github.com/prometheus-community/helm-charts/tree/main/charts/kube-prometheus-stack](https://github.com/prometheus-community/helm-charts/tree/main/charts/kube-prometheus-stack)
* **Prometheus Operator:** [https://github.com/prometheus-operator/prometheus-operator](https://github.com/prometheus-operator/prometheus-operator)
* **Flux Helm Controller:** [https://fluxcd.io/flux/components/helm/](https://fluxcd.io/flux/components/helm/)
