import path from "node:path";
import { humanPause, humanRead, humanScroll } from "./human.mjs";
import { describePage, isSafeInlineControl } from "./perception.mjs";
import { clickTarget } from "./semantic.mjs";
import { layoutFacts, pageMetrics, summarizeDiagnostics, visualFacts, waitForSettled } from "./runtime.mjs";
import { detailFacts } from "./details.mjs";

const RISKY_PATH =
  /\/(logout|log-out|signout|sign-out|delete|remove|checkout|cart|admin|unsubscribe|account\/delete)(\/|$|\?)/i;
const RISKY_TEXT =
  /\b(log ?out|sign ?out|delete|remove|checkout|pay now|buy now|purchase|subscribe now|unsubscribe)\b/i;

export function normalizePath(href, origin) {
  try {
    const url = new URL(href, origin);
    if (url.origin !== origin) return null;
    if (url.hash && url.pathname === "/" && url.search === "") return null;
    return `${url.pathname}${url.search}`;
  } catch {
    return null;
  }
}

export function linkIsSafe(link) {
  if (RISKY_PATH.test(link.href)) return false;
  if (RISKY_TEXT.test(link.name)) return false;
  return true;
}

function linkScore(link, persona) {
  const text = `${link.name} ${link.href}`.toLowerCase();
  let score = 0;
  if (persona === "paid-buyer") {
    if (/pricing|price|plan|cost|billing|subscribe/.test(text)) score += 40;
    if (/refund|guarantee|terms|privacy|security/.test(text)) score += 15;
    if (/demo|try|start/.test(text)) score += 10;
  } else if (persona === "impatient-newbie") {
    if (/start|get started|try|demo|sign up|free/.test(text)) score += 30;
    if (/feature|how it works|product/.test(text)) score += 12;
  } else if (persona === "visual-critic") {
    if (/gallery|case|showcase|product|feature|about/.test(text)) score += 20;
    if (/pricing|blog/.test(text)) score += 6;
  } else if (persona === "skeptical-veteran") {
    if (/terms|refund|privacy|security|legal|policy|guarantee/.test(text)) score += 40;
    if (/pricing|price|plan|limit|faq|docs|about/.test(text)) score += 20;
    if (/demo|try|start/.test(text)) score += 8;
  } else {
    if (/start|try|demo|feature|how it works/.test(text)) score += 24;
  }
  if (link.href === "/" || link.href === "") score -= 20;
  return score;
}

function firstViewportControls(description) {
  const controls = description.elements
    .filter((element) => element.box.y < description.viewport.height && element.box.y + element.box.height > 0)
    .filter((element) => ["button", "link"].includes(element.role))
    .filter((element) => element.name.length > 1);
  const chrome =
    /\b(cookie|consent|accept|reject|privacy|terms|log ?in|sign ?in|sign ?up|language|english|中文|简体|日本語|arabic|español|français|deutsch)\b|登录|注册|语言|拒绝|接受|隐私|条款|同意/i;
  const product = controls.filter(
    (element) =>
      !chrome.test(element.name) &&
      !/\/(terms|privacy|refund|login|signin|signup|logout)(\/|$|\?)/i.test(element.href || ""),
  );
  return (product.length ? product : controls).slice(0, 8).map((element) => element.name);
}

function priceSignals(text) {
  const matches =
    text.match(/(?:[$€£]\s?\d+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?\s?(?:USD|EUR|SEK|kr|€|\$)|free|per month|\/month|\/mo)\b/gi) || [];
  return Array.from(new Set(matches.map((item) => item.trim()))).slice(0, 10);
}

function trustSignals(description) {
  return description.elements
    .filter((element) => element.href)
    .filter((element) => /terms|privacy|refund|guarantee|security|policy/i.test(`${element.name} ${element.href}`))
    .map((element) => element.name || element.href)
    .slice(0, 8);
}

async function screenshot(page, dir, name, fullPage) {
  const file = `${name}.png`;
  await page.screenshot({ path: path.join(dir, file), fullPage, animations: "disabled", caret: "hide" });
  return file;
}

export async function explore(
  page,
  {
    startUrl,
    origin,
    persona,
    maxPages,
    patienceSeconds,
    screenshotsDir,
    timeline,
    diagnostics,
    blockedRequests,
    allowClicks = true,
    timeBudgetMs = 150_000,
    language = "en",
  },
) {
  const startedAt = Date.now();
  const zh = language === "zh";
  const queue = [{ url: startUrl, depth: 0 }];
  const visited = new Set();
  const routes = [];
  const screenshots = [];
  let shotIndex = 0;

  const record = (phase, action, detail, waitSeconds = 0) => {
    timeline.push({
      atSeconds: Number(((Date.now() - startedAt) / 1000).toFixed(1)),
      phase,
      action,
      detail,
      waitSeconds: Number(waitSeconds.toFixed(1)),
    });
  };

  while (queue.length > 0 && routes.length < maxPages) {
    if (Date.now() - startedAt > timeBudgetMs) {
      record("phase", "Stopped exploring", "The review reached its time budget.", 0);
      break;
    }
    const next = queue.shift();
    const key = normalizePath(next.url, origin) || next.url;
    if (visited.has(key)) continue;
    visited.add(key);

    const before = diagnostics.snapshot();
    let status = 0;
    let navigationMs = 0;
    let navigationFailed = false;
    try {
      const navStart = Date.now();
      const response = await page.goto(new URL(next.url, origin).toString(), { waitUntil: "commit", timeout: 45_000 });
      status = response?.status() ?? 0;
      navigationMs = Date.now() - navStart;
    } catch {
      status = 0;
      navigationFailed = true;
    }
    await page
      .locator("main, [data-testid], body")
      .first()
      .waitFor({ state: "visible", timeout: 20_000 })
      .catch(() => {});
    await waitForSettled(page);
    const pageReadyAt = Date.now();

    const finalPath = normalizePath(page.url(), origin) || key;
    if (navigationFailed && finalPath === key) {
      record("friction", `Could not open ${key}`, "The link did not load a new page, so I went back to the main path.", 0);
      continue;
    }
    if (finalPath !== key) {
      if (visited.has(finalPath)) continue;
      visited.add(finalPath);
    }
    const routePath = finalPath;
    const settleWait = Math.max(0, navigationMs / 1000 - patienceSeconds);
    await humanRead(page, 500 + (next.depth === 0 ? 500 : 0));
    await humanPause(page, 300, 700);

    const description = await describePage(page);
    const metrics = await pageMetrics(page);
    const layout = await layoutFacts(page);
    const visual = await visualFacts(page);
    const detail = await detailFacts(page).catch(() => null);
    const after = diagnostics.snapshot();
    const routeDiagnostics = {
      consoleErrors: after.consoleErrors.slice(before.consoleErrors.length),
      pageErrors: after.pageErrors.slice(before.pageErrors.length),
      failedRequests: after.failedRequests.slice(before.failedRequests.length),
      httpErrors: after.httpErrors.slice(before.httpErrors.length),
    };

    if (next.depth === 0) {
      record(
        "first-impression",
        "Entered the page",
        `The first screen showed "${description.headings[0] || description.title || "an untitled page"}".`,
        navigationMs / 1000,
      );
      if (settleWait > 0) {
        record(
          "first-impression",
          "Waited for the page",
          `Waited about ${settleWait.toFixed(1)}s longer than my ${patienceSeconds}s patience.`,
          settleWait,
        );
      }
    } else {
      record("walkthrough", `Opened ${routePath}`, `Moved to ${routePath} from the previous page.`, navigationMs / 1000);
    }

    const viewFull = persona === "visual-critic" || next.depth === 0;
    const viewShot = await screenshot(page, screenshotsDir, `${String(++shotIndex).padStart(2, "0")}-${next.depth === 0 ? "entry" : "page"}`, false).catch(() => null);
    if (viewShot) {
      screenshots.push({
        file: viewShot,
        label: next.depth === 0 ? (zh ? "首屏" : "First screen") : zh ? `页面 ${routes.length + 1}` : `Page ${routes.length + 1}`,
        caption: next.depth === 0 ? (zh ? `首页首屏：${routePath}` : `The first screen of ${routePath}`) : zh ? `页面：${routePath}` : `The page at ${routePath}`,
      });
    }
    if (viewFull) {
      const fullShot = await screenshot(page, screenshotsDir, `${String(++shotIndex).padStart(2, "0")}-${next.depth === 0 ? "entry-full" : "page-full"}`, true).catch(() => null);
      if (fullShot) {
        screenshots.push({
          file: fullShot,
          label: zh ? "整页" : "Full page",
          caption: zh ? `整页：${routePath}` : `The full page at ${routePath}`,
        });
      }
    }

    const links = [];
    for (const element of description.elements) {
      if (!element.href) continue;
      const pathname = normalizePath(element.href, origin);
      if (!pathname) continue;
      const link = { name: (element.name || element.href).slice(0, 120), href: pathname };
      links.push(link);
      if (next.depth < 1 && !visited.has(pathname) && linkIsSafe(link)) {
        queue.push({ url: pathname, depth: next.depth + 1 });
      }
    }
    queue.sort((left, right) => {
      const leftLink = links.find((link) => link.href === left.url) || { name: left.url, href: left.url };
      const rightLink = links.find((link) => link.href === right.url) || { name: right.url, href: right.url };
      return linkScore(rightLink, persona) - linkScore(leftLink, persona) || left.depth - right.depth;
    });

    const interactions = [];
    const interactionLabels = new Set();
    let repeatClicks = 0;
    let backtracks = 0;
    let firstActionDelaySeconds = null;
    if (allowClicks && routes.length < maxPages) {
      const candidates = description.elements
        .filter((element) => isSafeInlineControl(element, origin))
        .filter((element) => element.name.length > 1)
        .slice(0, 2);
      for (const element of candidates) {
        if (firstActionDelaySeconds === null) {
          firstActionDelaySeconds = Number(((Date.now() - pageReadyAt) / 1000).toFixed(1));
        }
        const targetKey = `${element.role}:${element.name}`.toLowerCase();
        const repeat = interactionLabels.has(targetKey);
        if (repeat) repeatClicks += 1;
        interactionLabels.add(targetKey);
        const beforeInteraction = diagnostics.snapshot();
        const beforeUrl = page.url();
        const interactionStart = Date.now();
        try {
          await clickTarget(
            page,
            { role: element.role, name: element.name, testId: element.testId, css: element.cssPath },
            { humanOptions: { minPauseMs: 70, maxPauseMs: 180 } },
          );
          await humanPause(page, 250, 600);
        } catch {
          continue;
        }
        const afterInteraction = diagnostics.snapshot();
        const afterUrl = page.url();
        const waitSeconds = (Date.now() - interactionStart) / 1000;
        const afterPath = normalizePath(afterUrl, origin);
        const interaction = {
          target: `${element.role}:${element.name}`.slice(0, 140),
          waitSeconds: Number(waitSeconds.toFixed(1)),
          afterSeconds: Number(((interactionStart - pageReadyAt) / 1000).toFixed(1)),
          repeat,
          backtrack: false,
          revisit: Boolean(afterPath && visited.has(afterPath) && afterPath !== routePath),
          note: afterUrl !== beforeUrl ? "Opened a new view" : "Expanded something on the page",
          consoleErrors: afterInteraction.consoleErrors.slice(beforeInteraction.consoleErrors.length),
          pageErrors: afterInteraction.pageErrors.slice(beforeInteraction.pageErrors.length),
        };
        interactions.push(interaction);
        record(
          "walkthrough",
          `Tried "${element.name}"`,
          afterUrl !== beforeUrl ? "It opened a new view." : "It changed something on the page.",
          waitSeconds,
        );
        if (afterUrl !== beforeUrl) {
          interaction.backtrack = true;
          backtracks += 1;
          record("walkthrough", "Went back", "I returned to the previous page to look for something I missed.", 0);
          await page.goBack({ waitUntil: "commit", timeout: 20_000 }).catch(() => {});
          await waitForSettled(page);
          await humanPause(page, 300, 600);
          break;
        }
        if (description.landmarks.dialog > 0) await page.keyboard.press("Escape").catch(() => {});
      }
    }

    if (firstActionDelaySeconds !== null && firstActionDelaySeconds > patienceSeconds) {
      record(
        "friction",
        "Hesitated before acting",
        `I read for ${firstActionDelaySeconds.toFixed(1)}s before clicking anything.`,
        firstActionDelaySeconds,
      );
    }
    if (metrics.horizontalOverflowPx > 1) {
      record("visual", "Noticed a layout problem", `The page is ${metrics.horizontalOverflowPx}px wider than the screen.`, 0);
    }
    if (routeDiagnostics.httpErrors.length || routeDiagnostics.pageErrors.length) {
      record("friction", "Something broke", "Part of the page did not load or threw an error.", 0);
    }

    routes.push({
      path: routePath,
      url: page.url(),
      status,
      title: description.title,
      headings: description.headings,
      textExcerpt: description.textExcerpt,
      timing: {
        loadMs: metrics.loadMs,
        lcpMs: metrics.lcpMs,
        cls: metrics.cls,
        ttfbMs: metrics.ttfbMs,
        fcpMs: metrics.fcpMs,
        longTasks: metrics.longTasks,
        navigationWaitSeconds: Number((navigationMs / 1000).toFixed(1)),
        aboveFoldTextLength: metrics.aboveFoldTextLength,
      },
      layout,
      visual: {
        ...visual,
        imagesWithoutAlt: layout.imagesWithoutAlt,
      },
      interactions,
      diagnostics: routeDiagnostics,
      firstViewportControls: next.depth === 0 ? firstViewportControls(description) : [],
      links,
      trustSignals: trustSignals(description),
      priceSignals: priceSignals(description.textExcerpt),
      detail,
      dwellSeconds: Number(((Date.now() - pageReadyAt) / 1000).toFixed(1)),
      firstActionDelaySeconds,
      repeatClicks,
      backtracks,
    });

    if (next.depth === 0 && persona === "impatient-newbie") {
      await humanScroll(page, "down");
      record("walkthrough", "Scrolled a little", "Scanned below the first screen for a clearer next step.", 0.8);
    }
  }

  return { routes, screenshots, blockedRequests };
}

export function personaObservations(routes, persona, patienceSeconds) {
  const entry = routes[0] || {};
  const observations = [];
  const blockers = [];
  for (const route of routes) {
    for (const blocker of summarizeDiagnostics(route.diagnostics || {})) {
      blockers.push({ path: route.path, ...blocker });
    }
    if (route.status && route.status >= 400) blockers.push({ path: route.path, kind: "bad_status", detail: `HTTP ${route.status}` });
  }

  if (persona === "impatient-newbie") {
    const wait = entry.timing?.navigationWaitSeconds || 0;
    observations.push(
      wait > patienceSeconds
        ? `The first screen took ${wait.toFixed(1)}s, longer than my ${patienceSeconds}s patience.`
        : `The first screen appeared in about ${wait.toFixed(1)}s, which felt acceptable.`,
    );
    observations.push(
      entry.firstViewportControls?.length
        ? `The first screen offered: ${entry.firstViewportControls.slice(0, 5).join(" / ")}.`
        : "I could not find an obvious next step above the fold.",
    );
    observations.push(`Above-the-fold text was about ${entry.timing?.aboveFoldTextLength || 0} characters long.`);
  }

  if (persona === "visual-critic") {
    const overflow = routes.filter((route) => (route.layout?.horizontalOverflowPx || 0) > 1);
    if (overflow.length) observations.push(`${overflow.length} page(s) overflowed horizontally.`);
    const missingAlt = routes.reduce((sum, route) => sum + (route.layout?.imagesWithoutAlt || 0), 0);
    if (missingAlt) observations.push(`${missingAlt} image(s) had no alt text, which weakens polish and accessibility.`);
    const broken = routes.reduce((sum, route) => sum + (route.layout?.brokenImages || 0), 0);
    if (broken) observations.push(`${broken} image(s) appeared broken on screen.`);
    const fontSamples = routes.flatMap((route) => route.layout?.fontSamples || []);
    if (fontSamples.length) observations.push(`Some text was very small: ${fontSamples.slice(0, 3).join("; ")}.`);
    const clipped = routes.flatMap((route) => route.layout?.clipped || []);
    if (clipped.length) observations.push(`Text looked cut off in places: ${clipped.slice(0, 3).join("; ")}.`);
    const h1 = routes.map((route) => route.layout?.h1Count || 0).filter((count) => count !== 1);
    if (h1.length) observations.push("Some pages did not have exactly one clear main heading.");
  }

  if (persona === "paid-buyer") {
    const pricingRoute = routes.find((route) => /pricing|plans|price/i.test(route.path));
    observations.push(
      pricingRoute
        ? `I found a pricing page at ${pricingRoute.path} after ${routes.indexOf(pricingRoute) + 1} step(s).`
        : "I did not find a clear pricing page during the walkthrough.",
    );
    const prices = Array.from(new Set(routes.flatMap((route) => route.priceSignals || []))).slice(0, 6);
    if (prices.length) observations.push(`Prices I could read: ${prices.join(", ")}.`);
    const trust = Array.from(new Set(routes.flatMap((route) => route.trustSignals || []))).slice(0, 5);
    observations.push(
      trust.length ? `Trust links I noticed: ${trust.join(", ")}.` : "I did not notice refund, terms or privacy reassurance near the offer.",
    );
    const ctas = Array.from(new Set(routes.flatMap((route) => route.firstViewportControls || []))).slice(0, 6);
    if (ctas.length) observations.push(`Purchase-related actions I saw: ${ctas.join(", ")}.`);
  }

  if (persona === "skeptical-veteran") {
    const trust = Array.from(new Set(routes.flatMap((route) => route.trustSignals || []))).slice(0, 6);
    observations.push(
      trust.length
        ? `I checked the proof: ${trust.join(", ")}.`
        : "I could not find terms, refund, privacy or security proof.",
    );
    const prices = Array.from(new Set(routes.flatMap((route) => route.priceSignals || []))).slice(0, 6);
    observations.push(
      prices.length
        ? `Concrete price signals I could verify: ${prices.join(", ")}.`
        : "I found no concrete price or plan, which makes it feel like a concept page.",
    );
    const limits = Array.from(
      new Set(
        routes
          .filter((route) => !/\/(terms|privacy|refund|legal|policy)(\/|$|\?)/i.test(route.path))
          .flatMap((route) => route.detail?.limitSignals || []),
      ),
    ).slice(0, 6);
    if (limits.length) observations.push(`Hidden-limit language I noticed: ${limits.join(", ")}.`);
    const jargon = routes.reduce((sum, route) => sum + (route.detail?.jargonCount || 0), 0);
    const concrete = routes.reduce((sum, route) => sum + (route.detail?.concreteCount || 0), 0);
    observations.push(`The copy had ${jargon} abstract claims versus ${concrete} concrete facts.`);
    if (!trust.length && !prices.length) observations.push("This reads like an empty concept page, not a product I can verify.");
  }

  if (persona === "mobile-thumb") {
    const overflow = routes.reduce((sum, route) => sum + (route.layout?.horizontalOverflowPx || 0), 0);
    observations.push(
      overflow > 1 ? `The phone view scrolled sideways by about ${overflow}px.` : "The phone view stayed within the screen width.",
    );
    const small = routes.flatMap((route) => route.layout?.smallTargets || []);
    observations.push(
      small.length ? `${small.length} tap targets were smaller than 44px: ${small.slice(0, 4).join("; ")}.` : "Tap targets were comfortably sized.",
    );
    const fixed = routes.flatMap((route) => route.layout?.fixedBottom || []);
    if (fixed.length) observations.push(`Fixed bottom elements took space: ${fixed.join(", ")}.`);
    const smallInputs = routes.reduce((sum, route) => sum + (route.layout?.smallInputs || 0), 0);
    if (smallInputs) observations.push(`${smallInputs} input(s) used text smaller than 16px, which can trigger zoom on phones.`);
  }

  const duplicates = routes.flatMap((route) => (route.detail?.duplicateLabels || []).map((item) => ({ path: route.path, ...item })));
  if (duplicates.length) {
    observations.push(
      `I saw repeated labels: ${duplicates.slice(0, 3).map((item) => `"${item.label}" x${item.count}`).join(", ")}.`,
    );
  }
  const tiny = routes.flatMap((route) => (route.detail?.smallCriticalText || []).map((item) => ({ path: route.path, ...item })));
  if (tiny.length) {
    observations.push(`Some explanatory text was only about ${tiny[0].fontSize}px, which is hard to read.`);
  }
  const manyCtas = routes.filter((route) => (route.detail?.ctas?.count || 0) >= 4);
  if (manyCtas.length) {
    observations.push(
      `The first screen had ${manyCtas[0].detail.ctas.count} competing actions (${manyCtas[0].detail.ctas.samples.slice(0, 4).map((item) => item.label).join(", ")}).`,
    );
  }
  const homogeneous = routes.filter((route) => route.detail?.ctas?.homogeneous);
  if (homogeneous.length) {
    observations.push("The main actions looked visually identical, so none stood out as the primary one.");
  }
  const slowPaint = routes
    .map((route) => ({ path: route.path, lcpMs: route.timing?.lcpMs || 0 }))
    .filter((item) => item.lcpMs > 4000);
  if (slowPaint.length) {
    observations.push(`The main content took ${Math.round(slowPaint[0].lcpMs)}ms to paint at ${slowPaint[0].path}, which felt like a dry wait.`);
  }

  if (!blockers.length) blockers.push({ kind: "none", detail: "No blocking errors were observed." });
  return { observations, blockers };
}
