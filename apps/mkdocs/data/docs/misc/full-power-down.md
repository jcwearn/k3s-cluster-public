# Full Rack Power-Down

Taking everything in the rack down cleanly and bringing it back in order: the k3s cluster, the
three Proxmox hosts, TrueNAS and the UniFi gear. Written for installing the UPS, and the same
sequence applies to any planned power work.

[Hypervisor Upgrades](hypervisor-upgrades.md) covers one host at a time, where a drain moves pods to
the other two nodes. With all three going down there is nowhere to move them to, so this procedure
cordons every node first and lets the drained pods sit Pending until power-up.

Order: **down** is k3s pods → k3s VMs → Proxmox hosts → TrueNAS → UniFi. **Up** is the reverse.

Work from a machine on the LAN **with Tailscale off**. The subnet-router Connectors run in k3s, and
a Mac with Tailscale on routes the cluster LAN through them (`route -n get <VIP>` shows `utun`). The
drain deletes the Connectors, so `kubectl` dies partway through the last drain, and the same path
stays dead on power-up until k3s is back. If Tailscale has to stay on, bind to the LAN interface
explicitly: `-o ProxyCommand='nc -b en0 %h %p'` on `ssh`, and for `kubectl` a SOCKS tunnel through
a node:

```bash
ssh -o ProxyCommand='nc -b en0 %h %p' -f -N -D 1080 jackson@${LAN_PREFIX}.11
export HTTPS_PROXY=socks5://127.0.0.1:1080
```

## Shutdown

### 1. Pre-flight

- Avoid the CNPG backup window (02:00–02:45 UTC); see [Postgres Backups](../infrastructure/postgres-backups.md).
- Pause the healthchecks.io Watchdog check and add an Alertmanager silence for a few hours. A
  silence matching every alert also mutes `Watchdog`, so **expire the silence before resuming the
  healthchecks.io check**, or the check pages the moment it is resumed.
- Confirm Proxmox HA is unused and that every k3s guest starts on boot. If there are HA resources,
  losing quorum arms the watchdog and the hosts fence themselves.

```bash
for h in 21 22 23; do
  echo "═══ pve .$h ═══"
  ssh -n root@${LAN_PREFIX}.$h '
    ha-manager status
    for id in $(qm list | awk "NR>1 {print \$1}"); do
      echo "$id $(qm config $id | grep -E ^onboot: || echo onboot: 0)"
    done'
done 2>&1 | tee >(pbcopy)
```

Expect no HA resources, and `onboot: 1` on 100, 201 and 301.

- Check health and take an etcd snapshot:

```bash
kubectl get nodes; flux get ks; kubectl get cluster -A
ssh -n jackson@${LAN_PREFIX}.11 'sudo k3s etcd-snapshot save --name pre-power-down' 2>&1 | tee >(pbcopy)
```

### 2. Stop pods gracefully

`k3s-pre-shutdown.service` runs `k3s-killall.sh`, which SIGKILLs whatever containers are still
running. Postgres survives that with crash recovery, but SQLite on NFS is at real risk. Stopping
the pods first means each one gets SIGTERM and its grace period.

Cordon all three nodes **before** draining any of them, so evicted pods go Pending and don't pile
onto the remaining nodes. `--disable-eviction` deletes pods instead of evicting them, so the CNPG
PodDisruptionBudgets can't block the drain.

Stop the Postgres instances **before** any drain. CoreDNS is a single replica, so once its node is
drained, cluster DNS is gone until power-up. A CNPG primary that shuts down after that writes its
shutdown checkpoint and then waits on the archiver, which cannot resolve the R2 endpoint
(`Could not connect to the endpoint URL`). The pod then sits `Terminating` for its full 1800 s grace
period. Replicas go first, so no failover has a target, and then the primaries:

```bash
{
kubectl cordon k3s-01 k3s-02 k3s-03
clusters=$(kubectl get cluster -A --no-headers \
  -o custom-columns=NS:.metadata.namespace,NAME:.metadata.name,PRIMARY:.status.currentPrimary)
echo "$clusters" | while read ns cl p; do
  kubectl -n $ns delete pod -l cnpg.io/cluster=$cl,cnpg.io/podRole=instance \
    --field-selector metadata.name!=$p </dev/null
done
echo "$clusters" | while read ns cl p; do kubectl -n $ns delete pod $p --wait=false </dev/null; done
until ! kubectl get pods -A -l cnpg.io/podRole=instance --no-headers | grep -v -q Pending; do sleep 10; done
kubectl get pods -A -l cnpg.io/podRole=instance
} 2>&1 | tee >(pbcopy)
```

The operator recreates each instance pod at once, and the cordon holds it `Pending`. Once every
instance is `Pending`, drain:

```bash
{
for n in k3s-03 k3s-02 k3s-01; do
  kubectl drain $n --ignore-daemonsets --delete-emptydir-data --force --disable-eviction --timeout=10m
done
kubectl get pods -A -o wide | grep -v -E 'Pending|Completed'
} 2>&1 | tee >(pbcopy)
```

If a primary is already stuck on the archiver, it is safe to stop it hard. Its checkpoint is
written, and the unarchived segment stays in `pg_wal` and uploads after power-up:
`kubectl -n <ns> exec <pod> -c postgres -- pg_ctl stop -D /var/lib/postgresql/data/pgdata -m immediate`.

Only DaemonSet pods should remain (kube-vip, alloy, node-exporter, …). This cordon is temporary
imperative state that the power-up undoes. It is not drift.

### 3. Shut down the k3s VMs

Always use `qm shutdown`. `qm stop` is a power cut.

```bash
ssh -n root@${LAN_PREFIX}.23 'qm shutdown 301 --timeout 300 && qm status 301'
ssh -n root@${LAN_PREFIX}.22 'qm shutdown 201 --timeout 300 && qm status 201'
ssh -n root@${LAN_PREFIX}.21 'qm shutdown 100 --timeout 300 && qm status 100' 2>&1 | tee >(pbcopy)
```

etcd loses quorum after the second VM stops. That is expected: the last VM still halts cleanly
through `k3s-pre-shutdown`. `kubectl` stops answering from here on.

### 4. Shut down the Proxmox hosts

```bash
for h in 23 22 21; do ssh -n root@${LAN_PREFIX}.$h 'qm list; shutdown -h now'; done
```

Wait until the power LEDs on all three SER8s are off.

### 5. Shut down TrueNAS

TrueNAS goes down only once every NFS client is gone.

- Check that no scrub, resilver, replication or cloud sync is running (Storage, Data Protection).
- In the web UI, open the power icon (top right) and choose **Shut Down**, or run
  `sudo midclt call system.shutdown "power-down"` from its Shell. Docker apps on TrueNAS stop as
  part of the shutdown.
- Wait for the power LED and fans to stop.

### 6. Shut down UniFi

This goes last because it is the LAN.

- **UDM Pro:** UniFi OS → Settings → Control Plane → Console → **Power Off**. The menu has moved
  between UniFi OS versions, so look for Power Off or Shut Down on the console settings page. With
  SSH enabled, `ssh root@<udm> poweroff` does the same. This step matters most when there is an
  HDD in the bay. Unplug once the touchscreen is dark and the fans have stopped.
- **Switch:** UniFi switches have no graceful shutdown and need none, because their config lives
  in flash and on the controller. Unplug the switch after the UDM. PoE devices lose power with it.

## Power-up

1. **Network:** power on the UDM Pro and the switch. Wait for the UDM to finish booting
   (3–5 minutes) and for internet access to return.
2. **TrueNAS:** wait for the UI to load, the pool to show `ONLINE` and the NFS service to be running.
3. **Proxmox hosts:** power them on, then check each one:

    ```bash
    for h in 21 22 23; do
      echo "═══ .$h ═══"
      ssh -n root@${LAN_PREFIX}.$h 'lsmod | grep -c kvm_amd; pvecm status | grep -E "Quorate|Nodes"; qm list'
    done 2>&1 | tee >(pbcopy)
    ```

    A VM that failed to start with "KVM virtualisation configured, but not available" is the
    missing-module case from the 2026-10-06 power cut. Run `modprobe kvm_amd && qm start <vmid>`.
    Do not go into the BIOS.

4. **k3s:** the nodes come up `Ready,SchedulingDisabled`. Uncordon them and watch everything converge:

    ```bash
    kubectl get nodes
    kubectl uncordon k3s-01 k3s-02 k3s-03
    kubectl get pods -A | grep -v -E 'Running|Completed'
    kubectl get cluster -A; flux get ks; flux get hr -A 2>&1 | tee >(pbcopy)
    ```

5. Expire the Alertmanager silence, **then** resume the Watchdog check.

The node uncordoned first takes most of the pods (55 / 19 / 15 the first time). The descheduler
evens this out over the following runs.

## UPS notes

- Plug the UPS **straight into the wall**. Never put a power strip or surge protector in front of
  it, and never put a surge-protecting PDU on its output.
- The UPS is rated for 1000 W. Read the load and the estimated runtime off its LCD once everything
  is connected, and remember the switch's PoE draw. A few hundred watts gives minutes of runtime,
  not hours. That covers short blips but not a long outage, which is what automatic shutdown is for.
- On the SER8s and the TrueNAS box, set **Restore on AC power loss** to **Power On**. Without it,
  nothing comes back after an outage that drains the battery. The UniFi gear powers on by itself.
- The UPS has a USB cable run but not yet plugged into a host, and its network port is unused
  because it is hard to reach in the rack. Until NUT is set up, nothing shuts down on battery: an
  outage longer than the runtime is still a hard power cut.
- Some units ship with the battery disconnected. Charge the battery for a few hours before you
  trust the runtime figure.

## History

- **2026-10-16** — first run, for the UPS install. Draining took about two minutes in total, the VM
  shutdowns 7–44 s each, and everything was back within ten minutes of power-on. `kvm_amd` loaded
  on all three hosts. The Tailscale-routing issue above cut `kubectl` off midway through the
  k3s-01 drain.
- **2026-12-22**: second run, to slide the rack over. Draining k3s-02 took CoreDNS down, so every
  CNPG primary after it hung on the WAL archive. Immich was stopped with `pg_ctl -m immediate`, and
  k3s-01 was drained with `--grace-period=300`. All six clusters came back healthy, and their WAL
  archiving caught up. The Postgres-first ordering in step 2 was written after this run and has not
  been run yet. All three k3s VMs also showed new SSH host keys. They were confirmed through the
  hypervisor (`qm guest exec <vmid> -- ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`) before
  `known_hosts` was updated.

## References

- [Hypervisor Upgrades](hypervisor-upgrades.md): the single-host version of the drain → `qm shutdown` sequence
- `apps/ansible/data/playbooks/configure-k3s-shutdown.yml`: installs `k3s-pre-shutdown.service`
