/*
 * TrialLens adapter: a dependency-free custom element for static pages.
 * Tag ids and labels mirror shared/contract.json; keep them in sync.
 */
(() => {
  if (typeof window === "undefined" || customElements.get("rant-box")) return;

  const TAGS = [
    { id: "slow", zh: "太慢/卡顿", en: "Too slow / laggy" },
    { id: "pricing", zh: "价格/方案没看懂", en: "Pricing / plans unclear" },
    { id: "layout", zh: "页面/布局别扭", en: "Awkward layout" },
    { id: "missing", zh: "缺功能", en: "Missing feature" },
    { id: "rant", zh: "纯吐槽", en: "Just venting" },
  ];

  const COPY = {
    zh: {
      title: "吐槽一下",
      hint: "选一个最贴切的，或者直接写一句。最多 280 字。",
      tagLegend: "哪里不舒服？",
      messageLabel: "想说的话（可选）",
      messagePlaceholder: "一句话就好，不用客气。",
      submit: "发送",
      sending: "发送中…",
      success: "收到，谢谢。",
      again: "再写一条",
      errorEmpty: "选一个标签，或者写一句话。",
      errorTooLong: "请控制在 280 字以内。",
      errorTooManyLinks: "请去掉多余的链接。",
      errorRate: "今天先到这里，明天再来。",
      errorGeneric: "没发出去，稍后再试。",
      privacy: "不记录账号、Cookie 或明文 IP。",
    },
    en: {
      title: "Quick rant",
      hint: "Pick the closest tag, or just write a line. 280 characters max.",
      tagLegend: "What felt off?",
      messageLabel: "Anything else? (optional)",
      messagePlaceholder: "One line is enough. No need to be polite.",
      submit: "Send",
      sending: "Sending…",
      success: "Got it. Thanks.",
      again: "Write another",
      errorEmpty: "Pick a tag or write a line.",
      errorTooLong: "Keep it under 280 characters.",
      errorTooManyLinks: "Please remove extra links.",
      errorRate: "That is enough for today. Try again tomorrow.",
      errorGeneric: "Could not send. Try again later.",
      privacy: "No account, cookie or plaintext IP is stored.",
    },
  };

  const MAX_MESSAGE = 280;
  const MAX_LINKS = 2;
  const LINK_RE = /https?:\/\/\S+/gi;
  let instance = 0;

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text != null) element.textContent = text;
    return element;
  }

  class RantBoxElement extends HTMLElement {
    connectedCallback() {
      if (this._rendered) return;
      this._rendered = true;

      const enabled = this.getAttribute("data-enabled");
      if (enabled === "0" || enabled === "false") {
        this.hidden = true;
        return;
      }

      const endpoint = (this.getAttribute("data-endpoint") || "").trim();
      if (!endpoint) {
        this.hidden = true;
        return;
      }

      const localeAttr = (this.getAttribute("data-locale") || "").toLowerCase();
      const docLang = (document.documentElement.lang || "").toLowerCase();
      const locale =
        localeAttr === "zh" || localeAttr === "en"
          ? localeAttr
          : docLang.startsWith("zh")
            ? "zh"
            : "en";
      const app = this.getAttribute("data-app") || "008ai-main";
      const version = this.getAttribute("data-version") || undefined;
      const copy = COPY[locale];
      const uid = `rant-box-${++instance}`;
      const startedAt = Date.now();

      const section = node("section", "rant-box");
      section.setAttribute("aria-labelledby", `${uid}-title`);

      const title = node("h2", "rant-box__title", copy.title);
      title.id = `${uid}-title`;

      const hint = node("p", "rant-box__hint", copy.hint);
      hint.id = `${uid}-hint`;

      const form = node("form");
      form.setAttribute("aria-labelledby", `${uid}-title`);
      form.noValidate = true;

      const fieldset = node("fieldset", "rant-box__tags");
      const legend = node("legend", "rant-box__legend", copy.tagLegend);
      fieldset.append(legend);

      let selectedTag = null;
      let firstRadio = null;
      for (const item of TAGS) {
        const wrap = node("span", "rant-box__tag");
        const input = document.createElement("input");
        input.type = "radio";
        input.name = `${uid}-tag`;
        input.value = item.id;
        input.id = `${uid}-tag-${item.id}`;
        input.className = "rant-box__tag-input";
        input.setAttribute("aria-invalid", "false");
        if (!firstRadio) firstRadio = input;

        const label = node("label", "rant-box__tag-label", item[locale]);
        label.htmlFor = input.id;

        input.addEventListener("change", () => {
          selectedTag = item.id;
          clearError();
        });

        wrap.append(input, label);
        fieldset.append(wrap);
      }

      const field = node("div", "rant-box__field");
      const messageLabel = node("label", "rant-box__label", copy.messageLabel);
      messageLabel.htmlFor = `${uid}-message`;

      const textarea = node("textarea", "rant-box__textarea");
      textarea.id = `${uid}-message`;
      textarea.name = "message";
      textarea.rows = 3;
      textarea.maxLength = MAX_MESSAGE;
      textarea.placeholder = copy.messagePlaceholder;
      textarea.setAttribute("aria-invalid", "false");
      textarea.setAttribute("aria-describedby", hint.id);

      const counter = node("span", "rant-box__counter", `0/${MAX_MESSAGE}`);
      counter.setAttribute("aria-hidden", "true");

      textarea.addEventListener("input", () => {
        counter.textContent = `${textarea.value.length}/${MAX_MESSAGE}`;
        if (error) clearError();
      });

      field.append(messageLabel, textarea, counter);

      const honeypot = document.createElement("input");
      honeypot.type = "text";
      honeypot.name = "website";
      honeypot.tabIndex = -1;
      honeypot.autocomplete = "off";
      honeypot.className = "rant-box__hp";
      honeypot.setAttribute("aria-hidden", "true");

      const actions = node("div", "rant-box__actions");
      const submit = node("button", "rant-box__submit", copy.submit);
      submit.type = "submit";
      const privacy = node("span", "rant-box__privacy", copy.privacy);
      actions.append(submit, privacy);

      const errorNode = node("p", "rant-box__error");
      errorNode.id = `${uid}-error`;
      errorNode.hidden = true;
      const errorIcon = node("span", "rant-box__error-icon", "!");
      errorIcon.setAttribute("role", "img");
      errorIcon.setAttribute("aria-label", "Error");
      const errorText = node("span");
      errorNode.append(errorIcon, document.createTextNode(" "), errorText);

      const live = node("p", "rant-box__live");
      live.setAttribute("role", "status");
      live.setAttribute("aria-live", "polite");

      const success = node("div");
      success.hidden = true;
      const successText = node("p", "rant-box__status", copy.success);
      successText.setAttribute("role", "status");
      const again = node("button", "rant-box__again", copy.again);
      again.type = "button";
      success.append(successText, again);

      let error = null;

      function clearError() {
        error = null;
        errorNode.hidden = true;
        live.textContent = "";
        if (firstRadio) {
          firstRadio.setAttribute("aria-invalid", "false");
          firstRadio.removeAttribute("aria-describedby");
        }
        textarea.setAttribute("aria-invalid", "false");
        textarea.setAttribute("aria-describedby", hint.id);
      }

      function showError(key, focusTarget) {
        error = key;
        if (key === "rate" || key === "generic") {
          errorNode.hidden = true;
          live.textContent = copy[key];
        } else {
          errorText.textContent = copy[key];
          errorNode.hidden = false;
          live.textContent = "";
        }
        if (key === "empty" && firstRadio) {
          firstRadio.setAttribute("aria-invalid", "true");
          firstRadio.setAttribute("aria-describedby", errorNode.id);
          focusTarget = firstRadio;
        } else if (key === "tooLong" || key === "tooManyLinks") {
          textarea.setAttribute("aria-invalid", "true");
          textarea.setAttribute("aria-describedby", `${hint.id} ${errorNode.id}`);
        }
        if (focusTarget) focusTarget.focus();
      }

      form.addEventListener("keydown", (event) => {
        if (
          (event.metaKey || event.ctrlKey) &&
          event.key === "Enter" &&
          !event.isComposing
        ) {
          event.preventDefault();
          form.requestSubmit();
        }
      });

      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (submit.disabled) return;

        const message = textarea.value.trim();
        if (!selectedTag && !message) {
          showError("empty");
          return;
        }
        if (message.length > MAX_MESSAGE) {
          showError("tooLong", textarea);
          return;
        }
        if ((message.match(LINK_RE) || []).length > MAX_LINKS) {
          showError("tooManyLinks", textarea);
          return;
        }

        clearError();
        submit.disabled = true;
        submit.textContent = copy.sending;

        try {
          const response = await fetch(endpoint, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              tag: selectedTag,
              message,
              page: window.location.pathname,
              locale,
              device: window.matchMedia("(pointer: coarse)").matches
                ? "mobile"
                : "desktop",
              app,
              version,
              elapsedMs: Date.now() - startedAt,
              website: honeypot.value,
            }),
            keepalive: true,
            credentials: "omit",
            referrerPolicy: "no-referrer",
          });

          if (response.status === 429) {
            showError("rate");
            return;
          }
          if (!response.ok) {
            showError("generic");
            return;
          }

          form.hidden = true;
          success.hidden = false;
          again.focus();
        } catch {
          showError("generic");
        } finally {
          submit.disabled = false;
          submit.textContent = copy.submit;
        }
      });

      again.addEventListener("click", () => {
        success.hidden = true;
        form.hidden = false;
        selectedTag = null;
        fieldset.querySelectorAll('input[type="radio"]').forEach((input) => {
          input.checked = false;
        });
        textarea.value = "";
        counter.textContent = `0/${MAX_MESSAGE}`;
        clearError();
        firstRadio?.focus();
      });

      form.append(fieldset, field, honeypot, actions, errorNode, live);
      section.append(title, hint, form, success);
      this.append(section);
    }
  }

  customElements.define("rant-box", RantBoxElement);
})();
