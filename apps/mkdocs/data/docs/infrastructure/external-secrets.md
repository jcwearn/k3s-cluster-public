# External Secrets Operator

[External Secrets Operator](https://external-secrets.io) (ESO) creates Kubernetes
Secrets from values stored in **Bitwarden Secrets Manager**. It is replacing SOPS: secrets
no longer live in git, even encrypted. Moving off SOPS was prompted by NSA's December 2026
post-quantum advisory, because SOPS ciphertext in a public mirror can be harvested now and
decrypted later.

| Setting | Value |
|---------|-------|
| Chart | `external-secrets` 2.15.0, with the bundled `bitwarden-sdk-server` |
| Install NS | `external-secrets` |
| Store | `ClusterSecretStore/bitwarden` (`infrastructure/external-secrets/store/`) |
| Bitwarden | Organization "Homelab", project `k3s-cluster`, machine account `k3s-eso` (read-only) |
| Flux objects | `external-secrets` (operator, after cert-manager) → `external-secrets-store` |

## How it fits together

```
ExternalSecret ──> ESO controller ──> bitwarden-sdk-server (in-cluster, HTTPS) ──> Bitwarden cloud
```

`bitwarden-sdk-server` wraps Bitwarden's Rust SDK and serves HTTPS only. Its certificate
comes from a private CA in `external-secrets` (`sdk-server-tls.yaml`), and the store pins
that CA through `caProvider`.

## Naming

Each Bitwarden secret holds one value and is named `<namespace>.<secret>.<key>`. For
example, key `password` of Secret `db-credentials` in namespace `immich` is
`immich.db-credentials.password`. ExternalSecrets fetch by name within the project.

```yaml
apiVersion: external-secrets.io/v1
kind: ExternalSecret
metadata:
  name: db-credentials
  namespace: immich
spec:
  refreshInterval: 1h
  secretStoreRef:
    kind: ClusterSecretStore
    name: bitwarden
  target:
    name: db-credentials
  data:
    - secretKey: password
      remoteRef:
        key: immich.db-credentials.password
```

## Bootstrap

The machine account's access token is the only secret created by hand. Run this in your
own terminal, so the token is never typed into the command line or saved to shell history:

```zsh
read -rs 'BWS_TOKEN?Bitwarden access token: '; echo
kubectl create namespace external-secrets
kubectl -n external-secrets create secret generic bitwarden-access-token \
  --from-file=token=<(printf %s "$BWS_TOKEN")
unset BWS_TOKEN
```

## Rotating the access token

1. In Bitwarden, create a new token on `k3s-eso` and name it with the date
   (`k3s-prod-eso-YYYY-MM`).
2. Delete the old Secret, then recreate it with the bootstrap commands above (skip the
   namespace creation).
3. Check that the canary syncs:
   `kubectl -n external-secrets annotate externalsecret bitwarden-canary force-sync=$(date +%s) --overwrite`.
4. Revoke the old token in Bitwarden.

## Monitoring

`bitwarden-canary` is an ExternalSecret that exists only to keep syncing. When a sync
fails, the existing Secret keeps its last value, so a broken store would otherwise go
unnoticed until a rotation failed to arrive. Two alerts cover this:

- `ExternalSecretNotSynced`: any ExternalSecret not Ready for 15 minutes.
- `ClusterSecretStoreNotReady`: the store not Ready for 10 minutes. The likely causes are
  an expired or revoked token, or the SDK server being down.
