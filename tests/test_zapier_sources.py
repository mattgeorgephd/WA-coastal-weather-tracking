"""The Zapier sources (zapier/workflows): the morning alert's own test, and nothing private in them.

The alert workflow is TypeScript and its test is written for Node (zapier/tests). It is started from
here so that `python3 -m pytest` covers the whole repository. Where Node 22.18 or newer is not
installed, that test is skipped.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / "zapier" / "workflows"
ALERT_TEST = ROOT / "zapier" / "tests" / "test_morning_alert.mjs"


def loads_typescript(version):
    """True for a Node version that loads a TypeScript file without a flag."""
    m = re.match(r"v?(\d+)\.(\d+)\.", version)
    if not m:
        return False
    major, minor = int(m.group(1)), int(m.group(2))
    return major > 23 or (major == 23 and minor >= 6) or (major == 22 and minor >= 18)


def node():
    path = shutil.which("node")
    if not path:
        return None
    try:
        version = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return path if loads_typescript(version) else None


def test_node_versions():
    assert loads_typescript("v22.18.0") and loads_typescript("v22.23.5")
    assert loads_typescript("v23.6.0") and loads_typescript("v24.0.1")
    assert not loads_typescript("v22.17.1") and not loads_typescript("v23.5.0")
    assert not loads_typescript("v20.19.0") and not loads_typescript("")


def test_morning_alert():
    path = node()
    if path is None:
        pytest.skip("needs Node 22.18 or newer")
    done = subprocess.run([path, str(ALERT_TEST)], capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stdout + done.stderr
    assert re.search(r"^all \d+ checks passed$", done.stdout, re.M), done.stdout


def test_sources_hold_nothing_private():
    """This repository is public. Addresses, Dropbox IDs and Zapier's own links and IDs stay on Zapier."""
    sources = sorted(WORKFLOWS.glob("*.ts"))
    assert len(sources) >= 10
    for source in sources:
        text = source.read_text(encoding="utf-8")
        assert not re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}", text), source.name
        assert not re.search(r"connection_id|hooks\.zapier\.com|workflows/trigger/", text), source.name
        for line in re.findall(r"^.*\broot_id\b.*$", text, re.M):
            assert '"YOUR_DROPBOX_ROOT_ID"' in line, "%s: %s" % (source.name, line.strip())
        for line in re.findall(r"^.*\bALERT_TO =.*$", text, re.M):
            assert '"YOUR_EMAIL_ADDRESS"' in line, "%s: %s" % (source.name, line.strip())
