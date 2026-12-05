/** Pure aggregation of behavior and detail signals for tests and the report. */

function severityFor(observed, patience) {
  if (!patience) return "medium";
  if (observed > patience * 2) return "high";
  if (observed > patience) return "medium";
  return "low";
}

function verdictFor(observed, patience) {
  return observed > patience * 2 ? "would abandon" : "would hesitate";
}

function uniqueBy(items, keyFn) {
  const seen = new Set();
  return items.filter((item) => {
    const key = keyFn(item);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export function buildBehaviorSignals(routes, persona, patienceSeconds) {
  const churnCandidates = [];
  const retentionCandidates = [];
  const pageDwell = [];
  const addChurn = (candidate) => churnCandidates.push(candidate);
  const addRetention = (candidate) => retentionCandidates.push(candidate);

  for (const route of routes) {
    const timing = route.timing || {};
    const layout = route.layout || {};
    const detail = route.detail || {};
    const interactions = route.interactions || [];
    const navWait = Number(timing.navigationWaitSeconds || 0);
    const firstAction = Number(route.firstActionDelaySeconds || 0);
    const dwell = Number(route.dwellSeconds || 0);

    pageDwell.push({
      path: route.path,
      seconds: dwell,
      firstActionDelaySeconds: firstAction,
      interactions: interactions.length,
      repeatClicks: interactions.filter((item) => item.repeat).length,
      backtracks: interactions.filter((item) => item.backtrack).length,
    });

    if (navWait > patienceSeconds) {
      addChurn({
        code: "slow_load",
        step: route.path,
        path: route.path,
        reason: `The page took ${navWait.toFixed(1)}s to appear.`,
        observedSeconds: navWait,
        patienceSeconds,
        severity: severityFor(navWait, patienceSeconds),
        verdict: verdictFor(navWait, patienceSeconds),
      });
    }
    if (Number(timing.lcpMs || 0) > 4000) {
      addChurn({
        code: "dry_wait",
        step: route.path,
        path: route.path,
        reason: `The main content took ${Math.round(timing.lcpMs)}ms to paint, so there was a dry wait.`,
        observedSeconds: Math.round(timing.lcpMs) / 1000,
        patienceSeconds,
        severity: "medium",
        verdict: "would hesitate",
      });
    }
    if (firstAction > patienceSeconds && ["impatient-newbie", "mobile-thumb"].includes(persona)) {
      addChurn({
        code: "slow_first_action",
        step: route.path,
        path: route.path,
        reason: `I read for ${firstAction.toFixed(1)}s before finding something to click.`,
        observedSeconds: firstAction,
        patienceSeconds,
        severity: severityFor(firstAction, patienceSeconds),
        verdict: verdictFor(firstAction, patienceSeconds),
      });
    }
    if (layout.horizontalOverflowPx > 1) {
      addChurn({
        code: "horizontal_overflow",
        step: route.path,
        path: route.path,
        reason: `The page is ${layout.horizontalOverflowPx}px wider than the screen.`,
        observedSeconds: 0,
        patienceSeconds,
        severity: persona === "mobile-thumb" ? "high" : "medium",
        verdict: "would hesitate",
      });
    }
    if ((detail.duplicateLabels || []).length) {
      addChurn({
        code: "duplicate_labels",
        step: route.path,
        path: route.path,
        reason: `I saw repeated labels such as ${detail.duplicateLabels.slice(0, 2).map((item) => `"${item.label}"`).join(" and ")}.`,
        observedSeconds: 0,
        patienceSeconds,
        severity: "medium",
        verdict: "would hesitate",
      });
    }
    if ((detail.smallCriticalText || []).length) {
      addChurn({
        code: "tiny_text",
        step: route.path,
        path: route.path,
        reason: `Important explanatory text is only about ${detail.smallCriticalText[0].fontSize}px.`,
        observedSeconds: 0,
        patienceSeconds,
        severity: "low",
        verdict: "would hesitate",
      });
    }
    const cta = detail.ctas;
    if (cta && (cta.count >= 4 || (cta.repeatedLabels || []).length)) {
      const repeated = (cta.repeatedLabels || []).map((item) => `"${item.label}" x${item.count}`).join(", ");
      addChurn({
        code: "cta_clutter",
        step: route.path,
        path: route.path,
        reason: `The first screen had ${cta.count} competing actions${repeated ? `, including ${repeated}` : ""}.`,
        observedSeconds: 0,
        patienceSeconds,
        severity: "medium",
        verdict: "would hesitate",
      });
    }
    const repeats = interactions.filter((item) => item.repeat);
    if (repeats.length) {
      addChurn({
        code: "repeat_click",
        step: route.path,
        path: route.path,
        reason: `I clicked "${repeats[0].target}" again because nothing seemed to happen.`,
        observedSeconds: repeats[0].waitSeconds || 0,
        patienceSeconds,
        severity: "medium",
        verdict: "would hesitate",
      });
    }
    if (interactions.some((item) => item.backtrack)) {
      addChurn({
        code: "backtrack",
        step: route.path,
        path: route.path,
        reason: "I went back to the previous page to look for something I missed.",
        observedSeconds: 0,
        patienceSeconds,
        severity: "medium",
        verdict: "would hesitate",
      });
    }
    if (persona === "mobile-thumb") {
      const small = (layout.smallTargets || []).length;
      if (small >= 5) {
        addChurn({
          code: "mobile_targets",
          step: route.path,
          path: route.path,
          reason: `${small} tap targets were smaller than 44px.`,
          observedSeconds: 0,
          patienceSeconds,
          severity: "medium",
          verdict: "would hesitate",
        });
      }
    }
    if (persona === "impatient-newbie" && detail.ctas && detail.ctas.count === 0) {
      addChurn({
        code: "no_clear_action",
        step: route.path,
        path: route.path,
        reason: "I could not find an obvious next action above the fold.",
        observedSeconds: 0,
        patienceSeconds,
        severity: "high",
        verdict: "would abandon",
      });
    }
  }

  if (persona === "paid-buyer" || persona === "skeptical-veteran") {
    const pricingRoute = routes.find((route) => /pricing|plans|price/i.test(route.path) || (route.priceSignals || []).length);
    if (!pricingRoute) {
      addChurn({
        code: "no_pricing",
        step: "pricing",
        path: "pricing",
        reason: "I never found a clear price or plan page.",
        observedSeconds: 0,
        patienceSeconds,
        severity: "high",
        verdict: "would abandon",
      });
    }
  }

  if (persona === "skeptical-veteran") {
    const trust = uniqueBy(
      routes.flatMap((route) => route.trustSignals || []),
      (item) => item,
    );
    if (!trust.length) {
      addChurn({
        code: "no_trust",
        step: "trust",
        path: "trust",
        reason: "I did not find terms, refund, privacy or security proof.",
        observedSeconds: 0,
        patienceSeconds,
        severity: "high",
        verdict: "would abandon",
      });
    }
    const detailSignals = buildDetailSignals(routes);
    if (detailSignals.jargonCount > detailSignals.concreteCount + 3) {
      addChurn({
        code: "concept_page",
        step: "positioning",
        path: "positioning",
        reason: "The copy had far more abstract claims than concrete prices, limits or proof.",
        observedSeconds: 0,
        patienceSeconds,
        severity: "medium",
        verdict: "would hesitate",
      });
    }
  }

  for (const route of routes) {
    if ((route.priceSignals || []).length) {
      addRetention({
        code: "price_visible",
        path: route.path,
        moment: `I found a readable price signal at ${route.path}.`,
        reason: `Visible prices: ${(route.priceSignals || []).slice(0, 3).join(", ")}.`,
      });
    }
    if ((route.trustSignals || []).length) {
      addRetention({
        code: "trust_visible",
        path: route.path,
        moment: `I found trust material at ${route.path}.`,
        reason: `Trust links: ${(route.trustSignals || []).slice(0, 3).join(", ")}.`,
      });
    }
    if (Number(route.timing?.navigationWaitSeconds || 99) < Math.min(patienceSeconds, 2.5)) {
      addRetention({
        code: "fast_first_screen",
        path: route.path,
        moment: `The first screen appeared quickly at ${route.path}.`,
        reason: `It took about ${route.timing.navigationWaitSeconds}s to appear.`,
      });
    }
    if (route.detail?.ctas?.count > 0) {
      addRetention({
        code: "clear_action",
        path: route.path,
        moment: `I could see a clear next action at ${route.path}.`,
        reason: `First-screen actions: ${route.detail.ctas.samples.slice(0, 3).map((item) => item.label).join(", ")}.`,
      });
    }
  }

  const sortedChurn = uniqueBy(
    churnCandidates.sort((left, right) => {
      const rank = { high: 0, medium: 1, low: 2 };
      return (rank[left.severity] ?? 3) - (rank[right.severity] ?? 3) || (right.observedSeconds || 0) - (left.observedSeconds || 0);
    }),
    (item) => `${item.code}:${item.path}`,
  ).slice(0, 8);

  const sortedRetention = uniqueBy(
    retentionCandidates,
    (item) => `${item.code}:${item.path}`,
  ).slice(0, 6);

  return {
    pageDwell,
    churnCandidates: sortedChurn,
    retentionCandidates: sortedRetention,
    abandonment: sortedChurn.filter((item) => item.verdict === "would abandon"),
  };
}

export function buildDetailSignals(routes) {
  const duplicateLabels = [];
  const smallCriticalText = [];
  const ctaPages = [];
  let jargonCount = 0;
  let concreteCount = 0;
  for (const route of routes) {
    const detail = route.detail || {};
    for (const item of detail.duplicateLabels || []) {
      duplicateLabels.push({ path: route.path, ...item });
    }
    for (const item of detail.smallCriticalText || []) {
      smallCriticalText.push({ path: route.path, ...item });
    }
    if (detail.ctas) ctaPages.push({ path: route.path, ...detail.ctas });
    jargonCount += Number(detail.jargonCount || 0);
    concreteCount += Number(detail.concreteCount || 0);
  }
  const worstCtas = [...ctaPages].sort((left, right) => (right.count || 0) - (left.count || 0))[0] || null;
  const homogeneousPages = ctaPages.filter((item) => item.homogeneous).map((item) => item.path);
  const dryWait = routes
    .map((route) => ({
      path: route.path,
      lcpMs: Number(route.timing?.lcpMs || 0),
      loadMs: Number(route.timing?.loadMs || 0),
      navigationWaitSeconds: Number(route.timing?.navigationWaitSeconds || 0),
    }))
    .sort((left, right) => right.lcpMs - left.lcpMs)[0] || null;
  return {
    duplicateLabels: duplicateLabels.slice(0, 8),
    smallCriticalText: smallCriticalText.slice(0, 8),
    ctaSummary: {
      worstPage: worstCtas,
      homogeneousPages,
      pagesWithCtas: ctaPages.length,
    },
    dryWait,
    jargonCount,
    concreteCount,
  };
}
