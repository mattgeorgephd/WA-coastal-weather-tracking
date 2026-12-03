// Runs the morning alert workflow against a stand-in for GitHub and for the
// email step, and checks what it does. Nothing is sent and nothing is read
// from the network.
//
//   node zapier/tests/test_morning_alert.mjs
//   node zapier/tests/test_morning_alert.mjs --self-test
//
// The second form prints what the workflow's self test returns from this
// source: compare it with a run of the copy on Zapier that was started with
// the input { "self_test": true }.
//
// Needs a Node version that loads TypeScript files directly (22.18 or newer).

import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

// Older versions do not load a TypeScript file without a flag.
const [major, minor] = process.versions.node.split(".").map(Number);
if (!(major > 23 || (major === 23 && minor >= 6) || (major === 22 && minor >= 18))) {
  console.error(`This test needs Node 22.18 or newer. This is Node ${process.versions.node}.`);
  process.exit(2);
}

const here = dirname(fileURLToPath(import.meta.url));
const sourceFile = join(here, "..", "workflows", "fishable-days-morning-alert.ts");
const original = readFileSync(sourceFile, "utf8");

// The two Zapier packages are replaced by stand-ins; every other line of the
// workflow runs as it is.
const IMPORTS = [
  [
    'import { defineDurable } from "@zapier/zapier-durable";',
    "const defineDurable = (name: string, run: unknown) => ({ name, run });",
  ],
  [
    'import { createZapierSdk } from "@zapier/zapier-sdk";',
    "const createZapierSdk = () => (globalThis as any).__zapierStandIn;",
  ],
];
let source = original;
for (const [line, standIn] of IMPORTS) {
  assert.ok(source.includes(line), `the workflow no longer has the line: ${line}`);
  source = source.replace(line, standIn);
}
const alertTo = /const ALERT_TO = "([^"]+)";/.exec(original)?.[1];
assert.ok(alertTo, "ALERT_TO was not found in the workflow");

// ---- Stand-ins -------------------------------------------------------------------

const DAY = "2026-12-03";
const LABELS = [
  "NOAA_Forecast",
  "Quillayute_River_Bar_Report",
  "Coastal_Bar_Reports",
  "Cape_Elizabeth_Buoy",
  "DI_Station",
  "Bogachiel_River",
  "NOAA_coastal_waters_forecast",
];
const HEADER = "date,D,E,F,G,I,J,K,N,N_note,O,P,Q,R,S,T,flags";
const record = (label, day = DAY, time = "090036") =>
  `data/2026-27/captures/${day}_${time}_${label}.json`;
const waiting = (label, day = DAY, time = "090036") => `inbox/${day}_${time}_${label}.json`;
const failed = (label, day = DAY, time = "090036") =>
  `inbox/failed/${day}_${time}_${label}.json`;
const csv = (...days) => [HEADER, ...days.map((day) => `${day},25,S,8,8,,,,,,,,,,,NO,`)].join("\n") + "\n";

// Files that are on the branch every day and must never count.
const ALWAYS = [
  ".github/workflows/update-table.yml",
  "README.md",
  "data/2026-27/captures.csv",
  "data/2026-27/table_auto.csv",
  "inbox/.gitkeep",
  "inbox/README.md",
  "output/2026-27/Fishable_Days_La_Push.2026.2027.AUTO.xlsx",
  ...LABELS.map((label) => record(label, "2026-12-02")),
  record("Quillayute_River_Bar_Report", "2026-12-02", "110047"),
];

// What GitHub holds at one moment: the files, and the table's text.
const github = (paths, table = csv("2026-12-02")) => ({ paths: [...ALWAYS, ...paths], table });
const complete = github(LABELS.map((label) => record(label)), csv("2026-12-02", DAY));
const empty = github([]);
const down = { status: 503 };
const broken = { throws: "The connection to GitHub has expired" };

// GitHub wraps base64 at 60 characters; the workflow has to cope with that.
const wrapped = (text) => Buffer.from(text, "utf8").toString("base64").replace(/(.{60})/g, "$1\n");

async function run(moments, ...given) {
  // "moments" is what GitHub holds at the first look and, when there is a
  // second entry, from the second look on. Without a second argument the run
  // gets what the Schedule trigger sends.
  const input = given.length ? given[0] : { id: `${DAY}T09:15:07-08:00` };
  let moment = 0;
  clock = START;
  const log = [];
  const emails = [];
  const requests = [];
  const answer = (value) => ({ ok: true, status: 200, json: async () => value });
  Object.assign(standIn, {
    fetch: async (url, options) => {
      requests.push(url);
      assert.deepEqual(options, { connection: "github_connection", method: "GET" });
      assert.ok(url.startsWith("https://api.github.com/repos/mattgeorgephd/WA-coastal-weather-tracking/"), url);
      const now = moments[Math.min(moment, moments.length - 1)];
      if (now.throws) throw new Error(now.throws);
      if (now.status) return { ok: false, status: now.status, json: async () => ({}) };
      if (url.endsWith("/git/trees/captures?recursive=1")) {
        return answer({
          sha: "0".repeat(40),
          truncated: now.truncated === true,
          tree: now.paths.map((path) => ({
            path,
            type: "blob",
            sha: path.endsWith("table_auto.csv") ? "table".padEnd(40, "0") : "f".repeat(40),
          })),
        });
      }
      if (url.endsWith(`/git/blobs/${"table".padEnd(40, "0")}`)) {
        return answer({ encoding: "base64", content: wrapped(now.table) });
      }
      throw new Error(`unexpected request: ${url}`);
    },
    // The answer has the shape Email by Zapier returned in a draft run.
    runAction: async (action) => {
      emails.push(action);
      return {
        data: [
          {
            cc: [],
            to: [action.inputs.to],
            bcc: [],
            body: action.inputs.body,
            uuid: null,
            subject: action.inputs.subject,
            from_email: `${action.inputs.from_name} <no-reply@zapiermail.example>`,
          },
        ],
        meta: { id: "stand-in" },
      };
    },
  });
  const ctx = {
    // A step's result goes through JSON, as it does in the run's journal.
    step: async (first, second) => {
      const name = typeof first === "string" ? first : first.name;
      const body = typeof first === "string" ? second : first.run;
      log.push(`step ${name}`);
      insideStep += 1;
      try {
        return JSON.parse(JSON.stringify(await body()));
      } finally {
        insideStep -= 1;
      }
    },
    wait: async (name, seconds) => {
      log.push(`wait ${name} ${seconds}`);
      if (name === "wait-for-second-look") {
        moment += 1;
        clock += seconds * 1000;
      }
    },
  };
  const output = await workflow.run(ctx, input);
  return { output, log, emails, requests, email: emails[0]?.inputs };
}

const folder = mkdtempSync(join(tmpdir(), "morning-alert-"));
const copy = join(folder, "workflow.ts");
writeFileSync(copy, source);
// The workflow engine refuses the clock, random numbers, timers and the network
// outside a step, and a run that breaks the rule fails. The same rule is put
// in place here, so a slip shows up in this test and not on Zapier.
//
// The clock is a stand-in too. Each run starts at 9:15:07 am Pacific time on
// December 3, 2026, and the wait before the second look moves it on.
const RealDate = Date;
const START = RealDate.UTC(2026, 11, 3, 17, 15, 7);
let clock = START;
let insideStep = 0;
const refuse = (api) => {
  if (!insideStep) throw new Error(`${api} was called outside a step`);
};
globalThis.Date = new Proxy(RealDate, {
  apply: (target, self, args) => (refuse("Date()"), new target(clock).toString()),
  construct: (target, args, newTarget) => (
    refuse("new Date()"), Reflect.construct(target, args.length ? args : [clock], newTarget)
  ),
  get: (target, name, receiver) =>
    name === "now" ? () => (refuse("Date.now()"), clock) : Reflect.get(target, name, receiver),
});
for (const [owner, name] of [
  [Math, "random"],
  [globalThis, "fetch"],
  [globalThis, "setTimeout"],
  [globalThis, "setInterval"],
  [globalThis, "setImmediate"],
  [performance, "now"],
]) {
  const real = owner[name].bind(owner);
  owner[name] = (...args) => (refuse(`${name}()`), real(...args));
}

// The workflow makes its client once, when it is loaded, so the stand-in is one
// object whose two functions are replaced for each run.
const standIn = {};
globalThis.__zapierStandIn = standIn;
const workflow = (await import(pathToFileURL(copy).href)).default;

// ---- Checks -----------------------------------------------------------------------

const checks = [];
const check = (name, body) => checks.push([name, body]);

// Every email: who it goes to, and nothing odd in the text.
function sound(result) {
  assert.equal(result.emails.length, 1, "exactly one email");
  const action = result.emails[0];
  assert.equal(action.appKey, "ZapierMailCLIAPI");
  assert.equal(action.actionType, "write");
  assert.equal(action.actionKey, "outbound");
  assert.equal("connection" in action, false, "Email by Zapier takes no connection");
  assert.equal(action.inputs.to, alertTo);
  assert.equal(action.inputs.from_name, "Fishable days alert");
  for (const text of [action.inputs.subject, action.inputs.body]) {
    assert.doesNotMatch(text, /undefined|NaN|\[object|\u2014|\u2013/);
  }
  assert.match(action.inputs.body, /Thursday, December 3, 2026/);
  assert.match(action.inputs.body, /switch that workflow off in Zapier/);
  assert.equal(result.output.emailed, true);
  assert.equal(result.output.went_through, false);
  assert.equal(result.output.subject, action.inputs.subject);
  assert.equal(result.output.sent_from, "Fishable days alert <no-reply@zapiermail.example>");
  assert.equal(result.log.at(-1), "step send-alert-email");
}

check("the workflow has its name", () => {
  assert.equal(workflow.name, "fishable-days-morning-alert");
});

check("a morning that went through: one look, no wait, no email", async () => {
  const result = await run([complete]);
  assert.deepEqual(result.log, ["step first-look-try-1"]);
  assert.equal(result.emails.length, 0);
  assert.equal(result.output.went_through, true);
  assert.equal(result.output.emailed, false);
  assert.equal(result.output.day, DAY);
  assert.equal(result.requests.length, 2, "the file list and the table");
  assert.equal(result.output.first.at, "9:15 AM", "the Pacific clock time of the look");
});

check("late captures that arrive before the second look: no email", async () => {
  const result = await run([empty, complete]);
  assert.deepEqual(result.log, [
    "step first-look-try-1",
    "wait wait-for-second-look 600",
    "step second-look-try-1",
  ]);
  assert.equal(result.emails.length, 0);
  assert.equal(result.output.went_through, true);
});

check("nothing arrived: one email that names every capture workflow", async () => {
  const result = await run([empty]);
  sound(result);
  assert.equal(result.email.subject, "Fishable days: no row and no captures for Thu, Dec 3");
  assert.match(result.email.body, /The table has no row for today\. None of the 7 captures of the 9 am run has reached GitHub\./);
  for (const name of [
    "noaa-forecast-9-am",
    "quillayute-river-bar-report-9am",
    "coastal-bar-reports-9am",
    "cape-elizabeth-buoy-9-am",
    "di-station-9-am",
    "bogachiel-river-9-am",
    "noaa-coastal-waters-forecast-9am",
  ]) {
    assert.ok(result.email.body.includes(name), name);
  }
  assert.equal(result.email.body.includes("TEST"), false);
  assert.deepEqual(result.output.second.states, Array(7).fill("absent"));
  assert.ok(result.email.body.includes(
    "<p>This is what GitHub showed at 9:25 AM Pacific time. It was the second look; the first was at 9:15 AM.</p>",
  ));
});

check("some arrived: the email says where each missing capture stopped", async () => {
  const now = github(
    [
      record("NOAA_Forecast"),
      record("Quillayute_River_Bar_Report"),
      waiting("Coastal_Bar_Reports"),
      failed("Cape_Elizabeth_Buoy"),
      record("Bogachiel_River"),
      record("NOAA_coastal_waters_forecast"),
    ],
    csv("2026-12-02", DAY),
  );
  const result = await run([now]);
  sound(result);
  assert.equal(result.email.subject, "Fishable days: 3 of 7 captures missing for Thu, Dec 3");
  assert.match(result.email.body, /The table has a row for today\. 3 of the 7 captures of the 9 am run have not been read\./);
  assert.deepEqual(result.output.second.states, [
    "read", "read", "waiting", "failed", "absent", "read", "read",
  ]);
  assert.match(result.email.body, /<li>NOAA_Forecast: read<\/li>/);
  assert.match(result.email.body, /<li><b>Coastal_Bar_Reports: reached GitHub, not read yet<\/b><\/li>/);
  assert.match(result.email.body, /<li><b>Cape_Elizabeth_Buoy: reached GitHub, could not be read<\/b><\/li>/);
  assert.match(result.email.body, /<li><b>DI_Station: nothing reached GitHub<\/b><\/li>/);
  assert.match(result.email.body, /<b>Nothing reached GitHub<\/b> \(DI_Station\)\. In Zapier, open this morning's run of: di-station-9-am\./);
  assert.match(result.email.body, /<b>Not read yet<\/b> \(Coastal_Bar_Reports\)/);
  assert.match(result.email.body, /<b>Could not be read<\/b> \(Cape_Elizabeth_Buoy\)/);
  assert.equal(result.email.body.includes("noaa-forecast-9-am,"), false, "only the workflows to look at");
});

check("one capture missing reads as singular", async () => {
  const now = github(LABELS.slice(1).map((label) => record(label)), csv(DAY));
  const result = await run([now]);
  sound(result);
  assert.equal(result.email.subject, "Fishable days: 1 of 7 captures missing for Thu, Dec 3");
  assert.match(result.email.body, /1 of the 7 captures of the 9 am run has not been read\./);
});

check("every pointer still waiting: the row is missing and nothing was read", async () => {
  const result = await run([github(LABELS.map((label) => waiting(label)))]);
  sound(result);
  assert.equal(result.email.subject, "Fishable days: no row, 7 of 7 captures missing for Thu, Dec 3");
  assert.match(result.email.body, /"Update fishable days table" has not taken them in/);
});

check("captures read but no row in the table", async () => {
  const result = await run([github(LABELS.map((label) => record(label)))]);
  sound(result);
  assert.equal(result.email.subject, "Fishable days: no table row for Thu, Dec 3");
  assert.match(result.email.body, /All 7 captures of the 9 am run have been read\./);
  assert.match(result.email.body, /the table was not rebuilt with them/);
});

check("no table file at all for the season counts as no row", async () => {
  const paths = [...LABELS.map((label) => record(label))];
  const now = { paths, table: "" };
  const result = await run([now]);
  sound(result);
  assert.equal(result.requests.length, 2, "one file list per look, no table to read");
  assert.equal(result.output.second.row, false);
});

check("only this day, this window and these labels count", async () => {
  const now = github(
    [
      record("NOAA_Forecast", "2026-12-04"), // another day
      record("NOAA_Forecast", DAY, "082959"), // before the window
      record("Quillayute_River_Bar_Report", DAY, "110047"), // the 11 am bar report
      record("NOAA_Forecast_extra"), // not one of the seven
      "data/2026-27/captures/notes.json",
      `inbox/_${DAY}_090036_DI_Station.json`, // set aside by hand
    ],
    csv("2026-12-02", "2026-12-04"),
  );
  const result = await run([now]);
  sound(result);
  assert.deepEqual(result.output.second.states, Array(7).fill("absent"));
  assert.equal(result.output.second.row, false);
});

check("the edges of the window: 8:30:00 counts, 10:30:00 does not", async () => {
  const now = github(
    [
      record("NOAA_Forecast", DAY, "083000"),
      record("Quillayute_River_Bar_Report", DAY, "102959"),
      record("Coastal_Bar_Reports", DAY, "103000"),
    ],
    csv(DAY),
  );
  const result = await run([now]);
  assert.deepEqual(result.output.second.states.slice(0, 3), ["read", "read", "absent"]);
});

check("a record wins over a pointer of the same capture", async () => {
  const now = github(
    [
      ...LABELS.map((label) => record(label)),
      failed("DI_Station", DAY, "090001"),
      waiting("Bogachiel_River", DAY, "091500"),
    ],
    csv(DAY),
  );
  const result = await run([now]);
  assert.equal(result.emails.length, 0);
  assert.equal(result.output.went_through, true);
});

check("a waiting pointer wins over a failed one", async () => {
  const now = github([failed("DI_Station", DAY, "090001"), waiting("DI_Station", DAY, "091500")], csv(DAY));
  const result = await run([now]);
  assert.equal(result.output.second.states[4], "waiting");
});

check("GitHub down at both looks: three tries each, then an email that says so", async () => {
  const result = await run([down]);
  sound(result);
  assert.deepEqual(result.log, [
    "step first-look-try-1",
    "wait first-look-pause-1 30",
    "step first-look-try-2",
    "wait first-look-pause-2 30",
    "step first-look-try-3",
    "wait wait-for-second-look 600",
    "step second-look-try-1",
    "wait second-look-pause-1 30",
    "step second-look-try-2",
    "wait second-look-pause-2 30",
    "step second-look-try-3",
    "step send-alert-email",
  ]);
  assert.equal(result.email.subject, "Fishable days: could not check Thu, Dec 3");
  assert.ok(result.email.body.includes(
    "<b>GitHub could not be read</b> at 9:15 AM or at 9:25 AM Pacific time",
  ));
  assert.ok(result.email.body.includes("<p>What came back: GitHub answered 503 for git/trees/captures</p>"));
});

check("a request that throws is reported, not raised", async () => {
  const result = await run([broken]);
  sound(result);
  assert.equal(result.email.subject, "Fishable days: could not check Thu, Dec 3");
  assert.match(result.email.body, /The connection to GitHub has expired/);
});

check("GitHub down at the second look only: the email is built from the first", async () => {
  const first = github([record("NOAA_Forecast")], csv(DAY));
  const result = await run([first, down]);
  sound(result);
  assert.equal(result.email.subject, "Fishable days: 6 of 7 captures missing for Thu, Dec 3");
  assert.ok(result.email.body.includes(
    "<p>This is what GitHub showed at 9:15 AM Pacific time. A second look at 9:25 AM could not read GitHub (GitHub answered 503 for git/trees/captures), so captures may have arrived since.</p>",
  ));
});

check("GitHub down at the first look only: the second look decides", async () => {
  const quiet = await run([down, complete]);
  assert.equal(quiet.emails.length, 0);
  assert.equal(quiet.output.went_through, true);
  const loud = await run([down, empty]);
  sound(loud);
  assert.equal(loud.email.subject, "Fishable days: no row and no captures for Thu, Dec 3");
});

check("a file list that GitHub cut short is not trusted", async () => {
  const result = await run([{ ...complete, truncated: true }]);
  sound(result);
  assert.match(result.email.body, /GitHub sent an incomplete list of files/);
});

check("text from GitHub is escaped in the email", async () => {
  const result = await run([{ throws: "<b>bad</b> & worse" }]);
  assert.ok(result.email.body.includes("&lt;b&gt;bad&lt;/b&gt; &amp; worse"));
});

check("a test run marks the email and can shorten the wait", async () => {
  const result = await run([empty], { id: `${DAY}T18:00:00-08:00`, test: true, wait_seconds: 5 });
  sound(result);
  assert.ok(result.email.subject.startsWith("TEST: Fishable days: no row and no captures"));
  assert.match(result.email.body, /This is a test of the alert\. Nothing needs doing\./);
  assert.ok(result.log.includes("wait wait-for-second-look 5"));
  const text = await run([empty], { id: `${DAY}T18:00:00-08:00`, test: "true", wait_seconds: "20" });
  assert.ok(text.email.subject.startsWith("TEST: "));
  assert.ok(text.log.includes("wait wait-for-second-look 20"));
});

check("a wait that makes no sense falls back to ten minutes", async () => {
  for (const value of [0, -5, 4000, "soon", null]) {
    const result = await run([empty], { id: `${DAY}T09:15:07-08:00`, wait_seconds: value });
    assert.ok(result.log.includes("wait wait-for-second-look 600"), String(value));
  }
});

check("a test run of a morning that went through sends nothing", async () => {
  const result = await run([complete], { id: `${DAY}T09:15:07-08:00`, test: true });
  assert.equal(result.emails.length, 0);
});

check("without trigger fields the day comes from the clock, in a step", async () => {
  for (const input of [undefined, null, {}, { id: "not a time" }]) {
    const result = await run([empty], input);
    assert.equal(result.log[0], "step read-date");
    assert.equal(result.output.day, DAY);
  }
});

check("the date in the email agrees with the calendar, every day for four years", async () => {
  const long = new Intl.DateTimeFormat("en-US", {
    timeZone: "UTC", weekday: "long", month: "long", day: "numeric", year: "numeric",
  });
  const short = new Intl.DateTimeFormat("en-US", {
    timeZone: "UTC", weekday: "short", month: "short", day: "numeric",
  });
  let days = 0;
  for (let time = RealDate.UTC(2026, 6, 1); time < RealDate.UTC(2030, 6, 1); time += 86400000) {
    const date = new RealDate(time);
    const day = date.toISOString().slice(0, 10);
    const result = await run([{ paths: [], table: "" }], { id: `${day}T09:15:07-08:00` });
    assert.ok(result.email.body.includes(`for ${long.format(date)}.</p>`), day);
    assert.ok(result.email.subject.endsWith(`for ${short.format(date)}`), `${day}: ${result.email.subject}`);
    days += 1;
  }
  assert.equal(days, 1461);
});

check("the self test reads nothing, sends nothing, and writes what real runs write", async () => {
  for (const flag of [true, "true", "TRUE"]) {
    const result = await run([complete], { id: `${DAY}T09:15:07-08:00`, self_test: flag });
    assert.deepEqual(result.log, []);
    assert.equal(result.requests.length, 0);
    assert.equal(result.emails.length, 0);
    assert.equal(result.output.self_test, true);
  }
  // FNV-1a, written out again here so the workflow's own sum is checked too.
  const sum = (text) => {
    let hash = 0x811c9dc5;
    for (const unit of text.split("")) hash = Math.imul(hash ^ unit.charCodeAt(0), 0x01000193);
    return (hash >>> 0).toString(16).padStart(8, "0");
  };
  // The same five mornings, taken through the whole workflow.
  const day = "2027-02-28";
  const at = { id: `${day}T09:15:07-08:00` };
  const nothing = { paths: [], table: "" };
  const some = {
    paths: [
      record("NOAA_Forecast", day),
      record("Quillayute_River_Bar_Report", day),
      waiting("Coastal_Bar_Reports", day),
      failed("Cape_Elizabeth_Buoy", day),
      record("Bogachiel_River", day),
      record("NOAA_coastal_waters_forecast", day),
      "data/2026-27/table_auto.csv",
    ],
    table: csv(day),
  };
  const all = { paths: LABELS.map((label) => record(label, day)), table: "" };
  const real = {
    "nothing arrived": await run([nothing], at),
    "some arrived": await run([nothing, some], at),
    "no row": await run([all], at),
    "second look failed": await run([some, down], at),
    "GitHub down": await run([down], at),
  };
  const { cases } = (await run([complete], { self_test: true })).output;
  assert.deepEqual(cases.map((entry) => entry.name), Object.keys(real));
  for (const entry of cases) {
    const email = real[entry.name].email;
    assert.equal(entry.subject, email.subject, entry.name);
    assert.equal(entry.checksum, sum(`${email.subject}\n${email.body}`), entry.name);
  }
  assert.equal(new Set(cases.map((entry) => entry.checksum)).size, 5, "five different emails");
  assert.equal(sum(""), "811c9dc5");
  assert.equal(sum("a"), "e40c292c");
});

check("the season of the table follows the July to June rule", async () => {
  // January 2027 still reads data/2026-27; a file of 2027-28 must not count.
  const january = "2027-01-15";
  const now = {
    paths: [
      ...LABELS.map((label) => record(label, january)),
      "data/2026-27/table_auto.csv",
    ],
    table: csv(january),
  };
  const result = await run([now], { id: `${january}T09:15:07-08:00` });
  assert.equal(result.output.went_through, true);
  const july = "2027-07-01";
  const wrong = { paths: ["data/2026-27/table_auto.csv"], table: csv(july) };
  const next = await run([wrong], { id: `${july}T09:15:07-07:00` });
  assert.equal(next.output.second.row, false);
});

check("the copy in this repository holds no address", async () => {
  // The repository is public. The address is set in the copy on Zapier only.
  assert.equal(alertTo, "YOUR_EMAIL_ADDRESS");
  assert.doesNotMatch(original, /[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}/);
});

if (process.argv.includes("--self-test")) {
  const { cases } = (await run([complete], { self_test: true })).output;
  for (const entry of cases) console.log(`${entry.checksum}  ${entry.name}: ${entry.subject}`);
  rmSync(folder, { recursive: true, force: true });
  process.exit(0);
}

let failures = 0;
for (const [name, body] of checks) {
  try {
    await body();
    console.log(`ok    ${name}`);
  } catch (error) {
    failures += 1;
    console.log(`FAIL  ${name}\n      ${String(error?.message ?? error).split("\n").join("\n      ")}`);
  }
}
rmSync(folder, { recursive: true, force: true });
console.log(failures ? `\n${failures} of ${checks.length} checks failed` : `\nall ${checks.length} checks passed`);
process.exit(failures ? 1 : 0);
