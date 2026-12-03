#!/usr/bin/env python3
"""Move SOPS-encrypted Secrets into Bitwarden Secrets Manager, one file at a time.

Temporary: it exists for the SOPS -> External Secrets migration
(docs/plans/post-quantum-sops) and is deleted with SOPS in that plan's last phase.

    scripts/sops-to-bws.py plan      <file.sops.yaml>...   # what would be created
    scripts/sops-to-bws.py apply     <file.sops.yaml>...   # create missing secrets
    scripts/sops-to-bws.py manifests <file.sops.yaml>...   # write ExternalSecrets

Secret values are never printed or written. Every mode decrypts with the local
age key (manifests only for metadata such as `type`); plan and apply also read
the write-capable `migrator` machine account token from the macOS keychain
(service `bws-migrator`).

Each value becomes one Bitwarden secret named <namespace>.<secret>.<key>, except
credentials deliberately shared across namespaces (SHARED below), which become
one shared.<name>.<key> secret so a single rotation reaches every copy.

bws only takes a value as a command-line argument, so each value is visible to
`ps` for the lifetime of one bws call. Run this on a single-user machine.
"""
import base64
import json
import os
import subprocess
import sys

PROJECT_ID = "0911ca1f-6826-478e-81a4-b515010c3be2"

# (namespace, secret, key) -> Bitwarden name. Built from a hash comparison of
# every decrypted value: these are the same credential, copied. Equal values that
# are coincidence (a username that matches a database name) are not listed.
SHARED = {
    **{(ns, "tools-sso", "client-secret"): "shared.tools-sso.client-secret"
       for ns in ("headlamp", "homepage", "stirling-pdf")},
    **{(ns, "postgres-backup-r2", k): f"shared.postgres-backup-r2.{k}"
       for ns in ("alert-agent", "immich", "jobsync", "paperless-ngx", "pocket-id")
       for k in ("ACCESS_KEY_ID", "ACCESS_SECRET_KEY")},
    ("ntfy", "ntfy-secrets", "ALERTMANAGER_NTFY_USERNAME"): "shared.ntfy-alertmanager.username",
    ("prometheus", "prometheus-secrets", "NTFY_USERNAME"): "shared.ntfy-alertmanager.username",
    ("ntfy", "ntfy-secrets", "ALERTMANAGER_NTFY_PASSWORD"): "shared.ntfy-alertmanager.password",
    ("prometheus", "prometheus-secrets", "NTFY_PASSWORD"): "shared.ntfy-alertmanager.password",
    ("ntfy", "ntfy-secrets", "NTFY_TOKEN"): "shared.ntfy.token",
    ("alert-agent", "alert-agent-notify", "NTFY_TOKEN"): "shared.ntfy.token",
    ("prometheus", "prometheus-secrets", "SLACK_WEBHOOK_URL"): "shared.slack.webhook-url",
    ("alert-agent", "alert-agent-notify", "SLACK_WEBHOOK_URL"): "shared.slack.webhook-url",
    ("prometheus", "prometheus-secrets", "ALERT_AGENT_WEBHOOK_TOKEN"): "shared.alert-agent-webhook.token",
    ("alert-agent", "alert-agent-notify", "WEBHOOK_TOKEN"): "shared.alert-agent-webhook.token",
}


def bws_name(ns, secret, key):
    return SHARED.get((ns, secret, key), f"{ns}.{secret}.{key}")


def docs(path):
    """Decrypted Secret documents in a file."""
    out = subprocess.run(["sops", "-d", path], check=True, capture_output=True, text=True).stdout
    src = subprocess.run(["yq", "-o", "json", "-I0", "."], input=out, check=True,
                         capture_output=True, text=True).stdout
    for line in src.splitlines():
        d = json.loads(line)
        if d and d.get("kind") == "Secret":
            yield d


def values(d):
    """{key: plaintext} for a decrypted Secret."""
    out = {k: str(v) for k, v in (d.get("stringData") or {}).items()}
    out.update({k: base64.b64decode(v).decode() for k, v in (d.get("data") or {}).items()})
    return out


def token():
    return subprocess.run(["security", "find-generic-password", "-s", "bws-migrator", "-w"],
                          check=True, capture_output=True, text=True).stdout.strip()


def existing(env):
    out = subprocess.run(["bws", "secret", "list", PROJECT_ID, "-o", "json", "-c", "no"], env=env,
                         check=True, capture_output=True, text=True).stdout
    return {s["key"]: s["value"] for s in json.loads(out)}


def sync(files, apply):
    env = {**os.environ, "BWS_ACCESS_TOKEN": token()}
    have = existing(env)
    planned = {}
    for path in files:
        for d in docs(path):
            ns, name = d["metadata"]["namespace"], d["metadata"]["name"]
            for key, val in values(d).items():
                target = bws_name(ns, name, key)
                if target in planned and planned[target] != val:
                    sys.exit(f"CONFLICT {target}: two sources in this run disagree")
                planned[target] = val
                if target not in have:
                    status = "create"
                elif have[target] == val:
                    status = "same"
                else:
                    status = "DIFFERENT"
                print(f"{status:9} {target:60} <- {ns}/{name}.{key}")
    if any(have.get(t, v) != v for t, v in planned.items()):
        sys.exit("refusing: a Bitwarden secret already holds a different value (see DIFFERENT)")
    if not apply:
        return
    for target, val in planned.items():
        if target in have:
            continue
        # `--` because a value starting with "-" (a PEM key) is otherwise parsed as
        # an option, and bws echoes it back in the error. Neither bws's stderr nor
        # a CalledProcessError (whose message includes the argv) is ever shown:
        # either can carry the value, in a form no redaction reliably matches.
        r = subprocess.run(["bws", "secret", "create", "-o", "none", "--", target, val, PROJECT_ID],
                           env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode:
            sys.exit(f"bws failed creating {target} (exit {r.returncode}); its output is suppressed "
                     "because it can contain the value")
        have[target] = val
    after = existing(env)
    missing = [t for t, v in planned.items() if after.get(t) != v]
    if missing:
        sys.exit(f"verification failed for: {', '.join(missing)}")
    print(f"verified {len(planned)} secrets in Bitwarden")


def manifest(d):
    ns, name = d["metadata"]["namespace"], d["metadata"]["name"]
    keys = list(d.get("stringData") or {}) + list(d.get("data") or {})
    meta = d["metadata"]
    template = []
    if d.get("type", "Opaque") != "Opaque":
        template.append(f"      type: {d['type']}")
    fields = [f for f in ("labels", "annotations") if meta.get(f)]
    if fields:
        template.append("      metadata:")
    for field in fields:
        template.append(f"        {field}:")
        template += [f"          {k}: {json.dumps(v)}" for k, v in meta[field].items()]
    lines = [
        "apiVersion: external-secrets.io/v1",
        "kind: ExternalSecret",
        "metadata:",
        f"  name: {name}",
        f"  namespace: {ns}",
        "spec:",
        "  refreshInterval: 1h",
        "  secretStoreRef:",
        "    kind: ClusterSecretStore",
        "    name: bitwarden",
        "  target:",
        f"    name: {name}",
    ]
    if template:
        lines += ["    template:"] + template
    lines.append("  data:")
    for k in keys:
        lines += [f"    - secretKey: {k}", "      remoteRef:", f"        key: {bws_name(ns, name, k)}"]
    return "\n".join(lines) + "\n"


def manifests(files):
    for path in files:
        out_path = path.replace("secrets.sops.yaml", "externalsecret.yaml").replace(
            "secret.sops.yaml", "externalsecret.yaml")
        if out_path == path:
            sys.exit(f"unexpected file name: {path}")
        # Decrypted for metadata only (older files encrypted `type` too); no value is written.
        body = "---\n".join(manifest(d) for d in docs(path))
        with open(out_path, "w") as f:
            f.write(body)
        kust = os.path.join(os.path.dirname(path), "kustomization.yaml")
        with open(kust) as f:
            text = f.read()
        old, new = f"- {os.path.basename(path)}\n", f"- {os.path.basename(out_path)}\n"
        if text.count(old) != 1:
            sys.exit(f"{kust}: expected exactly one entry for {os.path.basename(path)}")
        with open(kust, "w") as f:
            f.write(text.replace(old, new))
        os.remove(path)
        print(f"{path} -> {out_path}")


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] not in ("plan", "apply", "manifests"):
        sys.exit(__doc__)
    mode, files = sys.argv[1], sys.argv[2:]
    if mode == "manifests":
        manifests(files)
    else:
        sync(files, apply=(mode == "apply"))
