#!/bin/bash
# Tests for ci/run-gate.sh and ci/lane-guard.sh.
#
# Everything runs against a fake gate script in a throwaway mktemp scratch —
# no real gate, no network, no kata. Deliberately NO `set -e`: assertions use
# `command; check "desc" "$?"` accounting, and errexit would abort on the first
# failing assertion instead of recording it. bash 3.2 compatible. Same shape as
# tests/test_deploy.sh.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
RUN_GATE="$REPO_ROOT/ci/run-gate.sh"
LANE_GUARD="$REPO_ROOT/ci/lane-guard.sh"
PASS=0; FAIL=0; FAILED=""

ok()   { PASS=$((PASS+1)); echo "  ok: $1"; }
bad()  { FAIL=$((FAIL+1)); FAILED="$FAILED [$1]"; echo "  FAIL: $1"; }
check() { if [ "$2" = 0 ]; then ok "$1"; else bad "$1"; fi }
eq()     { if [ "$1" = "$2" ]; then ok "$3"; else bad "$3 — got '$1', want '$2'"; fi }
has()    { if grep -qF "$2" "$1"; then ok "$3"; else bad "$3 — '$2' not in $1"; fi }
hasnt()  { if grep -qF "$2" "$1"; then bad "$3 — '$2' unexpectedly in $1"; else ok "$3"; fi }
runs()   { if "$@" >/dev/null 2>&1; then echo 0; else echo $?; fi }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/ci-gate-test.XXXXXX")" || exit 1
trap 'rm -rf "$WORK"' EXIT

# A fake gate whose behaviour is driven by FILES in its scratch dir, not by the
# environment — `env -i` is the whole point of run-gate.sh, so a fake gate that
# read its plan from the environment would see nothing. Per attempt N the gate
# reads `rc.N` (falling back to `rc`) and `out.N` (falling back to `out`).
cat > "$WORK/gate.sh" <<'FAKE'
#!/bin/bash
state="$1"
n_file="$state/attempts"
n=$(cat "$n_file" 2>/dev/null || echo 0)
n=$((n+1)); echo "$n" > "$n_file"
rc=$(cat "$state/rc.$n" 2>/dev/null || cat "$state/rc" 2>/dev/null || echo 0)
out=$(cat "$state/out.$n" 2>/dev/null || cat "$state/out" 2>/dev/null || echo "")
[ -n "$out" ] && echo "$out"
echo "fake gate attempt $n exiting $rc"
tail_txt=$(cat "$state/tail.$n" 2>/dev/null || cat "$state/tail" 2>/dev/null || echo "")
[ -n "$tail_txt" ] && echo "$tail_txt"
# Record the environment this gate was handed, for the allowlist assertion.
env | sort > "$state/env-$n"
exit "$rc"
FAKE
chmod +x "$WORK/gate.sh"
GATE="$WORK/gate.sh"

plan() { # $1 = scratch subdir, then key=value pairs written as files
    local sub="$WORK/$1"; shift
    mkdir -p "$sub"
    local kv
    for kv in "$@"; do
        printf '%s' "${kv#*=}" > "$sub/${kv%%=*}"
    done
}

run() { # $1 = scratch subdir (its plan files must already exist)
    local sub="$WORK/$1"
    mkdir -p "$sub"
    # GATE_HOST_LOCK_PATH is unset unless a case sets it deliberately. The
    # workflow DOES set it, and this harness runs inside the gate it is
    # testing, so an inherited value would be passed through to the fixture
    # and fail the allowlist assertion — a locally green suite that goes red
    # the moment the workflow is switched on.
    env -u GATE_HOST_LOCK_PATH GATE_OUTCOME_FILE="$sub/outcome" \
        "$RUN_GATE" "$sub" "$GATE $sub" > "$sub/stdout" 2>&1
    echo $? > "$sub/rc_actual"
}

outcome() { head -n 1 "$WORK/$1/outcome" 2>/dev/null; }
exitrc()  { cat "$WORK/$1/rc_actual" 2>/dev/null; }

echo "== run-gate: the four exit codes =="

plan green rc=0
run green
eq "$(outcome green)" "outcome=passed" "exit 0 -> passed"
eq "$(exitrc green)" 0 "exit 0 -> the step succeeds"

plan red rc=1
run red
eq "$(outcome red)" "outcome=failed" "exit 1 -> failed"
eq "$(exitrc red)" 1 "exit 1 -> the step fails"

plan timeout rc=124
run timeout
eq "$(outcome timeout)" "outcome=failed" \
   "a bare exit 124 is an ordinary failure"
hasnt "$WORK/timeout/stdout" "retrying once" "a bare 124 is not retried"

echo "== run-gate: the defer predicate =="

plan defer2 rc=2
run defer2
eq "$(outcome defer2)" "outcome=deferred" "two exit 2s -> deferred"
eq "$(exitrc defer2)" 1 \
   "a deferred gate still fails the step (that is what dequeues the PR)"
eq "$(cat "$WORK/defer2/attempts")" 2 "a defer is retried exactly once"

plan defer_then_green rc.1=2 rc.2=0
run defer_then_green
eq "$(outcome defer_then_green)" "outcome=passed" \
   "exit 2 then 0 -> passed (most defers are transient)"

plan bare3 rc=3
run bare3
eq "$(outcome bare3)" "outcome=failed" \
   "a bare exit 3 is an ordinary failure, not a defer"

# drain._toolchain_of (drain.py:131-170): exactly one `test-gate: TOOLCHAIN
# probe=` line, and it must be the LAST nonblank line. The fake gate prints
# `fake gate attempt N exiting R` after `out`, so `out` alone is never last —
# these cases drive the marker through `out.N` with the trailing line suppressed
# by making the marker the final echo instead.
plan toolchain_loose rc=3 "out=test-gate: TOOLCHAIN python3 missing"
run toolchain_loose
eq "$(outcome toolchain_loose)" "outcome=failed" \
   "a loose TOOLCHAIN substring is NOT a defer (no probe=, not last)"

plan toolchain_notlast rc=3 "out=test-gate: TOOLCHAIN probe=python3"
run toolchain_notlast
eq "$(outcome toolchain_notlast)" "outcome=failed" \
   "a well-formed marker that is not the last nonblank line is not a defer"

# A conforming gate: the marker is the last nonblank line (gate_fail3 meets
# this by construction — record, then cause, then exit).
plan toolchain_ok rc=3 "tail=test-gate: TOOLCHAIN probe=python3 missing"
run toolchain_ok
eq "$(outcome toolchain_ok)" "outcome=deferred" \
   "exactly one well-formed marker, last nonblank line -> defer"

plan toolchain_twice rc=3 "tail=test-gate: TOOLCHAIN probe=a
test-gate: TOOLCHAIN probe=b"
run toolchain_twice
eq "$(outcome toolchain_twice)" "outcome=failed" \
   "two markers invalidate the field rather than letting the last one win"

# jp90: a python3 that cannot START is the host's toolchain being broken —
# which is exactly what exit 3 reports, and the gate's own probe names python3.
# Treating the parser's own failure as "invalid marker" would bounce a producer
# for a broken host.
mkdir -p "$WORK/nopython"
printf '#!/bin/sh\nexit 127\n' > "$WORK/nopython/python3"
chmod +x "$WORK/nopython/python3"
plan toolchain_noparser rc=3 "tail=test-gate: TOOLCHAIN probe=python3 missing"
PATH="$WORK/nopython:$PATH" run toolchain_noparser
eq "$(outcome toolchain_noparser)" "outcome=deferred" \
   "a parser that cannot run defers rather than bouncing (jp90)"

plan storemiss rc=1 "out=ERR_PNPM_NO_OFFLINE_TARBALL for foo@1"
run storemiss
eq "$(outcome storemiss)" "outcome=deferred" \
   "a store-miss signature defers whatever the exit code"

# The as-built predicate (drain.py:83-102) checks the store-miss signature
# first and a SUPERVISOR flag for timeouts, never the exit code — so a command
# that genuinely exits 124 with a cold store defers, as it does today. The
# workflow's own timeout cancels the step instead, which never reaches here.
plan storemiss_timeout rc=124 "out=ERR_PNPM_NO_OFFLINE_TARBALL for foo@1"
run storemiss_timeout
eq "$(outcome storemiss_timeout)" "outcome=deferred" \
   "a store miss defers even on exit 124 (the as-built predicate)"

has "$WORK/green/outcome" "run_id=" "the outcome artifact carries run_id"
has "$WORK/green/outcome" "run_attempt=" "the outcome artifact carries run_attempt"
has "$WORK/green/outcome" "head_sha=" "the outcome artifact carries head_sha"
has "$WORK/defer2/outcome" "outcome=deferred" "a deferred run still writes an outcome file"
has "$WORK/red/outcome" "outcome=failed" "a failed run still writes an outcome file"

echo "== run-gate: the environment allowlist =="

plan envtest rc=0
GITHUB_TOKEN=should-not-reach-the-gate \
KATA_AUTH_TOKEN=should-not-reach-the-gate \
GITHUB_ACTIONS=true RUNNER_NAME=mujin-gate-1 \
run envtest

envfile="$WORK/envtest/env-1"
if [ -f "$envfile" ]; then ok "the fake gate recorded its environment"
else bad "the fake gate recorded its environment"; fi
hasnt "$envfile" "KATA_AUTH_TOKEN=" "KATA_AUTH_TOKEN does not reach the gate"
hasnt "$envfile" "GITHUB_TOKEN=" "GITHUB_TOKEN does not reach the gate"
hasnt "$envfile" "GITHUB_" "no GITHUB_* variable reaches the gate"
hasnt "$envfile" "RUNNER_" "no RUNNER_* variable reaches the gate"
has "$envfile" "HOME=$WORK/envtest" "HOME is the scratch dir"
has "$envfile" "TMPDIR=$WORK/envtest/tmp" "TMPDIR is under the scratch dir"
has "$envfile" "PATH=" "PATH is passed through"

# marshalcore/sandbox.py:12-28 — PATH, LANG, LC_ALL, HOME, TMPDIR and nothing
# else. PWD, SHLVL and _ are set by the shell that `env -i` starts, not
# inherited, so they are allowed here.
allowed="PATH LANG LC_ALL HOME TMPDIR PWD SHLVL _"
unexpected=""
while IFS='=' read -r name _; do
    case " $allowed " in *" $name "*) ;; *) unexpected="$unexpected $name" ;; esac
done < "$envfile"
eq "$unexpected" "" "nothing outside the allowlist reaches the gate"

plan locktest rc=0
# Set deliberately, and passed through deliberately (agk3). This is the case
# the workflow actually runs, so it is asserted separately from the allowlist.
locktest_run() {
    mkdir -p "$WORK/locktest"
    GATE_HOST_LOCK_PATH=/usr/local/var/test-gate/host.lock \
    GATE_OUTCOME_FILE="$WORK/locktest/outcome" \
        "$RUN_GATE" "$WORK/locktest" "$GATE $WORK/locktest" \
        > "$WORK/locktest/stdout" 2>&1
}
locktest_run
has "$WORK/locktest/env-1" "GATE_HOST_LOCK_PATH=/usr/local/var/test-gate/host.lock" \
   "GATE_HOST_LOCK_PATH is passed through when set (agk3)"

# The harness itself must survive the environment the WORKFLOW supplies.
plan envtest_wf rc=0
GATE_HOST_LOCK_PATH=/usr/local/var/test-gate/host.lock \
GITHUB_ACTIONS=true RUNNER_TEMP=/tmp/x run envtest_wf
hasnt "$WORK/envtest_wf/env-1" "GITHUB_ACTIONS=" \
   "under the workflow's own environment the allowlist still holds"

echo "== run-gate: refusals =="

eq "$(runs "$RUN_GATE" relative/path "true")" 2 "a relative scratch dir is refused"
eq "$(runs "$RUN_GATE" /tmp/gate.abc "true")" 2 \
   "a scratch dir under /tmp/gate.* is refused (the gate sweeps it)"
eq "$(runs "$RUN_GATE")" 2 "no arguments is a usage error"

echo "== run-gate: the warm is advisory =="

mkdir -p "$WORK/warm"
eq "$(runs "$RUN_GATE" --warm "$WORK/warm" "exit 7")" 0 \
   "a failing warm exits 0 (it can never change the verdict)"

echo "== lane-guard =="

guard() { # $1 = subdir, $2 = marker first line (or "" for no marker)
    local d="$WORK/$1"
    mkdir -p "$d"
    [ -n "$2" ] && printf '%s\nprose below\n' "$2" > "$d/.repoman-managed"
    "$LANE_GUARD" "$d" 2>&1
}

# The guard prefers the BASE ref's marker when the workflow supplies one: on a
# pull_request event the checkout is the candidate's, and a marker it wrote is
# not the repository's landing authority.
guard_base() { # $1 = subdir, $2 = checkout marker, $3 = base marker
    local d="$WORK/$1"
    mkdir -p "$d"
    ( cd "$d" && git init -q . && git config user.email t@t && git config user.name t
      if [ -n "$3" ]; then printf '%s\n' "$3" > .repoman-managed; else : > .keep; fi
      git add -A && git commit -qm base
      printf '%s\n' "$2" > .repoman-managed )
    local base
    base=$(git -C "$d" rev-parse HEAD)
    LANE_BASE_SHA="$base" "$LANE_GUARD" "$d" 2>&1
}

guard lane_on "lane: pr-queue" | grep -q "active=true"
check "marker 'lane: pr-queue' activates the lane" "$?"

guard lane_off "lane: repoman" | grep -q "active=false"
check "marker 'lane: repoman' does not" "$?"

guard lane_legacy "This repo's main is managed by repoman" | grep -q "active=false"
check "today's marker text (no lane: line) does not activate the lane" "$?"

guard lane_none "" | grep -q "active=false"
check "no marker at all does not activate the lane" "$?"

d="$WORK/lane_marshal"; mkdir -p "$d"
printf 'lane: pr-queue\n' > "$d/.marshal-managed"
"$LANE_GUARD" "$d" 2>&1 | grep -q "active=false"
check "a lone pre-rename .marshal-managed is no longer a marker" "$?"

d="$WORK/lane_ws"; mkdir -p "$d"
printf '  lane: pr-queue  \r\n' > "$d/.repoman-managed"
"$LANE_GUARD" "$d" 2>&1 | grep -q "active=true"
check "leading/trailing whitespace and CRLF are tolerated" "$?"

eq "$(runs "$LANE_GUARD" "$WORK/lane_none")" 0 \
   "the guard always exits 0 (it skips a job, it does not fail one)"

# The BASE ref is the lane authority. On a pull_request event the checkout is
# the candidate's, so a marker it wrote must not be able to switch the lane on
# for its own pull request — nor keep it on after main has rolled back.
guard_base lane_base_off "lane: pr-queue" "lane: repoman" | grep -q "active=false"
check "a candidate marker cannot switch the lane ON when base says repoman" "$?"

guard_base lane_base_on "lane: repoman" "lane: pr-queue" | grep -q "active=true"
check "a candidate marker cannot switch the lane OFF when base says pr-queue" "$?"

# A marker the base ref does not have is not a reason to fall back to the
# candidate's copy.
guard_base lane_base_absent "lane: pr-queue" "" | grep -q "active=false"
check "no marker on the base ref does not fall back to the checkout" "$?"

# --- a failed gate names what failed (kata jibot-code#0nw0). The gate prints
# pytest first and its report last, so a failure early in the log was above
# `tail -40`, and the Actions log said "1 failed" without naming the test.
echo "== run-gate: a failure is named =="

passing=""
i=1
while [ "$i" -le 100 ]; do
    passing="${passing}tests/test_ok_$i.py::test_ok PASSED
"
    i=$((i+1))
done
plan early_fail rc=1 "out=___________________ test_boom ___________________
E       assert 1 == 2
tests/test_early.py:4: AssertionError
=========================== short test summary info ============================
FAILED tests/test_early.py::test_boom - assert 1 == 2
1 failed, 12569 passed in 812.30s
test-gate: pytest FAILED (812s)" "tail=$passing"
run early_fail
S="$WORK/early_fail/stdout"
eq "$(outcome early_fail)" "outcome=failed" "an early failure is still failed"
# The fixture must put the failure out of the tail's reach, or the case
# proves nothing about the block.
tail -40 "$WORK/early_fail/log/gate-1.txt" | grep -qF "test_boom"
eq "$?" 1 "fixture: the failing test is not in the last 40 lines of the log"
has "$S" "run-gate: failure lines from the whole log (4 matched)" "the block is announced with its count"
has "$S" "FAILED tests/test_early.py::test_boom - assert 1 == 2" "the failing test is named"
has "$S" "1 failed, 12569 passed in 812.30s" "the pytest result line is shown"
has "$S" "test-gate: pytest FAILED (812s)" "the lane verdict is shown"
hasnt "$S" "capped at" "a short block says nothing about a cap"
first_named=$(grep -nF "FAILED tests/test_early.py::test_boom" "$S" | head -1 | cut -d: -f1)
last_pass=$(grep -nF "tests/test_ok_100.py::test_ok PASSED" "$S" | tail -1 | cut -d: -f1)
[ -n "$first_named" ] && [ -n "$last_pass" ] && [ "$first_named" -lt "$last_pass" ]
check "the block comes before the tail" "$?"

many=""
i=1
while [ "$i" -le 250 ]; do
    many="${many}FAILED tests/t.py::test_$i - boom
"
    i=$((i+1))
done
plan many_fail rc=1 "out=$many" "tail=$passing"
run many_fail
has "$WORK/many_fail/stdout" "capped at 200 of 250 lines" "a long block says it was capped"
# Only the block can print these: they are all above the tail.
eq "$(grep -cF "FAILED tests/t.py::" "$WORK/many_fail/stdout")" 200 "the block stops at 200 lines"

long="FAILED tests/t.py::test_long - $(printf '%01000d' 0)"
plan long_fail rc=1 "out=$long" "tail=$passing"
run long_fail
len=$(grep -F "FAILED tests/t.py::test_long" "$WORK/long_fail/stdout" | head -1 | awk '{ print length($0) }')
[ -n "$len" ] && [ "$len" -le 400 ]
check "a matched line is cut to 400 characters (got ${len:-none})" "$?"

# pytest prints captured output BEFORE its short summary, and `ERROR: ` is a
# generic pattern any test output can carry (kata jibot-code#qr2k): 250 such
# lines used to fill the cap before the FAILED node line, and the block named
# no test. The harness-only lines are kept first; the generic ones fill the
# rest, and everything prints in log order.
noise=""
i=1
while [ "$i" -le 250 ]; do
    noise="${noise}ERROR: captured log line $i
"
    i=$((i+1))
done
plan crowded rc=1 "out=${noise}=========================== short test summary info ============================
FAILED tests/test_loud.py::test_loud - assert False
1 failed, 3 passed in 9.10s
test-gate: pytest FAILED (9s)" "tail=$passing"
run crowded
S="$WORK/crowded/stdout"
has "$S" "FAILED tests/test_loud.py::test_loud - assert False" "a FAILED line after 250 ERROR: lines is still named"
has "$S" "1 failed, 3 passed in 9.10s" "and so is the result line"
has "$S" "test-gate: pytest FAILED (9s)" "and the lane verdict"
has "$S" "run-gate: failure block capped at 200 of 254 lines" "the cap still counts every matched line"
eq "$(grep -c "^ERROR: captured log line" "$S")" 196 "the generic lines fill what the harness lines leave"
has "$S" "ERROR: captured log line 196" "the generic lines kept are the first ones"
hasnt "$S" "ERROR: captured log line 197" "and none past the room left"
last_noise=$(grep -n "^ERROR: captured log line 196$" "$S" | head -1 | cut -d: -f1)
first_node=$(grep -nF "FAILED tests/test_loud.py::test_loud" "$S" | head -1 | cut -d: -f1)
[ -n "$last_noise" ] && [ -n "$first_node" ] && [ "$last_noise" -lt "$first_node" ]
check "the kept lines print in log order" "$?"

# A captured line that merely CONTAINS a harness phrase is not a harness
# line: 250 of them must not fill tier 1 ahead of the real node line.
fakes=""
i=1
while [ "$i" -le 125 ]; do
    fakes="${fakes}ERROR: subprocess crashed while running job $i
ERROR: see the short test summary info for $i
"
    i=$((i+1))
done
plan crowded_phrases rc=1 "out=${fakes}worker 'gw2' crashed while running 'tests/test_w.py::test_w'
=========================== short test summary info ============================
FAILED tests/test_w.py::test_w - worker 'gw2' crashed while running 'tests/test_w.py::test_w'
1 failed in 3.00s" "tail=$passing"
run crowded_phrases
S="$WORK/crowded_phrases/stdout"
has "$S" "FAILED tests/test_w.py::test_w - worker" "a node line after 250 harness-phrase captures is still named"
has "$S" "worker 'gw2' crashed while running 'tests/test_w.py::test_w'" "the real xdist crash line is named"
has "$S" "=========================== short test summary info" "the real summary header is named"
eq "$(grep -c "^ERROR: subprocess crashed while running job" "$S")" 98 "the phrase captures are generic, and fill only the room left"

# Unprefixed lookalikes too: only xdist's repr-quoted form is tier 1.
bare=""
i=1
while [ "$i" -le 250 ]; do
    bare="${bare}worker gw0 crashed while running job $i
"
    i=$((i+1))
done
plan crowded_bare rc=1 "out=${bare}=========================== short test summary info ============================
FAILED tests/test_b.py::test_b - boom
1 failed in 1.00s" "tail=$passing"
run crowded_bare
has "$WORK/crowded_bare/stdout" "FAILED tests/test_b.py::test_b - boom" "unquoted crash lookalikes do not crowd the node line out"
hasnt "$WORK/crowded_bare/stdout" "worker gw0 crashed while running job" "and are not failure lines at all"

# A colored pytest run: the escapes are stripped before matching.
esc=$(printf '\033')
plan colored rc=1 "out=${esc}[36m${esc}[1m=========================== short test summary info ============================${esc}[0m
${esc}[31mFAILED${esc}[0m tests/test_c.py::test_c - boom" "tail=$passing"
run colored
has "$WORK/colored/stdout" "FAILED tests/test_c.py::test_c - boom" "a colored node line is named, without its escapes"
has "$WORK/colored/stdout" "(2 matched)" "and so is the colored summary header"

# pytest's captured log records pad the level (`ERROR    name:file:line`),
# colored or not, and print before the summary: they are not node lines.
logs=""
i=1
while [ "$i" -le 250 ]; do
    logs="${logs}${esc}[31mERROR   ${esc}[0m root:test_l.py:$i boom $i
ERROR    root:test_l.py:$i plain $i
ERROR     worker:test_l.py:$i spaced logger $i
"
    i=$((i+1))
done
plan crowded_logs rc=1 "out=${logs}=========================== short test summary info ============================
ERROR tests/test_l.py::test_l - fixture boom
1 error in 1.00s" "tail=$passing"
run crowded_logs
has "$WORK/crowded_logs/stdout" "ERROR tests/test_l.py::test_l - fixture boom" "750 captured ERROR log records do not crowd the node line out"
has "$WORK/crowded_logs/stdout" "(3 matched)" "and are not failure lines at all"

# A session-level collection error has an empty node id: two spaces.
plan session_err rc=1 "out=ERROR  - pytest.UsageError: bad option
1 error in 0.10s" "tail=$passing"
run session_err
has "$WORK/session_err/stdout" "ERROR  - pytest.UsageError: bad option" "a session-level ERROR summary line is named"

# repr() picks double quotes for a node id holding an apostrophe.
plan crash_dq rc=1 "out=worker 'gw2' crashed while running \"tests/t.py::test_q[can't]\"" "tail=$passing"
run crash_dq
has "$WORK/crash_dq/stdout" "worker 'gw2' crashed while running \"tests/t.py::test_q[can't]\"" "a double-quoted xdist crash line is named"

# The merge is in log order on both sides: generic, harness, generic, harness.
plan interleaved rc=1 "out=ERROR: generic one
FAILED tests/t.py::test_a - boom
not ok 2 generic two
FAILED tests/t.py::test_b - boom
  FAIL: generic three" "tail=$passing"
run interleaved
sed -n '/^run-gate: failure lines from the whole log/,/^run-gate: end of failure lines/p' "$WORK/interleaved/stdout" > "$WORK/interleaved/block"
printf '%s\n' "run-gate: failure lines from the whole log (5 matched)" "ERROR: generic one" \
    "FAILED tests/t.py::test_a - boom" "not ok 2 generic two" "FAILED tests/t.py::test_b - boom" \
    "  FAIL: generic three" "run-gate: end of failure lines; the last 40 lines of the log follow" > "$WORK/interleaved/want"
cmp -s "$WORK/interleaved/block" "$WORK/interleaved/want"
check "tiers interleave in exact log order" "$?"

# More harness lines than the cap: they alone fill it, in log order.
plan many_tier1 rc=1 "out=${noise}${many}" "tail=$passing"
run many_tier1
eq "$(grep -cF "FAILED tests/t.py::" "$WORK/many_tier1/stdout")" 200 "250 node lines alone fill the cap"
eq "$(grep -c "^ERROR: captured log line" "$WORK/many_tier1/stdout")" 0 "and leave no room for generic lines"
has "$WORK/many_tier1/stdout" "capped at 200 of 500 lines" "and the count is the whole match"

# The cut counts bytes (LC_ALL=C), so it must not split a multibyte UTF-8
# character. A 29-byte prefix and 3-byte euro signs put byte 400 inside one.
euros=""
i=1
while [ "$i" -le 300 ]; do euros="${euros}€"; i=$((i+1)); done
plan utf8_fail rc=1 "out=FAILED tests/t.py::test_u - x${euros}" "tail=$passing"
run utf8_fail
grep -F "FAILED tests/t.py::test_u" "$WORK/utf8_fail/stdout" | head -1 > "$WORK/utf8_fail/line"
bytes=$(LC_ALL=C awk '{ print length($0) }' "$WORK/utf8_fail/line")
[ "${bytes:-0}" -le 400 ] && [ "${bytes:-0}" -ge 398 ]
check "a non-ASCII line is cut to at most 400 bytes and no more than one character short (got ${bytes:-none})" "$?"
python3 -c 'import sys; open(sys.argv[1], "rb").read().decode("utf-8")' "$WORK/utf8_fail/line" 2>/dev/null
check "the cut line is valid UTF-8" "$?"
eq "$(LC_ALL=C awk '{ print length($0) }' "$WORK/utf8_fail/line")" 398 "the cut backs off to the last whole character"

plan green_quiet rc=0 "out=FAILED tests/t.py::test_x - not really"
run green_quiet
hasnt "$WORK/green_quiet/stdout" "run-gate: failure lines" "a passed gate prints no failure block"

plan defer_quiet rc=2 "out=FAILED tests/t.py::test_x - store cold"
run defer_quiet
eq "$(outcome defer_quiet)" "outcome=deferred" "a deferred gate is still deferred"
hasnt "$WORK/defer_quiet/stdout" "run-gate: failure lines" "a deferred gate prints no failure block"

plan retry_fail rc.1=2 rc.2=1 "out.1=FAILED tests/t.py::test_first - cold" \
    "out.2=FAILED tests/t.py::test_second - boom" "tail.1=$passing" "tail.2=$passing"
run retry_fail
eq "$(outcome retry_fail)" "outcome=failed" "a defer then a failure is failed"
has "$WORK/retry_fail/stdout" "FAILED tests/t.py::test_second - boom" "the second attempt's failure is named"
hasnt "$WORK/retry_fail/stdout" "FAILED tests/t.py::test_first" "the deferred first attempt is not mined"
eq "$(grep -c "run-gate: failure lines" "$WORK/retry_fail/stdout")" 1 "one block, for the failed attempt only"

# Exit 0 decides first, as before: a passing gate whose log carries a
# store-miss marker and a failure-looking line is passed, once, with no block.
plan green_marker rc=0 "out=ERR_PNPM_NO_OFFLINE_TARBALL
FAILED tests/t.py::test_x - not really"
run green_marker
eq "$(outcome green_marker)" "outcome=passed" "exit 0 with a store-miss marker is still passed"
eq "$(exitrc green_marker)" 0 "and the step succeeds"
eq "$(cat "$WORK/green_marker/attempts")" 1 "and the gate ran once"
hasnt "$WORK/green_marker/stdout" "run-gate: failure lines" "and prints no failure block"

# pytest orders `passed` before `error`, so an error-only failure's result
# line starts with the passing count.
plan error_only rc=1 "out=ERROR tests/t.py::test_setup - fixture boom
1 passed, 1 error in 0.40s" "tail=$passing"
run error_only
has "$WORK/error_only/stdout" "1 passed, 1 error in 0.40s" "an error-only result line is named"
has "$WORK/error_only/stdout" "ERROR tests/t.py::test_setup - fixture boom" "and its ERROR node line"

# A failed gate whose log names nothing says so, rather than printing nothing.
plan no_match rc=1 "out=something broke" "tail=$passing"
run no_match
has "$WORK/no_match/stdout" "run-gate: no line in the whole log names a failure" "a failure with no named line says so"

plan harness_fail rc=1 "out=  FAIL: run-gate keeps the tail
not ok 7 lane guard refuses
test-gate: tests/test_x.sh FAILED
test-gate: pytest exited 137 — not a test verdict (5s)
py39-smoke: FAIL: repair rc=3
ERROR: test_probe (test_x.ProbeTests.test_probe)
[gw3] node down: Not properly terminated" "tail=$passing"
run harness_fail
has "$WORK/harness_fail/stdout" "py39-smoke: FAIL: repair rc=3" "a prefixed harness FAIL line is named"
has "$WORK/harness_fail/stdout" "ERROR: test_probe (test_x.ProbeTests.test_probe)" "a unittest ERROR line is named"
has "$WORK/harness_fail/stdout" "[gw3] node down: Not properly terminated" "an xdist worker that went down is named"
has "$WORK/harness_fail/stdout" "  FAIL: run-gate keeps the tail" "a shell harness FAIL line is named"
has "$WORK/harness_fail/stdout" "not ok 7 lane guard refuses" "a TAP not-ok line is named"
has "$WORK/harness_fail/stdout" "test-gate: pytest exited 137 — not a test verdict (5s)" "a non-verdict exit is named"

# --- run-gate.sh preflight: a host that cannot start the gate's interpreter is
# a DEFERRAL, never a failure (jp90). The gate itself must not run at all.
echo "== run-gate preflight =="
PF="$WORK/preflight"; mkdir -p "$PF/state" "$PF/bin"
echo 0 > "$PF/state/rc"
GATE_OUTCOME_FILE="$PF/outcome" RUN_GATE_PREFLIGHT="no-such-interpreter-q4av" \
    "$RUN_GATE" "$PF/scratch" "sh $WORK/gate.sh $PF/state" > "$PF/log" 2>&1
eq "$?" 1 "a missing interpreter exits non-zero (the pull request leaves the queue)"
has "$PF/outcome" "outcome=deferred" "a missing interpreter is DEFERRED, not failed"
[ ! -e "$PF/state/attempts" ]
check "the gate is not run at all when the preflight fails" "$?"
# An interpreter that exists but cannot start (exit 126/127 territory).
printf '#!/bin/sh\nexit 127\n' > "$PF/bin/broken-python"; chmod +x "$PF/bin/broken-python"
PATH="$PF/bin:$PATH" GATE_OUTCOME_FILE="$PF/outcome2" RUN_GATE_PREFLIGHT="broken-python" \
    "$RUN_GATE" "$PF/scratch2" "sh $WORK/gate.sh $PF/state" > "$PF/log2" 2>&1
has "$PF/outcome2" "outcome=deferred" "an interpreter that cannot start is DEFERRED"
# A python that answers --version and cannot initialize (a lost standard
# library): --version is handled before start-up, so a --version probe passes it.
printf '#!/bin/sh\n[ "$1" = --version ] && { echo "Python 3.99"; exit 0; }\necho "Fatal Python error: init_fs_encoding" >&2; exit 1\n' > "$PF/bin/python3-hollow"
chmod +x "$PF/bin/python3-hollow"
PATH="$PF/bin:$PATH" GATE_OUTCOME_FILE="$PF/outcome4" RUN_GATE_PREFLIGHT="python3-hollow" \
    "$RUN_GATE" "$PF/scratch4" "sh $WORK/gate.sh $PF/state" > "$PF/log4" 2>&1
has "$PF/outcome4" "outcome=deferred" "a python that answers --version but cannot start is DEFERRED"
# And the control: with a working preflight a FAILING gate is still a failure.
# The working interpreter is a fixture, not `sh`: the preflight probes a
# non-python tool with `--version`, which dash (Ubuntu's sh) rejects, and this
# suite runs in the hosted gate on Linux (jimemo#n5tz).
printf '#!/bin/sh\necho "ok-interpreter 1.0"\n' > "$PF/bin/ok-interpreter"
chmod +x "$PF/bin/ok-interpreter"
echo 1 > "$PF/state/rc"
PATH="$PF/bin:$PATH" GATE_OUTCOME_FILE="$PF/outcome3" RUN_GATE_PREFLIGHT="ok-interpreter" \
    "$RUN_GATE" "$PF/scratch3" "sh $WORK/gate.sh $PF/state" > "$PF/log3" 2>&1
has "$PF/outcome3" "outcome=failed" "a working host and a failing gate is still FAILED"

echo
echo "test_ci_gate: $PASS passed, $FAIL failed"
if [ "$FAIL" != 0 ]; then
    echo "failed:$FAILED"
    exit 1
fi
exit 0
