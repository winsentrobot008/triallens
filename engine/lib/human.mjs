export function randomInt(min, max) {
  return Math.floor(min + Math.random() * (max - min + 1));
}

export function randomFloat(min, max) {
  return min + Math.random() * (max - min);
}

export function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

export async function humanPause(page, minMs = 600, maxMs = 1200) {
  await page.waitForTimeout(randomInt(minMs, Math.max(minMs, maxMs)));
}

const mouseState = new WeakMap();

export async function humanMouseMove(page, target) {
  const viewport = page.viewportSize() || { width: 1280, height: 720 };
  const start = mouseState.get(page) || {
    x: viewport.width * randomFloat(0.35, 0.65),
    y: viewport.height * randomFloat(0.35, 0.65),
  };
  const end = {
    x: clamp(target.x, 2, viewport.width - 2),
    y: clamp(target.y, 2, viewport.height - 2),
  };
  const distance = Math.hypot(end.x - start.x, end.y - start.y);
  if (distance < 3) {
    await page.mouse.move(end.x, end.y, { steps: 1 });
    mouseState.set(page, end);
    return;
  }
  const c1 = {
    x: start.x + (end.x - start.x) * randomFloat(0.2, 0.45) + randomFloat(-30, 30),
    y: start.y + (end.y - start.y) * randomFloat(0.2, 0.45) + randomFloat(-20, 20),
  };
  const c2 = {
    x: start.x + (end.x - start.x) * randomFloat(0.55, 0.85) + randomFloat(-30, 30),
    y: start.y + (end.y - start.y) * randomFloat(0.55, 0.85) + randomFloat(-20, 20),
  };
  const steps = clamp(Math.round(distance / randomInt(22, 38)), 10, 24);
  for (let index = 1; index <= steps; index += 1) {
    const t = index / steps;
    const inverse = 1 - t;
    const x =
      inverse ** 3 * start.x + 3 * inverse ** 2 * t * c1.x + 3 * inverse * t ** 2 * c2.x + t ** 3 * end.x;
    const y =
      inverse ** 3 * start.y + 3 * inverse ** 2 * t * c1.y + 3 * inverse * t ** 2 * c2.y + t ** 3 * end.y;
    await page.mouse.move(x, y);
    await page.waitForTimeout(randomInt(5, 14));
  }
  mouseState.set(page, end);
}

export async function humanClick(locator, options = {}) {
  const page = locator.page();
  await locator.scrollIntoViewIfNeeded({ timeout: 8000 }).catch(() => {});
  const box = await locator.boundingBox().catch(() => null);
  if (!box) {
    await locator.click({ timeout: 8000 });
    return;
  }
  const point = {
    x: box.x + box.width * randomFloat(0.28, 0.72),
    y: box.y + box.height * randomFloat(0.3, 0.7),
  };
  await humanMouseMove(page, point);
  await page.waitForTimeout(randomInt(options.minPauseMs ?? 80, options.maxPauseMs ?? 220));
  await locator.click({
    position: { x: point.x - box.x, y: point.y - box.y },
    delay: randomInt(20, 70),
    timeout: 8000,
  });
}

export async function humanRead(page, contentLength = 900) {
  const ms = clamp(500 + contentLength * 0.5, 500, 2200);
  await page.waitForTimeout(randomInt(ms * 0.7, ms));
}

export async function humanScroll(page, direction = "down") {
  const bursts = randomInt(2, 3);
  for (let index = 0; index < bursts; index += 1) {
    const delta = randomInt(160, 380) * (direction === "down" ? 1 : -1);
    await page.mouse.wheel(0, delta);
    await page.waitForTimeout(randomInt(150, 380));
  }
}
