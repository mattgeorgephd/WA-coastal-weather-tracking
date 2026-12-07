"""docs/HOW_IT_RUNS.md: its count of Zapier tasks is held against the workflow sources.

Zapier counts one task for each successful app action of a workflow and one for each Proxy API
call (the document quotes the rule). In the sources an action is a call of sdk.runAction and a
Proxy API call is a call of sdk.fetch. A workflow that gains or loses such a call makes the
document's arithmetic wrong, and these tests say so.

The documents are public, like the sources, so they are also checked for addresses and for the
links and IDs that stay on Zapier and Claude.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / "zapier" / "workflows"
DOC = ROOT / "docs" / "HOW_IT_RUNS.md"

COPY = "fishable-days-auto-table-to-dropbox.ts"
ALERT = "fishable-days-morning-alert.ts"


def source(name):
    return (WORKFLOWS / name).read_text(encoding="utf-8")


def actions(text):
    """The apps of the app actions in a source, in the order they stand there."""
    return re.findall(r'\bsdk\.runAction\(\{\s*app(?:Key)?: "([^"]+)"', text)


def api_calls(text):
    """How many places in a source make a Proxy API call."""
    return len(re.findall(r"\bsdk\.fetch\(", text))


def task_rows():
    """The document's table of tasks: first cell -> [runs a day, tasks a run, tasks a day]."""
    rows = {}
    for line in DOC.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip().strip("*") for cell in line.strip().strip("|").split("|")]
        if len(cells) == 5 and cells[4].isdigit():
            rows[cells[0]] = [int(cell) if cell.isdigit() else None for cell in (cells[1], cells[3], cells[4])]
    return rows


def test_the_table_of_tasks_is_found():
    assert sorted(task_rows()) == ["A capture", "A copy to Dropbox", "All eleven workflows", "The morning alert"]


def test_a_capture_is_three_tasks():
    captures = sorted(p.name for p in WORKFLOWS.glob("*.ts") if p.name not in (COPY, ALERT))
    assert len(captures) == 8
    for name in captures:
        text = source(name)
        # the screenshot, the file in Dropbox, the pointer file on GitHub; nothing else that counts
        assert actions(text) == ["getscreenshot", "dropbox", "github"], name
        assert len(re.findall(r"\bsdk\.runAction\(", text)) == 3, name
        assert api_calls(text) == 0, name
    assert task_rows()["A capture"] == [8, 3, 24]


def test_a_copy_is_two_tasks():
    text = source(COPY)
    # one lookup on GitHub, made in lookUp(), which the workflow calls in one place
    assert api_calls(text) == 1
    assert len(re.findall(r"\blookUp\(", text)) == 2, "its definition and one call"
    assert actions(text) == ["dropbox"]
    assert len(re.findall(r"\bsdk\.runAction\(", text)) == 1
    # one source, two workflows on Zapier: 9:30 and 11:30 am (README, "How it works")
    assert task_rows()["A copy to Dropbox"] == [2, 2, 4]


def test_the_alert_is_two_tasks_on_a_good_morning():
    text = source(ALERT)
    # every read of GitHub goes through askGitHub(); a look reads the list of files, then the table
    assert api_calls(text) == 1
    assert len(re.findall(r"\bawait askGitHub\(", text)) == 2
    # the email is the only app action, and it is sent only when something is missing
    assert actions(text) == ["ZapierMailCLIAPI"]
    assert len(re.findall(r"\bsdk\.runAction\(", text)) == 1
    assert task_rows()["The morning alert"] == [1, 2, 2]
    # a morning with something missing: two looks and the email
    doc = DOC.read_text(encoding="utf-8")
    assert "5 tasks, not 2" in doc and 2 * 2 + 1 == 5


def test_the_day_and_the_month_add_up():
    rows = task_rows()
    parts = [rows[name] for name in ("A capture", "A copy to Dropbox", "The morning alert")]
    assert all(runs * each == day for runs, each, day in parts)
    total = sum(day for _, _, day in parts)
    assert rows["All eleven workflows"] == [None, None, total] and total == 30
    assert sum(runs for runs, _, _ in parts) == 11, "eleven workflows, each run once a day"
    doc = " ".join(DOC.read_text(encoding="utf-8").split())
    assert "use %d tasks on a normal day" % total in doc
    assert "about %d in a month of 31 days" % (total * 31) in doc
    # the plan of 2026-27: 750 tasks, which is 25 days of runs; the ceiling is three times the plan
    assert "750 tasks a month, which is %d days of runs" % (750 // total) in doc and 750 % total == 0
    assert "here {:,} tasks".format(3 * 750) in doc
    # the pointer files, the copies' lookups and the alert's reads are the steps that talk to GitHub
    assert "Those %d are part of the %d above" % (8 + 2 + 2, total) in doc


def test_the_daily_check_makes_five_calls():
    doc = " ".join(DOC.read_text(encoding="utf-8").split())
    assert "four read-only calls through Zapier's connector" in doc
    assert "one read-only call through Zapier's connector" in doc
    assert "makes five tool calls a day" in doc
    # the look at 11:40 am on a day without a 9 am bar report: the 11:30 copy's run and the file in Dropbox
    assert "9:45 am, and 11:40 am on a day without a 9 am bar report" in doc
    assert "The second look makes two tool calls" in doc


def test_what_the_document_says_about_the_github_workflows():
    files = {path.name: path.read_text(encoding="utf-8") for path in (ROOT / ".github" / "workflows").glob("*.yml")}
    assert sorted(files) == ["tests.yml", "update-table.yml"]
    doc = " ".join(DOC.read_text(encoding="utf-8").split())
    # GitHub's free use in a public repository is for standard runners
    for name, text in files.items():
        runners = re.findall(r"^\s*runs-on:\s*(\S+)\s*$", text, re.M)
        assert runners and set(runners) == {"ubuntu-latest"}, name
    assert "Both workflow files ask for `ubuntu-latest`" in doc
    # only a workflow with a schedule is switched off after 60 quiet days
    assert re.search(r"^  schedule:\s*$", files["update-table.yml"], re.M)
    assert not re.search(r"^\s*schedule:", files["tests.yml"], re.M)
    assert "`update-table.yml` has a schedule" in doc
    assert "gh workflow enable update-table.yml" in doc


def test_the_documents_hold_nothing_private():
    """This repository is public. Addresses and the links and IDs of Zapier, Dropbox and Claude stay out."""
    documents = [ROOT / "README.md"] + sorted((ROOT / "docs").glob("*.md"))
    assert DOC in documents and len(documents) >= 3
    for document in documents:
        text = document.read_text(encoding="utf-8")
        assert not re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}", text), document.name
        assert not re.search(r"connection_id|hooks\.zapier\.com|workflows/trigger/|zapier\.com/workflow/", text), document.name
        assert not re.search(r"\b(?:session|trig)_0[0-9A-Za-z]{8,}|\bid:[A-Za-z0-9_-]{12,}|\bdbid:", text), document.name
        assert not re.search(r"claude\.ai/code/session", text), document.name
