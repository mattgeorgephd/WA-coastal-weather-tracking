import { defineDurable } from "@zapier/zapier-durable";
import { createZapierSdk } from "@zapier/zapier-sdk";

const sdk = createZapierSdk();

// ---- Settings for this capture ---------------------------------------------
const CAPTURE_URL = "https://www.weather.gov/pqr/AllBars";
const CAPTURE_OPTIONS = {
  fullpage: "true",
  pdf: true,
  timewait: "5000",
  customcss: ".center,.content,.center-content,.full-width-bordertop,.full-width-border,.partial-width-borderbottom,.div-full,#pagebody,.five-sixth-first,.one-sixth-first{float:none!important;overflow:visible!important;height:auto!important;max-height:none!important;position:static!important}html,body{height:auto!important;overflow:visible!important}",
};
const FILE_LABEL = "Coastal_Bar_Reports";
const DROPBOX_FOLDER = "/Fishable_days/QIN - weather";
const CAPTURE_ATTEMPTS = 5; // tries before the run is marked failed
const RETRY_DELAY_SECONDS = 60;

// ---- Handoff to the table pipeline ------------------------------------------
// Once the PDF is saved, a small pointer file is committed to the "captures"
// branch of the repository. That commit starts the GitHub Action that reads the
// PDF and updates the table.
const GITHUB_REPO = "mattgeorgephd/WA-coastal-weather-tracking";
const GITHUB_BRANCH = "captures";
const HANDOFF_DELAY_SECONDS = 95; // differs per workflow so commits do not collide
const HANDOFF_ATTEMPTS = 4;
const HANDOFF_RETRY_SECONDS = 45;

// Fields sent by the Schedule by Zapier "Every Day" trigger.
type Input = {
  id?: string | null; // e.g. "2026-12-01T09:00:14-08:00"
  date_year?: string | number | null;
  date_month?: string | number | null;
  date_day?: string | number | null;
  pretty_time?: string | null; // e.g. "09:00:14 AM"
};

const pad2 = (value: unknown) => String(value).padStart(2, "0");

// File-name stamp "YYYY-MM-DD_HHMMSS" (24-hour) from the trigger, or null when
// the trigger fields are missing.
function stampFromTrigger(input: Input | null | undefined): string | null {
  const iso = /^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):(\d{2})/.exec(
    String(input?.id ?? ""),
  );
  if (iso) return `${iso[1]}_${iso[2]}${iso[3]}${iso[4]}`;
  const time = /^(\d{1,2}):(\d{2}):(\d{2})\s*([AP]M)$/i.exec(
    String(input?.pretty_time ?? "").trim(),
  );
  if (input?.date_year && input?.date_month && input?.date_day && time) {
    const hour =
      (Number(time[1]) % 12) + (time[4].toUpperCase() === "PM" ? 12 : 0);
    return `${input.date_year}-${pad2(input.date_month)}-${pad2(input.date_day)}_${pad2(hour)}${time[2]}${time[3]}`;
  }
  return null;
}

// Same stamp from the clock in Pacific time. Used only when a run arrives
// without trigger fields (for example a manual run).
function stampFromClock(): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "America/Los_Angeles",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date());
  const part = (type: string) =>
    parts.find((p) => p.type === type)?.value ?? "00";
  return `${part("year")}-${part("month")}-${part("day")}_${part("hour")}${part("minute")}${part("second")}`;
}

export default defineDurable<Input>(
  "coastal-bar-reports-9am",
  async (ctx, input) => {
    const stamp =
      stampFromTrigger(input) ??
      (await ctx.step("Stamp run time", async () => stampFromClock()));

    // Retried when GetScreenshot errors, returns no PDF, or reports that the
    // page itself failed to load, so a brief outage does not lose the capture.
    const getScreenshotAction = await ctx.step({
      name: "Action in Get Screenshot",
      maxAttempts: CAPTURE_ATTEMPTS,
      retryDelaySeconds: RETRY_DELAY_SECONDS,
      run: async () => {
        const result = await sdk.runAction({
          app: "getscreenshot",
          actionType: "write",
          action: "action",
          connection: "getscreenshot_connection",
          inputs: { ...CAPTURE_OPTIONS, url: CAPTURE_URL },
        });
        const shot = (result.data[0] ?? {}) as Record<string, unknown>;
        const pageStatus = Number(shot.pageStatus);
        const pageFailed = Number.isFinite(pageStatus) && pageStatus >= 400;
        if (typeof shot.pdfFile !== "string" || !shot.pdfFile || pageFailed) {
          throw new Error(
            `Capture failed for ${CAPTURE_URL}: status=${String(shot.status)} pageStatus=${String(shot.pageStatus)}`,
          );
        }
        return result;
      },
    });

    const dropBoxFile = await ctx.step("File in Drop Box", async () => {
      return sdk.runAction({
        app: "dropbox",
        actionType: "write",
        action: "file",
        connection: "dropbox_connection",
        inputs: {
          directory: DROPBOX_FOLDER,
          root_id: "YOUR_DROPBOX_ROOT_ID",
          file: (getScreenshotAction.data[0] as Record<string, unknown>)
            .pdfFile,
          overwrite: false,
          new_name: `${stamp}_${FILE_LABEL}`,
          new_extension: ".pdf",
          include_sharing_link: "no",
        },
      });
    });

    // Handoff. The PDF is already safe in Dropbox, so a problem here is
    // reported in the run output instead of failing the run: a GitHub outage
    // must never stop the screenshots.
    const fileName = `${stamp}_${FILE_LABEL}`;
    const uploaded = (dropBoxFile.data[0] ?? {}) as Record<string, unknown>;
    const pointer = {
      name: `${fileName}.pdf`,
      pdf_url: (getScreenshotAction.data[0] as Record<string, unknown>).pdfFile,
      label: FILE_LABEL,
      stamp,
      dropbox_path:
        typeof uploaded.path === "string"
          ? uploaded.path
          : `${DROPBOX_FOLDER}/${fileName}.pdf`,
    };

    await ctx.wait("Stagger GitHub handoff", HANDOFF_DELAY_SECONDS);

    let handoff: { ok: boolean; path?: string; error?: string };
    try {
      await ctx.step({
        name: "Create File in GitHub",
        maxAttempts: HANDOFF_ATTEMPTS,
        retryDelaySeconds: HANDOFF_RETRY_SECONDS,
        run: async () =>
          sdk.runAction({
            app: "github",
            actionType: "write",
            action: "create_file",
            connection: "github_connection",
            inputs: {
              repo: GITHUB_REPO,
              branch: GITHUB_BRANCH,
              path: `inbox/${fileName}.json`,
              message: `capture: ${fileName}`,
              content: `${JSON.stringify(pointer, null, 2)}\n`,
            },
          }),
      });
      handoff = { ok: true, path: `inbox/${fileName}.json` };
    } catch (error) {
      handoff = { ok: false, error: String(error) };
    }

    return { upload: dropBoxFile.data, handoff };
  },
);
