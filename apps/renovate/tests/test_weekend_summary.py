import contextlib
import io
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "data"))

import weekend_summary as ws  # noqa: E402

NOW = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)
SINCE = NOW - ws.WINDOW
BOT = {"login": ws.BOT_LOGIN, "type": "Bot"}
HUMAN = {"login": "jcwearn", "type": "User"}
ENABLED = "🚦 **Automerge**: Enabled.\n"
DISABLED = "🚦 **Automerge**: Disabled by config. Please merge this manually.\n"


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def pr(number, state="open", user=BOT, body=ENABLED, labels=(), created=None, closed=None, merged=None):
    created = created or NOW - timedelta(hours=10)
    return {
        "number": number,
        "title": "chore(deps): update thing %d" % number,
        "html_url": "https://github.com/jcwearn/repo/pull/%d" % number,
        "state": state,
        "user": user,
        "body": body,
        "labels": [{"name": name} for name in labels],
        "created_at": iso(created),
        "closed_at": iso(closed) if closed else None,
        "merged_at": iso(merged) if merged else None,
    }


class RepositoriesTest(unittest.TestCase):
    def test_strings_and_objects(self):
        config = {"repositories": ["jcwearn/a", {"repository": "jcwearn/b", "allowedCommands": []}]}
        self.assertEqual(ws.repositories(config), ["jcwearn/a", "jcwearn/b"])

    def test_repo_config_parses(self):
        path = os.path.join(os.path.dirname(__file__), "..", "data", "renovate.json")
        import json

        with open(path) as f:
            repos = ws.repositories(json.load(f))
        self.assertIn("jcwearn/k3s-cluster", repos)
        self.assertTrue(all("/" in repo for repo in repos))


class ReasonsTest(unittest.TestCase):
    def test_automerge_enabled_passing_is_in_flight(self):
        self.assertEqual(ws.reasons(pr(1), "passing", NOW), [])

    def test_pending_checks_are_not_a_reason(self):
        self.assertEqual(ws.reasons(pr(1), "pending", NOW), [])

    def test_careful_review_and_automerge_off(self):
        why = ws.reasons(pr(1, body=DISABLED, labels=["needs-careful-review"]), "passing", NOW)
        self.assertEqual(why, ["needs careful review", "automerge off"])

    def test_missing_body_counts_as_automerge_off(self):
        self.assertEqual(ws.reasons(pr(1, body=None), "passing", NOW), ["automerge off"])

    def test_failing_and_stale(self):
        why = ws.reasons(pr(1, created=NOW - timedelta(days=12)), "failing", NOW)
        self.assertEqual(why, ["checks failing", "open 12 days"])


class CheckStateTest(unittest.TestCase):
    def test_failed_run(self):
        runs = [{"status": "completed", "conclusion": "success"}, {"status": "completed", "conclusion": "failure"}]
        self.assertEqual(ws.check_state(runs, "success"), "failing")

    def test_failed_legacy_status(self):
        self.assertEqual(ws.check_state([], "error"), "failing")

    def test_in_progress(self):
        self.assertEqual(ws.check_state([{"status": "in_progress", "conclusion": None}], "pending"), "pending")

    def test_no_legacy_statuses_reads_pending_but_passes(self):
        runs = [{"status": "completed", "conclusion": "success"}, {"status": "completed", "conclusion": "skipped"}]
        self.assertEqual(ws.check_state(runs, "pending"), "passing")


class ClassifyTest(unittest.TestCase):
    def setUp(self):
        old = NOW - timedelta(days=9)
        self.prs = {
            "jcwearn/a": [
                pr(1),
                pr(2, body=DISABLED),
                pr(3, state="closed", closed=NOW - timedelta(hours=5), merged=NOW - timedelta(hours=5)),
                pr(4, state="closed", closed=NOW - timedelta(hours=5)),
                pr(5, state="closed", created=old, closed=old, merged=old),
                pr(6, user=HUMAN),
            ],
            "jcwearn/b": [pr(7, state="closed", closed=NOW - timedelta(days=1), merged=NOW - timedelta(days=1))],
        }
        self.result = ws.classify(self.prs, {}, NOW, SINCE)

    def numbers(self, items):
        return [item[1]["number"] for item in items]

    def test_buckets(self):
        self.assertEqual(self.numbers(self.result["in_flight"]), [1])
        self.assertEqual(self.numbers(self.result["needs_you"]), [2])
        self.assertEqual([p["number"] for p in self.result["merged"]["jcwearn/a"]], [3])
        self.assertEqual([p["number"] for p in self.result["merged"]["jcwearn/b"]], [7])
        self.assertEqual([p["number"] for _, p in self.result["closed"]], [4])

    def test_merged_before_window_and_human_prs_dropped(self):
        everything = str(self.result)
        self.assertNotIn("pull/5", everything)
        self.assertNotIn("pull/6", everything)

    def test_failing_checks_move_pr_to_needs_you(self):
        result = ws.classify({"jcwearn/a": [pr(1)]}, {pr(1)["html_url"]: "failing"}, NOW, SINCE)
        self.assertEqual(self.numbers(result["needs_you"]), [1])


class RenderTest(unittest.TestCase):
    def test_sections_and_counts(self):
        prs = {
            "jcwearn/a": [
                pr(2, body=DISABLED, labels=["needs-careful-review"]),
                pr(3, state="closed", closed=NOW, merged=NOW),
            ]
        }
        body = ws.render(ws.classify(prs, {}, NOW, SINCE), SINCE, NOW)
        self.assertIn("**1** need you · **0** in flight · **1** merged · **0** closed unmerged", body)
        self.assertIn("## Needs you", body)
        self.assertIn("[a#2](https://github.com/jcwearn/repo/pull/2)", body)
        self.assertIn("_needs careful review, automerge off_", body)
        self.assertIn("<summary><b>a</b> (1)</summary>", body)
        self.assertNotIn("## In flight", body)
        self.assertNotIn("## Closed without merge", body)

    def test_empty(self):
        self.assertTrue(ws.is_empty(ws.classify({"jcwearn/a": []}, {}, NOW, SINCE)))


class FakeGitHub:
    def __init__(self, issues=(), comments=()):
        self.issues = list(issues)
        self.existing = list(comments)
        self.calls = []
        self.bodies = {}

    def find_issue(self):
        return ws.summary_issue(self.issues)

    def ensure_label(self):
        pass

    def create_issue(self, body):
        self.calls.append("create")
        self.bodies["issue"] = body
        return issue(50)

    def update_issue(self, number, body):
        self.calls.append("update %d" % number)
        self.bodies["issue"] = body

    def comments(self, number):
        return self.existing

    def add_comment(self, number, body):
        self.calls.append("comment %d" % number)
        self.bodies["comment"] = body

    def delete_comment(self, comment_id):
        self.calls.append("delete %d" % comment_id)


def issue(number, title=ws.TITLE, user=BOT, state="open"):
    url = "https://github.com/jcwearn/repo/issues/%d" % number
    return {"number": number, "title": title, "user": user, "state": state, "html_url": url}


def comment(comment_id, age, user=BOT, body=ws.COMMENT_HEADING + "2026-10-01"):
    return {"id": comment_id, "user": user, "body": body, "created_at": iso(NOW - age)}


class SummaryIssueTest(unittest.TestCase):
    def test_skips_dated_and_human_issues(self):
        issues = [issue(3, title=ws.TITLE + " — 2026-12-27"), issue(2, user=HUMAN), issue(1)]
        self.assertEqual(ws.summary_issue(issues)["number"], 1)
        self.assertIsNone(ws.summary_issue(issues[:2]))

    def test_closed_issue_is_found_and_reopened(self):
        requests = []

        class Recorder(ws.GitHub):
            def request(self, method, path, body=None):
                requests.append((method, path, body))
                return [issue(7, state="closed")], ""

        gh = Recorder("token")
        found = gh.find_issue()
        gh.update_issue(found["number"], "new")
        self.assertIn("state=all", requests[0][1])
        self.assertEqual(requests[1][0], "PATCH")
        self.assertTrue(requests[1][1].endswith("/issues/7"))
        self.assertEqual(requests[1][2], {"body": "new", "state": "open"})


class PublishTest(unittest.TestCase):
    def setUp(self):
        self.active = ws.classify({"jcwearn/a": [pr(1)]}, {}, NOW, SINCE)
        self.quiet = ws.classify({"jcwearn/a": []}, {}, NOW, SINCE)

    def publish(self, gh, result):
        with contextlib.redirect_stdout(io.StringIO()):
            ws.publish(gh, result, SINCE, NOW)

    def test_first_run_creates(self):
        gh = FakeGitHub()
        self.publish(gh, self.active)
        self.assertEqual(gh.calls, ["create", "comment 50"])

    def test_later_run_updates_and_comments(self):
        gh = FakeGitHub([issue(7)])
        self.publish(gh, self.active)
        self.assertEqual(gh.calls, ["update 7", "comment 7"])
        self.assertIn("pull/1", gh.bodies["issue"])
        self.assertIn(ws.FOOTER, gh.bodies["issue"])
        self.assertTrue(gh.bodies["comment"].startswith("## Week ending 2026-12-20\n\n"))
        self.assertIn("pull/1", gh.bodies["comment"])
        self.assertNotIn(ws.FOOTER, gh.bodies["comment"])

    def test_quiet_week_updates_without_comment(self):
        gh = FakeGitHub([issue(7)])
        self.publish(gh, self.quiet)
        self.assertEqual(gh.calls, ["update 7"])
        self.assertIn("No Renovate activity this week.", gh.bodies["issue"])

    def test_quiet_first_run_posts_nothing(self):
        gh = FakeGitHub()
        self.publish(gh, self.quiet)
        self.assertEqual(gh.calls, [])

    def test_prunes_only_expired_bot_summaries(self):
        old = ws.HISTORY + timedelta(days=1)
        gh = FakeGitHub(
            [issue(7)],
            [
                comment(1, old),
                comment(2, old, user=HUMAN),
                comment(3, old, body="something else"),
                comment(4, ws.HISTORY - timedelta(days=1)),
            ],
        )
        self.publish(gh, self.active)
        self.assertEqual(gh.calls, ["update 7", "comment 7", "delete 1"])


class NextLinkTest(unittest.TestCase):
    def test_next(self):
        header = '<https://api.github.com/x?page=2>; rel="next", <https://api.github.com/x?page=5>; rel="last"'
        self.assertEqual(ws.next_link(header), "https://api.github.com/x?page=2")

    def test_none(self):
        self.assertIsNone(ws.next_link(""))


if __name__ == "__main__":
    unittest.main()
