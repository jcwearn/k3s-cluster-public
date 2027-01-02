"""Weekly digest of the Renovate bot's pull requests, kept in one GitHub issue.

Renovate opens its PRs in a weekly Saturday window across every repo in renovate.json.
Instead of one email thread per PR, this collects the past week into a single
long-lived issue assigned to the owner. The issue body is always the latest
summary; editing it notifies nobody. The same summary is added as a comment, which
sends the week's one email and keeps a history for HISTORY.

Standard library only. The token is read from a file, never env or argv.
"""

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

API = "https://api.github.com"
BOT_LOGIN = "renovate-bot-jcwearn[bot]"
SUMMARY_REPO = "jcwearn/k3s-cluster"
ASSIGNEE = "jcwearn"
LABEL = "renovate-summary"
TITLE = "Renovate weekend summary"
COMMENT_HEADING = "## Week ending "
WINDOW = timedelta(days=7)
STALE_AFTER = timedelta(days=7)
HISTORY = timedelta(weeks=8)
FOOTER = (
    "_This issue is rewritten every week. Earlier weeks are in the comments, kept for %d weeks._"
    % (HISTORY.days // 7)
)

FAILED = {"failure", "timed_out", "cancelled", "action_required", "startup_failure"}
AUTOMERGE_RE = re.compile(r"\*\*Automerge\*\*: ([^.\n]+)")


# --- pure logic --------------------------------------------------------------


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def repositories(config):
    """Repo names from a Renovate global config's `repositories` list."""
    out = []
    for entry in config.get("repositories", []):
        out.append(entry["repository"] if isinstance(entry, dict) else entry)
    return out


def is_bot(item):
    """Whether the bot wrote this PR, issue or comment."""
    return (item.get("user") or {}).get("login") == BOT_LOGIN


def automerge_enabled(pr):
    match = AUTOMERGE_RE.search(pr.get("body") or "")
    return bool(match) and match.group(1).strip().startswith("Enabled")


def reasons(pr, checks, now):
    """Why an open PR needs a human. Empty means it is waiting to automerge.

    `checks` is "failing", "pending" or "passing" for the PR's head commit.
    """
    out = []
    labels = {label["name"] for label in pr.get("labels", [])}
    if "needs-careful-review" in labels:
        out.append("needs careful review")
    if not automerge_enabled(pr):
        out.append("automerge off")
    if checks == "failing":
        out.append("checks failing")
    age = now - parse_time(pr["created_at"])
    if age > STALE_AFTER:
        out.append("open %d days" % age.days)
    return out


def check_state(check_runs, combined_status):
    """Collapse check runs and the legacy commit status into one word."""
    states = [run.get("conclusion") for run in check_runs]
    if any(state in FAILED for state in states) or combined_status in {"failure", "error"}:
        return "failing"
    if any(run.get("status") != "completed" for run in check_runs):
        return "pending"
    return "passing"


def classify(repo_prs, checks_by_url, now, since):
    """Sort bot PRs into needs_you / in_flight / merged / closed.

    repo_prs: {repo: [pr, ...]} holding open PRs and recently closed ones.
    """
    result = {"needs_you": [], "in_flight": [], "merged": {}, "closed": []}
    for repo, prs in repo_prs.items():
        for pr in prs:
            if not is_bot(pr):
                continue
            if pr["state"] == "open":
                why = reasons(pr, checks_by_url.get(pr["html_url"], "passing"), now)
                bucket = "needs_you" if why else "in_flight"
                result[bucket].append((repo, pr, why))
                continue
            closed_at = pr.get("closed_at")
            if not closed_at or parse_time(closed_at) < since:
                continue
            if pr.get("merged_at"):
                result["merged"].setdefault(repo, []).append(pr)
            else:
                result["closed"].append((repo, pr))
    return result


def short(repo):
    return repo.split("/", 1)[-1]


def link(repo, pr):
    return "[%s#%d](%s) %s" % (short(repo), pr["number"], pr["html_url"], pr["title"])


def render(result, since, now):
    merged_count = sum(len(prs) for prs in result["merged"].values())
    lines = [
        "Renovate activity from %s to %s UTC."
        % (since.strftime("%a %b %d %H:%M"), now.strftime("%a %b %d %H:%M")),
        "",
        "**%d** need you · **%d** in flight · **%d** merged · **%d** closed unmerged"
        % (len(result["needs_you"]), len(result["in_flight"]), merged_count, len(result["closed"])),
        "",
    ]
    if result["needs_you"]:
        lines += ["## Needs you", ""]
        for repo, pr, why in result["needs_you"]:
            lines.append("- [ ] %s — _%s_" % (link(repo, pr), ", ".join(why)))
        lines.append("")
    if result["in_flight"]:
        lines += ["## In flight (will automerge)", ""]
        for repo, pr, _ in result["in_flight"]:
            lines.append("- %s" % link(repo, pr))
        lines.append("")
    if result["merged"]:
        lines += ["## Merged", ""]
        for repo in sorted(result["merged"]):
            prs = result["merged"][repo]
            lines.append("<details><summary><b>%s</b> (%d)</summary>" % (short(repo), len(prs)))
            lines.append("")
            for pr in prs:
                lines.append("- %s" % link(repo, pr))
            lines += ["", "</details>"]
        lines.append("")
    if result["closed"]:
        lines += ["## Closed without merge", ""]
        for repo, pr in result["closed"]:
            lines.append("- %s" % link(repo, pr))
        lines.append("")
    if is_empty(result):
        lines += ["No Renovate activity this week.", ""]
    return "\n".join(lines).rstrip()


def is_empty(result):
    return not (result["needs_you"] or result["in_flight"] or result["merged"] or result["closed"])


def summary_issue(issues):
    """The bot's long-lived summary issue, or None.

    The exact title match skips the dated issues posted before there was one.
    """
    for issue in issues:
        if is_bot(issue) and issue["title"] == TITLE:
            return issue
    return None


def expired_comments(comments, now):
    """The bot's weekly comments older than HISTORY. Anything else is left alone."""
    return [
        comment
        for comment in comments
        if is_bot(comment)
        and (comment.get("body") or "").startswith(COMMENT_HEADING)
        and now - parse_time(comment["created_at"]) > HISTORY
    ]


# --- GitHub ------------------------------------------------------------------


class GitHub:
    def __init__(self, token):
        self.token = token

    def request(self, method, path, body=None):
        url = path if path.startswith("http") else API + path
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", "Bearer " + self.token)
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = resp.read()
            return json.loads(payload) if payload else None, resp.headers.get("Link", "")

    def pages(self, path):
        url = path
        while url:
            items, link_header = self.request("GET", url)
            yield items
            url = next_link(link_header)

    def bot_prs(self, repo, since):
        prs = []
        for page in self.pages("/repos/%s/pulls?state=open&per_page=100" % repo):
            prs += page
        for page in self.pages(
            "/repos/%s/pulls?state=closed&sort=updated&direction=desc&per_page=100" % repo
        ):
            prs += page
            if not page or parse_time(page[-1]["updated_at"]) < since:
                break
        return [pr for pr in prs if is_bot(pr)]

    def checks(self, repo, sha):
        runs, _ = self.request("GET", "/repos/%s/commits/%s/check-runs?per_page=100" % (repo, sha))
        status, _ = self.request("GET", "/repos/%s/commits/%s/status" % (repo, sha))
        # A commit with no legacy statuses reports "pending"; only failure counts.
        return check_state(runs.get("check_runs", []), status.get("state"))

    def ensure_label(self):
        try:
            self.request(
                "POST",
                "/repos/%s/labels" % SUMMARY_REPO,
                {"name": LABEL, "color": "1d76db", "description": "Weekly Renovate digest"},
            )
        except urllib.error.HTTPError as err:
            if err.code != 422:  # already exists
                raise

    def find_issue(self):
        issues = []
        for page in self.pages("/repos/%s/issues?state=all&labels=%s&per_page=100" % (SUMMARY_REPO, LABEL)):
            issues += page
        return summary_issue(issues)

    def create_issue(self, body):
        issue, _ = self.request(
            "POST",
            "/repos/%s/issues" % SUMMARY_REPO,
            {"title": TITLE, "body": body, "labels": [LABEL], "assignees": [ASSIGNEE]},
        )
        return issue

    def update_issue(self, number, body):
        self.request(
            "PATCH", "/repos/%s/issues/%d" % (SUMMARY_REPO, number), {"body": body, "state": "open"}
        )

    def comments(self, number):
        comments = []
        for page in self.pages("/repos/%s/issues/%d/comments?per_page=100" % (SUMMARY_REPO, number)):
            comments += page
        return comments

    def add_comment(self, number, body):
        self.request("POST", "/repos/%s/issues/%d/comments" % (SUMMARY_REPO, number), {"body": body})

    def delete_comment(self, comment_id):
        self.request("DELETE", "/repos/%s/issues/comments/%d" % (SUMMARY_REPO, comment_id))


def next_link(header):
    for part in header.split(","):
        if 'rel="next"' in part:
            return part[part.index("<") + 1 : part.index(">")]
    return None


def publish(gh, result, since, now):
    """Write the summary to the issue, add it to the history, drop expired history."""
    summary = render(result, since, now)
    body = summary + "\n\n" + FOOTER
    issue = gh.find_issue()
    if issue:
        gh.update_issue(issue["number"], body)
        print("updated " + issue["html_url"])
    elif is_empty(result):
        print("no Renovate activity this week; nothing posted")
        return
    else:
        gh.ensure_label()
        issue = gh.create_issue(body)
        print("created " + issue["html_url"])

    # A quiet week is not worth an email.
    if not is_empty(result):
        gh.add_comment(issue["number"], COMMENT_HEADING + now.strftime("%Y-%m-%d") + "\n\n" + summary)
    for comment in expired_comments(gh.comments(issue["number"]), now):
        gh.delete_comment(comment["id"])
        print("deleted comment from " + comment["created_at"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="/config/renovate.json")
    parser.add_argument("--token-file", default="/shared/token")
    parser.add_argument("--dry-run", action="store_true", help="print the summary, post nothing")
    args = parser.parse_args(argv)

    with open(args.config) as f:
        repos = repositories(json.load(f))
    with open(args.token_file) as f:
        gh = GitHub(f.read().strip())

    now = datetime.now(timezone.utc)
    since = now - WINDOW
    repo_prs, checks_by_url = {}, {}
    for repo in repos:
        try:
            repo_prs[repo] = gh.bot_prs(repo, since)
        except urllib.error.HTTPError as err:
            print("skipping %s: HTTP %d" % (repo, err.code), file=sys.stderr)
            continue
        for pr in repo_prs[repo]:
            if pr["state"] == "open":
                checks_by_url[pr["html_url"]] = gh.checks(repo, pr["head"]["sha"])

    result = classify(repo_prs, checks_by_url, now, since)
    if args.dry_run:
        print(TITLE + "\n\n" + render(result, since, now) + "\n\n" + FOOTER)
        return 0
    publish(gh, result, since, now)
    return 0


if __name__ == "__main__":
    sys.exit(main())
