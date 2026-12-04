"""The GitHub workflow files, checked as text (no YAML library is needed to run the tests).

update-table.yml fills the table and has to be the same file on "main" and on "captures".
tests.yml runs this test suite on GitHub and is not on "captures". A commit goes to "main" only
after the job named in REQUIRED_CHECK passed for it; GitHub enforces that when "main" is a
protected branch that requires the check (README, "Changing the code on main").
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
WORKFLOW = WORKFLOWS / "update-table.yml"
TESTS = WORKFLOWS / "tests.yml"

# The version of each action in use. These run on Node 24 ("using: node24" in the action.yml of
# each). checkout v4 and setup-python v5 ran on Node 20, which GitHub is retiring.
ACTIONS = {"actions/checkout": "v7", "actions/setup-python": "v7", "actions/setup-node": "v7"}

# The status check that the rule for "main" asks for (README, "Changing the code on main"). The
# rule is a setting of the repository on GitHub: a new name here needs the same change there, or a
# protected "main" takes no commit at all.
REQUIRED_CHECK = "All tests"


def text():
    return WORKFLOW.read_text(encoding="utf-8")


def suite_text():
    return TESTS.read_text(encoding="utf-8")


def uses(source):
    """``[(action, version)]`` in the order the steps name them."""
    return re.findall(r"^\s*(?:- )?uses: ([^@\s]+)@(\S+)\s*$", source, re.M)


def run_blocks(source):
    """The shell scripts of the workflow: the lines under each 'run: |'."""
    blocks, lines, i = [], source.splitlines(), 0
    while i < len(lines):
        m = re.match(r"^(\s*)run: \|\s*$", lines[i])
        i += 1
        if not m:
            continue
        indent, block = len(m.group(1)), []
        while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent):
            block.append(lines[i])
            i += 1
        blocks.append("\n".join(block))
    return blocks


def test_triggers():
    t = text()
    assert re.search(r"push:\s*\n\s*branches: \[captures\]\s*\n\s*paths: \['inbox/\*\*'\]", t)
    assert "workflow_dispatch:" in t
    assert re.search(r"schedule:\s*\n\s*- cron: '30 19 \* \* \*'", t)
    assert "repository_dispatch" not in t


def test_permissions_and_concurrency():
    t = text()
    assert re.search(r"^permissions:\s*\n\s+contents: write\s*$", t, re.M)
    assert re.search(r"^concurrency:\s*\n\s+group: fishable-days-ingest\s*\n\s+cancel-in-progress: false\s*$", t, re.M)


def test_code_comes_from_main_and_data_goes_to_captures():
    t = text()
    assert re.search(r"uses: actions/checkout@v7\s*\n\s*with:\s*\n\s*ref: main\s*\n\s*path: code", t)
    assert re.search(r"uses: actions/checkout@v7\s*\n\s*with:\s*\n\s*ref: captures\s*\n\s*path: store", t)
    assert "PYTHONPATH: ${{ github.workspace }}/code" in t
    assert t.count("working-directory: store") == 2
    assert "python-version: '3.12'" in t
    assert "sudo apt-get install -y poppler-utils" in t and "pip install \"openpyxl" in t
    assert "python -m fishable_days ingest-inbox" in t
    assert "git push origin HEAD:captures" in t and "git rebase origin/captures" in t
    assert "git push origin HEAD:main" not in t and "reset --hard" not in t


def test_no_secrets_and_no_event_text_inside_the_shell_scripts():
    t = text()
    assert "secrets." not in t and "DROPBOX" not in t.upper()
    blocks = run_blocks(t)
    assert len(blocks) == 4
    for block in blocks:
        assert "${{" not in block, "values reach the scripts through env, never by text substitution"
    assert 'REBUILD_SEASON: ${{ inputs.rebuild_season }}' in t
    assert '--season "$REBUILD_SEASON"' in t


def test_commit_step_only_stages_what_the_job_writes():
    t = text()
    assert "for dir in inbox data output; do" in t
    assert "git add -A -- \"$dir\"" in t
    assert "git add -A\n" not in t and "git add .\n" not in t
    assert "Nothing to commit." in t
    assert "for attempt in 1 2 3 4 5 6 7 8; do" in t


# ------------------------------------------------------- both files, and tests.yml

def test_actions_and_their_versions():
    assert uses(text()) == [("actions/checkout", "v7"), ("actions/checkout", "v7"), ("actions/setup-python", "v7")]
    assert uses(suite_text()) == [("actions/checkout", "v7"), ("actions/setup-python", "v7"), ("actions/setup-node", "v7")]
    for source in (text(), suite_text()):
        assert source.count("uses:") == len(uses(source))  # none written in a way the check above misses
        for name, version in uses(source):
            assert ACTIONS[name] == version


def test_the_tests_workflow_is_started_by_every_push_of_code():
    t = suite_text()
    assert re.search(r"^on:\s*\n\s+push:\s*\n\s+branches-ignore: \[captures\]\s*\n\s+pull_request:\s*\n\s+workflow_dispatch:\s*\n\s*\npermissions:", t, re.M)
    assert "pull_request_target" not in t and "workflow_run" not in t and "schedule:" not in t
    # A commit that a filter keeps the workflow from running on never gets its check, and "main"
    # would refuse it for good. So: every branch that holds code, and no filter by path.
    assert "branches:" not in t and "paths:" not in t and "paths-ignore:" not in t and "tags" not in t


def test_the_tests_workflow_can_change_nothing():
    t = suite_text()
    assert re.search(r"^permissions:\s*\n\s+contents: read\s*$", t, re.M)
    assert t.count("permissions:") == 1 and "write" not in t
    assert "persist-credentials: false" in t
    assert "secrets." not in t and "git push" not in t and "git commit" not in t
    blocks = run_blocks(t)
    assert len(blocks) == 3
    for block in blocks:
        assert "${{" not in block, "values reach the scripts through env, never by text substitution"


def test_the_tests_run_with_what_the_table_workflow_uses():
    t, table = suite_text(), text()
    version = re.search(r"python-version: '([\d.]+)'", table).group(1)
    matrix = re.search(r"^\s+python: \[([^\]]*)\]\s*$", t, re.M).group(1)
    assert version == "3.12" and "'%s'" % version in [v.strip() for v in matrix.split(",")]
    assert "python-version: ${{ matrix.python }}" in t and "fail-fast: false" in t
    pin = re.search(r'pip install ("openpyxl[^"]*")', table).group(1)
    assert pin == '"openpyxl>=3.1,<3.2"' and ("python -m pip install %s " % pin) in t
    assert "sudo apt-get install -y poppler-utils" in t
    assert "runs-on: ubuntu-latest" in t and "runs-on: ubuntu-latest" in table


def test_a_skipped_test_fails_the_run_on_github():
    t = suite_text()
    step = t[t.index("- name: Run the tests"):]
    # the result of pytest has to get past tee: without pipefail a failing test would not fail the step
    assert "shell: bash" in step
    assert re.search(r"\n\s+set -o pipefail\s*\n\s+python -m pytest -q -p no:cacheprovider -rs \| tee \"\$RUNNER_TEMP/pytest\.txt\"\s*\n", step)
    assert re.search(r"if grep -Eq '\[0-9\]\+ skipped' \"\$RUNNER_TEMP/pytest\.txt\"; then\s*\n\s*echo \"::error::[^\n]*\"\s*\n\s*exit 1\s*\n\s*fi", step)
    assert "node-version: '24'" in t  # tests/test_zapier_sources.py skips the alert test below Node 22.18


# ------------------------------------------- tests.yml and the rule on "main"

def test_one_job_sums_up_the_run_for_the_rule_on_main():
    t = suite_text()
    assert "\n  tests:\n" in t
    job = t[t.index("\n  all:\n"):]
    # always(): GitHub counts a skipped job as passed. Without it this job would be skipped, and so
    # pass, exactly when a test job failed or was cancelled.
    assert re.search(r"^\s+name: %s\s*\n\s+needs: tests\s*\n\s+if: \$\{\{ always\(\) \}\}\s*$" % REQUIRED_CHECK, job, re.M)
    assert "RESULT: ${{ needs.tests.result }}" in job
    assert t.count("name: %s\n" % REQUIRED_CHECK) == 1 and t.count("always()") == 2  # the job, and the comment on it
    assert "continue-on-error" not in t and "fail-fast: false" in t


def test_the_summing_up_job_passes_only_when_every_test_job_passed():
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not installed")
    script = run_blocks(suite_text())[-1]
    assert "$RESULT" in script
    for result, status in (("success", 0), ("failure", 1), ("cancelled", 1), ("skipped", 1), ("", 1)):
        env = {"RESULT": result, "PATH": os.environ.get("PATH", "")}
        done = subprocess.run([bash, "-e", "-c", script], env=env, capture_output=True, text=True, timeout=30)
        assert done.returncode == status, (result, done.stdout, done.stderr)
        assert ("::error::" in done.stdout) == (status == 1)


def test_a_run_started_by_hand_cannot_cancel_the_run_of_a_push():
    # For the rule on "main" GitHub looks at the run that the push itself started (trials of
    # 3 Dec 2026, README). On that day a run started by hand cancelled the run of a push that
    # shared its group, and "main" refused the commit as failing. Hence the event in the group.
    t = suite_text()
    assert re.search(r"^concurrency:\s*\n\s+group: tests-\$\{\{ github\.event_name \}\}-\$\{\{ github\.ref \}\}\s*\n\s+cancel-in-progress: true\s*$", t, re.M)
    assert t.count("concurrency:") == 1
    # nothing in the file makes a job depend on how the run was started
    assert "inputs" not in t and t.count("github.event_name") == 1
    assert t.count("if:") == 1  # always(), on the job that sums up
