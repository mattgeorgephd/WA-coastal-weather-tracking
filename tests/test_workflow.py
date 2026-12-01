"""The GitHub workflow file, checked as text (no YAML library is needed to run the tests)."""

import re
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "update-table.yml"


def text():
    return WORKFLOW.read_text(encoding="utf-8")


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
    assert re.search(r"uses: actions/checkout@v4\s*\n\s*with:\s*\n\s*ref: main\s*\n\s*path: code", t)
    assert re.search(r"uses: actions/checkout@v4\s*\n\s*with:\s*\n\s*ref: captures\s*\n\s*path: store", t)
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
