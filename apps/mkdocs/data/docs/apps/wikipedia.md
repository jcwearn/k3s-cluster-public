# Wikipedia

An offline copy of English Wikipedia, served by [Kiwix](https://kiwix.org)
from a ZIM file on the NAS. It has articles, images and full-text search, and
needs no internet once the file is downloaded.

| Setting / Resource | Value |
|--------------------|-------|
| **URL**            | `https://wiki.${DOMAIN}` |
| **Images**         | `ghcr.io/kiwix/kiwix-serve` (web), `ghcr.io/kiwix/kiwix-tools` (refresh), both 4.0.0 |
| **Edition**        | `wikipedia_en_all_maxi` (127 GB, with images) |
| **Storage**        | `wikipedia-zim`, 400 GiB RWX on `truenas-nfs-kiwix` |
| **Namespace**      | `wikipedia` |

### Manifests

* **Deployment** - `kiwix-serve --library --monitorLibrary --nodatealiases
  /data/library.xml` as uid 1001 with `/data` read-only. An init container
  writes an empty library on first start, so the pod is Ready before the first
  download. `--monitorLibrary` reloads the library when the refresh job
  changes it, with no restart.
* **Service / HTTPRoute** - ClusterIP on 8080, and `wiki.${DOMAIN}` on
  `main-gateway`. There is no SSO policy: the content is public Wikipedia.
* **CronJob `wikipedia-refresh`** - runs at 03:00 America/New_York.
* **PersistentVolumeClaim** - on the `truenas-nfs-kiwix` StorageClass, backed
  by the `k8s-nfs-kiwix` dataset in `truenas-infra`. The dataset has no
  snapshots and a 400 GiB quota.

### Refresh

Kiwix publishes English Wikipedia about twice a year, and no full edition is
published monthly. The job runs every night but downloads only when a newer
file exists:

1. `download` (curl image) lists `download.kiwix.org/zim/wikipedia/` and picks
   the newest dated `wikipedia_en_all_maxi_YYYY-MM.zim`. If that file name is
   already in the library it logs `up to date` and stops. Otherwise it
   resumes the download into `<name>.part` and checks it against the
   `.sha256` beside the file.
2. `install` (kiwix-tools image) renames the file, runs `kiwix-manage add`,
   removes the previous book from the library, then deletes the old file and
   any stale `.part`.

A refresh peaks at about 255 GB, with the old and new files side by side. The
script is `apps/wikipedia/data/refresh.sh`.

### Operations

```bash
# Run the refresh now. Only when `kubectl -n wikipedia get jobs` shows no
# wikipedia-refresh Job still active: a manual Job ignores the CronJob's
# Forbid, and two downloads into one .part corrupt it.
kubectl -n wikipedia create job --from=cronjob/wikipedia-refresh wikipedia-refresh-manual

# What is in the library
kubectl -n wikipedia exec deploy/wikipedia -- ls -l /data
```

* **Change the edition** - set `EDITION` on both containers of the CronJob
  (for example `wikipedia_en_all_nopic`, 53 GB), and size the claim and the
  `k8s-nfs-kiwix` refquota in `truenas-infra` to fit.
  `install` removes every other book and its file, so never run another
  edition's job once a download or `.part` of the current one exists.
* **First download** - the site answers with an empty library until the first
  job finishes. A 127 GB download takes about 6 hours at 50 Mbit/s. The job's
  10-hour deadline lets the next night resume the `.part` file.
* **Alerts** - `KubeJobFailed` is not routed for this namespace, because a
  failed night is retried the next night, and the failed Job is deleted after
  24 hours. `KubeContainerWaiting` is not routed for the refresh pod, whose
  main container waits for the whole download. `WikipediaRefreshStale` fires when
  the job has not succeeded in 3 days, or the CronJob is 3 days old with no
  success yet. The refresh pod is left out of `KubernetesPodNotHealthy`: it
  is Pending for the whole download.
* **Image updates** - Renovate groups `kiwix-serve` and `kiwix-tools` into one
  PR, because `kiwix-manage` writes the library file `kiwix-serve` reads.
