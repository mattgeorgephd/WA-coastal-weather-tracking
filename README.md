# WA coastal weather tracking: fishable days, La Push

[![Tests](https://github.com/mattgeorgephd/WA-coastal-weather-tracking/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/mattgeorgephd/WA-coastal-weather-tracking/actions/workflows/tests.yml)

Each winter day a fisheries technician fills in a table of weather and bar
conditions for La Push ("Fishable Days, La Push") from screenshots of public
NOAA and Coast Guard web pages. This repository reads the same screenshots
and fills in the weather columns automatically. The screenshots stay the
record: every automatic value names the file it came from, so a person can
check it.

The pipeline does not decide anything. **FISHABLE (column C), the crab
landings (columns U and V) and the arithmetic of column H are left exactly as
the people who own the table define them.** Column C is never written.
Column H stays the table's own formula, F + G.

## How it works

1. **Capture.** Zapier workflows take eight PDF screenshots every day (seven
   pages at about 9 am Pacific time, and the bar report again at 11 am) and
   file each PDF in a Dropbox folder. The workflow sources are in
   `zapier/workflows/`.
2. **Hand-off.** Each workflow then adds a small pointer file to the
   `captures` branch of this repository:

   ```
   inbox/2026-12-01_090014_NOAA_Forecast.json
   {"name": "2026-12-01_090014_NOAA_Forecast.pdf",
    "pdf_url": "https://storage.googleapis.com/getscreenshot-storage/pdfXXXX.pdf",
    "label": "NOAA_Forecast", "stamp": "2026-12-01_090014",
    "dropbox_path": "/Fishable_days/2026-12-01_090014_NOAA_Forecast.pdf"}
   ```
3. **Read.** The push starts the GitHub Action
   (`.github/workflows/update-table.yml`). It downloads each waiting PDF,
   reads its text with `pdftotext`, and stores one small JSON record per
   capture in `data/<season>/captures/`. The PDF is not stored. The used
   pointer is deleted; a pointer that fails is moved to `inbox/failed/` with
   the reason.
4. **Build.** From all records of the season the Action rebuilds
   `data/<season>/table_auto.csv`, `data/<season>/captures.csv` and the AUTO
   workbook `output/<season>/Fishable_Days_La_Push.<years>.AUTO.xlsx`, and
   commits them to `captures`.
5. **Deliver.** Two small Zapier workflows copy the AUTO workbook into the
   Dropbox folder, beside the screenshots: one at 9:30 am and one at
   11:30 am, after the second bar report. Each looks the file up on GitHub
   first, so a missing file is never copied over a good one. Both run the
   same source, `zapier/workflows/fishable-days-auto-table-to-dropbox.ts`;
   the 11:30 one only has another name and trigger time.
6. **Watch.** One more Zapier workflow looks at the `captures` branch at
   9:15 am and sends an email when the day's row or one of the seven 9 am
   captures is missing. See
   [Checking that a day went through](#checking-that-a-day-went-through).

A season runs from July to June and is written `2026-27`.

Which service runs which part, what each one counts for it (Zapier's tasks,
GitHub's runs, the daily check) and what happens at the limits is described
in [docs/HOW_IT_RUNS.md](docs/HOW_IT_RUNS.md).

This repository is public, so the copies in `zapier/workflows/` leave out
two values that the workflows on Zapier hold: the Dropbox root ID
(`YOUR_DROPBOX_ROOT_ID`) and the address the alert writes to
(`YOUR_EMAIL_ADDRESS`).

### The two branches

`main` holds the code, the tests, the documents and the workflow files.
Everything written by machines (the pointer files, `data/` and `output/`)
lives on the branch `captures`, so the history of `main` stays readable. The
file of the Action, `update-table.yml`, is the same on both branches; a push
to `captures` starts the copy that is on `captures`. The file that runs the
tests, `tests.yml`, is not on `captures`, which holds no code. How a commit
gets to `main` is described under "Changing the code on `main`" below.

The latest AUTO workbook can be downloaded from

```
https://raw.githubusercontent.com/mattgeorgephd/WA-coastal-weather-tracking/captures/output/<season>/<file>
```

for example `.../captures/output/2026-27/Fishable_Days_La_Push.2026.2027.AUTO.xlsx`.

### When the Action runs

* on every push to `captures` that touches `inbox/`;
* on a daily schedule set for 19:30 UTC (11:30 am Pacific standard time), as a
  safety net that does not keep to that time (see below);
* by hand from the Actions tab. A manual run can also rebuild one season from
  its stored records, which is the way to apply a change in the rules.

Do not count on the scheduled run for timing. GitHub starts scheduled runs
late when it is busy and can skip one: "The `schedule` event can be delayed
during periods of high loads of GitHub Actions workflow runs", and "some
queued jobs may be dropped"
([GitHub Docs, the `schedule` event](https://docs.github.com/en/actions/writing-workflows/choosing-when-your-workflow-runs/events-that-trigger-workflows#schedule)).
In the first two days of the 2026-27 season, the run set for December 1
started about 20 hours late, and the run set for December 2 had not started
two hours after its time. Nothing in the flow waits for it. Each capture
starts a run of its own, and the copies to Dropbox are made by Zapier at 9:30
and 11:30 am. The scheduled run only matters when a pointer is still waiting
in `inbox/` after a run that did not finish, and the next capture's run takes
that pointer in as well.

Because the Action has a schedule, GitHub can switch it off between seasons:
"In a public repository, scheduled workflows are automatically disabled when
no repository activity has occurred in 60 days"
([GitHub Docs, disabling and enabling a workflow](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows)).
Look before the first capture of a season; how is described in
[docs/HOW_IT_RUNS.md](docs/HOW_IT_RUNS.md#github-runs).

Only one run works at a time. A run takes in everything that is waiting, so
nothing is lost when several pointers arrive together. A run is marked as
failed when a pointer could not be taken in. GitHub then emails the account
that pushed the pointer, if that account has notifications for failed Actions
runs turned on.

### What has to be in place

* The branch `captures` exists and holds the same
  `.github/workflows/update-table.yml` as `main`.
* GitHub Actions may write to the repository. The workflow asks for
  `contents: write` and needs no secrets.
* Each capture workflow ends by creating its pointer file in `inbox/` on
  `captures`, with at least `name` (the PDF's file name) and `pdf_url` (an
  https link to the PDF on an allowed host).

## The AUTO workbook

The sheet `LaPush` has the weather columns in the same rows and columns as
the official table: title in A1, headers in rows 10 to 13, Dec 1 in row 15,
through Mar 3 (later if captures continue). Columns C, U and V are empty and
labelled as filled by a person in the official table. H is F + G and M is
K + L as formulas, with their results stored in the file so that previews
show numbers too. Column N follows the technician's convention: "NO
RESTRICTIONS" on green, "RESTRICTED" on yellow with a cell note holding the
restriction text. "LIGHT/VARIABLE" is written in I with I and J merged.

The sheet `Review` has one row per date: the flags for that day, the
automatic values, the file each one came from, when it was captured, the
page's own observation or issue time, and three aids (see below).

The file is rebuilt from the stored records on every run. Anything typed
into it is lost at the next run, so checks are recorded in the official
table, not here. The same captures always give the same file, byte for byte.

## What each column is read from

| Col | Table heading | Page captured (file label) | What is read |
|---|---|---|---|
| D | Forecast wind, max speed (kt) | NWS marine zone forecast, zone PZZ150 (`NOAA_Forecast`) | First forecast period: the upper end of the first wind range stated. "SW wind 10 to 15 kt, rising to 15 to 20 kt" gives 15 |
| E | Forecast wind direction | same | Direction of that first range |
| F | Forecast seas, "max swell" (ft) | same | Upper end of the first "Seas" range |
| G | Forecast seas, "max wind wave" (ft) | same | Largest height listed under "Wave detail" |
| H | Combined seas | not written | The table's formula, F + G |
| I | Bar report wind, max speed (kt) | Coast Guard observation for the Quillayute River bar on the NWS Portland bar page (`Quillayute_River_Bar_Report`): the 9 am capture, or the 11 am capture when the 9 am report was not posted on time | Upper end of the wind range, or the text LIGHT/VARIABLE |
| J | Bar report wind direction | same | Wind direction |
| K | Bar report seas, "max swell" (ft) | same | Height in the main channel and at the buoy line; the "on the series" height when one is given |
| L | Bar report wind wave | not written | Left empty, as in the hand-filled table |
| M | Combined seas | not written | The table's formula, K + L |
| N | Bar crossing restrictions | same | RESTRICTED or NO RESTRICTIONS, as that report says. The cell note holds the restriction text |
| O | Buoy wind speed (kt) | NDBC station 46041, Cape Elizabeth (`Cape_Elizabeth_Buoy`) | Current wind speed |
| P | Buoy wind direction | same | Current wind direction |
| Q | Buoy seas, "max swell" (ft) | same | Swell Height (SwH) in the wave summary |
| R | DI station wind speed (kt) | NDBC station DESW1, Destruction Island (`DI_Station`) | Current wind speed |
| S | DI station wind direction | same | Wind direction when the page shows one (so far it has not) |
| T | Bogachiel River at flood level | NWPS gauge BOGW1 (`Bogachiel_River`) | YES when the observed stage is at or above flood stage (37 ft) or the page carries a Flood Warning, else NO |
| C, U, V | FISHABLE, crab landings | filled by a person | Never written |

The 11 am bar report is a backup. The 9 am report is used whenever it holds
an observation from that day. When it does not (the Coast Guard had not
posted yet, so the page still showed an earlier day's report, or none), the
11 am capture is used and the day is flagged. When neither capture holds a
report from that day, columns I, J, K and N are left empty and the day is
flagged: an older report is never passed off as the day's. A rule that looks
at both reports for column N (`restricted_if_any`) is kept beside the
default.

Two more pages are captured each day. The all-bars page
(`Coastal_Bar_Reports`) stands in when the bar report page was captured with
an empty observation; the day is then flagged. The coastal waters forecast
(`NOAA_coastal_waters_forecast`) is recorded but not read.

The pages, all public:

| File label | Page |
|---|---|
| `NOAA_Forecast` | https://marine.weather.gov/MapClick.php?zoneid=PZZ150&TextType=2 |
| `Quillayute_River_Bar_Report` | https://www.weather.gov/pqr/barcams |
| `Coastal_Bar_Reports` | https://www.weather.gov/pqr/AllBars |
| `Cape_Elizabeth_Buoy` | https://www.ndbc.noaa.gov/station_page.php?station=46041 |
| `DI_Station` | https://www.ndbc.noaa.gov/station_page.php?station=DESW1&tz=PST |
| `Bogachiel_River` | https://water.noaa.gov/gauges/bogw1 |
| `NOAA_coastal_waters_forecast` | https://forecast.weather.gov/product.php?site=SEW&issuedby=SEW&product=CWF |

The rules follow the way the table is filled in: the first forecast range
and one morning reading. Rules that take a maximum over the period or
the day, or the buoy's significant wave height, are kept beside them in
`fishable_days/derive.py` and can be switched on in one place,
`DEFAULT_RULES`, if the people who own the table decide the method should
change.

## How well it matches the hand-filled table

The rules were chosen by comparing them with 37 days filled in by hand in
2025-26 (Dec 1 to Jan 6). Days out of 37 on which the
automatic value equals the hand-entered one:

| D | E | F | G | I | J | K | N | O | P | Q | R | S | T |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 36 | 37 | 32 | 32 | 37 | 35 | 33 | 36 | 35 | 36 | 35 | 37 | 37 | 35 |

That is 493 of 518 cells, 95.2 percent. Taken as a pair, F and G agree on
all 37 days. The remaining differences come from days when a capture was
missing or the page was still loading (the day is flagged), from rounding,
and from free text in the forecast or the bar report that can be read in more
than one way.

Across the archived captures of three seasons (954 pages read), 27 had a
field that could not be read or had to be inferred: an empty or unusually
worded bar report, or a river page still loading. The 42 river captures of
2023-24 are not counted; that older page showed the level only as an image.
Each such case is flagged on the day it affects.

To repeat the comparison you need the hand-filled workbook, which is not in
this repository:

```
python3 tools/validate_2025_26.py --archive /path/to/the/PDF/folders --truth /path/to/hand-filled.xlsx
```

## How a technician checks a day

Details are in [docs/TECHNICIAN_CHECK.md](docs/TECHNICIAN_CHECK.md). In short:

1. Open the AUTO workbook and go to the `Review` sheet. Find the date.
2. Read the Flags column. No flag means every expected page was captured at
   the usual time and read without trouble.
3. For any value you want to confirm, open the PDF named in the row and
   compare. The capture time and the page's own time are beside the file name.
4. Copy the values you accept into the official table and record your check
   there.

The three AID columns apply the weather clause (seas 12 ft or less, wind
25 kt or less, river below flood stage) to one source at a time: forecast
(F and D), bar report (K and I), buoy (Q and O), each with river T. They are
aids, not determinations.

## Running it yourself

You need Python 3.10 or newer, `openpyxl`, and `pdftotext` from poppler-utils:

```
sudo apt-get install poppler-utils        # macOS: brew install poppler
python3 -m pip install openpyxl pytest
python3 -m pytest                          # all tests run offline
```

Commands (paths are relative to the current directory, or to `--root`):

```
# take in every pointer waiting in inbox/, then rebuild
python3 -m fishable_days ingest-inbox

# take in one capture, from a link or from a PDF on disk
python3 -m fishable_days ingest --url URL --name 2026-12-01_090014_NOAA_Forecast.pdf
python3 -m fishable_days ingest --file some.pdf --name 2026-12-01_090014_NOAA_Forecast.pdf

# rebuild a season's CSV files and AUTO workbook from its stored records
python3 -m fishable_days rebuild --season 2026-27

# backfill: read a whole folder of capture PDFs
python3 -m fishable_days update --source local --pdf-dir "/path/2025-26 - archive" --season 2025-26
```

Links are followed only over https to `storage.googleapis.com` and to
subdomains of `dl.dropboxusercontent.com`, up to 10 MB, and the download
must be a PDF. A file name must match the pattern of the daily captures.

If a pointer ends up in `inbox/failed/`, read its `error` field. To try it
again, move the file back to `inbox/` on the `captures` branch. The capture
service keeps each PDF for 30 days, so the link works for that long. After
that, use `ingest --file` with the copy in Dropbox.

### Tests on GitHub

`.github/workflows/tests.yml` runs the same tests on GitHub on every push of
code (every branch but `captures`), on pull requests, and by hand from the
Actions tab. Each run uses three versions of Python: 3.10 (the oldest named
above), 3.12 (the one the Action uses) and 3.13. A run fails when a test
fails, and also when a test is skipped, because everything the tests need is
installed there. The last job, `All tests`, sums the run up: it passes only
when the tests passed on every version.

The badge at the top of this page shows the latest result on `main`. GitHub
emails the account that started a run when it fails, if that account has
notifications for failed Actions runs turned on.

### Changing the code on `main`

The Action reads the next captures with whatever is on `main`. So a commit
goes to `main` only after `All tests` has passed for that same commit:

1. Commit on a working branch and push it. The tests start by themselves.
2. When `All tests` is green, push the same commit to `main`, for example
   with `git push origin HEAD:main`, or merge the pull request (both of its
   runs have to be green, see below).

GitHub enforces this when `main` is a protected branch that requires the
check `All tests`
([GitHub Docs, about protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)).
It then refuses a push to `main` of a commit whose tests have not run or
have failed, and it refuses force pushes to `main` and deleting it. A
refused push of a commit whose tests have not run ends like this:

```
remote: error: GH006: Protected branch update failed for refs/heads/main.
remote: - Required status check "All tests" is expected.
 ! [remote rejected] HEAD -> main (protected branch hook declined)
```

After a run that failed or was cancelled, the second line ends with "is
failing".

The rule is a setting of the repository, not a file in it, so this page
cannot show whether it is on. The owner switched it on on 3 December 2026,
like this
([GitHub Docs, managing a branch protection rule](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/managing-a-branch-protection-rule)):

1. On the repository's page click "Settings", then "Branches" (in the
   section "Code, planning, and automation"), then "Add classic branch
   protection rule".
2. Under "Branch name pattern" type `main`.
3. Select "Require status checks to pass before merging" and "Require
   branches to be up to date before merging". In the search field, find
   `All tests` and select it.
4. Select "Do not allow bypassing the above settings". Without it the rule
   leaves the owner out: "By default, the restrictions of a branch
   protection rule do not apply to people with admin permissions to the
   repository" (GitHub Docs, about protected branches).
5. Click "Create".

To see whether the rule is on, look at Settings, Branches, or run

```
gh api repos/mattgeorgephd/WA-coastal-weather-tracking/branches/main --jq .protected
```

which prints `true` when it is. The rule asks for the one check `All tests`,
so the list of Python versions can change without touching the setting. If
GitHub cannot run the tests and a fix cannot wait, the owner can switch the
rule off, and should switch it on again afterwards.

What the rule did in trials on 3 December 2026, the day it was switched on:

| The commit's test runs | Answer of `main` |
|---|---|
| none: the commit had not been pushed anywhere | refused, "is expected" |
| the run started by the push was still going | refused, "is expected" |
| the run started by the push had been cancelled | refused, "is failing" |
| that same run, started again, had passed | accepted |

Only the run that the push itself started counted. Runs started by hand
from the Actions tab were not looked at: one that failed did not hold back a
commit whose own run had passed, and one that passed did not release the
commit whose own run had been cancelled. So:

* When a run fails for a reason outside the code (it was cancelled, or
  GitHub's machine broke), start that same run again: "Re-run all jobs" on
  the run's page, or `gh run rerun` with the run's number. A new run started
  by hand does not help.
* GitHub does not always start the run at once. In one trial it started 2
  minutes 42 seconds after the push. Until the run has finished, `main`
  answers "is expected".

A pull request was tried the same evening
([pull request 1](https://github.com/mattgeorgephd/WA-coastal-weather-tracking/pull/1)).
A pull request from a branch of this repository starts two runs for its
newest commit, one for the push and one for the pull request, and `main`
wanted both of them:

| The two runs of the newest commit | Answer to "merge" |
|---|---|
| both still going | refused, "is expected" |
| the push's run passed, the pull request's run had been cancelled | refused, "is failing" |
| the pull request's run passed, the push's run had been cancelled | refused, "is failing" |
| both passed | merged |

GitHub shows such a pull request as blocked, and its answer to a merge is
the same sentence as for a push. A cancelled or broken run is started again
as described above.

That pull request was merged with "Create a merge commit", which puts the
tested commits on `main` as they are. Afterwards the working branch is moved
forward to `main` (`git merge --ff-only origin/main`, then a push), so that
both branches hold the same commits again.

## Checking that a day went through

Two checks watch the daily flow. Neither changes anything.

### The morning alert

The Zapier workflow `fishable-days-morning-alert` starts at 9:15 am Pacific
time every day. By then the 9 am captures have normally been read: on the
first two days of the 2026-27 season the last of them was read by 9:06 am.
The workflow reads the list of files on the `captures` branch and the
season's `table_auto.csv` through the GitHub API. The morning has gone
through when the table has a row for the day and each of the seven 9 am
captures has a record. Then it sends nothing.

Otherwise it looks again ten minutes later. If something is still missing, it
sends one email, at about 9:25 am, before the first copy to Dropbox. The
email says for each of the seven captures how far it got, and where to look:

| In the email | What it means |
|---|---|
| read | its record is in `data/<season>/captures/` |
| reached GitHub, not read yet | its pointer is still waiting in `inbox/` |
| reached GitHub, could not be read | its pointer was moved to `inbox/failed/` |
| nothing reached GitHub | the capture workflow did not hand it over |

If GitHub cannot be read (three tries, 30 seconds apart, at each look), the
email says that instead of reporting a missing morning.

What the alert does not cover:

* **The values.** A row with empty cells or flags still counts as a row. The
  `Review` sheet and `tools/daily_check.py` show those.
* **The 11 am bar report and the copies in Dropbox.** It looks only at the
  9 am run, and only on GitHub.
* **Zapier itself.** The alert runs on the same Zapier account as the
  captures. If Zapier is down, or the account is paused or out of tasks, the
  captures stop and so does the alert. An empty inbox is therefore not proof
  of a good morning.
* **A late recovery.** One email is sent per morning. Nothing follows when
  the captures arrive later; the 11:30 am copy then has their values.

The email comes from an address at `zapiermail.com` under the name "Fishable
days alert". Add that sender to your contacts, or the first alert may be
filed as spam. Email by Zapier sends "up to 5 emails per day on Free or Trial
Zapier plans, or up to 10 emails per hour on paid Zapier plans" (the action's
own description), so keep test emails few.

**Switch the alert off when the captures are stopped** at the end of the
season. Left on, it sends an email every morning.

The source is `zapier/workflows/fishable-days-morning-alert.ts`. Its test
needs Node 22.18 or newer and no packages:

```
node zapier/tests/test_morning_alert.mjs
```

The test runs the source against a stand-in for GitHub and for the email
step. Like Zapier's engine, it refuses the clock, timers and the network
outside a step. `python3 -m pytest` runs it too where that Node is installed.

To check the copy on Zapier without sending anything, run the workflow there
with the input `{"self_test": true}`. It writes each kind of alert for a
made-up morning and returns a checksum of every email.
`node zapier/tests/test_morning_alert.mjs --self-test` prints the same list
from the source here; the two lists must be equal. To get a real test email,
run the workflow with
`{"id": "2026-11-30T09:15:07-08:00", "test": true, "wait_seconds": 5}`.
No capture exists for that day, so an email marked as a test arrives.

### The check from a clone

`tools/daily_check.py` reads the `captures` branch through git and says
whether the day's captures arrived and whether the day's row is complete. It
changes nothing and works from any clone:

```
python3 tools/daily_check.py                    # today and yesterday, Pacific time
python3 tools/daily_check.py --date 2026-12-02  # that day and the day before
python3 tools/daily_check.py --pdf-dir DIR      # also fetch the day's PDFs and their text
```

It looks at what is waiting in `inbox/` and what was moved to
`inbox/failed/`, at the captures that are due (seven at 9 am, the bar report
at 11 am), at the problems noted in each record, at the empty cells and flags
of the day's row, and at the same row in the AUTO workbook. It ends with
`RESULT: OK`, or with `RESULT: LOOK` and a numbered list. `LOOK` means a
person should look, not that something is broken: a flag on a value that was
read correctly is listed too. For the day before it lists only what is new
since 10:00 that morning, plus what is still open.

The check cannot see the Zapier side or Dropbox. It prints the workbook's
size and Dropbox content hash, so the copy in Dropbox can be compared with
the file on GitHub.

In the 2026-27 season a scheduled task of Claude Code runs this check every
morning at 9:45 am, adds what the script cannot see (the Zapier side and the
copy in Dropbox), compares the row with the PDFs and reports to the owner.
What it does and what it counts against is in
[docs/HOW_IT_RUNS.md](docs/HOW_IT_RUNS.md#the-daily-check).

## Optional: updating the official workbook in place

The daily flow above never touches the official table. For backfill, or if
the owners later want the pipeline to write into the official workbook, there
is a second path:

```
python3 -m fishable_days update --source local --pdf-dir DIR --season 2025-26 \
    --workbook official.xlsx --out filled.xlsx
```

It finds the date rows by reading the month in column A, the day in column B
and the season in the title, and fills only the weather cells (D, E, F, G, I,
J, K, N, O, P, Q, R, S, T) of those rows. Human edits win: the last value the
pipeline wrote to each cell is kept in a hidden sheet `_auto`, and a cell is
written only when it is empty or still holds that value. A value typed by a
person is never replaced; it is listed on the `Review` sheet instead. In this
variant the `Review` sheet has the columns "Checked by", "Checked on" and
"Notes", which belong to the person checking and are kept from run to run.
The criteria text box, the fonts, borders and notes of the workbook are
preserved, and formula results are stored in the file.

`tools/backfill_demo.py` runs this path on a copy of a hand-filled workbook
and reports how the automatic values compare.

## Repository layout

```
fishable_days/
  parsers.py     text of a captured page in, plain values out (one parser per page type)
  derive.py      one rule per table column; DEFAULT_RULES names the ones in use
  captures.py    PDF to capture record, and the JSON store
  table.py       records of a season to table rows, with provenance and flags
  layout.py      builds the AUTO workbook
  review.py      builds the Review sheet
  ingest.py      pointer files, download rules, rebuild
  workbook.py    optional: fills an existing workbook in place
  xlsxfix.py     keeps the text box, stores formula results, formats notes
  formulas.py    works out the table's simple formulas
  __main__.py    command line
tests/           pytest suite and text fixtures taken from public page captures
tools/           daily_check.py (did the day's captures arrive, is the row complete),
                 validate_2025_26.py (rules against a hand-filled season), backfill_demo.py
zapier/
  workflows/     sources of the Zapier workflows: the eight captures, the copy to
                 Dropbox, the morning alert
  tests/         test of the morning alert (Node)
docs/            TECHNICIAN_CHECK.md (checking a day against the screenshots),
                 HOW_IT_RUNS.md (who runs what, what is counted, the limits)
.github/workflows/
  update-table.yml   the Action that fills the table (the same file is on `captures`)
  tests.yml          runs the tests on GitHub; a commit goes to `main` only after they passed
```

On the `captures` branch:

```
inbox/                      pointer files waiting; inbox/failed/ for those that failed
data/<season>/captures/     one JSON record per capture
data/<season>/captures.csv  the same, one readable line per capture
data/<season>/table_auto.csv
output/<season>/Fishable_Days_La_Push.<years>.AUTO.xlsx
```

`table_auto.csv` and the AUTO workbook hold automatic weather values and
where they came from, nothing a person entered.

## Known limits

* The pipeline reads what a page showed when it was captured. If the page was
  wrong, late or still loading, so is the value. Flags point at these days.
* The bar report is typed by hand at the Coast Guard station, with varying
  wording and the odd typing slip. The reading is best effort, and anything
  inferred (a missing dash, missing units, a misspelt direction, a wind read
  from a later sentence or from a speed in knots that is not called wind) is
  flagged. A wording the parser has not met can still leave a cell empty.
  The day is then flagged, and the parser has to be taught the new wording.
  That happened on 3 Dec 2026, when "WIND CHOP" stood ahead of the wind
  sentence, and on 4 Dec 2026, when the report gave "5 TO 10 KNOTS EAST"
  without the word wind. So that such a lesson does not change what is read
  from older reports, every distinct bar report of 2025-26 is kept in the
  tests with what the parser read from it (`tests/test_bar_corpus.py`).
* A page that changes its layout may stop being read. The affected cells then
  stay empty and the day is flagged; nothing is guessed.
* Column S stays empty because the Destruction Island page shows no wind
  direction.
* Times are Pacific time, taken from the file name. The usual window is 8:30
  to 10:30 am (to 12:30 for the bar report). A capture from another hour is
  used only when the scheduled one is missing, and is flagged.
* Records keep the parsed values, not the PDF. A change in the rules can be
  applied to past days with `rebuild`; a change in a parser needs the PDFs
  again.
* Stored formula results cover the simple formulas the table uses (sums, IF,
  plain arithmetic). Excel and LibreOffice recalculate on opening in any case.
* The AUTO workbook is rewritten on every run, about eight times a day in
  season, which adds roughly 40 KB to the history of `captures` each time.
* The captures, the copies and the alert run on one Zapier account and use
  about 930 tasks in a month of 31 days. If the account's plan holds fewer
  and its pay-per-task billing is off, all of them stop at the plan's limit,
  the alert included ([docs/HOW_IT_RUNS.md](docs/HOW_IT_RUNS.md#the-month-and-the-plans-limit)).
* GitHub switches a scheduled workflow off after 60 days without activity in
  the repository, so the Action may have to be enabled again before a season
  starts ([docs/HOW_IT_RUNS.md](docs/HOW_IT_RUNS.md#github-runs)).
* The copies to Dropbox download the workbook from
  `raw.githubusercontent.com`, which lets a file be reused for five minutes
  (`cache-control: max-age=300`). If the workbook changes in the five minutes
  before a copy, and someone downloaded it in that time, the copy can be the
  older file. The next copy carries the change.
* In the optional in-place path the workbook is saved with openpyxl, which
  drops parts it does not know: the printer settings and the separate
  sensitivity-label part (the label kept in the document properties stays).
  Close the workbook before it is updated, and do not delete the hidden
  `_auto` sheet: without it the pipeline treats every filled cell as typed by
  a person and stops updating it.
