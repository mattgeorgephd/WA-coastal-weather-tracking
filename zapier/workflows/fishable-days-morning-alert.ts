import { defineDurable } from "@zapier/zapier-durable";
import { createZapierSdk } from "@zapier/zapier-sdk";

const sdk = createZapierSdk();

// ---- What this workflow does -------------------------------------------------
// It starts at 9:15 am, when the 9 am captures have normally been read, and
// looks at the "captures" branch on GitHub. A morning has gone through when the
// table has a row for the day and each of the seven 9 am captures has a record.
// If not, it looks again ten minutes later, and if something is still missing
// it sends one email. A morning that went through sends nothing.
//
// It only reads GitHub. It does not change the table, the captures or Dropbox,
// and it does not judge the values in the row: flags and empty cells are shown
// on the Review sheet of the workbook.

// ---- Settings -----------------------------------------------------------------
const ALERT_TO = "YOUR_EMAIL_ADDRESS";
const FROM_NAME = "Fishable days alert";
const GITHUB_REPO = "mattgeorgephd/WA-coastal-weather-tracking";
const GITHUB_BRANCH = "captures"; // where the pointers, records and table are
const DROPBOX_FOLDER = "/Fishable_days";
const SECOND_LOOK_SECONDS = 600; // from the first look to the second
const READ_ATTEMPTS = 3; // tries per look when GitHub does not answer
const READ_RETRY_SECONDS = 30;
// The 9 am run. A capture counts when the time in its file name is from 8:30
// to 10:30 am, the window the table uses.
const WINDOW_FROM = 83000;
const WINDOW_TO = 103000;
// File label of each 9 am capture, and the Zapier workflow that makes it.
const CAPTURES = [
  { label: "NOAA_Forecast", workflow: "noaa-forecast-9-am" },
  { label: "Quillayute_River_Bar_Report", workflow: "quillayute-river-bar-report-9am" },
  { label: "Coastal_Bar_Reports", workflow: "coastal-bar-reports-9am" },
  { label: "Cape_Elizabeth_Buoy", workflow: "cape-elizabeth-buoy-9-am" },
  { label: "DI_Station", workflow: "di-station-9-am" },
  { label: "Bogachiel_River", workflow: "bogachiel-river-9-am" },
  { label: "NOAA_coastal_waters_forecast", workflow: "noaa-coastal-waters-forecast-9am" },
];

// "id" is sent by the Schedule by Zapier "Every Day" trigger. The other fields
// are for test runs only; the trigger never sends them.
type Input = {
  id?: string | null; // e.g. "2026-12-03T09:15:07-08:00"
  test?: boolean | string | null; // true marks the email as a test
  wait_seconds?: number | string | null; // a shorter wait before the second look
  self_test?: boolean | string | null; // true: see selfTest() below
};

// Where a capture stands:
//   read     its record is in data/<season>/captures/
//   waiting  its pointer is in inbox/, not taken in yet
//   failed   its pointer was moved to inbox/failed/
//   absent   nothing of it is on GitHub
type State = "read" | "waiting" | "failed" | "absent";

type Look = {
  readable: boolean; // false when GitHub could not be read
  problem: string; // why not
  at: string; // Pacific clock time of the look, e.g. "9:15 AM"
  row: boolean; // the table has a row for the day
  states: State[]; // one per entry of CAPTURES, in that order
};

// The day in Pacific time, from the trigger.
function dayFromTrigger(input: Input | null | undefined): string | null {
  const iso = /^(\d{4}-\d{2}-\d{2})T/.exec(String(input?.id ?? ""));
  return iso ? iso[1] : null;
}

// The same from the clock. Used only when a run arrives without trigger fields
// (for example a manual run).
function dayFromClock(): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/Los_Angeles",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const part = (type: string) =>
    parts.find((p) => p.type === type)?.value ?? "00";
  return `${part("year")}-${part("month")}-${part("day")}`;
}

function clockTime(): string {
  return new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Los_Angeles",
    hour: "numeric",
    minute: "2-digit",
  })
    .format(new Date())
    .replace(/\s+/g, " ");
}

const WEEKDAYS = [
  "Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday",
];
const MONTHS = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];
const MONTH_OFFSETS = [0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4];

// "Thursday, December 3, 2026", or "Thu, Dec 3" for the subject line. The day
// of the week is worked out by arithmetic (Sakamoto's method), because the
// workflow engine allows clock and calendar objects only inside a step.
function dayText(day: string, long: boolean): string {
  const [year, month, date] = day.split("-").map(Number);
  const y = month < 3 ? year - 1 : year;
  const weekday =
    WEEKDAYS[
      (y + Math.floor(y / 4) - Math.floor(y / 100) + Math.floor(y / 400) +
        MONTH_OFFSETS[month - 1] + date) % 7
    ];
  return long
    ? `${weekday}, ${MONTHS[month - 1]} ${date}, ${year}`
    : `${weekday.slice(0, 3)}, ${MONTHS[month - 1].slice(0, 3)} ${date}`;
}

// A season runs July to June, the same rule as the pipeline: December 2026 and
// February 2027 both belong to "2026-27".
function seasonOf(day: string): string {
  const year = Number(day.slice(0, 4));
  const start = Number(day.slice(5, 7)) >= 7 ? year : year - 1;
  return `${start}-${String((start + 1) % 100).padStart(2, "0")}`;
}

const CAPTURE_FILE =
  /^(data\/[^/]+\/captures|inbox\/failed|inbox)\/(\d{4}-\d{2}-\d{2})_(\d{6})_(.+)\.json$/;

// Where each 9 am capture of the day stands, from the list of files on the
// branch. When a capture has several files, the one furthest along counts.
function statesFor(paths: string[], day: string): State[] {
  const rank: Record<State, number> = { absent: 0, failed: 1, waiting: 2, read: 3 };
  const states: State[] = CAPTURES.map(() => "absent");
  for (const path of paths) {
    const file = CAPTURE_FILE.exec(path);
    if (!file || file[2] !== day) continue;
    const time = Number(file[3]);
    if (time < WINDOW_FROM || time >= WINDOW_TO) continue;
    const index = CAPTURES.findIndex((capture) => capture.label === file[4]);
    if (index < 0) continue;
    const state: State =
      file[1] === "inbox" ? "waiting" : file[1] === "inbox/failed" ? "failed" : "read";
    if (rank[state] > rank[states[index]]) states[index] = state;
  }
  return states;
}

async function askGitHub(path: string): Promise<Record<string, unknown>> {
  const response = await sdk.fetch(
    `https://api.github.com/repos/${GITHUB_REPO}/${path}`,
    { connection: "github_connection", method: "GET" },
  );
  if (!response.ok) {
    throw new Error(`GitHub answered ${response.status} for ${path.split("?")[0]}`);
  }
  return (await response.json()) as Record<string, unknown>;
}

// One look at the branch. It never throws: when GitHub cannot be read, that is
// part of the answer, so it can be reported.
async function lookAtGitHub(day: string): Promise<Look> {
  const at = clockTime();
  try {
    const listing = await askGitHub(`git/trees/${GITHUB_BRANCH}?recursive=1`);
    if (!Array.isArray(listing.tree) || listing.truncated === true) {
      throw new Error("GitHub sent an incomplete list of files");
    }
    const files = listing.tree as Record<string, unknown>[];
    const paths = files.map((file) => String(file?.path ?? ""));
    // The table is read as the exact version named in that list, so the list
    // and the table are from the same moment.
    const tablePath = `data/${seasonOf(day)}/table_auto.csv`;
    const table = files.find((file) => file?.path === tablePath);
    let row = false;
    if (table) {
      const blob = await askGitHub(`git/blobs/${String(table.sha)}`);
      const content = String(blob.content ?? "");
      const text =
        blob.encoding === "base64" ? atob(content.replace(/\s/g, "")) : content;
      row = text.split(/\r?\n/).some((line) => line.startsWith(`${day},`));
    }
    return { readable: true, problem: "", at, row, states: statesFor(paths, day) };
  } catch (error) {
    return {
      readable: false,
      problem: error instanceof Error ? error.message : String(error),
      at,
      row: false,
      states: CAPTURES.map(() => "absent" as State),
    };
  }
}

function wentThrough(look: Look): boolean {
  return look.readable && look.row && look.states.every((state) => state === "read");
}

const escapeHtml = (text: string) =>
  text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

const STATE_TEXT: Record<State, string> = {
  read: "read",
  waiting: "reached GitHub, not read yet",
  failed: "reached GitHub, could not be read",
  absent: "nothing reached GitHub",
};

// The email. It is built from the second look, or from the first when the
// second could not read GitHub.
function composeEmail(day: string, first: Look, second: Look, test: boolean) {
  const seen = second.readable ? second : first.readable ? first : null;
  const total = CAPTURES.length;
  const actionsUrl = `https://github.com/${GITHUB_REPO}/actions`;
  const failedUrl = `https://github.com/${GITHUB_REPO}/tree/${GITHUB_BRANCH}/inbox/failed`;
  const readmeUrl = `https://github.com/${GITHUB_REPO}#running-it-yourself`;
  const link = (url: string) => `<a href="${url}">${url}</a>`;
  const body: string[] = [];
  let subject: string;

  if (test) {
    body.push(
      "<p><b>This is a test of the alert. Nothing needs doing.</b> A real alert looks like the rest of this email.</p>",
    );
  }
  body.push(`<p>Morning check of the fishable days table for ${dayText(day, true)}.</p>`);

  if (!seen) {
    subject = `Fishable days: could not check ${dayText(day, false)}`;
    body.push(
      `<p><b>GitHub could not be read</b> at ${first.at} or at ${second.at} Pacific time, so this check cannot say whether today's captures arrived.</p>`,
      `<p>What came back: ${escapeHtml(second.problem)}</p>`,
      `<p><b>Where to look.</b> After 9:30 am, open the AUTO workbook in ${DROPBOX_FOLDER} in Dropbox and see whether the Review sheet has today's date. If this email comes again tomorrow, the GitHub connection in Zapier may need to be reconnected: the capture workflows hand their captures over through the same connection.</p>`,
    );
  } else {
    const labelsIn = (state: State) =>
      CAPTURES.filter((_, index) => seen.states[index] === state).map((capture) => capture.label);
    const absent = labelsIn("absent");
    const waiting = labelsIn("waiting");
    const failed = labelsIn("failed");
    const missing = absent.length + waiting.length + failed.length;

    if (!seen.row && absent.length === total) {
      subject = `Fishable days: no row and no captures for ${dayText(day, false)}`;
    } else if (missing > 0) {
      subject = `Fishable days: ${seen.row ? "" : "no row, "}${missing} of ${total} captures missing for ${dayText(day, false)}`;
    } else {
      subject = `Fishable days: no table row for ${dayText(day, false)}`;
    }

    const rowText = seen.row
      ? "The table has a row for today."
      : "The table has no row for today.";
    const countText =
      missing === 0
        ? `All ${total} captures of the 9 am run have been read.`
        : absent.length === total
          ? `None of the ${total} captures of the 9 am run has reached GitHub.`
          : `${missing} of the ${total} captures of the 9 am run ${missing === 1 ? "has" : "have"} not been read.`;
    body.push(`<p><b>${rowText} ${countText}</b></p>`);
    body.push(
      second.readable
        ? `<p>This is what GitHub showed at ${second.at} Pacific time. It was the second look; the first was at ${first.at}.</p>`
        : `<p>This is what GitHub showed at ${first.at} Pacific time. A second look at ${second.at} could not read GitHub (${escapeHtml(second.problem)}), so captures may have arrived since.</p>`,
    );
    body.push(
      `<ul>${CAPTURES.map((capture, index) => {
        const state = seen.states[index];
        const text = `${capture.label}: ${STATE_TEXT[state]}`;
        return `<li>${state === "read" ? text : `<b>${text}</b>`}</li>`;
      }).join("")}</ul>`,
    );

    body.push(
      missing > 0
        ? "<p><b>What this means.</b> Unless they are read in the next few minutes, the copy of the workbook made in Dropbox at 9:30 am will not have these values. The 11:30 am copy will have whatever has been read by then. A row built without a capture leaves those cells empty and says so in the Flags column of the Review sheet.</p>"
        : "<p><b>What this means.</b> The captures were read, but the table was not rebuilt with them, so the workbook has no line for today.</p>",
    );

    const where: string[] = [];
    if (absent.length > 0) {
      const workflows = CAPTURES.filter((capture) => absent.includes(capture.label))
        .map((capture) => capture.workflow)
        .join(", ");
      where.push(
        `<li><b>Nothing reached GitHub</b> (${absent.join(", ")}). In Zapier, open this morning's run of: ${workflows}. If a run saved its PDF, the file is in ${DROPBOX_FOLDER} in Dropbox and can still be taken in by hand: ${link(readmeUrl)}</li>`,
      );
    }
    if (waiting.length > 0) {
      where.push(
        `<li><b>Not read yet</b> (${waiting.join(", ")}). The GitHub Action "Update fishable days table" has not taken them in. Its runs are listed at ${link(actionsUrl)}, and it can be started there by hand with "Run workflow".</li>`,
      );
    }
    if (failed.length > 0) {
      where.push(
        `<li><b>Could not be read</b> (${failed.join(", ")}). The reason is in the "error" field of the pointer file in ${link(failedUrl)}. To try again, move the file back to inbox/.</li>`,
      );
    }
    if (missing === 0) {
      where.push(
        `<li>See the latest runs of the GitHub Action "Update fishable days table" at ${link(actionsUrl)}.</li>`,
      );
    }
    body.push(`<p><b>Where to look.</b></p><ul>${where.join("")}</ul>`);
  }

  body.push(
    '<p style="color:#555555">Sent by the Zapier workflow fishable-days-morning-alert. It looks at GitHub at about 9:15 am Pacific time and, when something is missing, again ten minutes later. It sends nothing on a morning that went through, and it does not check the values in the row. To stop these emails, switch that workflow off in Zapier.</p>',
  );

  return { subject: `${test ? "TEST: " : ""}${subject}`, body: body.join("\n") };
}

// FNV-1a over the text, as eight hex digits.
function checksum(text: string): string {
  let hash = 0x811c9dc5;
  for (let index = 0; index < text.length; index += 1) {
    hash = Math.imul(hash ^ text.charCodeAt(index), 0x01000193);
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
}

// A check that reads nothing and sends nothing. Every kind of alert is written
// for a made-up morning, and the subject and a checksum of each email are
// returned. zapier/tests/test_morning_alert.mjs prints the same list from the
// tested source, so one run with { "self_test": true } shows that the copy on
// Zapier writes every alert exactly as the tested source does.
function selfTest() {
  const day = "2027-02-28";
  const records = "data/2026-27/captures";
  const file = (folder: string, index: number) =>
    `${folder}/${day}_090000_${CAPTURES[index].label}.json`;
  const seen = (at: string, row: boolean, paths: string[]): Look => ({
    readable: true,
    problem: "",
    at,
    row,
    states: statesFor(paths, day),
  });
  const down = (at: string): Look => ({
    readable: false,
    problem: "GitHub answered 503 for git/trees/captures",
    at,
    row: false,
    states: CAPTURES.map(() => "absent" as State),
  });
  const some = [
    file(records, 0),
    file(records, 1),
    file("inbox", 2),
    file("inbox/failed", 3),
    file(records, 5),
    file(records, 6),
  ];
  const all = CAPTURES.map((_, index) => file(records, index));
  const cases: [string, Look, Look][] = [
    ["nothing arrived", seen("9:15 AM", false, []), seen("9:25 AM", false, [])],
    ["some arrived", seen("9:15 AM", false, []), seen("9:25 AM", true, some)],
    ["no row", seen("9:15 AM", false, all), seen("9:25 AM", false, all)],
    ["second look failed", seen("9:15 AM", true, some), down("9:25 AM")],
    ["GitHub down", down("9:15 AM"), down("9:25 AM")],
  ];
  return cases.map(([name, first, second]) => {
    const email = composeEmail(day, first, second, false);
    return {
      name,
      subject: email.subject,
      checksum: checksum(`${email.subject}\n${email.body}`),
    };
  });
}

const isTrue = (value: unknown) =>
  value === true || String(value ?? "").toLowerCase() === "true";

export default defineDurable<Input>(
  "fishable-days-morning-alert",
  async (ctx, input) => {
    if (isTrue(input?.self_test)) {
      return { self_test: true, cases: selfTest() };
    }

    const day =
      dayFromTrigger(input) ??
      (await ctx.step("read-date", async () => dayFromClock()));
    const test = isTrue(input?.test);
    const asked = Number(input?.wait_seconds ?? NaN);
    const waitSeconds =
      Number.isFinite(asked) && asked >= 1 && asked <= 3600
        ? Math.round(asked)
        : SECOND_LOOK_SECONDS;

    // A look is tried again after a short pause when GitHub does not answer,
    // so a brief outage is not reported as a missing morning.
    const look = async (name: string): Promise<Look> => {
      for (let attempt = 1; ; attempt += 1) {
        const seen = await ctx.step(`${name}-try-${attempt}`, async () =>
          lookAtGitHub(day),
        );
        if (seen.readable || attempt >= READ_ATTEMPTS) return seen;
        await ctx.wait(`${name}-pause-${attempt}`, READ_RETRY_SECONDS);
      }
    };

    const first = await look("first-look");
    if (wentThrough(first)) {
      return { day, went_through: true, emailed: false, first };
    }

    await ctx.wait("wait-for-second-look", waitSeconds);
    const second = await look("second-look");
    if (wentThrough(second)) {
      return { day, went_through: true, emailed: false, first, second };
    }

    const email = composeEmail(day, first, second, test);
    const sent = await ctx.step({
      name: "send-alert-email",
      maxAttempts: 2,
      retryDelaySeconds: 60,
      run: async () =>
        sdk.runAction({
          appKey: "ZapierMailCLIAPI",
          actionType: "write",
          actionKey: "outbound",
          inputs: {
            to: ALERT_TO,
            from_name: FROM_NAME,
            subject: email.subject,
            body: email.body,
          },
        }),
    });

    return {
      day,
      went_through: false,
      emailed: true,
      subject: email.subject,
      sent_from: (sent.data[0] as Record<string, unknown> | undefined)?.from_email,
      first,
      second,
    };
  },
);
