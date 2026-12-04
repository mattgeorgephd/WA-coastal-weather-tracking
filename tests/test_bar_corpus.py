"""Last season's bar reports, read again: a change in how one of them is read has to be meant.

tests/fixtures/bar_reports_2025_26.json holds every distinct Coast Guard observation text for the
Quillayute River bar that the captures of 2025-26 showed (1 Dec 2025 to 28 Jan 2026, 111 texts),
each with what the parser read from it on 4 Dec 2026. The texts are public page text. The readings
are the parser's own and not a person's: they hold today's behaviour in place, they are not a
reference.

The bar report is typed by hand, and the parser is taught a new wording now and then. This test
makes sure that such a lesson does not change what is read from the reports it already knew. When a
change is meant to read one of these texts differently, change that entry in the JSON file in the
same commit and say so in the commit message.
"""

import json
from pathlib import Path

from fishable_days import parsers

CORPUS = Path(__file__).resolve().parent / "fixtures" / "bar_reports_2025_26.json"

# What stands before the conditions text on the page: the time and the status of the report.
HEADER = "12/1/2025 7:00:00 Restricted "


def entries():
    return json.loads(CORPUS.read_text(encoding="utf-8"))


def read(text):
    """The wind, the heights and the notes, as the parser gives them for a report with this text."""
    out = parsers._read_bar_block(HEADER + text, parsers._bar_result("Quillayute River Bar"))
    wind = out["wind"]
    return {
        "text": out["conditions"],
        "wind": [wind.get("lo_kt"), wind.get("hi_kt"), wind.get("dir"), wind.get("category"), wind.get("gust_kt")],
        "heights": [out["channel_buoy_hi_ft"], out["channel_buoy_series_hi_ft"],
                    out["channel_buoy_occasional_hi_ft"], out["mouth_hi_ft"]],
        "notes": out["problems"],
    }


def test_the_corpus_is_whole():
    found = entries()
    assert len(found) == 111
    assert len({e["text"] for e in found}) == 111, "every text once"
    assert all(set(e) == {"first_seen", "text", "wind", "heights", "notes"} for e in found)
    assert all("2025-12-01" <= e["first_seen"] <= "2026-01-28" for e in found)
    assert all(len(e["wind"]) == 5 and len(e["heights"]) == 4 for e in found)
    # every one of them gave a wind: a speed, or calm or light
    assert all(e["wind"][1] is not None or e["wind"][3] for e in found)


def test_every_report_of_2025_26_is_read_as_before():
    changed = []
    for entry in entries():
        got = read(entry["text"])
        want = {key: entry[key] for key in ("text", "wind", "heights", "notes")}
        if got != want:
            changed.append("%s  %s\n      was  wind %s  heights %s  notes %s\n      now  wind %s  heights %s  notes %s" % (
                entry["first_seen"], entry["text"][:110], want["wind"], want["heights"], want["notes"],
                got["wind"], got["heights"], got["notes"]))
    assert not changed, "%d of last season's reports are read differently:\n   %s" % (len(changed), "\n   ".join(changed[:10]))


def test_the_corpus_test_notices_a_change(monkeypatch):
    # the comparison above must be able to fail: read the first report with a wind stop that comes too early
    entry = entries()[0]
    assert read(entry["text"])["wind"] == entry["wind"]
    monkeypatch.setattr(parsers, "_WIND_STOP", parsers.re.compile(r"KNOTS?"))
    assert read(entry["text"])["wind"] != entry["wind"]
