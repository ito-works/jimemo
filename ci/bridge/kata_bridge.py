"""Tell kata what GitHub did (kata jibot-code#q4av).

Two entry points, both on the bridge runner, both from main's copy of the
workflow, neither executing anything a pull request wrote:

  landed    a push to the main branch. Every pull request the push merged gets
            its kata issue closed with the landed commit as evidence — or, for
            `close: false`, a comment saying it landed and the issue stays open.
  outcome   a finished `gate` run (workflow_run, completed). A gate that FAILED
            bounces the producer: a comment naming the failed check, then the
            `merge-blocked` label. Every other non-success — cancelled, timed
            out, deferred, no verdict — is infrastructure: it is reported on
            the job and kata is not touched (jp90).

The decisions are not made here. `ci/scripts/kata_close.py` and
`ci/scripts/gate_outcome.py` are the tested decision tables; this module does
the reading and the writing around them.

  dequeued  a pull request left the merge queue (pull_request_target,
            dequeued). The producer session is usually gone by then, so kata is
            where it has to be said. A conflict with main is the producer's to
            fix and bounces. A CI failure is NOT bounced from here: it may be a
            gate that could not run, which jp90 forbids bouncing, and a gate
            that failed at the pull-request level is bounced by `outcome` with
            the evidence. It gets a plain comment, so that a removal caused by the REVIEW check
            failing in the merge group is not silent — which it was on the
            canary's first pull request.

Every path binds the pull request to THIS repository before it makes a kata
call: the pull request's own base repository must be GITHUB_REPOSITORY, and
the project its body names must be in the repository variable KATA_PROJECTS
(`bound`, kata jibot-code#3vb4). Anything else is skipped with the reason
printed, and kata is not touched.

A landing the bridge cannot record — kata does not take the close after its
retries, or the bridge itself fails on it — is not left to a red run nobody
reads (kata jibot-code#m9c1, ported by jibot-code#zr7w): the issue the body
names gets a comment saying it merged and was not recorded, why, and the one
command that re-drives the run, then `needs-review` when the issue's own kata
`pr` record names this pull request. A close whose outcome is unknown (kata
exit 7) is sent again verbatim, and kata's own error line is printed on the
job.

NOT built yet, and reported rather than faked when they come up: the one
automatic retry of a deferred gate (needs Actions: write), the landing record
and reconciler, and the waived-landing alert.
"""

import io
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

import gate_outcome  # noqa: E402
import kata_close  # noqa: E402
import pr_meta  # noqa: E402
import review_check  # noqa: E402
import review_evidence as gh  # noqa: E402  (its GitHub read helpers)

API = gh.API
BridgeError = gh.BridgeError
ZERO_SHA = "0" * 40
PR_OPEN_LABEL = "pr-open"


# kata's exit codes (kata v0.23.0 cmd/kata/helpers.go). 7 is a transport
# failure on the request to the daemon — a timeout or a dropped connection —
# so the outcome of a mutation sent with it is unknown (kata jibot-code#m9c1).
DAEMON_UNAVAILABLE_EXIT = 7
# kata's default per-request budget is 5 s; the bridge reaches the daemon over
# the tailnet, and the 0jbz close of 2026-12-02 (PR 39) died on it.
KATA_HTTP_TIMEOUT = "30s"
# A close whose outcome is unknown is sent again, verbatim, this many times.
TRANSPORT_RETRIES = 2
TRANSPORT_RETRY_S = 3
UNRECORDED_LABEL = "needs-review"
# The job's own limit is timeout-minutes in kata-bridge.yml. Past this many
# seconds the landing path stops retrying and stops calling kata, and spends
# what is left saying, on the run, which landings were not recorded: a job the
# runner kills says nothing at all.
#
# Two clocks, both from the start of the landing path (before discovery):
# no pull request is begun after LANDED_BUDGET_S, and no kata call is begun
# after KATA_STOP_S. A call takes at most KATA_HTTP_TIMEOUT (30 s) and a
# GitHub read 30 s, so the job ends well inside its 600 s limit with the
# annotations printed.
LANDED_BUDGET_S = 5 * 60
KATA_STOP_S = 7 * 60
RETRY_HEADROOM_S = 90
_now = time.monotonic
_kata_stop = None  # set by `landed` for its own duration
OUT_OF_TIME_EXIT = 124


def _safe(text, limit=None):
    """One line that the Actions runner cannot read as a workflow command.

    Text from kata (metadata, error lines) and from GitHub reaches the job log
    and the annotation. The runner takes `::cmd::` at a line's start and the
    legacy `##[cmd]` anywhere in a line, so newlines are collapsed and both
    sequences are broken apart.
    """
    one = " ".join(str(text).split()).replace("::", ": :").replace("##[", "## [")
    return one[:limit] if limit else one


# --- kata
def kata(argv, project, kata_bin, runner=None):
    """(rc, stdout). Never raises on a non-zero exit; the caller decides.

    A failure prints kata's own first error line, so a red run says why
    (run 46776793769 said only "rc 7"). kata's errors carry no token.
    """
    cmd = [kata_bin] + list(argv) + ["--project", project, "--agent"]
    done = _call(cmd, runner)
    if done.returncode != 0:
        print("kata-bridge: kata %s rc %d: %s"
              % (" ".join(str(a) for a in list(argv)[:2]), done.returncode,
                 _first_line(getattr(done, "stderr", "") or done.stdout or "")),
              file=sys.stderr)
    return done.returncode, (done.stdout or "")


class _Skipped:
    """A kata call not made because the landing path is out of time."""
    returncode, stdout, stderr = OUT_OF_TIME_EXIT, "", "not sent: the job is out of time"


def _call(cmd, runner=None):
    if _kata_stop is not None and _now() >= _kata_stop:
        return _Skipped()
    return (runner or _run)(cmd)


def _first_line(text, limit=300):
    for line in (text or "").splitlines():
        if line.strip():
            return _safe(line, limit)
    return "(no output)"


class _Launch:
    """What `_run` returns when kata could not be started at all."""

    def __init__(self, exc):
        self.returncode, self.stdout = 127, ""
        self.stderr = "could not start kata: %s" % type(exc).__name__


def _run(cmd):
    # A missing or non-executable kata is a failed call like any other, so the
    # landing is reported and the next pull request is still served.
    try:
        return subprocess.run(cmd, capture_output=True, text=True)
    except OSError as exc:
        return _Launch(exc)


def apply_labels(ref, project, add, rm, kata_bin, runner=None):
    """(ok, why). Adds first, then removals, stopping at the first failure.

    Called only once the comment is known to be posted, so a label never
    arrives without its explanation. Adds go first so that `merge-blocked` is
    on the issue before anything is taken off it. Removing a label the issue
    does not carry exits 0 (kata v0.18.0), so any non-zero rc is a real error.
    """
    for verb, labels in (("add", add), ("rm", rm)):
        for label in labels:
            rc, _ = kata(["label", verb, ref, label], project, kata_bin, runner)
            if rc != 0:
                return False, ("comment posted but label %s %s failed (rc %d)"
                               % (verb, label, rc))
    return True, ""


# --- binding (kata jibot-code#3vb4)
def _base_repo(pr):
    """The repository the pull request itself belongs to, or None."""
    return ((pr.get("base") or {}).get("repo") or {}).get("full_name")


def bound(pr, meta, env):
    """(ok, why): is this pull request's kata target one this repository may touch?

    Two bindings, both fail closed. The pull request must belong to the
    repository this workflow runs in — its own base repository, not the
    environment compared with itself. And the body's kata project must be one
    the repository declares in KATA_PROJECTS: the body is text a producer
    wrote, and the bridge holds a token that can close any issue.
    """
    repo_now = _base_repo(pr)
    expected = env.get("GITHUB_REPOSITORY") or ""
    if not expected or repo_now != expected:
        return False, "pull request #%s belongs to %r, which is not %r" % (
            pr.get("number"), repo_now, expected)
    return pr_meta.project_declared(meta, env.get("KATA_PROJECTS"))


def kata_issue(ref, project, kata_bin, runner=None):
    """(revision, status, metadata) of the issue, through the real JSON contract."""
    done = _call([kata_bin, "show", ref, "--project", project, "--json"], runner)
    if done.returncode != 0:
        raise BridgeError("kata show %s failed (rc %d): %s" % (
            ref, done.returncode,
            _first_line(getattr(done, "stderr", "") or done.stdout or "")))
    try:
        issue = json.loads(done.stdout)["issue"]
        rev = issue["revision"]
    except (ValueError, KeyError, TypeError):
        raise BridgeError("kata show %s: no issue.revision in the reply" % ref)
    if not isinstance(rev, int) or isinstance(rev, bool):
        raise BridgeError("kata show %s: revision is not an integer" % ref)
    return rev, issue.get("status"), issue.get("metadata")


def kata_revision(ref, project, kata_bin, runner=None):
    """The issue's revision, through the real JSON contract."""
    return kata_issue(ref, project, kata_bin, runner)[0]


def pull_url(pr, repo):
    """The pull request's own web URL, as repoman-submit records it."""
    url = pr.get("html_url")
    if isinstance(url, str) and url:
        return url
    return "https://github.com/%s/pull/%s" % (repo, pr.get("number"))


def kata_pr_record(meta, env, runner=None):
    """(record, why): the `pr` handoff record on the issue the body names, or
    (None, why) when kata cannot be read or the issue records none."""
    try:
        _rev, _status, metadata = kata_issue(meta["ref"], meta["project"],
                                             env.get("KATA_BIN", "kata"), runner)
    except BridgeError as exc:
        return None, "the issue's kata record could not be read (%s)" % exc
    record = metadata.get("pr") if isinstance(metadata, dict) else None
    if not isinstance(record, dict):
        return None, "%s#%s records no pull request" % (meta["project"], meta["ref"])
    return record, ""


# --- landed
def merged_pulls(repo, before, after, token, opener=None):
    """The pull requests a push to main merged, oldest first, deduplicated."""
    if before == ZERO_SHA:
        commits = [{"sha": after}]
    else:
        commits = gh._pages("%s/repos/%s/compare/%s...%s" % (API, repo, before, after),
                            token, key="commits", opener=opener)
    out, seen = [], set()
    for c in commits:
        pulls = gh._pages("%s/repos/%s/commits/%s/pulls" % (API, repo, c["sha"]),
                          token, opener=opener)
        for p in pulls:
            if p.get("merged_at") and p["number"] not in seen:
                seen.add(p["number"])
                out.append(p)
    return out


def land_one(pr, repo, main_branch, kata_bin, runner=None, projects=None,
             sleep=None, deadline=None):
    """(status, detail, unrecorded) for one merged pull request.

    `projects` is the repository's KATA_PROJECTS value. The repository half of
    `bound` is `should_close`'s own check here, against the pull request's
    base repository.

    `unrecorded` is the reason the landing was NOT recorded, once the body has
    named an issue in a declared project: kata did not take the close or the
    landing comment. `landed` tells that issue so (kata jibot-code#m9c1). It
    is None otherwise — including a skip, which is not this repository's
    issue, and a close that landed but whose `pr-open` removal failed.
    """
    merge_sha = pr.get("merge_commit_sha") or ""
    ok, why = kata_close.should_close(pr, merge_sha, main_branch, repo, _base_repo(pr))
    if not ok:
        return "skipped", why, None
    meta, err = pr_meta.parse_body(pr.get("body") or "")
    if err:
        return "skipped", "pull request #%d body is malformed: %s" % (pr["number"], err), None
    if "ref" not in meta:
        return "skipped", "pull request #%d names no kata issue" % pr["number"], None
    ok, why = pr_meta.project_declared(meta, projects)
    if not ok:
        return "skipped", why, None
    meta["head_sha"] = (pr.get("head") or {}).get("sha")

    if not meta["close"]:
        rc, _ = kata(kata_close.no_close_comment_argv(meta, merge_sha),
                     meta["project"], kata_bin, runner)
        return ("commented" if rc == 0 else "failed",
                "%s#%s landed %s, left open (rc %d)"
                % (meta["project"], meta["ref"], merge_sha[:8], rc),
                None if rc == 0 else "the landing comment failed (kata rc %d)" % rc)

    # The pull request has merged, so `pr-open` is no longer true (kata
    # jibot-code#x7sm). Taken off before the close, so the close's --if-match
    # revision is read after this change. Removing a label the issue does not
    # carry exits 0, so a non-zero rc is a real failure: the close still runs,
    # so the landing is recorded, and the job fails so the stale label is seen.
    note = ""
    label_rc, _ = kata(["label", "rm", meta["ref"], PR_OPEN_LABEL], meta["project"],
                       kata_bin, runner)
    if label_rc != 0:
        note = "; label rm %s failed (rc %d)" % (PR_OPEN_LABEL, label_rc)

    try:
        revision, status, _meta = kata_issue(meta["ref"], meta["project"], kata_bin, runner)
    except BridgeError as exc:
        return ("failed", "%s#%s not closed: %s" % (meta["project"], meta["ref"], exc),
                "kata could not be read (%s)" % exc)
    if status == "closed":
        # Closed by hand, or by an earlier attempt of this run. Nothing to
        # record, and a re-drive after a close by hand must not go red.
        return ("closed" if label_rc == 0 else "failed",
                "%s#%s was already closed; landed %s%s"
                % (meta["project"], meta["ref"], merge_sha[:8], note), None)

    # The argv is built ONCE. kata fingerprints the idempotency key together
    # with the request, so only a definite revision conflict (exit 6) may
    # change it: one re-read, the SAME key. A transport failure (exit 7) leaves
    # the outcome unknown, so the SAME argv is sent again — if the first one
    # landed, the daemon returns that close; a re-read revision there would
    # make it an idempotency_mismatch instead.
    argv = kata_close.close_argv(meta, merge_sha, revision)
    conflict_retried, transport_left = False, TRANSPORT_RETRIES
    while True:
        rc, _ = kata(argv, meta["project"], kata_bin, runner)
        if rc == kata_close.REVISION_CONFLICT_EXIT and not conflict_retried:
            conflict_retried = True
            try:
                revision = kata_revision(meta["ref"], meta["project"], kata_bin, runner)
            except BridgeError:
                break
            argv = kata_close.close_argv(meta, merge_sha, revision)
            continue
        if (rc == DAEMON_UNAVAILABLE_EXIT and transport_left > 0
                and (deadline is None or _now() < deadline - RETRY_HEADROOM_S)):
            transport_left -= 1
            (sleep or time.sleep)(TRANSPORT_RETRY_S)
            continue
        break
    if rc != 0:
        # A close whose reply was lost may still have landed, and a replay
        # can then come back 6 or a mismatch. kata's own word decides.
        try:
            if kata_issue(meta["ref"], meta["project"], kata_bin, runner)[1] == "closed":
                rc = 0
                note += "; kata shows it closed"
        except BridgeError:
            pass
    detail = ("%s#%s closed with commit %s (rc %d)%s"
              % (meta["project"], meta["ref"], merge_sha[:8], rc, note))
    if rc != 0:
        why = ("kata did not take the close (rc %d%s)"
               % (rc, ", the daemon was unreachable" if rc == DAEMON_UNAVAILABLE_EXIT else ""))
        return "failed", detail, why
    return ("closed" if label_rc == 0 else "failed"), detail, None


def report_unrecorded(pr, merge_sha, why, env, runner=None):
    """Tell the issue the body names that its landing was not recorded.

    The comment goes first and the label only once the comment is there, the
    rule every bounce follows. `needs-review` is the label the board counts
    and the morning digest lists — and the one dispatch refuses, so it goes
    only on an issue that is this landing's: one whose own kata `pr` record
    (written by repoman-submit) names this pull request. This repository has
    no review-check binding (jibot-zoom's verified_binding), so that record is
    the only proof. A body pointed at an unrelated issue gets the comment
    alone, never a label that would stop its work; the run carries the error
    annotation. When kata cannot take even the comment, the annotation is all
    there is; the job is red either way. Returns True when kata has the
    comment and the label.
    """
    meta, err = pr_meta.parse_body(pr.get("body") or "")
    repo = env.get("GITHUB_REPOSITORY") or ""
    run_id = env.get("BRIDGE_SELF_RUN_ID") or ""
    attempt = env.get("BRIDGE_SELF_RUN_ATTEMPT") or "1"
    if run_id.isdigit():
        url = "https://github.com/%s/actions/runs/%s" % (repo, run_id)
        redrive = ("Once the cause is fixed, re-drive it with "
                   "`gh run rerun %s -R %s --failed`; the close is idempotent."
                   % (run_id, repo))
    else:
        url, redrive = "", "Re-run the kata-bridge push run for this merge."
    body = ("kata-bridge: %s pull request #%s merged as %s, not recorded: %s. "
            "The code is on main; this issue is still open. %s"
            % (repo, pr.get("number"), merge_sha, _safe(why), redrive))
    if url:
        body += "\n\n" + url
    if (err or "ref" not in meta or _base_repo(pr) != repo
            or not pr_meta.project_declared(meta, env.get("KATA_PROJECTS"))[0]):
        _annotate(body)
        return False
    key = "kata-bridge-unrecorded-%s-%s-%s-%s-%s" % (
        repo.replace("/", "-"), pr.get("number"), merge_sha, run_id or "0", attempt)
    rc, _ = kata(["comment", meta["ref"], "--body", body, "--idempotency-key", key],
                 meta["project"], env["KATA_BIN"], runner)
    if rc != 0:
        print("kata-bridge: could not comment on %s#%s (rc %d) — NOT labelling"
              % (meta["project"], meta["ref"], rc), file=sys.stderr)
        _annotate(body)
        return False
    record, _rwhy = kata_pr_record(meta, env, runner)
    if not record or record.get("url") != pull_url(pr, repo):
        print("kata-bridge: %s#%s does not record pull request #%s — commented, "
              "NOT labelled" % (meta["project"], meta["ref"], pr.get("number")))
        _annotate(body)
        return False
    ok, lwhy = apply_labels(meta["ref"], meta["project"], [UNRECORDED_LABEL], [],
                            env["KATA_BIN"], runner)
    if not ok:
        print("kata-bridge: %s" % lwhy, file=sys.stderr)
        _annotate(body)
        return False
    print("kata-bridge: told %s#%s its landing was not recorded"
          % (meta["project"], meta["ref"]))
    return True


def _annotate(text):
    """A GitHub Actions error annotation: shown on the run's summary page.
    Its message is made safe first, so it can hold no command of its own."""
    one = _safe(text)
    for a, b in (("%", "%25"), ("\r", "%0D"), ("\n", "%0A")):
        one = one.replace(a, b)
    print("::error title=kata-bridge: landing not recorded::%s" % one)


def landed(env, opener=None, runner=None, sleep=None):
    global _kata_stop
    start = _now()
    _kata_stop = start + KATA_STOP_S
    try:
        return _landed(env, opener, runner, sleep, start + LANDED_BUDGET_S)
    finally:
        _kata_stop = None


def _landed(env, opener, runner, sleep, deadline):
    repo, token = env["GITHUB_REPOSITORY"], env["GITHUB_TOKEN"]
    main_branch = env.get("BRIDGE_BASE_BRANCH", "main")
    pulls = merged_pulls(repo, env["BRIDGE_BEFORE"], env["BRIDGE_AFTER"], token,
                         opener=opener)
    if not pulls:
        print("kata-bridge: this push merged no pull request — nothing to tell kata")
        return 0
    worst = 0
    caught = (BridgeError, KeyError, ValueError, TypeError, OSError)
    for pr in pulls:
        merge_sha = pr.get("merge_commit_sha") or ""
        if _now() >= deadline:
            # Out of time: no more kata calls, only the run's own record.
            print("kata-bridge: #%s not attempted: out of time" % pr.get("number"))
            _annotate("%s pull request #%s merged as %s, not recorded: the job ran "
                      "out of time before reaching it. Re-run this job."
                      % (repo, pr.get("number"), merge_sha))
            worst = 1
            continue
        # One pull request's failure never stops the next one being told.
        try:
            status, detail, unrecorded = land_one(
                pr, repo, main_branch, env["KATA_BIN"], runner,
                projects=env.get("KATA_PROJECTS"), sleep=sleep, deadline=deadline)
        except caught as exc:
            status, detail = "failed", "pull request #%s: %s" % (pr.get("number"), exc)
            unrecorded = "the bridge failed: %s" % type(exc).__name__
        print("kata-bridge: #%s %s: %s" % (pr.get("number"), status, _safe(detail)))
        if status == "failed":
            worst = 1
        if unrecorded:
            try:
                report_unrecorded(pr, merge_sha, unrecorded, env, runner)
            except caught as exc:
                print("kata-bridge: could not report #%s: %s"
                      % (pr.get("number"), _safe(exc)), file=sys.stderr)
                _annotate("%s pull request #%s merged as %s, not recorded: %s"
                          % (repo, pr.get("number"), merge_sha, unrecorded))
    return worst


# --- outcome
def fetch_outcome(repo, run_id, run_attempt, token, opener=None, fetch=None):
    """The gate's own verdict from its artifact, or None when there is none.

    The two runner accounts share no filesystem, so the artifact is DOWNLOADED;
    a local path would find nothing and read every real failure as "no verdict".
    """
    arts = gh._pages("%s/repos/%s/actions/runs/%d/artifacts" % (API, repo, int(run_id)),
                     token, key="artifacts", opener=opener)
    arts = [a for a in arts if a.get("name") == "gate-outcome" and not a.get("expired")]
    if not arts:
        return None
    # A run keeps the artifacts of EVERY attempt. A re-run that died in
    # checkout uploads nothing, and the previous attempt's `outcome=failed` is
    # still there — so the artifact must say which attempt it is from, and only
    # this event's attempt counts. The gate wrapper writes both fields.
    for art in reversed(arts):
        blob = (fetch or _download)(art["archive_download_url"], token)
        try:
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                text = z.read("gate-outcome").decode("utf-8", "replace")
        except (zipfile.BadZipFile, KeyError):
            continue
        fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
        if (fields.get("outcome") and fields.get("run_id") == str(run_id)
                and fields.get("run_attempt") == str(run_attempt)):
            return fields
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _download(url, token):
    """GitHub answers with a redirect to blob storage. The second request must
    NOT carry the GitHub token: it is another host's URL, already signed."""
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer %s" % token,
        "Accept": "application/vnd.github+json"})
    try:
        urllib.request.build_opener(_NoRedirect).open(req, timeout=30)
    except urllib.error.HTTPError as exc:
        location = exc.headers.get("Location") if exc.code in (301, 302, 303, 307) else None
        if not location:
            raise BridgeError("artifact download: HTTP %s" % exc.code)
        with urllib.request.urlopen(location, timeout=60) as resp:
            return resp.read()
    raise BridgeError("artifact download: expected a redirect")


def pull_for_run(repo, env, token, opener=None):
    """The pull request a gate run was about, read once."""
    if env.get("BRIDGE_RUN_EVENT") == "merge_group":
        number, _base = review_check.parse_queue_ref(env.get("BRIDGE_RUN_BRANCH", ""))
    else:
        pulls = gh._pages("%s/repos/%s/commits/%s/pulls"
                          % (API, repo, env["BRIDGE_RUN_HEAD_SHA"]), token, opener=opener)
        open_pulls = [p for p in pulls if p.get("state") == "open"]
        number = open_pulls[0]["number"] if len(open_pulls) == 1 else None
    if number is None:
        return None
    return gh._request("%s/repos/%s/pulls/%d" % (API, repo, number), token, opener=opener)


def outcome(env, opener=None, runner=None, fetch=None):
    repo, token = env["GITHUB_REPOSITORY"], env["GITHUB_TOKEN"]
    conclusion = env.get("BRIDGE_RUN_CONCLUSION") or None
    if conclusion == "success":
        print("kata-bridge: the gate passed — nothing to tell kata")
        return 0

    pr = pull_for_run(repo, env, token, opener=opener)
    if pr is None:
        print("kata-bridge: ALERT the failed gate run %s belongs to no single open "
              "pull request — nobody was bounced" % env.get("BRIDGE_RUN_URL"))
        return 0
    meta, err = pr_meta.parse_body(pr.get("body") or "")
    if err or "ref" not in meta:
        print("kata-bridge: pull request #%d names no kata issue — nobody to tell"
              % pr["number"])
        return 0
    ok, why = bound(pr, meta, env)
    if not ok:
        print("kata-bridge: pull request #%d skipped: %s — kata not touched"
              % (pr["number"], why))
        return 0

    # AUTHORITY: is this the newest attempt of this run? The event names its
    # own attempt; the API names the latest.
    run_attempt = env["BRIDGE_RUN_ATTEMPT"]
    run_now = gh._request("%s/repos/%s/actions/runs/%d" % (API, repo, int(env["BRIDGE_RUN_ID"])),
                          token, opener=opener)
    latest_attempt = run_now.get("run_attempt")

    verdict = fetch_outcome(repo, env["BRIDGE_RUN_ID"], run_attempt, token,
                            opener=opener, fetch=fetch)
    if env.get("BRIDGE_RUN_EVENT") == "merge_group":
        # A MERGE-GROUP VERDICT IS NEVER BOUNCED FROM HERE. It is about an
        # integration commit, so there is no head to compare, and nothing
        # immutable ties the run to the submission the pull request body names
        # NOW: a producer can repair and re-submit while this job waits for a
        # runner, and the old failure would land on the new attempt. (Comparing
        # the run's start with the attempt's timestamp was tried and reverted:
        # the two clocks are different machines'.) GitHub removes the pull
        # request from the queue, and the `dequeued` path — which does have the
        # event's own head to check — is what tells the producer.
        print("kata-bridge: ALERT gate %s in the merge group for #%d (outcome=%s) %s — "
              "not bounced from here; the dequeue comment tells the producer"
              % (conclusion, pr["number"], (verdict or {}).get("outcome"),
                 env.get("BRIDGE_RUN_URL") or ""))
        return 0
    plan = gate_outcome.decide(
        conclusion, (verdict or {}).get("outcome"), meta["attempt"],
        head_at_event=env.get("BRIDGE_RUN_HEAD_SHA"),
        head_now=(pr.get("head") or {}).get("sha"),
        reason="gate failed",
        run_url=env.get("BRIDGE_RUN_URL"),
        run_attempt=run_attempt, latest_run_attempt=latest_attempt,
        pr_state=pr.get("state"), pr_merged=bool(pr.get("merged_at")))

    if plan["alert"]:
        print("kata-bridge: ALERT %s" % plan["alert"])
    if plan["rerun_gate"] or plan["reenqueue"]:
        print("kata-bridge: the automatic retry is NOT built yet — a human re-runs this one")
    if not plan["comment"]:
        return 0

    # Comment FIRST, and only label once the comment is known to be there: a
    # label without its explanation is the state this lane must never produce.
    body = plan["comment"] + ("\n\n%s" % env["BRIDGE_RUN_URL"] if env.get("BRIDGE_RUN_URL") else "")
    rc, _ = kata(["comment", meta["ref"], "--body", body], meta["project"],
                 env["KATA_BIN"], runner)
    if rc != 0:
        print("kata-bridge: could not comment on %s#%s (rc %d) — NOT labelling"
              % (meta["project"], meta["ref"], rc), file=sys.stderr)
        return 1
    ok, why = apply_labels(meta["ref"], meta["project"], plan["labels_add"],
                           plan["labels_rm"], env["KATA_BIN"], runner)
    if not ok:
        print("kata-bridge: %s" % why, file=sys.stderr)
        return 1
    print("kata-bridge: bounced %s#%s" % (meta["project"], meta["ref"]))
    return 0


# --- dequeued
# The webhook's removal reasons. MERGE and ALREADY_MERGED are landings, which
# `landed` reports; saying anything here would be noise on a closed issue.
DEQUEUE_SILENT = ("MERGE", "ALREADY_MERGED")
DEQUEUE_BOUNCES = {
    "MERGE_CONFLICT": "removed from the merge queue: it conflicts with main — "
                      "rebase onto main and re-run repoman-submit",
}


def dequeued(env, opener=None, runner=None):
    repo, token = env["GITHUB_REPOSITORY"], env["GITHUB_TOKEN"]
    reason = (env.get("BRIDGE_DEQUEUE_REASON") or "UNKNOWN_REMOVAL_REASON").upper()
    if reason in DEQUEUE_SILENT:
        print("kata-bridge: dequeued for %s — a landing, reported elsewhere" % reason)
        return 0
    pr = gh._request("%s/repos/%s/pulls/%d" % (API, repo, int(env["BRIDGE_PR_NUMBER"])),
                     token, opener=opener)
    # AUTHORITY BEFORE ACTION, as on the outcome path: the event describes the
    # pull request as it WAS. By the time this job runs the producer may have
    # rebased and re-submitted, and the body read here would then carry the NEW
    # attempt — so an old conflict would be pinned on repaired work. A conflict
    # cannot be fixed without moving the head, so a moved head means the event
    # is about work that no longer exists. The event's head is required: with
    # no head to compare, nothing can be said about which submission this was.
    event_head = env.get("BRIDGE_PR_HEAD_SHA") or ""
    if not event_head:
        raise BridgeError("the dequeued event carried no pull request head")
    ok, why = gate_outcome.is_authoritative(
        event_head, (pr.get("head") or {}).get("sha"), None, None,
        pr.get("state"), bool(pr.get("merged_at")))
    if not ok:
        print("kata-bridge: dropping a stale dequeue (%s) for #%d — %s"
              % (reason, pr["number"], why))
        return 0
    meta, err = pr_meta.parse_body(pr.get("body") or "")
    if err or "ref" not in meta:
        print("kata-bridge: pull request #%d names no kata issue — nobody to tell"
              % pr["number"])
        return 0
    ok, why = bound(pr, meta, env)
    if not ok:
        print("kata-bridge: pull request #%d skipped: %s — kata not touched"
              % (pr["number"], why))
        return 0
    url = pr.get("html_url") or ""

    if reason in DEQUEUE_BOUNCES:
        body = gate_outcome.bounce_comment(meta["attempt"], DEQUEUE_BOUNCES[reason])
        # The same pair a gate bounce plans: blocked on, deferred off.
        labels = [gate_outcome.BLOCKED_LABEL]
        labels_rm = [gate_outcome.DEFERRED_LABEL]
    else:
        # Deliberately NOT the bounce prefix and NOT a label: see the module
        # docstring. This is information, and it says what would follow if the
        # cause were the producer's.
        body = ("repoman queue: pull request #%d left the merge queue without "
                "landing (%s, attempt %s). A required check did not pass in its "
                "merge group — the gate against main plus this change, or "
                "mujin/review-evidence, which is re-verified there. The runs are "
                "on the pull request. If the gate could not run at all, nothing "
                "is needed from you; otherwise fix, push and re-run repoman-submit."
                % (pr["number"], reason, meta["attempt"]))
        labels, labels_rm = [], []
    if url:
        body += "\n\n" + url
    rc, _ = kata(["comment", meta["ref"], "--body", body], meta["project"],
                 env["KATA_BIN"], runner)
    if rc != 0:
        print("kata-bridge: could not comment on %s#%s (rc %d) — NOT labelling"
              % (meta["project"], meta["ref"], rc), file=sys.stderr)
        return 1
    ok, why = apply_labels(meta["ref"], meta["project"], labels, labels_rm,
                           env["KATA_BIN"], runner)
    if not ok:
        print("kata-bridge: %s" % why, file=sys.stderr)
        return 1
    print("kata-bridge: told %s#%s the pull request left the queue (%s)"
          % (meta["project"], meta["ref"], reason))
    return 0


def main(argv=None, env=None, opener=None, runner=None, fetch=None, sleep=None):
    argv = argv if argv is not None else sys.argv[1:]
    env = dict(env if env is not None else os.environ)
    env.setdefault("KATA_BIN", "/opt/homebrew/bin/kata")
    # The kata subprocesses inherit os.environ (kata jibot-code#m9c1).
    os.environ.setdefault("KATA_HTTP_TIMEOUT", KATA_HTTP_TIMEOUT)
    try:
        if runner is None:
            gh.load_kata_token(env.get("MUJIN_KATA_TOKEN", gh.KATA_TOKEN_PATH), os.environ)
        if argv == ["landed"]:
            return landed(env, opener=opener, runner=runner, sleep=sleep)
        if argv == ["outcome"]:
            return outcome(env, opener=opener, runner=runner, fetch=fetch)
        if argv == ["dequeued"]:
            return dequeued(env, opener=opener, runner=runner)
        raise BridgeError("usage: kata_bridge.py landed|outcome|dequeued")
    except (BridgeError, KeyError, ValueError, OSError) as exc:
        print("kata-bridge: %s" % _safe(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
