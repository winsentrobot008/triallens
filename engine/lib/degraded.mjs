import https from "node:https";
import http from "node:http";
import { assertPublicUrl, isPublicIp } from "./guard.mjs";

const MAX_HTML_BYTES = 1_500_000;
const MAX_REDIRECTS = 5;
const DEFAULT_TIMEOUT_MS = 20_000;
const DOH_HOST = "cloudflare-dns.com";

function dohQuery(host, type) {
  return new Promise((resolve) => {
    const request = https.request(
      {
        host: DOH_HOST,
        path: `/dns-query?name=${encodeURIComponent(host)}&type=${type}`,
        method: "GET",
        headers: { accept: "application/dns-json" },
        timeout: 5_000,
      },
      (response) => {
        let body = "";
        response.setEncoding("utf8");
        response.on("data", (chunk) => {
          body += chunk;
        });
        response.on("end", () => {
          try {
            resolve(JSON.parse(body));
          } catch {
            resolve(null);
          }
        });
      },
    );
    request.on("timeout", () => request.destroy());
    request.on("error", () => resolve(null));
    request.end();
  });
}

/** Resolve A/AAAA through DNS-over-HTTPS; the local resolver may block hosts. */
async function dohLookup(host) {
  const addresses = [];
  for (const type of ["A", "AAAA"]) {
    const payload = await dohQuery(host, type);
    for (const answer of payload?.Answer || []) {
      if ((answer.type === 1 || answer.type === 28) && typeof answer.data === "string") {
        addresses.push(answer.data);
      }
    }
  }
  return addresses.filter(isPublicIp);
}

function dohLookupCallback(host, options, callback) {
  dohLookup(host)
    .then((addresses) => {
      const family = options && typeof options === "object" ? options.family : options;
      const filtered = family === 4
        ? addresses.filter((address) => !address.includes(":"))
        : family === 6
          ? addresses.filter((address) => address.includes(":"))
          : addresses;
      if (!filtered.length) {
        const error = new Error("URL_DNS_FAILED");
        error.code = "ENOTFOUND";
        callback(error);
        return;
      }
      if (options && typeof options === "object" && options.all) {
        callback(
          null,
          filtered.map((address) => ({ address, family: address.includes(":") ? 6 : 4 })),
        );
        return;
      }
      const chosen = filtered.find((address) => !address.includes(":")) || filtered[0];
      callback(null, chosen, chosen.includes(":") ? 6 : 4);
    })
    .catch((error) => callback(error));
}

function requestOnce(url, { headers, timeoutMs }) {
  return new Promise((resolve, reject) => {
    const transport = url.protocol === "http:" ? http : https;
    const request = transport.request(
      url,
      {
        method: "GET",
        headers,
        lookup: dohLookupCallback,
        timeout: timeoutMs,
      },
      (response) => {
        const chunks = [];
        let size = 0;
        response.on("data", (chunk) => {
          if (size < MAX_HTML_BYTES) chunks.push(chunk);
          size += chunk.length;
          if (size >= MAX_HTML_BYTES) response.destroy();
        });
        response.on("end", () => {
          resolve({
            status: response.statusCode || 0,
            headers: response.headers,
            body: Buffer.concat(chunks).subarray(0, MAX_HTML_BYTES).toString("utf8"),
            bytes: size,
            finalUrl: url.toString(),
          });
        });
        response.on("error", reject);
      },
    );
    request.on("timeout", () => request.destroy(new Error("The HTML request timed out.")));
    request.on("error", reject);
    request.end();
  });
}

/**
 * Fetch the target document without a browser, resolving over DoH so a local
 * resolver outage does not hide a publicly reachable site.
 */
export async function fetchHomepage(url, { language = "en", timeoutMs = DEFAULT_TIMEOUT_MS } = {}) {
  const startedAt = Date.now();
  const headers = {
    "user-agent":
      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36 TrialLens/1.0",
    accept: "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "accept-language": language === "zh" ? "zh-CN,zh;q=0.9,en;q=0.6" : "en-US,en;q=0.9",
  };
  try {
    let current = new URL(url);
    for (let redirects = 0; redirects <= MAX_REDIRECTS; redirects += 1) {
      const response = await requestOnce(current, { headers, timeoutMs });
      const location = response.headers.location;
      if (response.status >= 300 && response.status < 400 && location) {
        if (redirects === MAX_REDIRECTS) throw new Error("Too many redirects.");
        const next = new URL(location, current);
        await assertPublicUrl(next.toString());
        current = next;
        continue;
      }
      return {
        ok: response.status >= 200 && response.status < 400,
        status: response.status,
        finalUrl: response.finalUrl,
        contentType: String(response.headers["content-type"] || ""),
        html: response.body,
        bytes: response.bytes,
        durationMs: Date.now() - startedAt,
        error: "",
      };
    }
  } catch (error) {
    return {
      ok: false,
      status: 0,
      finalUrl: url,
      contentType: "",
      html: "",
      bytes: 0,
      durationMs: Date.now() - startedAt,
      error: error instanceof Error ? error.message : String(error),
    };
  }
  return {
    ok: false,
    status: 0,
    finalUrl: url,
    contentType: "",
    html: "",
    bytes: 0,
    durationMs: Date.now() - startedAt,
    error: "Too many redirects.",
  };
}

function decodeEntities(value) {
  return value
    .replace(/&nbsp;/gi, " ")
    .replace(/&amp;/gi, "&")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'");
}

function stripTags(value) {
  return decodeEntities(value.replace(/<[^>]*>/g, " ")).replace(/\s+/g, " ").trim();
}

function pick(html, pattern) {
  const match = html.match(pattern);
  return match ? stripTags(match[1]) : "";
}

function count(html, pattern) {
  return (html.match(pattern) || []).length;
}

function priceSignals(text) {
  const matches =
    text.match(
      /(?:[$€£]\s?\d+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?\s?(?:USD|EUR|SEK|kr|€|\$)|free|per month|\/month|\/mo)\b/gi,
    ) || [];
  return Array.from(new Set(matches.map((item) => item.trim()))).slice(0, 10);
}

/**
 * Basic accessibility and structure checks that do not require layout.
 * Every issue carries a stable code so reports and tests can assert on it.
 */
export function analyzeHtml(html, { url = "" } = {}) {
  const issues = [];
  const raw = typeof html === "string" ? html : "";
  const title = pick(raw, /<title[^>]*>([\s\S]*?)<\/title>/i);
  const lang = pick(raw, /<html[^>]*\blang\s*=\s*["']?([^"'\s>]+)/i);
  const viewport = /<meta[^>]+name\s*=\s*["']?viewport["']?[^>]*>/i.test(raw);
  const description = pick(
    raw,
    /<meta[^>]+name\s*=\s*["']?description["']?[^>]*content\s*=\s*["']?([^"'>]*)/i,
  );

  const headings = [];
  const headingPattern = /<(h[1-3])\b[^>]*>([\s\S]*?)<\/\1>/gi;
  let match;
  while ((match = headingPattern.exec(raw)) && headings.length < 40) {
    const text = stripTags(match[2]);
    if (text) headings.push({ level: Number(match[1].slice(1)), text: text.slice(0, 160) });
  }
  const h1Count = headings.filter((heading) => heading.level === 1).length;

  const images = raw.match(/<img\b[^>]*>/gi) || [];
  const imagesWithoutAlt = images.filter((tag) => !/\balt\s*=/i.test(tag)).length;
  const links = count(raw, /<a\b[^>]*\bhref\s*=/gi);
  const buttons = count(raw, /<button\b/gi);
  const forms = count(raw, /<form\b/gi);
  const inputs = raw.match(/<(input|select|textarea)\b[^>]*>/gi) || [];
  const ids = new Set(
    [...raw.matchAll(/\bfor\s*=\s*["']?([^"'\s>]+)/gi)].map((entry) => entry[1]),
  );
  let labeledInputs = 0;
  let unlabeledInputs = 0;
  for (const tag of inputs) {
    const id = (tag.match(/\bid\s*=\s*["']?([^"'\s>]+)/i) || [])[1];
    const hasAria = /\baria-label(?:ledby)?\s*=/i.test(tag);
    const hasLabel = id && ids.has(id);
    if (hasAria || hasLabel) labeledInputs += 1;
    else unlabeledInputs += 1;
  }

  const landmarks = {
    header: count(raw, /<header\b/gi),
    nav: count(raw, /<nav\b/gi),
    main: count(raw, /<main\b/gi),
    footer: count(raw, /<footer\b/gi),
    aside: count(raw, /<aside\b/gi),
  };

  const text = stripTags(
    raw
      .replace(/<script[\s\S]*?<\/script>/gi, " ")
      .replace(/<style[\s\S]*?<\/style>/gi, " ")
      .replace(/<noscript[\s\S]*?<\/noscript>/gi, " "),
  );

  if (!title) issues.push({ code: "MISSING_TITLE", detail: "The page has no <title>." });
  if (!lang) issues.push({ code: "MISSING_LANG", detail: "<html> has no lang attribute." });
  if (!viewport) issues.push({ code: "MISSING_VIEWPORT", detail: "No viewport meta tag." });
  if (!headings.length) issues.push({ code: "NO_HEADINGS", detail: "No h1-h3 headings were found." });
  if (h1Count === 0) issues.push({ code: "NO_H1", detail: "The page has no h1." });
  if (h1Count > 1) issues.push({ code: "MULTIPLE_H1", detail: `The page has ${h1Count} h1 elements.` });
  if (images.length && imagesWithoutAlt) {
    issues.push({
      code: "IMAGES_WITHOUT_ALT",
      detail: `${imagesWithoutAlt} of ${images.length} images have no alt attribute.`,
    });
  }
  if (!landmarks.main) issues.push({ code: "NO_MAIN_LANDMARK", detail: "No main landmark." });
  if (unlabeledInputs) {
    issues.push({
      code: "UNLABELED_INPUTS",
      detail: `${unlabeledInputs} form control(s) have no label or aria-label.`,
    });
  }
  if (url && !/^https:/i.test(url)) {
    issues.push({ code: "NOT_HTTPS", detail: "The page is not served over HTTPS." });
  }

  return {
    title,
    lang,
    description,
    viewport,
    headings,
    h1Count,
    images: images.length,
    imagesWithoutAlt,
    links,
    buttons,
    forms,
    inputs: inputs.length,
    labeledInputs,
    unlabeledInputs,
    landmarks,
    issues,
    textExcerpt: text.slice(0, 700),
    priceSignals: priceSignals(text),
  };
}

/**
 * Build a schema-compatible facts document from a structure-only review.
 * The browser could not render the site, so every layout metric is explicitly
 * unknown instead of being reported as zero.
 */
export function degradedFacts({
  target,
  persona,
  language = "en",
  customGoal = "",
  viewport = { width: 1280, height: 800, isMobile: false },
  reason,
  fetchResult,
  screenshot,
}) {
  const url = fetchResult?.finalUrl || target;
  const analysis = analyzeHtml(fetchResult?.html || "", { url });
  const blockers = [
    {
      kind: "degraded",
      detail:
        reason ||
        fetchResult?.error ||
        "The browser could not render the site; only the served HTML was reviewed.",
    },
  ];
  if (fetchResult && !fetchResult.ok) {
    blockers.push({
      kind: "fetch_failed",
      detail: `The HTML request returned ${fetchResult.status || "no response"}.`,
    });
  }
  return {
    schema: "triallens.facts/1",
    target,
    mode: "url",
    persona,
    language,
    customGoal,
    generatedAt: new Date().toISOString(),
    viewport,
    degraded: true,
    degradeReason: blockers[0].detail,
    pages: [
      {
        path: (() => {
          try {
            const parsed = new URL(url);
            return `${parsed.pathname}${parsed.search}`;
          } catch {
            return "/";
          }
        })(),
        title: analysis.title,
        status: fetchResult?.status || 0,
        headings: analysis.headings.map((heading) => heading.text).slice(0, 20),
        textExcerpt: analysis.textExcerpt,
        timing: { loadMs: fetchResult?.durationMs ?? null },
        layout: { horizontalOverflowPx: null, smallTargets: [] },
        visual: { imagesWithoutAlt: analysis.imagesWithoutAlt, images: analysis.images },
        interactions: [],
        firstViewportControls: [],
        priceSignals: analysis.priceSignals,
        trustSignals: [],
        detail: {
          degraded: true,
          issues: analysis.issues,
          landmarks: analysis.landmarks,
          links: analysis.links,
          buttons: analysis.buttons,
          forms: analysis.forms,
          inputs: analysis.inputs,
          labeledInputs: analysis.labeledInputs,
          unlabeledInputs: analysis.unlabeledInputs,
          lang: analysis.lang,
          viewportMeta: analysis.viewport,
        },
        dwellSeconds: 0,
        firstActionDelaySeconds: null,
        repeatClicks: 0,
        backtracks: 0,
      },
    ],
    timeline: [
      {
        atSeconds: 0,
        phase: "phase",
        action: "Collected a structure-only snapshot",
        detail: blockers[0].detail.slice(0, 180),
        waitSeconds: 0,
      },
    ],
    personaObservations: [],
    signals: {
      behavior: { churnCandidates: [], retentionCandidates: [] },
      detail: { issues: analysis.issues },
    },
    screenshots: screenshot ? [screenshot] : [],
    blockers,
    guardBlocked: [],
  };
}

/** Render the offline summary page used for the degraded screenshot. */
export function degradedSummaryHtml(facts) {
  const page = facts.pages[0];
  const issues = (page.detail.issues || [])
    .map((issue) => `<li>${escapeHtml(issue.code)}: ${escapeHtml(issue.detail)}</li>`)
    .join("");
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Structure-only review</title>
<style>
  body { margin: 0; font-family: ui-sans-serif, system-ui, sans-serif; background: #fff0f6; color: #3f1230; }
  main { padding: 32px; max-width: 900px; }
  h1 { font-size: 28px; margin: 0 0 8px; }
  p { color: #7a3a5e; margin: 0 0 16px; }
  ul { background: #fff; border: 1px solid #f3c3d8; border-radius: 16px; padding: 16px 16px 16px 32px; line-height: 1.6; }
</style></head><body><main>
  <h1>Structure-only review</h1>
  <p>The browser could not render ${escapeHtml(facts.target)}. Accessibility and structure were checked from the served HTML.</p>
  <ul>${issues || "<li>No structural issues detected.</li>"}</ul>
</main></body></html>`;
}

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}
