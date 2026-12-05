import { describePage, rankElements } from "./perception.mjs";
import { humanClick } from "./human.mjs";

function describeTarget(target) {
  if (target.testId) return `testid=${target.testId}`;
  if (target.role && target.name) return `${target.role}:${target.name}`;
  if (target.text) return `text=${target.text}`;
  if (target.css) return `css=${target.css}`;
  return "unknown-target";
}

async function firstVisible(locator, nth = 0) {
  try {
    const count = await locator.count();
    if (count === 0) return null;
    let seen = 0;
    for (let index = 0; index < count; index += 1) {
      const candidate = locator.nth(index);
      if (await candidate.isVisible().catch(() => false)) {
        if (seen === nth) return candidate;
        seen += 1;
      }
    }
    return null;
  } catch {
    return null;
  }
}

function strategyLocator(page, target, strategy) {
  const nth = target.nth ?? 0;
  switch (strategy) {
    case "testId":
      return target.testId ? page.getByTestId(target.testId).nth(nth) : null;
    case "role":
      return target.role && target.name
        ? page.getByRole(target.role, { name: target.name, exact: target.exact ?? false }).nth(nth)
        : null;
    case "text":
      return target.text || target.name ? page.getByText(target.text || target.name, { exact: false }).nth(nth) : null;
    case "css":
      return target.css ? page.locator(target.css).nth(nth) : null;
    default:
      return null;
  }
}

export async function resolveTarget(page, target) {
  const strategies = ["testId", "role", "text", "css"];
  for (const strategy of strategies) {
    const candidate = strategyLocator(page, target, strategy);
    if (!candidate) continue;
    const visible = await firstVisible(candidate, 0);
    if (visible) return { locator: visible, strategy };
  }
  const description = await describePage(page);
  const query = target.name || target.text || target.testId || "";
  for (const candidate of rankElements(description, query, 5)) {
    const element = candidate.element;
    let locator = null;
    if (element.testId) locator = page.getByTestId(element.testId).first();
    else if (element.role && element.name) locator = await firstVisible(page.getByRole(element.role, { name: element.name }), 0);
    if (!locator) locator = await firstVisible(page.locator(element.cssPath), 0);
    if (locator) return { locator, strategy: "semantic" };
  }
  throw new Error(`Could not resolve target ${describeTarget(target)} on ${new URL(page.url()).pathname}`);
}

export async function waitForTarget(page, target, timeoutMs = 12_000) {
  const started = Date.now();
  let lastError = null;
  while (Date.now() - started < timeoutMs) {
    try {
      return await resolveTarget(page, target);
    } catch (error) {
      lastError = error;
      await page.waitForTimeout(300);
    }
  }
  throw lastError instanceof Error ? lastError : new Error(String(lastError));
}

export async function clickTarget(page, target, options = {}) {
  const resolved = await waitForTarget(page, target);
  if (options.human === false) await resolved.locator.click();
  else await humanClick(resolved.locator, options.humanOptions);
  return resolved.locator;
}

export async function expectVisible(page, target, timeoutMs = 12_000) {
  const resolved = await waitForTarget(page, target, timeoutMs);
  if (!(await resolved.locator.isVisible())) throw new Error(`${describeTarget(target)} is not visible`);
  return resolved.locator;
}
