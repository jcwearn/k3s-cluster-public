# Workstation Keys

Where the workstation's SSH keys, age keys and infra credentials live, what breaks when
Bitwarden is unavailable, and how to get back in if the account itself is lost.

Since December 2026 there is **no private key or credential file on the workstation**. Every
secret it uses lives in Bitwarden and is fetched at the moment it's used.

## Where things live

| What | Where | How it is used |
|---|---|---|
| SSH keys (hosts, GitHub auth, commit signing) | SSH-key items in the Bitwarden vault, generated there | The Bitwarden desktop app's SSH agent. `~/.ssh` holds only `.pub` files, which `~/.ssh/config` names as `IdentityFile` with `IdentitiesOnly yes`, so ssh offers exactly one agent key per host |
| CI keys (deploy key, mirror and resume signing keys) | Their own Bitwarden SSH-key items | Copied once into GitHub Actions secrets from the clipboard, validated, on stdin. Never a file |
| age keys for sops repos (Home Assistant config, router) | Secrets Manager project `workstation`, keys `age.<repo>` | `SOPS_AGE_KEY_CMD=sops-age-keys` prints them for sops on demand |
| Infra repo credentials (OpenTofu repos) | Secrets Manager project `workstation`, keys `<repo>.<NAME>` | `bws-env <repo> -- '<cmd>'` exports only that repo's keys, prefix stripped, into one command |
| The Secrets Manager token | macOS Keychain | `bws-mac` reads it into the environment of one `bws` call and strips it from child processes |

The workstation's machine account can **read** `workstation` and nothing else. The cluster's
projects are read by the cluster's own machine account; see
[External Secrets](../infrastructure/external-secrets.md).

The Secrets Manager plan allows three projects, and all three are in use. Add a repo's
credentials as prefixed keys in `workstation`, not as a new project.

## When Bitwarden is unavailable

| Situation | Breaks | Still works |
|---|---|---|
| Desktop app locked | Prompts to unlock on first SSH or signing | — |
| Desktop app not running | All SSH from the workstation, git push over SSH, commit signing, local Ansible, the router deploy | CI deploys and applies (GitHub secrets), in-cluster Ansible (Secrets Manager via ESO) |
| Bitwarden cloud down | Local OpenTofu plans and local sops decrypts | The desktop agent with its cached vault; CI; the cluster keeps its synced Secrets |
| Account lost | Everything above | The offline recovery bundle, plus console access to each host |

## Recovery if the account is lost

An offline bundle (never on the NAS) holds:

- a password-protected vault export, which includes the SSH-key items;
- a Secrets Manager export of all three projects;
- a README with the full restore steps.

Each file is wrapped with `age -p`. The passphrases are on paper, stored apart from the bundle.

In outline:

1. Try account recovery first (master password + 2FA recovery code).
2. Otherwise, import the vault into a new account and turn the SSH agent back on. The `.pub`
   selectors on disk still match, so SSH and signing work again.
3. Import the Secrets Manager export into a new organization. The projects come back **with new
   IDs**, so the two ClusterSecretStores and the Cloudflare OpenTofu repo, which pin them, need a
   PR. The workstation helpers look projects up by name.
4. Create new machine-account tokens: the workstation's (into the Keychain), the cluster's (the
   one hand-made Secret, see [External Secrets](../infrastructure/external-secrets.md)), and the
   Cloudflare repo's (local and its Actions secret). Then rotate the Cloudflare tokens, since the
   export's copy may be stale.

If the account may have been **compromised**, rotate every key instead of restoring it. Each
host can take a new public key without SSH:

| Host | Without SSH |
|---|---|
| Proxmox | Web UI → node → Shell; `/etc/pve/priv/authorized_keys` is shared by all hosts |
| k3s VMs | Proxmox VM console, or the VM's cloud-init SSH key |
| TrueNAS | Web UI → Credentials → Users → SSH public key |
| Home Assistant | SSH add-on configuration; **save, then restart the add-on** |
| UniFi gateway | UniFi UI → Control Plane → Console → SSH password; its key script only appends, so remove old keys by hand |
| GitHub | Web login with 2FA (recovery codes on paper) → SSH and signing keys, then the Actions secrets |

Refresh the bundle after any new or rotated key, secret, project or machine account.
