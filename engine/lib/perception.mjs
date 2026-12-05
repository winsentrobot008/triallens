const PAYMENT_PATTERN =
  /\b(pay|payment|checkout|buy|purchase|subscribe|subscription|billing|upgrade|pro\b|4k|stripe|paypal|maotang|usdt|wallet|top ?up|recharge)\b/i;
const DESTRUCTIVE_PATTERN =
  /\b(delete|remove|clear|reset|sign out|log out|logout|unsubscribe|cancel|rollback|drop|erase|destroy|wipe)\b/i;
const AUTH_PATTERN = /\b(log in|login|sign in|signin|register|sign up|create account|forgot password)\b/i;
const WRITE_PATTERN =
  /\b(generate|submit|send|publish|post|save|create|confirm|apply|render|analy[sz]e|recognize|upload|claim|redeem|buy)\b/i;
const SAFE_BUTTON_PATTERN =
  /\b(more|menu|close|dismiss|next|previous|back|forward|guide|learn more|view|open|try|explore|details|expand|collapse|tab|language|theme|help|info|show|hide|features|how it works|pricing|plans)\b/i;

export async function describePage(page) {
  return page.evaluate(() => {
    const normalize = (value) => (value || "").replace(/\s+/g, " ").trim();
    const visible = (element) => {
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      return (
        rect.width > 0 &&
        rect.height > 0 &&
        style.visibility !== "hidden" &&
        style.display !== "none" &&
        Number(style.opacity || "1") > 0.01
      );
    };
    const labelledBy = (element) => {
      const ids = (element.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean);
      return ids.map((id) => document.getElementById(id)?.textContent || "").join(" ").trim();
    };
    const labelFor = (element) => {
      if (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement) {
        if (element.labels && element.labels.length) {
          return Array.from(element.labels).map((label) => label.textContent || "").join(" ");
        }
      }
      return "";
    };
    const accessibleName = (element) => {
      if (element instanceof HTMLInputElement) {
        const type = (element.type || "").toLowerCase();
        if (type === "submit" || type === "button") return normalize(element.value);
        if (type === "image") return normalize(element.alt || element.value);
      }
      return normalize(
        element.getAttribute("aria-label") ||
          labelledBy(element) ||
          labelFor(element) ||
          element.innerText ||
          element.placeholder ||
          element.getAttribute("title") ||
          element.getAttribute("alt") ||
          "",
      );
    };
    const roleOf = (element) => {
      const explicit = (element.getAttribute("role") || "").trim();
      if (explicit) return explicit;
      const tag = element.tagName.toUpperCase();
      if (tag === "INPUT") {
        const type = (element.type || "text").toLowerCase();
        if (type === "checkbox") return "checkbox";
        if (type === "radio") return "radio";
        if (type === "file") return "file";
        if (type === "submit" || type === "button") return "button";
      }
      return (
        {
          A: "link",
          BUTTON: "button",
          INPUT: "textbox",
          TEXTAREA: "textbox",
          SELECT: "combobox",
          SUMMARY: "button",
          H1: "heading",
          H2: "heading",
          H3: "heading",
          IMG: "img",
        }[tag] || tag.toLowerCase()
      );
    };
    const cssEscape = (value) => {
      if (typeof CSS !== "undefined" && typeof CSS.escape === "function") return CSS.escape(value);
      return value.replace(/["\\]/g, "\\$&");
    };
    const cssPath = (element) => {
      const testId = element.getAttribute("data-testid");
      if (testId) return `[data-testid="${cssEscape(testId)}"]`;
      const id = element.getAttribute("id");
      if (id && document.querySelectorAll(`#${cssEscape(id)}`).length === 1) return `#${cssEscape(id)}`;
      const parts = [];
      let node = element;
      for (let depth = 0; node && depth < 5; depth += 1) {
        const tag = node.tagName.toLowerCase();
        const parent = node.parentElement;
        if (!parent) {
          parts.unshift(tag);
          break;
        }
        const sameTag = Array.from(parent.children).filter((child) => child.tagName === node.tagName);
        const index = sameTag.indexOf(node) + 1;
        parts.unshift(`${tag}:nth-of-type(${index})`);
        if (parent === document.body) break;
        node = parent;
      }
      return parts.join(" > ");
    };

    const selector = "a[href],button,input,textarea,select,summary,[role],[data-testid]";
    const elements = Array.from(document.querySelectorAll(selector))
      .filter(visible)
      .slice(0, 500)
      .map((element, index) => {
        const rect = element.getBoundingClientRect();
        return {
          index,
          tag: element.tagName.toLowerCase(),
          role: roleOf(element),
          name: accessibleName(element).slice(0, 160),
          testId: element.getAttribute("data-testid") || undefined,
          placeholder: element.placeholder || undefined,
          href: element instanceof HTMLAnchorElement ? element.href : undefined,
          inputType: element instanceof HTMLInputElement ? (element.type || "text").toLowerCase() : undefined,
          disabled: element.disabled === true || element.getAttribute("aria-disabled") === "true",
          inDialog: Boolean(element.closest('[role="dialog"],[aria-modal="true"]')),
          inForm: Boolean(element.closest("form")),
          box: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
          cssPath: cssPath(element),
        };
      });

    const main = document.querySelector("main") || document.body;
    const text = main.innerText || "";
    const headings = Array.from(document.querySelectorAll("h1,h2,h3"))
      .filter(visible)
      .map((heading) => normalize(heading.textContent).slice(0, 140))
      .filter(Boolean)
      .slice(0, 18);
    const forms = Array.from(document.querySelectorAll("form"));
    const images = Array.from(document.querySelectorAll("img"));

    return {
      url: location.href,
      title: document.title,
      lang: document.documentElement.lang || "",
      viewport: { width: innerWidth, height: innerHeight },
      headings,
      landmarks: {
        main: document.querySelectorAll("main").length,
        nav: document.querySelectorAll("nav").length,
        header: document.querySelectorAll("header").length,
        footer: document.querySelectorAll("footer").length,
        dialog: document.querySelectorAll('[role="dialog"],[aria-modal="true"]').length,
      },
      elements,
      forms: {
        count: forms.length,
        required: document.querySelectorAll("[required]").length,
        password: document.querySelectorAll('input[type="password"]').length,
      },
      imagesWithoutAlt: images.filter((image) => !image.getAttribute("alt")).length,
      bodyTextLength: text.trim().length,
      textExcerpt: normalize(text).slice(0, 900),
    };
  });
}

export function classifyElement(element, origin) {
  if (element.disabled) return "unknown";
  if (element.inputType === "file" || element.role === "file") return "upload";
  if (element.href) {
    try {
      const target = new URL(element.href);
      if (target.origin !== origin) return "external";
    } catch {
      return "unknown";
    }
  }
  const label = `${element.name} ${element.testId || ""}`.trim();
  if (DESTRUCTIVE_PATTERN.test(label)) return "destructive";
  if (PAYMENT_PATTERN.test(label)) return "payment";
  if (AUTH_PATTERN.test(label)) return "auth";
  if (WRITE_PATTERN.test(label)) return "data-write";
  if (element.href) return "navigation";
  if (element.role === "tab" || element.tag === "summary") return "safe";
  if (element.role === "button" && SAFE_BUTTON_PATTERN.test(label)) return "safe";
  return "unknown";
}

export function isSafeToClick(element, origin) {
  const risk = classifyElement(element, origin);
  return risk === "safe" || risk === "navigation";
}

export function isSafeInlineControl(element, origin) {
  if (element.href) return false;
  if (element.inForm) return false;
  if (element.inputType && element.inputType !== "button" && element.inputType !== "submit") return false;
  return classifyElement(element, origin) === "safe";
}

function normalize(value) {
  return value.toLowerCase().replace(/\s+/g, " ").trim();
}

export function rankElements(description, query, limit = 8) {
  const needle = normalize(query);
  const tokens = needle.split(" ").filter(Boolean);
  return description.elements
    .map((element) => {
      const name = normalize(element.name);
      const testId = normalize(element.testId || "");
      const href = normalize(element.href || "");
      let score = 0;
      if (name === needle) score += 120;
      else if (name.startsWith(needle)) score += 80;
      else if (name.includes(needle)) score += 55;
      if (testId === needle) score += 110;
      else if (testId.includes(needle)) score += 45;
      if (href.includes(needle)) score += 20;
      for (const token of tokens) {
        if (name.includes(token)) score += 8;
        if (testId.includes(token)) score += 5;
      }
      if (element.role === "button" || element.role === "link") score += 6;
      if (element.inDialog) score += 4;
      return { element, score };
    })
    .filter((candidate) => candidate.score > 0)
    .sort((left, right) => right.score - left.score)
    .slice(0, limit);
}
