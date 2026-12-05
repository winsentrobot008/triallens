import assert from "node:assert/strict";
import test from "node:test";
import { buildBehaviorSignals, buildDetailSignals } from "../lib/signals.mjs";

function route(overrides = {}) {
  return {
    path: "/",
    timing: { navigationWaitSeconds: 1.2, lcpMs: 1500, loadMs: 1200 },
    layout: { horizontalOverflowPx: 0, smallTargets: [], imagesWithoutAlt: 0 },
    detail: {
      duplicateLabels: [],
      smallCriticalText: [],
      ctas: { count: 1, homogeneous: false, samples: [{ label: "Start" }] },
      jargonCount: 1,
      concreteCount: 2,
      limitSignals: [],
    },
    interactions: [],
    trustSignals: [],
    priceSignals: [],
    ...overrides,
  };
}

test("marks slow loads as abandonment risks with the persona threshold", () => {
  const result = buildBehaviorSignals([route({ timing: { navigationWaitSeconds: 12, lcpMs: 5200, loadMs: 5000 } })], "impatient-newbie", 5);
  const slow = result.churnCandidates.find((item) => item.code === "slow_load");
  assert.ok(slow);
  assert.equal(slow.verdict, "would abandon");
  assert.equal(slow.severity, "high");
  assert.ok(result.churnCandidates.some((item) => item.code === "dry_wait"));
  assert.ok(result.abandonment.length >= 1);
});

test("flags no clear action and repeated labels", () => {
  const result = buildBehaviorSignals(
    [
      route({
        detail: {
          duplicateLabels: [{ label: "注册", count: 2, roles: ["button"] }],
          smallCriticalText: [{ fontSize: 10, text: "Terms apply to every plan" }],
          ctas: { count: 0, homogeneous: false, samples: [] },
          jargonCount: 1,
          concreteCount: 1,
          limitSignals: [],
        },
      }),
    ],
    "impatient-newbie",
    5,
  );
  assert.ok(result.churnCandidates.some((item) => item.code === "no_clear_action"));
  assert.ok(result.churnCandidates.some((item) => item.code === "duplicate_labels"));
  assert.ok(result.churnCandidates.some((item) => item.code === "tiny_text"));
});

test("skeptical veteran requires trust and concrete pricing", () => {
  const result = buildBehaviorSignals(
    [
      route({
        detail: {
          duplicateLabels: [],
          smallCriticalText: [],
          ctas: { count: 2, homogeneous: true, samples: [{ label: "Get access" }] },
          jargonCount: 12,
          concreteCount: 1,
          limitSignals: ["only", "quota"],
        },
      }),
    ],
    "skeptical-veteran",
    9,
  );
  assert.ok(result.churnCandidates.some((item) => item.code === "no_trust"));
  assert.ok(result.churnCandidates.some((item) => item.code === "no_pricing"));
  assert.ok(result.churnCandidates.some((item) => item.code === "concept_page"));
});

test("records retention moments for price, trust, speed and action", () => {
  const result = buildBehaviorSignals(
    [
      route({
        priceSignals: ["$9.99"],
        trustSignals: ["Refund policy"],
        timing: { navigationWaitSeconds: 0.8, lcpMs: 900, loadMs: 700 },
        detail: {
          duplicateLabels: [],
          smallCriticalText: [],
          ctas: { count: 1, homogeneous: false, samples: [{ label: "Start" }] },
          jargonCount: 1,
          concreteCount: 3,
          limitSignals: [],
        },
      }),
    ],
    "paid-buyer",
    10,
  );
  const codes = result.retentionCandidates.map((item) => item.code);
  assert.ok(codes.includes("price_visible"));
  assert.ok(codes.includes("trust_visible"));
  assert.ok(codes.includes("fast_first_screen"));
  assert.ok(codes.includes("clear_action"));
});

test("detail aggregation keeps duplicate copy, tiny text and dry wait", () => {
  const result = buildDetailSignals([
    route({
      path: "/pricing",
      timing: { navigationWaitSeconds: 6, lcpMs: 6500, loadMs: 6200 },
      detail: {
        duplicateLabels: [{ label: "注册注册", count: 3, roles: ["button"] }],
        smallCriticalText: [{ fontSize: 9, text: "Only one report per account" }],
        ctas: { count: 5, homogeneous: true, samples: [{ label: "Buy" }] },
        jargonCount: 7,
        concreteCount: 1,
        limitSignals: ["one per account"],
      },
    }),
  ]);
  assert.equal(result.duplicateLabels[0].label, "注册注册");
  assert.equal(result.smallCriticalText[0].fontSize, 9);
  assert.equal(result.ctaSummary.worstPage.count, 5);
  assert.deepEqual(result.ctaSummary.homogeneousPages, ["/pricing"]);
  assert.equal(result.dryWait.lcpMs, 6500);
  assert.ok(result.jargonCount > result.concreteCount);
});
