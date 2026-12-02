"""Tests for the kata bridge. No network, no kata, no token file."""

import contextlib
import io
import json
import unittest
import zipfile
from unittest import mock

import kata_bridge as kb
from test_bridge import FakeGitHub, REPO, SHA_A, SHA_B

MERGE = "e" * 40
BODY = "\n".join(["kata: jibot-code#kc3m", "repo: canary-ops", "branch: feat",
                  "attempt: 20260921T120000Z.abcdef", "host: macct",
                  "worktree: /Users/joi/repos/canary-ops"])


def pr(number=7, merged=True, base="main", body=BODY, head=SHA_A, state="closed",
       repo=REPO):
    base_doc = {"ref": base}
    if repo is not None:
        base_doc["repo"] = {"full_name": repo}
    return {"number": number, "merged_at": "2026-09-21T12:00:00Z" if merged else None,
            "merge_commit_sha": MERGE, "base": base_doc, "body": body,
            "head": {"sha": head}, "state": state}


def captured(fn):
    """(result, stdout, stderr) of fn()."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        result = fn()
    return result, out.getvalue(), err.getvalue()


class Kata:
    """Records argv; `show` answers with a revision, `close` with a scripted rc."""

    def __init__(self, close_rcs=(0,), comment_rc=0, label_rc=0, revisions=(5, 6),
                 label_rm_rc=0, metadata=None, status="open", stderr=""):
        self.argv, self.close_rcs = [], list(close_rcs)
        self.comment_rc, self.label_rc, self.revisions = comment_rc, label_rc, list(revisions)
        self.label_rm_rc = label_rm_rc
        self.metadata, self.status, self.stderr = metadata, status, stderr

    def __call__(self, cmd):
        self.argv.append(cmd[1:])
        verb = cmd[1]

        class R:
            stdout, stderr, returncode = "", "", 0
        if verb == "show":
            # The last revision repeats once the scripted ones are spent.
            rev = self.revisions.pop(0) if len(self.revisions) > 1 else self.revisions[0]
            issue = {"revision": rev, "status": self.status}
            if self.metadata is not None:
                issue["metadata"] = self.metadata
            R.stdout = json.dumps({"issue": issue})
        elif verb == "close":
            R.returncode = self.close_rcs.pop(0)
            if R.returncode:
                R.stderr = self.stderr
        elif verb == "comment":
            R.returncode = self.comment_rc
        elif verb == "label":
            R.returncode = self.label_rm_rc if cmd[2] == "rm" else self.label_rc
        return R

    def verbs(self):
        return [a[0] for a in self.argv]


def landed_env(**kw):
    e = {"GITHUB_REPOSITORY": REPO, "GITHUB_TOKEN": "t", "KATA_BIN": "kata",
         "KATA_PROJECTS": "jibot-code",
         "BRIDGE_BEFORE": SHA_B, "BRIDGE_AFTER": MERGE}
    e.update(kw)
    return e


def landed_gh(pulls):
    return FakeGitHub({
        ("GET", "/repos/%s/compare/%s...%s" % (REPO, SHA_B, MERGE)): {"commits": [{"sha": MERGE}]},
        ("GET", "/repos/%s/commits/%s/pulls" % (REPO, MERGE)): pulls})


class Landed(unittest.TestCase):
    def test_a_merged_pull_request_closes_its_issue_with_the_landed_commit(self):
        k = Kata()
        rc = kb.main(["landed"], landed_env(), opener=landed_gh([pr()]), runner=k)
        self.assertEqual(rc, 0)
        self.assertEqual(k.verbs(), ["label", "show", "close"])
        close = k.argv[2]
        self.assertEqual(close[:3], ["close", "kc3m", "--done"])
        self.assertIn("commit:%s" % MERGE, close)
        self.assertEqual(close[close.index("--if-match") + 1], "5")
        self.assertEqual(close[close.index("--idempotency-key") + 1],
                         "repoman-canary-ops-kc3m-20260921T120000Z.abcdef-%s" % MERGE)
        self.assertEqual(close[-3:], ["--project", "jibot-code", "--agent"])

    def test_a_close_also_removes_the_pr_open_label(self):
        # kata jibot-code#x7sm: the pull request has merged, so `pr-open` is
        # no longer true. Taken off before the close, so the close's
        # --if-match revision is read after the label change.
        k = Kata()
        rc = kb.main(["landed"], landed_env(), opener=landed_gh([pr()]), runner=k)
        self.assertEqual(rc, 0)
        self.assertEqual(k.verbs(), ["label", "show", "close"])
        self.assertEqual(k.argv[0], ["label", "rm", "kc3m", "pr-open",
                                     "--project", "jibot-code", "--agent"])

    def test_a_failed_pr_open_removal_still_closes_and_fails_the_job(self):
        # A missing label exits 0 under kata's contract, so a non-zero rc is a
        # real failure: the landing is still recorded, and the job goes red so
        # the stale `pr-open` is seen.
        k = Kata(label_rm_rc=1)
        rc, out, _ = captured(lambda: kb.main(["landed"], landed_env(),
                                              opener=landed_gh([pr()]), runner=k))
        self.assertEqual(rc, 1)
        self.assertIn("failed", out)
        self.assertEqual(k.verbs(), ["label", "show", "close"])
        self.assertIn("pr-open", out)

    def test_close_false_leaves_the_labels_alone(self):
        k = Kata()
        kb.main(["landed"], landed_env(), opener=landed_gh([pr(body=BODY + "\nclose: false")]),
                runner=k)
        self.assertNotIn("label", k.verbs())

    def test_a_revision_conflict_retries_once_with_the_new_revision_and_the_same_key(self):
        k = Kata(close_rcs=(6, 0))
        rc = kb.main(["landed"], landed_env(), opener=landed_gh([pr()]), runner=k)
        self.assertEqual(rc, 0)
        self.assertEqual(k.verbs(), ["label", "show", "close", "show", "close"])
        first, second = k.argv[2], k.argv[4]
        self.assertEqual(first[first.index("--if-match") + 1], "5")
        self.assertEqual(second[second.index("--if-match") + 1], "6")
        self.assertEqual(first[first.index("--idempotency-key") + 1],
                         second[second.index("--idempotency-key") + 1])

    def test_close_false_comments_and_never_closes(self):
        k = Kata()
        kb.main(["landed"], landed_env(), opener=landed_gh([pr(body=BODY + "\nclose: false")]),
                runner=k)
        self.assertEqual(k.verbs(), ["comment"])
        self.assertIn("repoman landed %s" % MERGE, k.argv[0][3])
        self.assertIn("issue left open", k.argv[0][3])

    def test_a_merge_into_another_branch_is_not_a_landing(self):
        k = Kata()
        rc = kb.main(["landed"], landed_env(), opener=landed_gh([pr(base="feature")]), runner=k)
        self.assertEqual((rc, k.argv), (0, []))

    def test_an_unmerged_pull_request_on_the_commit_is_ignored(self):
        k = Kata()
        kb.main(["landed"], landed_env(), opener=landed_gh([pr(merged=False)]), runner=k)
        self.assertEqual(k.argv, [])

    def test_a_hostile_body_never_reaches_kata(self):
        k = Kata()
        kb.main(["landed"], landed_env(),
                opener=landed_gh([pr(body=BODY.replace("kc3m", "x; rm -rf ~"))]), runner=k)
        self.assertEqual(k.argv, [])

    def test_a_failed_close_fails_the_job(self):
        # A definite refusal (not 6, not 7) is not retried; kata is asked once
        # more, and the issue is told (kata jibot-code#m9c1). Its record names
        # no pull request, so it is not labelled.
        k = Kata(close_rcs=(1,))
        rc, out, _ = captured(lambda: kb.main(["landed"], landed_env(),
                                              opener=landed_gh([pr()]), runner=k))
        self.assertEqual(rc, 1)
        self.assertEqual(k.verbs(), ["label", "show", "close", "show", "comment", "show"])
        self.assertIn("kata did not take the close (rc 1)", k.argv[4][3])
        self.assertIn("NOT labelled", out)

    def test_a_failed_close_false_comment_is_reported(self):
        k = Kata(comment_rc=1)
        rc, out, _ = captured(lambda: kb.main(
            ["landed"], landed_env(), opener=landed_gh([pr(body=BODY + "\nclose: false")]),
            runner=k))
        self.assertEqual(rc, 1)
        self.assertEqual(k.verbs(), ["comment", "comment"])
        self.assertIn("not recorded", k.argv[1][3])
        self.assertIn("::error", out)

    # --- the kata target is bound to this repository (kata jibot-code#3vb4)
    def refused(self, env, pulls, reason):
        k = Kata()
        rc, out, _ = captured(lambda: kb.main(["landed"], env, opener=landed_gh(pulls),
                                              runner=k))
        self.assertEqual((rc, k.argv), (0, []))
        self.assertIn("skipped", out)
        self.assertIn(reason, out)

    def test_a_pull_request_from_another_repository_is_skipped(self):
        # should_close used to compare GITHUB_REPOSITORY with itself.
        self.refused(landed_env(), [pr(repo="Someone/else")], "'Someone/else'")

    def test_a_pull_request_with_no_base_repository_is_skipped(self):
        self.refused(landed_env(), [pr(repo=None)], "is not")

    def test_an_undeclared_project_is_skipped(self):
        body = BODY.replace("kata: jibot-code#kc3m", "kata: other#kc3m")
        self.refused(landed_env(), [pr(body=body)], "'other' is not in KATA_PROJECTS")

    def test_an_undeclared_project_gets_no_close_false_comment_either(self):
        body = BODY.replace("kata: jibot-code#kc3m", "kata: other#kc3m") + "\nclose: false"
        self.refused(landed_env(), [pr(body=body)], "not in KATA_PROJECTS")

    def test_an_unset_kata_projects_touches_nothing(self):
        env = landed_env()
        del env["KATA_PROJECTS"]
        self.refused(env, [pr()], "KATA_PROJECTS is not set")
        self.refused(landed_env(KATA_PROJECTS=""), [pr()], "KATA_PROJECTS is not set")

    def test_a_malformed_kata_projects_touches_nothing(self):
        for value in ("jibot-code,", "jibot-code,Bad!"):
            self.refused(landed_env(KATA_PROJECTS=value), [pr()],
                         "KATA_PROJECTS is malformed")

    def test_a_second_declared_project_is_accepted(self):
        # Passes before the fix too: it is here to catch a parser that keeps
        # only one entry.
        k = Kata()
        rc = kb.main(["landed"], landed_env(KATA_PROJECTS="nanoclaw,jibot-code"),
                     opener=landed_gh([pr()]), runner=k)
        self.assertEqual((rc, k.verbs()), (0, ["label", "show", "close"]))

    def test_both_declared_projects_are_served(self):
        other = BODY.replace("kata: jibot-code#kc3m", "kata: nanoclaw#aaaa")
        k = Kata(close_rcs=(0, 0))
        rc = kb.main(["landed"], landed_env(KATA_PROJECTS="nanoclaw,jibot-code"),
                     opener=landed_gh([pr(number=7, body=other), pr(number=8)]), runner=k)
        self.assertEqual((rc, k.verbs()),
                         (0, ["label", "show", "close", "label", "show", "close"]))
        projects = [a[a.index("--project") + 1] for a in k.argv]
        self.assertEqual(projects, ["nanoclaw"] * 3 + ["jibot-code"] * 3)
        self.assertEqual(k.argv[2][1], "aaaa")
        self.assertEqual(k.argv[5][1], "kc3m")


# --- kata jibot-code#m9c1, ported by jibot-code#zr7w: the landing of
# 2026-12-02 the bridge failed to record, replayed from its run's inputs.
NANOCLAW = "ito-works/nanoclaw-private"
JBZ_BEFORE = "a6914311b6979838d192f73cb9405295b1bbd220"
JBZ_MERGE = "272528ac148ccb61b3df2ea01fb91b70c6f9983b"
JBZ_HEAD = "bde81d94da354d85209fb4c402df2ad42969551e"
JBZ_BODY = "\n".join([
    "Landing handoff for nanoclaw/0jbz-nanoclaw-fork-email-channel-trusts-the-f.", "",
    "kata: jibot-code#0jbz", "repo: nanoclaw",
    "branch: 0jbz-nanoclaw-fork-email-channel-trusts-the-f",
    "attempt: 20261202T000424Z.dc170f", "host: azbdmini",
    "worktree: /Users/joi/repos/.worktrees/0jbz-nanoclaw-fork-email-channel-trusts-the-f",
    "dispatch_id: azbdmini-1796169335-58385", "close: true"])
JBZ_RECORD = {"pr": {"url": "https://github.com/%s/pull/39" % NANOCLAW, "repo": "nanoclaw",
                     "branch": "0jbz-nanoclaw-fork-email-channel-trusts-the-f",
                     "head": JBZ_HEAD, "attempt": "20261202T000424Z.dc170f"}}


def nc_pr(number=39, body=JBZ_BODY, head=JBZ_HEAD, merge=JBZ_MERGE):
    return {"number": number, "merged_at": "2026-12-02T00:12:15Z",
            "merge_commit_sha": merge,
            "base": {"ref": "main", "repo": {"full_name": NANOCLAW}},
            "body": body, "head": {"sha": head}, "state": "closed",
            "html_url": "https://github.com/%s/pull/%d" % (NANOCLAW, number)}


def nc_env(**kw):
    e = {"GITHUB_REPOSITORY": NANOCLAW, "GITHUB_TOKEN": "t", "KATA_BIN": "kata",
         "KATA_PROJECTS": "jibot-code", "BRIDGE_BEFORE": JBZ_BEFORE,
         "BRIDGE_AFTER": JBZ_MERGE, "BRIDGE_SELF_RUN_ID": "46776793769",
         "BRIDGE_SELF_RUN_ATTEMPT": "1"}
    e.update(kw)
    return e


def nc_gh(pulls):
    return FakeGitHub({
        ("GET", "/repos/%s/compare/%s...%s" % (NANOCLAW, JBZ_BEFORE, JBZ_MERGE)):
            {"commits": [{"sha": JBZ_MERGE}]},
        ("GET", "/repos/%s/commits/%s/pulls" % (NANOCLAW, JBZ_MERGE)): pulls})


class Replay0jbz(unittest.TestCase):
    """Run 46776793769: PR 39, `kata close` exited 7 (a transport failure:
    kata's 5 s default budget against a remote daemon), and jibot-code#0jbz
    stayed open until it was closed by hand."""

    def run_it(self, k, pulls=None):
        naps = []
        rc, out, err = captured(lambda: kb.main(
            ["landed"], nc_env(), opener=nc_gh(pulls or [nc_pr()]),
            runner=k, sleep=naps.append))
        return rc, out, err, naps

    def test_a_close_lost_in_transport_is_sent_again_verbatim_and_closes(self):
        k = Kata(close_rcs=(7, 0),
                 stderr="kata: selected daemon timed out while reading response headers")
        rc, out, err, naps = self.run_it(k)
        self.assertEqual(rc, 0)
        self.assertEqual(k.verbs(), ["label", "show", "close", "close"])
        # The SAME request: kata fingerprints the key with it, so a replay of
        # a close that did land returns that close.
        self.assertEqual(k.argv[2], k.argv[3])
        close = k.argv[2]
        self.assertEqual(close[1], "0jbz")
        self.assertIn("commit:%s" % JBZ_MERGE, close)
        self.assertEqual(close[close.index("--idempotency-key") + 1],
                         "repoman-nanoclaw-0jbz-20261202T000424Z.dc170f-%s" % JBZ_MERGE)
        self.assertEqual(naps, [kb.TRANSPORT_RETRY_S])
        self.assertIn("timed out while reading response headers", err)
        self.assertIn("#39 closed", out)

    def test_a_daemon_that_stays_down_leaves_the_comment_and_the_label(self):
        k = Kata(close_rcs=(7, 7, 7), metadata=JBZ_RECORD)
        rc, out, _err, naps = self.run_it(k)
        self.assertEqual(rc, 1)
        # After the last failure kata is asked once more whether it closed;
        # the comment goes first, then the record is read, then the label.
        self.assertEqual(k.verbs(), ["label", "show", "close", "close", "close",
                                     "show", "comment", "show", "label"])
        self.assertEqual(len(naps), kb.TRANSPORT_RETRIES)
        comment = k.argv[6]
        self.assertEqual(comment[1], "0jbz")
        text = comment[3]
        self.assertIn("pull request #39 merged as %s, not recorded" % JBZ_MERGE, text)
        self.assertIn("rc 7, the daemon was unreachable", text)
        self.assertIn("gh run rerun 46776793769 -R ito-works/nanoclaw-private --failed", text)
        self.assertIn("https://github.com/ito-works/nanoclaw-private/actions/runs/46776793769",
                      text)
        self.assertEqual(comment[comment.index("--idempotency-key") + 1],
                         "kata-bridge-unrecorded-ito-works-nanoclaw-private-39-%s-46776793769-1"
                         % JBZ_MERGE)
        self.assertEqual(k.argv[8][:4], ["label", "add", "0jbz", "needs-review"])
        self.assertIn("told jibot-code#0jbz its landing was not recorded", out)

    def test_an_issue_that_does_not_record_this_pull_request_is_told_but_not_labelled(self):
        # A body pointed at an unrelated issue cannot put `needs-review`, which
        # dispatch refuses, on it.
        for metadata in (None, {"pr": dict(JBZ_RECORD["pr"],
                                           url="https://github.com/%s/pull/9" % NANOCLAW)}):
            k = Kata(close_rcs=(7, 7, 7), metadata=metadata)
            rc, out, _err, _naps = self.run_it(k)
            self.assertEqual(rc, 1)
            self.assertEqual(k.verbs()[-3:], ["show", "comment", "show"])
            self.assertIn("NOT labelled", out)
            self.assertIn("::error title=kata-bridge: landing not recorded::", out)

    def test_a_transport_failure_then_a_stale_revision_rereads_once_with_the_same_key(self):
        k = Kata(close_rcs=(7, 6, 0))
        rc, _out, _err, _naps = self.run_it(k)
        self.assertEqual(rc, 0)
        self.assertEqual(k.verbs(), ["label", "show", "close", "close", "show", "close"])
        first, last = k.argv[2], k.argv[5]
        self.assertEqual(first[first.index("--if-match") + 1], "5")
        self.assertEqual(last[last.index("--if-match") + 1], "6")
        self.assertEqual(first[first.index("--idempotency-key") + 1],
                         last[last.index("--idempotency-key") + 1])

    def test_a_redrive_after_a_close_by_hand_is_not_a_failure(self):
        # 0jbz was closed by hand on 2026-12-02; re-running the run is safe.
        k = Kata(status="closed")
        rc, out, _err, _naps = self.run_it(k)
        self.assertEqual((rc, k.verbs()), (0, ["label", "show"]))
        self.assertIn("already closed", out)

    def test_a_comment_kata_cannot_take_goes_on_the_run_as_an_error(self):
        k = Kata(close_rcs=(7, 7, 7), comment_rc=7, metadata=JBZ_RECORD)
        rc, out, _err, _naps = self.run_it(k)
        self.assertEqual(rc, 1)
        self.assertNotIn("label", k.verbs()[6:])
        self.assertIn("::error title=kata-bridge: landing not recorded::", out)
        self.assertIn("gh run rerun 46776793769", out)

    def test_a_failed_pr_open_removal_after_a_close_is_not_unrecorded(self):
        k = Kata(label_rm_rc=1)
        rc, _out, _err, _naps = self.run_it(k)
        self.assertEqual((rc, k.verbs()), (1, ["label", "show", "close"]))

    def test_without_the_run_id_the_comment_still_says_how_to_redrive(self):
        k = Kata(close_rcs=(7, 7, 7), metadata=JBZ_RECORD)
        env = nc_env()
        del env["BRIDGE_SELF_RUN_ID"]
        rc, _out, _ = captured(lambda: kb.main(
            ["landed"], env, opener=nc_gh([nc_pr()]), runner=k, sleep=lambda s: None))
        self.assertEqual(rc, 1)
        comment = [a for a in k.argv if a[0] == "comment"][0]
        self.assertIn("Re-run the kata-bridge push run for this merge.", comment[3])
        self.assertEqual(comment[comment.index("--idempotency-key") + 1],
                         "kata-bridge-unrecorded-ito-works-nanoclaw-private-39-%s-0-1"
                         % JBZ_MERGE)


class UnrecordedEdges(unittest.TestCase):
    """The m9c1 review findings, carried over with the port."""

    def run_it(self, runner, pulls=None, **env_kw):
        return captured(lambda: kb.main(
            ["landed"], nc_env(**env_kw), opener=nc_gh(pulls or [nc_pr()]),
            runner=runner, sleep=lambda s: None))

    def test_kata_output_cannot_write_a_workflow_command_into_the_log(self):
        evil = "::error::forged ##[stop-commands]tok\n::warning::second"
        k = Kata(close_rcs=(1,), stderr=evil,
                 metadata={"pr": {"url": evil, "head": JBZ_HEAD}})
        rc, out, err = self.run_it(k)
        self.assertEqual(rc, 1)
        prefix = "::error title=kata-bridge: landing not recorded::"
        for line in (out + err).splitlines():
            self.assertNotIn("##[", line)
            if line.startswith("::"):
                self.assertTrue(line.startswith(prefix), line)
                self.assertNotIn("::error::", line[len(prefix):])
        self.assertIn("forged", err)  # said, but defused

    def test_a_kata_binary_that_cannot_start_is_reported_on_the_run(self):
        with mock.patch.object(kb.subprocess, "run", side_effect=FileNotFoundError("kata")):
            rc, out, err = captured(lambda: kb.landed(
                nc_env(), opener=nc_gh([nc_pr()]), sleep=lambda s: None))
        self.assertEqual(rc, 1)
        self.assertIn("could not start kata: FileNotFoundError", err)
        self.assertIn("::error title=kata-bridge: landing not recorded::", out)

    def test_a_close_whose_replies_were_all_lost_but_which_landed_is_recorded(self):
        k = Kata(close_rcs=(7, 7, 7))
        statuses = iter(["open", "closed"])
        real = k.__call__

        def runner(cmd):
            if cmd[1] == "show":
                k.status = next(statuses)
            return real(cmd)
        rc, out, _ = self.run_it(runner)
        self.assertEqual(rc, 0)
        self.assertNotIn("comment", k.verbs())
        self.assertIn("kata shows it closed", out)

    def test_past_the_budget_no_retry_is_spent(self):
        k = Kata(close_rcs=(7,))
        clock = iter([0, 0, kb.LANDED_BUDGET_S, kb.LANDED_BUDGET_S + 1, kb.LANDED_BUDGET_S + 2])
        with mock.patch.object(kb, "_now", lambda: next(clock, kb.LANDED_BUDGET_S + 9)):
            rc, _out, _ = self.run_it(k)
        self.assertEqual(rc, 1)
        self.assertEqual(k.verbs().count("close"), 1)

    def test_a_pull_request_reached_after_the_budget_is_annotated_not_attempted(self):
        k = Kata()
        with mock.patch.object(kb, "_now", side_effect=[0, kb.LANDED_BUDGET_S]):
            rc, out, _ = self.run_it(k)
        self.assertEqual((rc, k.argv), (1, []))
        self.assertIn("out of time", out)
        self.assertIn("::error", out)

    def test_slow_kata_across_two_pull_requests_ends_inside_the_job_limit(self):
        # Every kata call takes the full 30 s and every close is lost. No kata
        # call may START after KATA_STOP_S, the pull request not reached gets
        # its annotation, and the last call ends inside the 600 s job limit.
        second = nc_pr(number=40, body=JBZ_BODY.replace("0jbz", "zzzz"), head=SHA_B)
        clock = [0.0]
        starts = []
        k = Kata(close_rcs=(7,) * 20, revisions=tuple(range(5, 40)), metadata=JBZ_RECORD)

        def slow(cmd):
            starts.append(clock[0])
            clock[0] += 30
            return k(cmd)

        def nap(seconds):
            clock[0] += seconds
        with mock.patch.object(kb, "_now", lambda: clock[0]):
            rc, out, _ = captured(lambda: kb.main(
                ["landed"], nc_env(), opener=nc_gh([nc_pr(), second]),
                runner=slow, sleep=nap))
        self.assertEqual(rc, 1)
        self.assertTrue(all(t < kb.KATA_STOP_S for t in starts), starts)
        self.assertLess(clock[0], 600)
        for ref, number in (("0jbz", 39), ("zzzz", 40)):
            self.assertTrue("told jibot-code#%s" % ref in out
                            or ("::error" in out and "#%d merged" % number in out), out)
        self.assertIsNone(kb._kata_stop)

    def test_kata_calls_stop_at_the_hard_stop_and_the_landing_is_annotated(self):
        clock = [kb.KATA_STOP_S - 31.0]
        k = Kata(close_rcs=(7,) * 5)

        def slow(cmd):
            clock[0] += 30
            return k(cmd)
        # The landing path starts at 0 and is admitted; the clock then jumps.
        times = iter([0.0, 0.0])
        with mock.patch.object(kb, "_now", lambda: next(times, clock[0])):
            rc, out, err = self.run_it(slow)
        self.assertEqual(rc, 1)
        # The label rm starts at STOP-31 and the show at STOP-1; the close,
        # at STOP+29, is never sent, and neither is the comment.
        self.assertEqual(k.verbs(), ["label", "show"])
        self.assertIn("not sent: the job is out of time", err)
        self.assertIn("::error", out)

    def test_an_exception_inside_land_one_still_serves_the_next_pull_request(self):
        second = nc_pr(number=40, body=JBZ_BODY.replace("0jbz", "zzzz"), head=SHA_B)
        k = Kata(revisions=(5, 6, 7, 8))
        real = kb.land_one
        calls = []

        def flaky(pr, *a, **kw):
            calls.append(pr["number"])
            if pr["number"] == 39:
                raise ValueError("boom")
            return real(pr, *a, **kw)
        with mock.patch.object(kb, "land_one", flaky):
            rc, out, _ = self.run_it(k, pulls=[nc_pr(), second])
        self.assertEqual(rc, 1)
        self.assertEqual(calls, [39, 40])
        self.assertIn("#40 closed", out)
        self.assertIn("the bridge failed: ValueError", k.argv[0][3])

    def test_an_undeclared_project_is_never_commented_on_even_after_an_exception(self):
        body = JBZ_BODY.replace("kata: jibot-code#0jbz", "kata: other#0jbz")
        k = Kata()
        with mock.patch.object(kb, "land_one", side_effect=KeyError("x")):
            rc, out, _ = self.run_it(k, pulls=[nc_pr(body=body)])
        self.assertEqual((rc, k.argv), (1, []))
        self.assertIn("::error", out)

    def test_a_pull_request_from_another_repository_is_never_commented_on(self):
        foreign = nc_pr()
        foreign["base"]["repo"]["full_name"] = "Someone/else"
        k = Kata()
        with mock.patch.object(kb, "land_one", side_effect=ValueError("x")):
            rc, out, _ = self.run_it(k, pulls=[foreign])
        self.assertEqual((rc, k.argv), (1, []))
        self.assertIn("::error", out)


class KataTimeout(unittest.TestCase):
    def test_main_gives_kata_a_budget_longer_than_its_5s_default(self):
        with mock.patch.dict(kb.os.environ, {}, clear=False):
            kb.os.environ.pop("KATA_HTTP_TIMEOUT", None)
            kb.main(["nonsense"], landed_env(), runner=Kata())
            self.assertEqual(kb.os.environ["KATA_HTTP_TIMEOUT"], "30s")

    def test_an_operators_setting_is_kept(self):
        with mock.patch.dict(kb.os.environ, {"KATA_HTTP_TIMEOUT": "90s"}):
            kb.main(["nonsense"], landed_env(), runner=Kata())
            self.assertEqual(kb.os.environ["KATA_HTTP_TIMEOUT"], "90s")


def artifact_zip(text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("gate-outcome", text)
    return buf.getvalue()


def outcome_env(**kw):
    e = {"GITHUB_REPOSITORY": REPO, "GITHUB_TOKEN": "t", "KATA_BIN": "kata",
         "KATA_PROJECTS": "jibot-code",
         "BRIDGE_RUN_ID": "42", "BRIDGE_RUN_CONCLUSION": "failure",
         "BRIDGE_RUN_ATTEMPT": "1",
         "BRIDGE_RUN_EVENT": "pull_request", "BRIDGE_RUN_HEAD_SHA": SHA_A,
         "BRIDGE_RUN_URL": "https://github.test/run/42"}
    e.update(kw)
    return e


def outcome_gh(open_pr, artifacts=True, latest_attempt=1, n_artifacts=1):
    return FakeGitHub({
        # Routed BEFORE the bare run lookup: FakeGitHub matches by prefix.
        ("GET", "/repos/%s/actions/runs/42/artifacts" % REPO): {"artifacts": (
            [{"name": "gate-outcome", "expired": False,
              "archive_download_url": "https://x/zip/%d" % i}
             for i in range(n_artifacts)] if artifacts else [])},
        ("GET", "/repos/%s/actions/runs/42" % REPO): {"run_attempt": latest_attempt},
        ("GET", "/repos/%s/commits/%s/pulls" % (REPO, SHA_A)): [open_pr],
        ("GET", "/repos/%s/pulls/7" % REPO): open_pr})


def verdict_text(outcome, run_id="42", run_attempt="1"):
    return "outcome=%s\nrun_id=%s\nrun_attempt=%s\nhead_sha=%s\n" % (
        outcome, run_id, run_attempt, SHA_A)


OPEN = pr(merged=False, state="open")


class Outcome(unittest.TestCase):
    def run_outcome(self, text, k=None, env=None, artifacts=True, open_pr=OPEN,
                    latest_attempt=1, texts=None):
        """`text` is an outcome word, expanded to a full artifact for run 42
        attempt 1; pass `texts` for raw artifact bodies, one per artifact."""
        k = k or Kata()
        bodies = texts if texts is not None else [verdict_text(text) if text else ""]
        by_url = {"https://x/zip/%d" % i: b for i, b in enumerate(bodies)}
        rc = kb.main(["outcome"], env or outcome_env(),
                     opener=outcome_gh(open_pr, artifacts, latest_attempt, len(bodies)),
                     runner=k, fetch=lambda url, tok: artifact_zip(by_url[url]))
        return rc, k

    def test_a_failed_gate_comments_first_then_labels(self):
        rc, k = self.run_outcome("failed")
        self.assertEqual(rc, 0)
        self.assertEqual(k.verbs(), ["comment", "label", "label"])
        body = k.argv[0][3]
        self.assertTrue(body.startswith(
            "repoman bounced (attempt 20260921T120000Z.abcdef): gate failed"), body)
        self.assertIn("https://github.test/run/42", body)
        self.assertEqual(k.argv[1][:4], ["label", "add", "kc3m", "merge-blocked"])

    def test_a_bounce_removes_the_deferred_label(self):
        # gate_outcome plans labels_rm for a bounce; it used to be dropped,
        # leaving queue:deferred next to merge-blocked.
        rc, k = self.run_outcome("failed")
        self.assertEqual(rc, 0)
        self.assertEqual(k.argv[2][:4], ["label", "rm", "kc3m", "queue:deferred"])
        self.assertEqual(k.argv[2][-3:], ["--project", "jibot-code", "--agent"])

    def test_a_failed_label_removal_fails_the_job(self):
        k = Kata(label_rm_rc=1)
        (rc, k), _, err = captured(lambda: self.run_outcome("failed", k=k))
        self.assertEqual((rc, k.verbs()), (1, ["comment", "label", "label"]))
        self.assertIn("label rm queue:deferred failed", err)

    # --- the kata target is bound to this repository (kata jibot-code#3vb4)
    def refused(self, reason, env=None, open_pr=OPEN):
        (rc, k), out, _ = captured(lambda: self.run_outcome(
            "failed", env=env or outcome_env(), open_pr=open_pr))
        self.assertEqual((rc, k.argv), (0, []))
        self.assertIn("skipped", out)
        self.assertIn(reason, out)

    def test_an_undeclared_project_is_not_bounced(self):
        body = BODY.replace("kata: jibot-code#kc3m", "kata: other#kc3m")
        self.refused("'other' is not in KATA_PROJECTS",
                     open_pr=pr(merged=False, state="open", body=body))

    def test_a_pull_request_from_another_repository_is_not_bounced(self):
        self.refused("'Someone/else'",
                     open_pr=pr(merged=False, state="open", repo="Someone/else"))

    def test_an_unset_or_empty_kata_projects_bounces_nobody(self):
        env = outcome_env()
        del env["KATA_PROJECTS"]
        self.refused("KATA_PROJECTS is not set", env=env)
        self.refused("KATA_PROJECTS is not set", env=outcome_env(KATA_PROJECTS=""))

    def test_a_malformed_kata_projects_bounces_nobody(self):
        self.refused("KATA_PROJECTS is malformed",
                     env=outcome_env(KATA_PROJECTS="jibot-code,,x"))

    def test_a_comment_that_fails_means_no_label(self):
        rc, k = self.run_outcome("failed", k=Kata(comment_rc=1))
        self.assertEqual(rc, 1)
        self.assertEqual(k.verbs(), ["comment"])

    def test_a_deferred_gate_never_touches_kata(self):
        rc, k = self.run_outcome("deferred")
        self.assertEqual((rc, k.argv), (0, []))

    def test_a_cancelled_run_never_bounces_even_with_a_failed_artifact(self):
        rc, k = self.run_outcome("failed",
                                 env=outcome_env(BRIDGE_RUN_CONCLUSION="cancelled"))
        self.assertEqual((rc, k.argv), (0, []))

    def test_no_artifact_is_infrastructure_not_a_bounce(self):
        rc, k = self.run_outcome(None, artifacts=False)
        self.assertEqual((rc, k.argv), (0, []))

    def test_a_verdict_for_a_head_the_pull_request_has_left_is_dropped(self):
        moved = pr(merged=False, state="open", head=SHA_B)
        rc, k = self.run_outcome("failed", open_pr=moved)
        self.assertEqual((rc, k.argv), (0, []))

    def test_a_passing_gate_reads_nothing(self):
        k = Kata()
        rc = kb.main(["outcome"], outcome_env(BRIDGE_RUN_CONCLUSION="success"),
                     opener=FakeGitHub({}), runner=k)
        self.assertEqual((rc, k.argv), (0, []))

    def test_a_merge_group_failure_is_never_bounced_from_the_outcome_path(self):
        # Nothing immutable ties a merge-group run to the submission the body
        # names now, so a repaired re-submission could inherit the old failure.
        # The dequeue path, which has the event's head, tells the producer.
        for word in ("failed", "deferred", None):
            env = outcome_env(BRIDGE_RUN_EVENT="merge_group", BRIDGE_RUN_HEAD_SHA="f" * 40,
                              BRIDGE_RUN_BRANCH="gh-readonly-queue/main/pr-7-" + "d" * 40)
            rc, k = self.run_outcome(word, env=env)
            self.assertEqual((rc, k.argv), (0, []), word)

    # --- a verdict is bound to ITS run attempt and to the CURRENT submission
    def test_a_rerun_that_uploaded_nothing_does_not_inherit_the_old_attempts_failure(self):
        # Attempt 2 died in checkout; attempt 1's artifact is still on the run.
        rc, k = self.run_outcome(None, texts=[verdict_text("failed", run_attempt="1")],
                                 env=outcome_env(BRIDGE_RUN_ATTEMPT="2"), latest_attempt=2)
        self.assertEqual((rc, k.argv), (0, []))

    def test_the_artifact_of_this_attempt_is_found_among_older_ones(self):
        rc, k = self.run_outcome(None, texts=[verdict_text("passed", run_attempt="1"),
                                              verdict_text("failed", run_attempt="2")],
                                 env=outcome_env(BRIDGE_RUN_ATTEMPT="2"), latest_attempt=2)
        self.assertEqual(k.verbs(), ["comment", "label", "label"])

    def test_an_artifact_from_another_run_is_not_a_verdict(self):
        rc, k = self.run_outcome(None, texts=[verdict_text("failed", run_id="41")])
        self.assertEqual((rc, k.argv), (0, []))

    def test_a_superseded_run_attempt_is_dropped(self):
        rc, k = self.run_outcome("failed", latest_attempt=2)
        self.assertEqual((rc, k.argv), (0, []))

class ArtifactDownload(unittest.TestCase):
    """The real downloader, with the transport mocked. GitHub answers an
    artifact download with a redirect to blob storage: the GitHub token must go
    to GitHub and must NOT follow the redirect to the other host."""

    def setUp(self):
        self.first, self.second = [], []
        self._build, self._urlopen = kb.urllib.request.build_opener, kb.urllib.request.urlopen

        class Opener:
            def __init__(opener_self, handlers):
                opener_self.handlers = handlers

            def open(opener_self, req, timeout=None):
                self.first.append((req.full_url, dict(req.header_items()), opener_self.handlers))
                raise self.first_reply

        def urlopen(target, timeout=None):
            self.second.append(target)
            return io.BytesIO(b"ZIPBYTES")
        kb.urllib.request.build_opener = lambda *handlers: Opener(handlers)
        kb.urllib.request.urlopen = urlopen

    def tearDown(self):
        kb.urllib.request.build_opener, kb.urllib.request.urlopen = self._build, self._urlopen

    def redirect(self, code=302, location="https://blob.example/artifact.zip?sig=abc"):
        import email.message
        headers = email.message.Message()
        if location:
            headers["Location"] = location
        return kb.urllib.error.HTTPError("https://api.github.com/x", code, "Found", headers, None)

    def test_the_token_goes_to_github_and_not_to_the_redirect_target(self):
        self.first_reply = self.redirect()
        self.assertEqual(kb._download("https://api.github.com/x", "SECRET-TOKEN"), b"ZIPBYTES")
        (url, headers, handlers), = self.first
        self.assertEqual(headers.get("Authorization"), "Bearer SECRET-TOKEN")
        # The opener must not follow redirects by itself: urllib would carry
        # the Authorization header along to the new host.
        self.assertIn(kb._NoRedirect, handlers)
        # The second request is a bare URL: no Request object, so no headers
        # of ours at all, and certainly not the token.
        self.assertEqual(self.second, ["https://blob.example/artifact.zip?sig=abc"])
        self.assertNotIn("SECRET-TOKEN", repr(self.second))

    def test_the_redirect_handler_really_refuses_to_follow(self):
        self.assertIsNone(kb._NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://x"))

    def test_an_error_that_is_not_a_redirect_is_a_bridge_error(self):
        for reply in (self.redirect(code=403), self.redirect(code=302, location=None)):
            self.first_reply = reply
            with self.assertRaises(kb.BridgeError):
                kb._download("https://api.github.com/x", "SECRET-TOKEN")
        self.assertEqual(self.second, [])


class Dequeued(unittest.TestCase):
    def run_dq(self, reason, the_pr=OPEN, k=None, event_head=SHA_A, **env_kw):
        k = k or Kata()
        env = {"GITHUB_REPOSITORY": REPO, "GITHUB_TOKEN": "t", "KATA_BIN": "kata",
               "KATA_PROJECTS": "jibot-code",
               "BRIDGE_PR_NUMBER": "7", "BRIDGE_DEQUEUE_REASON": reason,
               "BRIDGE_PR_HEAD_SHA": event_head}
        env.update(env_kw)
        for key in [key for key, v in env.items() if v is None]:
            del env[key]
        gh_ = FakeGitHub({("GET", "/repos/%s/pulls/7" % REPO): the_pr})
        return kb.main(["dequeued"], env, opener=gh_, runner=k), k

    def test_a_ci_failure_is_said_but_never_labelled(self):
        # It may be a gate that could not run. jp90: that never bounces.
        rc, k = self.run_dq("CI_FAILURE")
        self.assertEqual(rc, 0)
        self.assertEqual(k.verbs(), ["comment"])
        body = k.argv[0][3]
        self.assertTrue(body.startswith("repoman queue: pull request #7 left the merge queue"), body)
        self.assertNotIn("repoman bounced", body)
        self.assertIn("merge group", body)
        self.assertIn("CI_FAILURE", body)

    def test_a_conflict_bounces_comment_first_then_label(self):
        rc, k = self.run_dq("MERGE_CONFLICT")
        self.assertEqual((rc, k.verbs()), (0, ["comment", "label", "label"]))
        self.assertTrue(k.argv[0][3].startswith(
            "repoman bounced (attempt 20260921T120000Z.abcdef): removed from the merge queue"))
        self.assertEqual(k.argv[1][:4], ["label", "add", "kc3m", "merge-blocked"])
        self.assertEqual(k.argv[2][:4], ["label", "rm", "kc3m", "queue:deferred"])

    def test_a_conflict_whose_label_removal_fails_fails_the_job(self):
        (rc, k), _, err = captured(lambda: self.run_dq("MERGE_CONFLICT",
                                                       k=Kata(label_rm_rc=1)))
        self.assertEqual((rc, k.verbs()), (1, ["comment", "label", "label"]))
        self.assertIn("label rm queue:deferred failed", err)

    # --- the kata target is bound to this repository (kata jibot-code#3vb4)
    def refused(self, reason, the_pr=OPEN, **env_kw):
        (rc, k), out, _ = captured(lambda: self.run_dq("MERGE_CONFLICT", the_pr=the_pr,
                                                       **env_kw))
        self.assertEqual((rc, k.argv), (0, []))
        self.assertIn("skipped", out)
        self.assertIn(reason, out)

    def test_an_undeclared_project_is_not_told(self):
        body = BODY.replace("kata: jibot-code#kc3m", "kata: other#kc3m")
        self.refused("'other' is not in KATA_PROJECTS",
                     the_pr=pr(merged=False, state="open", body=body))

    def test_an_unset_kata_projects_tells_nobody(self):
        self.refused("KATA_PROJECTS is not set", KATA_PROJECTS=None)
        self.refused("KATA_PROJECTS is not set", KATA_PROJECTS="")

    def test_a_malformed_kata_projects_tells_nobody(self):
        self.refused("KATA_PROJECTS is malformed", KATA_PROJECTS="jibot-code,Bad!")

    def test_a_pull_request_from_another_repository_is_not_told(self):
        self.refused("'Someone/else'",
                     the_pr=pr(merged=False, state="open", repo="Someone/else"))

    def test_a_conflict_whose_comment_fails_is_not_labelled(self):
        rc, k = self.run_dq("MERGE_CONFLICT", k=Kata(comment_rc=1))
        self.assertEqual((rc, k.verbs()), (1, ["comment"]))

    def test_a_conflict_whose_label_fails_fails_the_job_after_the_comment(self):
        rc, k = self.run_dq("MERGE_CONFLICT", k=Kata(label_rc=1))
        self.assertEqual((rc, k.verbs()), (1, ["comment", "label"]))

    def test_a_conflict_event_for_a_head_the_producer_has_moved_past_is_dropped(self):
        # The producer rebased and re-submitted while this job waited for a
        # runner: the body now names the NEW attempt, and the old conflict must
        # not be pinned on it.
        rebased = pr(merged=False, state="open", head=SHA_B)
        for reason in ("MERGE_CONFLICT", "CI_FAILURE"):
            rc, k = self.run_dq(reason, the_pr=rebased, event_head=SHA_A)
            self.assertEqual((rc, k.argv), (0, []), reason)

    def test_a_closed_unmerged_pull_request_is_not_bounced(self):
        closed = pr(merged=False, state="closed")
        rc, k = self.run_dq("MERGE_CONFLICT", the_pr=closed)
        self.assertEqual((rc, k.argv), (0, []))

    def test_an_event_with_no_head_cannot_be_attributed_and_fails_the_job(self):
        rc, k = self.run_dq("MERGE_CONFLICT", event_head="")
        self.assertEqual((rc, k.argv), (1, []))

    def test_a_landing_says_nothing_and_reads_nothing(self):
        for reason in ("MERGE", "ALREADY_MERGED", "merge"):
            k = Kata()
            env = {"GITHUB_REPOSITORY": REPO, "GITHUB_TOKEN": "t", "KATA_BIN": "kata",
                   "BRIDGE_PR_NUMBER": "7", "BRIDGE_DEQUEUE_REASON": reason}
            rc = kb.main(["dequeued"], env, opener=FakeGitHub({}), runner=k)
            self.assertEqual((rc, k.argv), (0, []))

    def test_a_merged_pull_request_says_nothing_whatever_the_reason(self):
        rc, k = self.run_dq("CI_FAILURE", the_pr=pr())
        self.assertEqual((rc, k.argv), (0, []))

    def test_an_absent_or_unknown_reason_is_still_said(self):
        for reason in ("", "SOMETHING_NEW"):
            rc, k = self.run_dq(reason)
            self.assertEqual(k.verbs(), ["comment"])

    def test_a_pull_request_with_no_kata_ref_tells_nobody(self):
        rc, k = self.run_dq("CI_FAILURE", the_pr=pr(merged=False, state="open", body="prose"))
        self.assertEqual((rc, k.argv), (0, []))


if __name__ == "__main__":
    unittest.main()
