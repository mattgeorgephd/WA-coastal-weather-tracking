import { defineDurable } from "@zapier/zapier-durable";
import { createZapierSdk } from "@zapier/zapier-sdk";

const sdk = createZapierSdk();

// ---- Settings -----------------------------------------------------------------
// Two copies of this workflow run each day: one at 9:30 am, after the 9 am
// captures have been read, and one at 11:30 am, after the second bar report.
const GITHUB_REPO = "mattgeorgephd/WA-coastal-weather-tracking";
const GITHUB_BRANCH = "captures"; // where the GitHub Action writes the workbook
const DROPBOX_FOLDER = "/Fishable_days";
const MIN_WORKBOOK_BYTES = 5000; // a real workbook is far larger than this
const CHECK_ATTEMPTS = 3;
const RETRY_DELAY_SECONDS = 60;

// Field sent by the Schedule by Zapier "Every Day" trigger.
type Input = {
  id?: string | null; // e.g. "2026-12-01T09:30:05-08:00"
};

type Lookup = { found: boolean; status: number; size: number; sha: string; url: string };

// Year and month in Pacific time, from the trigger.
function yearMonthFromTrigger(input: Input | null | undefined): number[] | null {
  const iso = /^(\d{4})-(\d{2})-\d{2}T/.exec(String(input?.id ?? ""));
  return iso ? [Number(iso[1]), Number(iso[2])] : null;
}

// The same from the clock. Used only when a run arrives without trigger fields
// (for example a manual run).
function yearMonthFromClock(): number[] {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/Los_Angeles",
    year: "numeric",
    month: "2-digit",
  }).formatToParts(new Date());
  const part = (type: string) =>
    Number(parts.find((p) => p.type === type)?.value ?? "0");
  return [part("year"), part("month")];
}

// A season runs July to June, the same rule as the pipeline: December 2026 and
// February 2027 both belong to "2026-27".
function workbookFor(year: number, month: number) {
  const start = month >= 7 ? year : year - 1;
  const season = `${start}-${String((start + 1) % 100).padStart(2, "0")}`;
  const name = `Fishable_Days_La_Push.${start}.${start + 1}.AUTO`;
  return { season, name, path: `output/${season}/${name}.xlsx` };
}

// Asks GitHub about the workbook. A missing file is an answer, not an error.
async function lookUp(path: string): Promise<Lookup> {
  const response = await sdk.fetch(
    `https://api.github.com/repos/${GITHUB_REPO}/contents/${path}?ref=${GITHUB_BRANCH}`,
    { connection: "github_connection", method: "GET" },
  );
  if (response.status === 404) {
    return { found: false, status: 404, size: 0, sha: "", url: "" };
  }
  if (!response.ok) {
    throw new Error(`GitHub answered ${response.status} for ${path}`);
  }
  const file = (await response.json()) as Record<string, unknown>;
  const size = Number(file.size) || 0;
  const url = typeof file.download_url === "string" ? file.download_url : "";
  return {
    found: url !== "" && size >= MIN_WORKBOOK_BYTES,
    status: response.status,
    size,
    sha: String(file.sha ?? ""),
    url,
  };
}

export default defineDurable<Input>(
  "fishable-days-auto-table-to-dropbox",
  async (ctx, input) => {
    const [year, month] =
      yearMonthFromTrigger(input) ??
      (await ctx.step("Read the date", async () => yearMonthFromClock()));
    const book = workbookFor(year, month);

    // The workbook is looked up on GitHub first, so a missing or broken file is
    // never copied over the good one in Dropbox.
    const found = await ctx.step({
      name: "Look up workbook on GitHub",
      maxAttempts: CHECK_ATTEMPTS,
      retryDelaySeconds: RETRY_DELAY_SECONDS,
      run: async () => lookUp(book.path),
    });

    if (!found.found) {
      return {
        workbook: book.path,
        copied: false,
        reason:
          found.status === 404
            ? "the workbook is not on GitHub yet"
            : "the file on GitHub is too small to be a workbook",
      };
    }

    const uploadFile = await ctx.step("Upload File in Dropbox", async () => {
      return sdk.runAction({
        app: "dropbox",
        actionType: "write",
        action: "file",
        connection: "dropbox_connection",
        inputs: {
          directory: DROPBOX_FOLDER,
          root_id: "YOUR_DROPBOX_ROOT_ID",
          file: found.url,
          overwrite: true,
          new_name: book.name,
          new_extension: ".xlsx",
          include_sharing_link: "no",
        },
      });
    });

    return {
      workbook: book.path,
      copied: true,
      sha: found.sha,
      path: (uploadFile.data[0] as Record<string, unknown> | undefined)?.path,
    };
  },
);
