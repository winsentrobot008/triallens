/** Collects detail-level friction: repeated labels, tiny copy, CTA noise and vague claims. */

const ACTION_WORDS =
  /(start|try|get started|buy|purchase|pricing|plans|subscribe|book|demo|contact|download|create|launch|sign up|get access|开始|试用|购买|定价|订阅|预约|下载|创建|联系|立即|免费获取)/i;
const CHROME_WORDS =
  /^(home|menu|close|dismiss|next|back|previous|view|open|more|learn more|home page|首页|菜单|关闭|下一步|上一步)$/i;
const JARGON =
  /revolutionary|next-gen|game[- ]chang|world-class|seamless|empower|synergy|unlock|cutting-edge|disrupt|颠覆|赋能|生态|闭环|未来已来|一站式|颠覆式|革命性/g;
const CONCRETE =
  /[$€£]\s?\d|\b\d+(?:[.,]\d+)?\s?(?:days?|hours?|minutes?|reports?|credits?|users?|tokens?|exports?|runs?|kr)\b|refund|guarantee|cancel anytime|free trial|no credit card|退款|保证|随时取消|免费试用|无需信用卡|天|小时|分钟|次|额度/g;
const LIMITS =
  /\b(only|limited to|limit|cap|quota|fair use|non-refundable|no refunds?|subject to|restrictions?|exclusions?|not included|one per|per account)\b|仅限|上限|额度|不退款|不可退|最终解释权|限制|除外|不含|每账户/gi;

export async function detailFacts(page) {
  return page.evaluate(
    ({ actionWords, chromeWords, jargonSource, concreteSource, limitsSource }) => {
      const actionRe = new RegExp(actionWords, "i");
      const chromeRe = new RegExp(chromeWords, "i");
      const jargonRe = new RegExp(jargonSource, "gi");
      const concreteRe = new RegExp(concreteSource, "gi");
      const limitsRe = new RegExp(limitsSource, "gi");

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
      const normalize = (value) => (value || "").replace(/\s+/g, " ").trim();
      const accessibleName = (element) => {
        const labelledBy = (element.getAttribute("aria-labelledby") || "")
          .split(/\s+/)
          .filter(Boolean)
          .map((id) => document.getElementById(id)?.textContent || "")
          .join(" ");
        if (element instanceof HTMLInputElement) {
          const type = (element.type || "").toLowerCase();
          if (type === "submit" || type === "button") return normalize(element.value);
        }
        return normalize(
          element.getAttribute("aria-label") ||
            labelledBy ||
            element.innerText ||
            element.textContent ||
            element.placeholder ||
            element.getAttribute("title") ||
            "",
        );
      };

      const interactive = Array.from(
        document.querySelectorAll('a[href],button,[role="button"],input[type="button"],input[type="submit"]'),
      ).filter(visible);

      const counts = new Map();
      for (const element of interactive) {
        const rect = element.getBoundingClientRect();
        const label = accessibleName(element).slice(0, 120);
        if (label.length < 2 || chromeRe.test(label)) continue;
        const key = label.toLowerCase();
        const current = counts.get(key) || { label, count: 0, roles: new Set(), rects: [] };
        current.count += 1;
        current.roles.add(element.tagName.toLowerCase());
        current.rects.push({ top: rect.top, left: rect.left });
        counts.set(key, current);
      }
      const duplicateLabels = Array.from(counts.values())
        .filter((item) => item.count > 1 && item.label.length <= 60)
        .filter((item) =>
          item.rects.some((left, leftIndex) =>
            item.rects.some(
              (right, rightIndex) =>
                rightIndex > leftIndex &&
                Math.abs(left.top - right.top) < 140 &&
                Math.abs(left.left - right.left) < 700,
            ),
          ),
        )
        .sort((left, right) => right.count - left.count)
        .slice(0, 8)
        .map((item) => ({ label: item.label, count: item.count, roles: Array.from(item.roles) }));

      const ctas = [];
      for (const element of interactive) {
        const rect = element.getBoundingClientRect();
        if (rect.top >= window.innerHeight || rect.bottom <= 0) continue;
        const label = accessibleName(element);
        if (!label || label.length < 2 || label.length > 70 || chromeRe.test(label) || !actionRe.test(label)) continue;
        const style = getComputedStyle(element);
        const signature = [
          style.backgroundColor,
          style.color,
          style.borderRadius,
          style.fontWeight,
          style.borderTopWidth,
          style.borderTopColor,
          style.paddingTop,
          style.paddingLeft,
        ].join("|");
        ctas.push({
          label: label.slice(0, 100),
          tag: element.tagName.toLowerCase(),
          signature,
          background: style.backgroundColor,
          color: style.color,
          radius: style.borderRadius,
          fontWeight: style.fontWeight,
        });
      }
      const uniqueStyles = new Set(ctas.map((item) => item.signature));
      const ctaLabelCounts = new Map();
      for (const item of ctas) {
        const key = item.label.toLowerCase();
        ctaLabelCounts.set(key, (ctaLabelCounts.get(key) || 0) + 1);
      }
      const repeatedLabels = Array.from(ctaLabelCounts.entries())
        .filter(([, count]) => count > 1)
        .map(([label, count]) => ({ label, count }));
      const ctaSummary = {
        count: ctas.length,
        uniqueStyles: uniqueStyles.size,
        homogeneous: ctas.length >= 3 && uniqueStyles.size <= 2,
        repeatedLabels,
        samples: ctas.slice(0, 8).map(({ label, background, color, radius, fontWeight }) => ({
          label,
          background,
          color,
          radius,
          fontWeight,
        })),
      };

      const smallCriticalText = [];
      for (const element of Array.from(document.querySelectorAll("p,span,li,small,div"))) {
        if (!visible(element) || smallCriticalText.length >= 8) continue;
        if (element.children.length > 2) continue;
        const text = normalize(element.textContent);
        if (text.length < 20) continue;
        const size = parseFloat(getComputedStyle(element).fontSize || "16");
        if (size && size < 12) {
          smallCriticalText.push({
            tag: element.tagName.toLowerCase(),
            fontSize: Math.round(size),
            text: text.slice(0, 60),
          });
        }
      }

      const main = document.querySelector("main") || document.body;
      const bodyText = normalize(main.innerText || "");
      const jargonCount = (bodyText.match(jargonRe) || []).length;
      const concreteCount = (bodyText.match(concreteRe) || []).length;
      const limitSignals = Array.from(
        new Set((bodyText.match(limitsRe) || []).map((item) => item.trim().toLowerCase())),
      ).slice(0, 8);

      return {
        duplicateLabels,
        ctas: ctaSummary,
        smallCriticalText,
        jargonCount,
        concreteCount,
        limitSignals,
      };
    },
    {
      actionWords: ACTION_WORDS.source,
      chromeWords: CHROME_WORDS.source,
      jargonSource: JARGON.source,
      concreteSource: CONCRETE.source,
      limitsSource: LIMITS.source,
    },
  );
}
