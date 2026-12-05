const IGNORES = [
  /favicon/i,
  /service-worker/i,
  /sw\.js/i,
  /ResizeObserver loop/i,
  /React DevTools/i,
  /net::ERR_ABORTED/i,
  /net::ERR_BLOCKED_BY_CLIENT/i,
];

export async function installPerfHooks(context) {
  await context.addInitScript(() => {
    const heap = performance.memory;
    const w = window;
    w.__tlPerf = {
      lcp: 0,
      cls: 0,
      longTasks: 0,
      longTaskMaxMs: 0,
      heapStart: heap ? heap.usedJSHeapSize : null,
      heapPeak: heap ? heap.usedJSHeapSize : null,
    };
    if (heap) {
      setInterval(() => {
        if (!performance.memory || !w.__tlPerf) return;
        w.__tlPerf.heapPeak = Math.max(w.__tlPerf.heapPeak || 0, performance.memory.usedJSHeapSize);
      }, 1000);
    }
    try {
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          w.__tlPerf.lcp = Math.max(w.__tlPerf.lcp, entry.startTime || 0);
        }
      }).observe({ type: "largest-contentful-paint", buffered: true });
    } catch {}
    try {
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          if (!entry.hadRecentInput) w.__tlPerf.cls += entry.value || 0;
        }
      }).observe({ type: "layout-shift", buffered: true });
    } catch {}
    try {
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          w.__tlPerf.longTasks += 1;
          w.__tlPerf.longTaskMaxMs = Math.max(w.__tlPerf.longTaskMaxMs, Math.round(entry.duration || 0));
        }
      }).observe({ type: "longtask", buffered: true });
    } catch {}
  });
}

export function createDiagnostics(page, onBlocked) {
  const consoleErrors = [];
  const pageErrors = [];
  const failedRequests = [];
  const httpErrors = [];
  const ignored = (text) => IGNORES.some((pattern) => pattern.test(text));

  page.on("console", (message) => {
    if (message.type() !== "error") return;
    const text = message.text();
    if (!ignored(text)) consoleErrors.push(text.slice(0, 300));
  });
  page.on("pageerror", (error) => {
    const text = error.message || String(error);
    if (!ignored(text)) pageErrors.push(text.slice(0, 300));
  });
  page.on("requestfailed", (request) => {
    const text = `${request.method()} ${request.url()} :: ${request.failure()?.errorText || "failed"}`;
    if (ignored(text)) return;
    if (/BLOCKED_BY_TRIALLENS_GUARD/.test(text)) {
      onBlocked?.(request.url());
      return;
    }
    failedRequests.push(text.slice(0, 300));
  });
  page.on("response", (response) => {
    const status = response.status();
    if (status < 400) return;
    const text = `${status} ${response.request().method()} ${response.url()}`;
    if (ignored(text)) return;
    if (status >= 500) httpErrors.push(text.slice(0, 300));
    else failedRequests.push(text.slice(0, 300));
  });

  return {
    snapshot: () => ({
      consoleErrors: [...consoleErrors],
      pageErrors: [...pageErrors],
      failedRequests: [...failedRequests],
      httpErrors: [...httpErrors],
    }),
  };
}

export async function waitForSettled(page, timeoutMs = 6000) {
  await page.waitForLoadState("load", { timeout: timeoutMs }).catch(() => {});
  await page.waitForLoadState("networkidle", { timeout: timeoutMs }).catch(() => {});
  await page.waitForTimeout(350);
}

export async function pageMetrics(page) {
  return page.evaluate(() => {
    const qa = window.__tlPerf || { lcp: 0, cls: 0, longTasks: 0, longTaskMaxMs: 0, heapStart: null, heapPeak: null };
    const nav = performance.getEntriesByType("navigation")[0];
    const paints = performance.getEntriesByType("paint");
    const resources = performance.getEntriesByType("resource");
    const fcp = paints.find((entry) => entry.name === "first-contentful-paint");
    const heap = performance.memory;
    const toMb = (value) => (value === null || value === undefined ? null : Math.round(value / 104857.6) / 10);
    return {
      url: location.href,
      title: document.title,
      viewport: { width: innerWidth, height: innerHeight },
      ttfbMs: nav ? Math.round(nav.responseStart) : null,
      domContentLoadedMs: nav ? Math.round(nav.domContentLoadedEventEnd) : null,
      loadMs: nav ? Math.round(nav.loadEventEnd) : null,
      fcpMs: fcp ? Math.round(fcp.startTime) : null,
      lcpMs: Math.round(qa.lcp || 0),
      cls: Number((qa.cls || 0).toFixed(4)),
      longTasks: qa.longTasks || 0,
      longTaskMaxMs: Math.round(qa.longTaskMaxMs || 0),
      heapUsedMb: heap ? toMb(heap.usedJSHeapSize) : null,
      heapDeltaMb: qa.heapStart !== null && heap ? toMb(heap.usedJSHeapSize - qa.heapStart) : null,
      requestCount: resources.length,
      transferBytes: resources.reduce((sum, entry) => sum + (entry.transferSize || 0), 0),
      horizontalOverflowPx: Math.max(0, document.documentElement.scrollWidth - document.documentElement.clientWidth),
      documentHeight: document.documentElement.scrollHeight,
      aboveFoldTextLength: (() => {
        const main = document.querySelector("main") || document.body;
        const walker = document.createTreeWalker(main, NodeFilter.SHOW_TEXT);
        let total = 0;
        let node;
        while ((node = walker.nextNode())) {
          const parent = node.parentElement;
          if (!parent) continue;
          const rect = parent.getBoundingClientRect();
          if (rect.top < innerHeight && rect.bottom > 0 && rect.width > 0) total += node.textContent.trim().length;
        }
        return total;
      })(),
    };
  });
}

export async function layoutFacts(page) {
  return page.evaluate(() => {
    const viewportWidth = document.documentElement.clientWidth;
    const viewportHeight = window.innerHeight;
    const isVisible = (element) => {
      const style = getComputedStyle(element);
      const rect = element.getBoundingClientRect();
      return style.visibility !== "hidden" && style.display !== "none" && rect.width > 0 && rect.height > 0;
    };
    const offenders = Array.from(document.querySelectorAll("body *"))
      .filter((element) => {
        const style = getComputedStyle(element);
        if (style.position === "fixed" || style.position === "absolute") return false;
        const rect = element.getBoundingClientRect();
        return rect.height > 0 && rect.width > viewportWidth + 2;
      })
      .slice(0, 8)
      .map((element) => `${element.tagName.toLowerCase()}.${String(element.className || "").split(/\s+/).slice(0, 2).join(".")}`);

    const interactive = Array.from(document.querySelectorAll("button, a[href], input, select, textarea")).filter(isVisible);
    const smallTargets = interactive
      .filter((element) => {
        const rect = element.getBoundingClientRect();
        return rect.width < 44 || rect.height < 44;
      })
      .slice(0, 15)
      .map((element) => {
        const rect = element.getBoundingClientRect();
        const label = (element.textContent || element.getAttribute("aria-label") || element.placeholder || "")
          .trim()
          .replace(/\s+/g, " ")
          .slice(0, 36);
        return `${element.tagName.toLowerCase()} "${label}" ${Math.round(rect.width)}x${Math.round(rect.height)}`;
      });

    const fontSamples = [];
    const clipped = [];
    for (const element of Array.from(document.querySelectorAll("body *"))) {
      if (!isVisible(element) || !element.textContent || element.children.length > 3) continue;
      const style = getComputedStyle(element);
      const size = parseFloat(style.fontSize || "16");
      if (size && size < 12 && fontSamples.length < 8) {
        fontSamples.push(`${element.tagName.toLowerCase()} ${Math.round(size)}px "${element.textContent.trim().slice(0, 24)}"`);
      }
      if (
        element.scrollWidth > element.clientWidth + 2 &&
        (style.overflow === "hidden" || style.overflowX === "hidden" || style.whiteSpace === "nowrap") &&
        clipped.length < 8
      ) {
        clipped.push(`${element.tagName.toLowerCase()} "${element.textContent.trim().slice(0, 28)}"`);
      }
    }

    const fixedBottom = Array.from(document.querySelectorAll("body *"))
      .filter((element) => {
        const style = getComputedStyle(element);
        if (!["fixed", "sticky"].includes(style.position)) return false;
        const rect = element.getBoundingClientRect();
        return rect.height > 36 && rect.bottom > viewportHeight - 6 && rect.top < viewportHeight;
      })
      .slice(0, 5)
      .map((element) => {
        const rect = element.getBoundingClientRect();
        return `${element.tagName.toLowerCase()} ${Math.round(rect.width)}x${Math.round(rect.height)}`;
      });

    const headings = Array.from(document.querySelectorAll("h1,h2,h3,h4,h5,h6")).filter(isVisible);
    const levels = headings.map((heading) => Number(heading.tagName.slice(1)));
    const skips = [];
    for (let index = 1; index < levels.length; index += 1) {
      if (levels[index] - levels[index - 1] > 1) skips.push(`h${levels[index - 1]}→h${levels[index]}`);
    }

    const images = Array.from(document.querySelectorAll("img"));
    const brokenImages = images.filter((image) => image.src && image.complete && image.naturalWidth === 0).length;
    const smallInputs = Array.from(document.querySelectorAll("input, textarea, select"))
      .filter(isVisible)
      .filter((element) => parseFloat(getComputedStyle(element).fontSize || "16") < 16).length;

    return {
      horizontalOverflowPx: Math.max(0, document.documentElement.scrollWidth - viewportWidth),
      offenders,
      smallTargets,
      fontSamples,
      clipped,
      fixedBottom,
      headingCount: headings.length,
      h1Count: levels.filter((level) => level === 1).length,
      headingSkips: skips.slice(0, 5),
      imagesWithoutAlt: images.filter((image) => !image.getAttribute("alt")).length,
      brokenImages,
      smallInputs,
      interactiveCount: interactive.length,
    };
  });
}

export async function visualFacts(page) {
  return page.evaluate(() => {
    const visible = (element) => {
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      return rect.width > 0 && rect.height > 0 && style.visibility !== "hidden" && style.display !== "none";
    };
    const bodyStyle = getComputedStyle(document.body);
    const fonts = new Set();
    const colors = new Set();
    for (const element of Array.from(document.querySelectorAll("body *")).slice(0, 400)) {
      if (!visible(element)) continue;
      const style = getComputedStyle(element);
      fonts.add(style.fontFamily);
      colors.add(style.color);
    }
    return {
      bodyFontSize: bodyStyle.fontSize,
      bodyLineHeight: bodyStyle.lineHeight,
      fontFamilies: Array.from(fonts).slice(0, 8),
      colorCount: colors.size,
      emojiText: (document.body.innerText.match(/[\u{1F300}-\u{1FAFF}]/gu) || []).length,
      longParagraphs: Array.from(document.querySelectorAll("p")).filter((paragraph) => {
        const text = paragraph.innerText || "";
        return text.length > 500 && visible(paragraph);
      }).length,
    };
  });
}

export function summarizeDiagnostics(snapshot) {
  const blockers = [];
  for (const error of snapshot.pageErrors.slice(0, 3)) blockers.push({ kind: "page_error", detail: error });
  for (const error of snapshot.httpErrors.slice(0, 3)) blockers.push({ kind: "server_error", detail: error });
  for (const error of snapshot.failedRequests.slice(0, 3)) blockers.push({ kind: "failed_request", detail: error });
  return blockers;
}
