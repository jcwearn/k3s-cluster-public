# Flux GitHub App Authentication

Flux authenticates to GitHub using a **GitHub App** instead of personal access tokens (PATs) or SSH deploy keys. The app's private key doesn't expire, so there are no periodic token rotations to manage — Flux automatically generates short-lived tokens from the private key.

## How It Works

1. A GitHub App (`flux-k3s-cluster`) is installed on the `jcwearn/k3s-cluster` repository with **Contents (read-only)** and **Metadata (read-only)** permissions; nothing in the cluster pushes to Git.
2. The app's private key, App ID, and Installation ID are in Bitwarden Secrets Manager (project `k3s-cluster`) as `flux-system.flux-github-app.githubAppPrivateKey`, `.githubAppID` and `.githubAppInstallationID`. The `flux-github-app` ExternalSecret (`infrastructure/flux-operator/externalsecret.yaml`) syncs them into the `flux-github-app` Secret in `flux-system`.
3. Flux's source-controller uses the `provider: github` field on the GitRepository resource to generate short-lived installation tokens from the private key on each reconciliation.

## Where the Secret Lives

```bash
kubectl -n flux-system get secret flux-github-app -o json | jq -r '.data | to_entries[] | "\(.key) \(.value | @base64d | length)"'
```

Expected keys: `githubAppID`, `githubAppInstallationID`, `githubAppPrivateKey`. The command prints lengths only.

The ExternalSecret uses `creationPolicy: Orphan`: the Secret has no owner, so pruning the ExternalSecret can't delete the credentials Flux needs to pull the commit that restores it.

## Rotating the Private Key

A GitHub App can hold several private keys at once, so rotation has no downtime. Keep the downloaded key off disk:

1. Make a RAM disk: `diskutil erasevolume APFS FluxKey $(hdiutil attach -nomount ram://65536)`.
2. **GitHub → Settings → Developer settings → GitHub Apps → flux-k3s-cluster → General → Private keys → Generate a private key.** Save the `.pem` to `/Volumes/FluxKey`.
3. `pbcopy < /Volumes/FluxKey/*.pem`, paste it into Bitwarden as the new value of `flux-system.flux-github-app.githubAppPrivateKey`, then `pbcopy < /dev/null`.
4. Force the sync and compare public-key hashes (no key material is printed):
   ```bash
   kubectl -n flux-system annotate externalsecret flux-github-app force-sync=$(date +%s) --overwrite
   kubectl -n flux-system get secret flux-github-app -o json | jq -r '.data.githubAppPrivateKey | @base64d' \
     | openssl pkey -pubout | shasum -a 256 | cut -c1-12
   openssl pkey -in /Volumes/FluxKey/*.pem -pubout | shasum -a 256 | cut -c1-12
   ```
5. `flux reconcile source git flux-system` and check `flux get sources git -A` is Ready on the latest commit.
6. Delete the old key under **Private keys**, reconcile again, then `hdiutil detach /Volumes/FluxKey`.

## Bootstrapping a new cluster

Flux needs this Secret before External Secrets is running, so on a fresh cluster create it by hand once, from Bitwarden, without the key touching argv or disk (in your own terminal; paste the key, then Ctrl-D):

```zsh
kubectl -n flux-system create secret generic flux-github-app \
  --from-literal=githubAppID=<APP_ID> \
  --from-literal=githubAppInstallationID=<INSTALLATION_ID> \
  --from-file=githubAppPrivateKey=/dev/stdin
```

The App and Installation IDs are not secret. Once External Secrets is up, the ExternalSecret takes the Secret over and keeps it in sync with Bitwarden.

## References

* [Flux GitHub App authentication docs](https://fluxcd.io/flux/components/source/gitrepositories/#github)
