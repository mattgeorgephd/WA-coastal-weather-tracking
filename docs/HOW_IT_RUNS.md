# What runs each day, what watches it, and what is counted

Three services do the daily work and a fourth watches it. This page says
which one does what, what each of them counts or charges for it, and what
happens at the limits. It was written on 6 December 2026, in the first week
of the 2026-27 season. The counting rules belong to Zapier, GitHub and
Anthropic and can change, so each one is quoted with its link.

How a capture becomes a table row is described in the
[README](../README.md#how-it-works). How a technician checks a day is in
[TECHNICIAN_CHECK.md](TECHNICIAN_CHECK.md).

## In short

* **Zapier counts tasks.** The eleven workflows use 30 tasks on a normal day,
  about 930 in a month of 31 days.
* **What GitHub does is not counted by Zapier**, and GitHub does not charge
  for it either, because this repository is public.
* **The daily check is not a Zap.** It is a scheduled task of Claude Code and
  counts against the owner's Claude plan. The calls it makes through Zapier
  are free until 5 January 2027. From that day each one is a task, and the
  check is set to make one a day.

## Who does what

| Piece | Runs on | When (Pacific time) | Counted by |
|---|---|---|---|
| Eight capture workflows: screenshot, file in Dropbox, pointer file on GitHub | Zapier | 9:00 am (seven pages) and 11:00 am (the bar report again) | Zapier: 3 tasks a run |
| The Action that reads the PDFs and rebuilds the table (`update-table.yml`) | GitHub Actions | at every pointer file, about eight times a day; also on its own schedule and by hand | GitHub: free here |
| The morning alert | Zapier | 9:15 am | Zapier: 2 tasks on a good morning |
| Two copies of the AUTO workbook to Dropbox | Zapier | 9:30 and 11:30 am | Zapier: 2 tasks a run |
| The tests (`tests.yml`) | GitHub Actions | at every push of code | GitHub: free here |
| The daily check | Claude Code, as a scheduled task | 9:45 am, and 11:40 am on a day without a 9 am bar report | the owner's Claude plan; Zapier only for the calls made through Zapier |

## Zapier: tasks

Zapier counts tasks, not workflows or runs: "A task is any successful action
that runs in Zapier. Only successful actions count toward your task usage."
The workflows here are of the kind Zapier calls Next Gen Zaps, which are
counted at "The same rates as Classic Zaps, and 1 task for each Proxy API
call"
([Zapier Help, How is task usage measured in Zapier?](https://help.zapier.com/hc/en-us/articles/8496196837261-How-is-task-usage-measured-in-Zapier),
as updated on 1 December 2026). In the sources in `zapier/workflows/`, an
action is a call of `sdk.runAction`, and a Proxy API call is a call of
`sdk.fetch`.

| Workflow | Runs a day | What Zapier counts in one run | Tasks a run | Tasks a day |
|---|---|---|---|---|
| A capture | 8 | the screenshot, the file in Dropbox, the pointer file on GitHub | 3 | 24 |
| A copy to Dropbox | 2 | the lookup on GitHub, the file in Dropbox | 2 | 4 |
| The morning alert | 1 | two reads of GitHub: the list of files, then the table | 2 | 2 |
| **All eleven workflows** | | | | **30** |

`tests/test_how_it_runs.py` holds this table against the sources, so a
workflow that gains or loses a step cannot leave it wrong unnoticed. The
account's own count agreed: two readings of its usage page, taken on 3 and
5 December 2026 with two days of runs between them, differed by 60 tasks.

What does not count:

* the daily trigger that starts each workflow: "Zap triggers never use
  tasks";
* the waits between steps and the code that builds dates and file names: "In
  Next Gen Zaps, filters, formatting, loops, and branching do not use tasks";
* a step that fails.

What adds to the 30:

* **A step that is tried again.** A capture asks for the screenshot up to
  five times when no PDF comes back. How Zapier counts a try whose action
  succeeded but whose result the workflow turned down was not measured here.
  Expect one task for each such try.
* **A morning with something missing.** The alert then looks a second time
  (two more reads) and sends its email (one action): 5 tasks, not 2.
* **A run started by hand**, on Zapier or through Zapier's connector. It is a
  run like any other and uses that workflow's tasks.

### The month, and the plan's limit

A month of 31 days needs about 930 tasks. The plan used in 2026-27 includes
750 tasks a month, which is 25 days of runs. The count therefore passes the
plan's allowance on about the 25th day of each billing month: about 25 or
26 December 2026, and again about 25 January 2027 if the captures run that
long.

What happens then depends on one setting of the account, pay-per-task billing
([Zapier Help, How pay-per-task billing works in Zapier](https://help.zapier.com/hc/en-us/articles/15279018245901-How-pay-per-task-billing-works-in-Zapier),
as updated on 16 November 2026):

* **On:** the runs go on, and the tasks beyond the plan are charged one by
  one. "Your pay-per-task rate depends on your plan and billing cycle type.
  Check your Billing settings for the exact rate." In December 2026 that rate
  was $0.10 a task, so the 130 to 190 extra tasks of that month come to about
  $13 to $19. There is a ceiling: "This is set at 3 times your plan's task
  limit, which includes your plan allocation and optional pay-per-task
  usage", here 2,250 tasks, and "Zap workflows will stop running if your
  account reaches the maximum pay-per-task usage amount." A normal month
  stays far below it.
* **Off:** the workflows stop at the plan's limit until the next billing
  month. The article offers the switch for just that: "You can disable this
  feature in your account if you want your Zap workflows to stop running once
  you reach your plan's task limit." The morning alert is one of those
  workflows, so it stops too and sends nothing. Most of the captured pages
  show only their latest state, so a morning that was missed cannot be
  captured later.

**The owner confirmed on 6 December 2026 that pay-per-task billing is on.**
To look again: on Zapier's "Billing and usage" page, the tab "Billing
settings" has the section "Per-task billing" with the switch. "Only the
account owner can enable or disable pay-per-task billing on Professional and
Team plans." The tab "Usage Insights" of the same page shows the tasks used,
"grouped by product, including MCP"
([Zapier Docs, MCP usage and billing](https://docs.zapier.com/mcp/features/usage)).

## Zapier: calls made through its connector

The daily check (below) looks at Zapier and at Dropbox through Zapier's
connector for AI assistants, which Zapier calls MCP. Such a call is not a Zap
and starts no workflow. Zapier calls it a tool call and counts it like this
(How is task usage measured in Zapier?, linked above):

* "From November 23, 2026, at 12 pm ET until January 5, 2027, at 12 pm ET,
  successful tool calls use no tasks."
* "Starting January 5, 2027, at 12 pm ET, each successful tool call uses 1
  task." 12 pm Eastern time is 9 am Pacific time, so the check of 5 January
  2027 is the first whose calls count.
* "Failed tool calls do not count toward your task usage."

These tasks come out of the same allowance as the workflows' tasks: "If
pay-per-task billing is on: tool calls keep working up to a usage cap, and
Zapier charges for the extra tasks." If it is off, "tool calls stop until
your billing cycle resets" (MCP usage and billing, linked above).

That page lists three things as not counted: "Asking what tools are
available", "Authentication and setup" and "Viewing action history". It does
not say whether listing workflows and their runs is counted. The check is
planned as if it is.

## GitHub: runs

Nothing that GitHub does here is counted by Zapier. The Action that reads the
PDFs, the tests and GitHub's own scheduled run are jobs of GitHub Actions,
which GitHub starts when a commit arrives, at the set time, or by hand. What
Zapier counts is its own step that talks to GitHub: the pointer file a
capture creates (8 a day), the lookup a copy makes (2 a day) and the alert's
reads (2 a day). Those 12 are part of the 30 above.

GitHub does not charge for the runs: "GitHub Actions usage is free for
standard GitHub-hosted runners in public repositories, and for self-hosted
runners"
([GitHub Docs, Billing and usage](https://docs.github.com/en/actions/concepts/billing-and-usage)).
Both workflow files ask for `ubuntu-24.04`, a standard runner, and this
repository is public. If it were made private, the other rule of that page
would apply: "For private repositories, each GitHub account receives storage
and a monthly included compute usage, depending on the account's plan."

The image is named by its version on purpose. On 10 December 2026 a run on
`ubuntu-latest` got a newer image on which `poppler-utils` could not be
installed, and failed. With a fixed version, a new image arrives only when
someone changes the name and the tests have passed on it. GitHub retires old
images in time, so the name has to be moved on then.

Two things GitHub does on its own:

* **It starts scheduled runs late and can drop one**
  ([README, "When the Action runs"](../README.md#when-the-action-runs)).
  Nothing in the flow waits for that run.
* **It switches scheduled workflows off in a quiet repository.** "In a public
  repository, scheduled workflows are automatically disabled when no
  repository activity has occurred in 60 days"
  ([GitHub Docs, Disabling and enabling a workflow](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows)).
  `update-table.yml` has a schedule, so this can happen to it between
  seasons. GitHub's pages do not say whether a workflow that was switched off
  this way is still started by a push, and it has not been tried here. Until
  someone has seen it, assume that it is not, and look before the first
  capture of a season: on the repository's page click "Actions", then "Update
  fishable days table" in the list on the left. If GitHub shows the button
  "Enable workflow", click it. The command line does the same:

  ```
  gh workflow enable update-table.yml
  ```

  If the Action is off when the captures start, the pointer files wait in
  `inbox/`, and the morning alert reports the captures as "reached GitHub,
  not read yet".

## The daily check

A scheduled task of Claude Code, Anthropic's coding assistant, looks every
morning at 9:45 am Pacific time at how the day went and reports to the
owner. It was set up on 2 December 2026 and first ran the next morning. The
owner asked for it and can stop it at any time.

It is neither a Zap nor a GitHub workflow. "A cloud scheduled task, formerly
a routine, is a saved Claude Code configuration: a prompt, one or more
repositories, and a set of connectors, packaged once and run automatically"
([Claude Code Docs, Automate work with scheduled tasks](https://code.claude.com/docs/en/routines)).
It runs on the owner's Claude account and is counted there, like any session
in the cloud: "It counts toward your plan's usage limits alongside the rest
of your Claude and Claude Code usage, and there's no separate charge for the
cloud VM"
([Claude Code Docs, Claude Code on the web](https://code.claude.com/docs/en/claude-code-on-the-web)).

What it does each morning, and what each part touches:

| Part of the check | How | Counted by Zapier |
|---|---|---|
| The seven 9 am captures, the day's row, `inbox/`, yesterday's 11 am bar report; the tests and the rule on `main` | `tools/daily_check.py` and GitHub's command line, straight from GitHub | no |
| Every filled cell of the row against its page | the day's PDFs, downloaded from the links in the pointer files | no |
| The eleven workflows: switched on, not published again, yesterday's 11:30 copy made, the alert's 9:15 run | four read-only calls through Zapier's connector | as tool calls |
| The copy in Dropbox: the same file as on GitHub | one read-only call through Zapier's connector | as a tool call |
| The report, with a notification on the owner's phone when there is an issue | Claude | no |

So the check makes five tool calls a day, which use no tasks until 5 January
2027. From the check of that day it makes one a day, the one for Dropbox, and
on Mondays also the list of workflows: about 35 tasks a month. What that
gives up: the runs of the alert and of the 11:30 copy are no longer read
every day, and a workflow that was published again is noticed up to six days
late. A missing capture, a missing row, a value that does not match its page
or a copy that does not match is still seen the same morning, and the check
then makes the calls it needs to find the cause.

**A second look on some days.** When the Coast Guard has not posted the
day's bar report by 9 am, columns I, J, K and N are still empty at 9:45 and
wait for the 11 am capture. On such a day the check looks again at 11:40 am,
after the 11 am capture and the 11:30 copy: whether a report from that day
was posted, what the four cells hold now, whether they match the 11 am page,
and whether the copy in Dropbox has them. The owner asked for this on
7 December 2026, the first day of the 2026-27 season on which the 9 am page
still showed the report of the day before. On other days there is one check.
The second look makes two tool calls (the run of the 11:30 copy and the file
in Dropbox), and one from 5 January 2027 (the file in Dropbox).

The check observes. It starts no workflow and changes nothing on Zapier or
in Dropbox, and it cannot change the repository's settings, such as the rule
on `main`. There is one thing it may change, which the owner allowed on
4 December 2026: when the Coast Guard words a bar report in a way the parser
does not read, the check corrects the parser, through the tests and the
protected `main`
([README, "Changing the code on `main`"](../README.md#changing-the-code-on-main)),
has that day's bar captures read again, and reports afterwards. Reading
captures again is a push to `captures` made with git. It starts the Action
and uses no Zapier task.

## What to do when

| When | What |
|---|---|
| Before the first capture of a season | Look whether the Action is enabled (see "GitHub: runs"). Switch on the eleven workflows on Zapier. Look at the pay-per-task switch. Ask for the daily check again if it is wanted. |
| About the 25th day of a Zapier billing month | Nothing, as long as pay-per-task billing is on. The runs go on and the extra tasks are charged. |
| 5 January 2027, 9 am Pacific time | Calls through Zapier's connector start to count. The daily check drops to one a day by itself. |
| When the season ends | Switch off the eight captures, the two copies and the alert on Zapier. Left on, the alert sends an email every morning ([README, "The morning alert"](../README.md#the-morning-alert)). Stop the daily check; it also stops by itself after seven days without a capture. |

## Sources

* Zapier Help, [How is task usage measured in Zapier?](https://help.zapier.com/hc/en-us/articles/8496196837261-How-is-task-usage-measured-in-Zapier), as updated on 1 December 2026
* Zapier Help, [How pay-per-task billing works in Zapier](https://help.zapier.com/hc/en-us/articles/15279018245901-How-pay-per-task-billing-works-in-Zapier), as updated on 16 November 2026
* Zapier Docs, [MCP usage and billing](https://docs.zapier.com/mcp/features/usage)
* GitHub Docs, [Billing and usage](https://docs.github.com/en/actions/concepts/billing-and-usage)
* GitHub Docs, [Disabling and enabling a workflow](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows)
* Claude Code Docs, [Automate work with scheduled tasks](https://code.claude.com/docs/en/routines)
* Claude Code Docs, [Claude Code on the web](https://code.claude.com/docs/en/claude-code-on-the-web)

All were read on 6 December 2026.
