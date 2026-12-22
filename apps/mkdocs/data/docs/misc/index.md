# Miscellaneous Guides

This section collects “grab-and go” reference documents that don't fit under
Infrastructure or Application workloads—handy for quick look-ups while working
on the homelab.

| Guide | What it covers | Docs |
|-------|----------------|------|
| **Adding Docs** | Step-by-step from new docs to mkdocs | [Read more](adding-docs.md) |
| **Canary Deployments** | Running a second copy of one app beside the real one to rehearse a risky upgrade, and what does not copy cleanly. | [Read more](canary-deployments.md) |
| **Bootstrapping a 3-Node k3s Cluster** | Step-by-step from fresh Ubuntu 24.04 installs to a fully GitOps-driven, HA k3s control-plane with Flux. | [Read more](bootstrapping-k3s.md) |
| **Diagnosing a Blocked Domain** | Finding which name a DNS blocklist is eating when an app half-loads or only works with Tailscale off, and allowlisting it narrowly. | [Read more](diagnosing-blocked-domains.md) |
| **Fast Revert** | The first five minutes after a merge breaks something: how the alert arrives, where to look, how to revert or freeze, and what a revert does not undo. | [Read more](fast-revert.md) |
| **Updating kube-vip** | Quick guide for pulling the latest kube-vip manifest, recreating the symlink, and notes on better long-term management patterns. | [Read more](kube-vip-update.md) |
| **Reinitializing Tailscale Machine** | Quick guide on how to refresh/reinitialize a tailscale machine that has gotten in a bad state. | [Read more](refreshing-tailscale-machines.md) |
| **Flux GitHub App Authentication** | How Flux authenticates to GitHub via a GitHub App, and how to rotate the private key | [Read more](rotating-flux-github-pat.md) |
| **Reclaiming Guest Disk Space** | Why the k3s guests filled with unused container images, and how to get the space back to the thin pool. | [Read more](reclaiming-guest-disk.md) |
| **Full Rack Power-Down** | Taking the whole rack down for power work and bringing it back in order: k3s, Proxmox, TrueNAS, UniFi. | [Read more](full-power-down.md) |
| **Hypervisor Upgrades** | How the weekly Proxmox + k3s-guest upgrades drain, reboot and return one host at a time, and what to do when a run stops with a node cordoned. | [Read more](hypervisor-upgrades.md) |
| **Proxmox Kernel Maintenance** | Why `autoremove` never prunes kernels on the hypervisors, and how to do it safely by hand. | [Read more](proxmox-kernel-maintenance.md) |
| **Security Hardening** | Where the cluster stands on each security layer, the phased roadmap that closes the gaps, and what is deliberately left alone. | [Read more](security-hardening.md) |
| **TrueNAS Docker Default Interface Fix** | Troubleshooting "Unable to determine default interface" Docker/Apps failure on TrueNAS | [Read more](truenas-docker-default-interface.md) |
| **Upgrading TrueNAS** | Moving the NAS between major TrueNAS releases: why it is manual, the two ways it can lock you out, and the verify-and-rollback procedure. | [Read more](truenas-upgrade.md) |
| **Updating flux** | Quick guide for updating to the latest version of flux | [Read more](updating-flux.md) |
| **Workstation Keys** | Where the workstation's SSH keys, age keys and infra credentials live in Bitwarden, what breaks when it is unavailable, and recovery if the account is lost. | [Read more](workstation-keys.md) |
| **kubectl Cheat Sheet** | *Coming soon* — common commands, JSONPath tricks, log tailing, and context juggling. | |
| **Flux Cheat Sheet** | *Coming soon* — reconciling Kustomizations, suspending HelmReleases, and debugging drift. | |

> **Tip**  
> Have another snippet you reference often? Drop it in this folder and add a
> row to the table so you’ll never hunt for it again.