#!/usr/bin/env node
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { chromium } from "playwright";
import { assertPublicUrl, isRequestAllowed } from "./lib/guard.mjs";
import {
  degradedFacts,
  degradedSummaryHtml,
  fetchHomepage,
} from "./lib/degraded.mjs";
import { createDiagnostics, installPerfHooks } from "./lib/runtime.mjs";
import { explore, personaObservations } from "./lib/explorer.mjs";
import { buildBehaviorSignals, buildDetailSignals } from "./lib/signals.mjs";

function arg(name, fallback = "") {
  const index = process.argv.indexOf(`--${name}`);
  return index >= 0 && process.argv[index + 1] ? process.argv[index + 1] : fallback;
}

const target = arg("url");
const persona = arg("persona", "impatient-newbie");
const outDir = path.resolve(arg("out", "trial-output"));
const language = arg("language", "en");
const customGoal = arg("custom-goal", "");
const maxPages = Math.max(1, Math.min(8, Number(arg("max-pages", "4"))));
const [width, height] = arg("viewport", "1280x800").split("x").map(Number);
const isMobile = arg("mobile", "0") === "1";
const patienceSeconds = Math.max(2, Number(arg("patience", "5")));
const headless = arg("headless", "1") !== "0";

function progress(stage, detail) {
  process.stdout.write(`TL_PROGRESS ${JSON.stringify({ stage, detail })}\n`);
}

function fail(code, message) {
  process.stderr.write(`TL_ENGINE_ERROR ${code}: ${message}\n`);
  process.exit(1);
}

if (!target) fail("TARGET_REQUIRED", "No target URL was provided.");

let targetUrl;
try {
  targetUrl = await assertPublicUrl(target);
} catch (error) {
  fail(error.message || "URL_BLOCKED", "The target URL is not allowed.");
}

fs.mkdirSync(outDir, { recursive: true });
const screenshotsDir = path.join(outDir, "screenshots");
fs.mkdirSync(screenshotsDir, { recursive: true });

const timeline = [];
const blockedRequests = [];
progress(1, `Entering ${targetUrl.hostname} as a ${persona}.`);

let browser = null;
let browserLaunchError = "";
try {
  browser = await chromium.launch({
    headless,
    args: ["--disable-dev-shm-usage", "--no-sandbox"],
  });
} catch (error) {
  browserLaunchError = error instanceof Error ? error.message : String(error);
}

const PNG_1PX = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII=",
  "base64",
);

async function captureDegradedScreenshot(facts) {
  const file = "degraded.png";
  try {
    if (browser) {
      const page = await browser.newPage({ viewport: { width: 1024, height: 640 } });
      await page.setContent(degradedSummaryHtml(facts), { waitUntil: "load" });
      await page.screenshot({ path: path.join(screenshotsDir, file), animations: "disabled" });
      await page.close().catch(() => {});
      return {
        file,
        label: "Structure-only review",
        caption:
          "Browser rendering was unavailable. This card summarizes the HTML-only accessibility and structure checks.",
      };
    }
  } catch {
    // Fall back to the placeholder below.
  }
  fs.writeFileSync(path.join(screenshotsDir, file), PNG_1PX);
  return {
    file,
    label: "Structure-only review",
    caption:
      "Browser rendering was unavailable. The HTML-only accessibility and structure checks are summarized in this report.",
  };
}

let result = null;
let degradedReason = browserLaunchError
  ? `The browser could not start: ${browserLaunchError}`
  : "";
if (browser) {
try {
  const context = await browser.newContext({
    viewport: { width: width || 1280, height: height || 800 },
    isMobile,
    hasTouch: isMobile,
    deviceScaleFactor: 1,
    locale: language === "zh" ? "zh-CN" : "en-US",
    colorScheme: "light",
    serviceWorkers: "block",
    ignoreHTTPSErrors: false,
  });
  await installPerfHooks(context);
  await context.route("**/*", async (route) => {
    const url = route.request().url();
    if (await isRequestAllowed(url)) {
      await route.continue().catch(() => {});
    } else {
      blockedRequests.push(url.slice(0, 300));
      await route.abort("blockedbyclient").catch(() => {});
    }
  });
  const page = await context.newPage();
  page.on("dialog", (dialog) => dialog.dismiss().catch(() => {}));
  const diagnostics = createDiagnostics(page, (url) => blockedRequests.push(url.slice(0, 300)));

  progress(2, "Walking the main path and capturing screenshots.");
  const exploration = await explore(page, {
    startUrl: targetUrl.toString(),
    origin: targetUrl.origin,
    persona,
    maxPages,
    patienceSeconds,
    screenshotsDir,
    timeline,
    diagnostics,
    blockedRequests,
    allowClicks: true,
    language,
    timeBudgetMs: Math.min(150_000, 45_000 + maxPages * 18_000),
  });
  progress(3, "Checking visuals, waits and friction points.");

  if (exploration.routes.length === 0) {
    degradedReason =
      "The browser could not load any page from the target; the site may be unreachable from this host.";
  } else {
  const behavior = buildBehaviorSignals(exploration.routes, persona, patienceSeconds);
  const detailSignals = buildDetailSignals(exploration.routes);
  const { observations, blockers } = personaObservations(exploration.routes, persona, patienceSeconds);
  if (blockedRequests.length) {
    blockers.push({
      kind: "guard_blocked",
      detail: `${blockedRequests.length} outbound request(s) to private or non-public hosts were blocked.`,
    });
  }

  result = {
    schema: "triallens.facts/1",
    target: targetUrl.toString(),
    mode: "url",
    persona,
    language,
    customGoal,
    generatedAt: new Date().toISOString(),
    viewport: { width: width || 1280, height: height || 800, isMobile },
    pages: exploration.routes.map((route) => ({
      path: route.path,
      title: route.title,
      status: route.status,
      headings: route.headings,
      textExcerpt: route.textExcerpt,
      timing: route.timing,
      layout: route.layout,
      visual: route.visual,
      interactions: route.interactions,
      firstViewportControls: route.firstViewportControls,
      priceSignals: route.priceSignals,
      trustSignals: route.trustSignals,
      detail: route.detail,
      dwellSeconds: route.dwellSeconds,
      firstActionDelaySeconds: route.firstActionDelaySeconds,
      repeatClicks: route.repeatClicks,
      backtracks: route.backtracks,
    })),
    timeline,
    personaObservations: observations,
    signals: { behavior, detail: detailSignals },
    screenshots: exploration.screenshots,
    blockers,
    guardBlocked: blockedRequests.slice(0, 20),
  };
  }
} catch (error) {
  degradedReason = error instanceof Error ? error.message : String(error);
}
}

if (!result) {
  progress(2, "Browser rendering is unavailable; collecting a structure-only snapshot.");
  const fetchResult = await fetchHomepage(targetUrl.toString(), { language });
  result = degradedFacts({
    target: targetUrl.toString(),
    persona,
    language,
    customGoal,
    viewport: { width: width || 1280, height: height || 800, isMobile },
    reason: degradedReason,
    fetchResult,
    screenshot: null,
  });
  progress(3, "Checking the served HTML structure.");
  result.screenshots = [await captureDegradedScreenshot(result)];
}

await browser?.close().catch(() => {});

fs.writeFileSync(path.join(outDir, "result.json"), JSON.stringify(result, null, 2), "utf8");
progress(3, "Facts collected.");
process.stdout.write("TL_DONE\n");
