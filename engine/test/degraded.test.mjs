import test from "node:test";
import assert from "node:assert/strict";
import { analyzeHtml, degradedFacts } from "../lib/degraded.mjs";

test("analyzeHtml reads quoted and unquoted attributes", () => {
  const html = `<!doctype html><html lang=en><head>
    <meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
    <meta name="description" content="Prices in USD.">
    <title>Example Domain</title></head>
    <body><header>Top</header><main><h1>Example Domain</h1>
    <p>From $4.90 per month.</p>
    <img src="a.png" alt="Chart"><a href="/pricing">Pricing</a>
    <form><label for=email>Email</label><input id=email></form></main>
    <footer>End</footer></body></html>`;
  const analysis = analyzeHtml(html, { url: "https://example.com/" });
  assert.equal(analysis.title, "Example Domain");
  assert.equal(analysis.lang, "en");
  assert.equal(analysis.description, "Prices in USD.");
  assert.equal(analysis.viewport, true);
  assert.equal(analysis.h1Count, 1);
  assert.equal(analysis.imagesWithoutAlt, 0);
  assert.equal(analysis.unlabeledInputs, 0);
  assert.equal(analysis.landmarks.main, 1);
  assert.deepEqual(analysis.issues, []);
  assert.ok(analysis.priceSignals.includes("$4.90"));
});

test("analyzeHtml reports structural accessibility issues", () => {
  const html = `<html><head><title>Broken</title></head><body>
    <h1>One</h1><h1>Two</h1><img src="x.png"><img src="y.png" alt="">
    <input placeholder="no label"><button>Go</button></body></html>`;
  const analysis = analyzeHtml(html, { url: "http://example.com/" });
  const codes = analysis.issues.map((issue) => issue.code);
  assert.ok(codes.includes("MISSING_LANG"));
  assert.ok(codes.includes("MISSING_VIEWPORT"));
  assert.ok(codes.includes("MULTIPLE_H1"));
  assert.ok(codes.includes("IMAGES_WITHOUT_ALT"));
  assert.ok(codes.includes("UNLABELED_INPUTS"));
  assert.ok(codes.includes("NO_MAIN_LANDMARK"));
  assert.ok(codes.includes("NOT_HTTPS"));
  assert.equal(analysis.imagesWithoutAlt, 1);
});

test("degradedFacts builds a schema-compatible single-page result", () => {
  const facts = degradedFacts({
    target: "https://example.com/",
    persona: "impatient-newbie",
    language: "en",
    viewport: { width: 1024, height: 1024, isMobile: false },
    reason: "The browser could not start.",
    fetchResult: {
      ok: true,
      status: 200,
      finalUrl: "https://example.com/",
      contentType: "text/html",
      html: "<html lang=en><title>Example Domain</title><body><h1>Example</h1></body></html>",
      bytes: 96,
      durationMs: 120,
      error: "",
    },
    screenshot: { file: "degraded.png", label: "Structure-only review", caption: "" },
  });
  assert.equal(facts.schema, "triallens.facts/1");
  assert.equal(facts.degraded, true);
  assert.equal(facts.pages.length, 1);
  assert.equal(facts.pages[0].status, 200);
  assert.equal(facts.pages[0].title, "Example Domain");
  assert.deepEqual(facts.pages[0].headings, ["Example"]);
  assert.equal(facts.pages[0].detail.degraded, true);
  assert.deepEqual(facts.screenshots.map((shot) => shot.file), ["degraded.png"]);
  assert.equal(facts.blockers[0].kind, "degraded");
});

test("degradedFacts keeps a failed fetch as a readable blocker", () => {
  const facts = degradedFacts({
    target: "https://down.example/",
    persona: "paid-buyer",
    reason: "The browser could not load any page from the target.",
    fetchResult: {
      ok: false,
      status: 0,
      finalUrl: "https://down.example/",
      contentType: "",
      html: "",
      bytes: 0,
      durationMs: 30,
      error: "URL_DNS_FAILED",
    },
    screenshot: null,
  });
  assert.equal(facts.pages[0].status, 0);
  assert.equal(facts.screenshots.length, 0);
  assert.ok(facts.blockers.some((blocker) => blocker.kind === "fetch_failed"));
  assert.ok(facts.degradeReason.includes("browser could not load"));
});
