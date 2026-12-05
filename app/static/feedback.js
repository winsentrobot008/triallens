(() => {
  const dialog = document.getElementById("feedback-dialog");
  const form = document.getElementById("feedback-form");
  if (!dialog || !form) return;

  const copies = {
    zh: {
      title: "哪里卡住你了？",
      intro: "一句话就够。每条都会看，但不会公开。",
      messageLabel: "一句话吐槽 / 卡点",
      messageHint: "5–500 字。请勿填写密码、卡号或隐私信息。",
      messagePlaceholder: "例如：等了 6 秒，撞上 403，找不到价格，只能关页。",
      contextLabel: "当前页面 / 报告",
      contextHint: "自动带入，方便我们复现。",
      contactLabel: "联系方式（选填）",
      contactPlaceholder: "邮箱或社交账号，仅在需要回复时填写。",
      submit: "提交",
      sending: "提交中…",
      cancel: "取消",
      close: "关闭",
      success: "收到，谢谢。每条都会看，不会公开。",
      required: "请至少写 5 个字。",
      tooLong: "请控制在 500 字以内。",
      rateLimited: "这个网络提交太频繁，请稍后再试。",
      dailyCap: "今天的反馈已满，请明天再试。",
      failed: "提交失败，请稍后再试。",
    },
    en: {
      title: "What got in your way?",
      intro: "One sentence is enough. We read every note; nothing is published.",
      messageLabel: "Your one-line blocker",
      messageHint: "5–500 characters. No passwords, card numbers or private data.",
      messagePlaceholder: "e.g. I waited 6 seconds, hit 403, and could not find the price.",
      contextLabel: "Page or report",
      contextHint: "Added automatically so we can reproduce it.",
      contactLabel: "Contact (optional)",
      contactPlaceholder: "Email or handle, only if you want a reply.",
      submit: "Send note",
      sending: "Sending…",
      cancel: "Cancel",
      close: "Close",
      success: "Thanks — we read every note. Nothing is published.",
      required: "Please add at least 5 characters.",
      tooLong: "Please keep the note under 500 characters.",
      rateLimited: "Too many notes from this network. Try again later.",
      dailyCap: "Feedback is at capacity today. Try again tomorrow.",
      failed: "Could not send the note. Please try again.",
    },
  };
  const i18n = window.TrialLensI18n;
  const currentLanguage = () =>
    document.documentElement.lang.startsWith("zh") ? "zh" : "en";
  const buildCopy = () => {
    if (i18n) {
      const t = (key) => i18n.t(key);
      return {
        title: t("feedback.title"),
        intro: t("feedback.intro"),
        messageLabel: t("feedback.messageLabel"),
        messageHint: t("feedback.messageHint"),
        messagePlaceholder: t("feedback.messagePlaceholder"),
        contextLabel: t("feedback.contextLabel"),
        contextHint: t("feedback.contextHint"),
        contactLabel: t("feedback.contactLabel"),
        contactPlaceholder: t("feedback.contactPlaceholder"),
        submit: t("feedback.submit"),
        sending: t("feedback.sending"),
        cancel: t("feedback.cancel"),
        close: t("feedback.close"),
        success: t("feedback.success"),
        required: t("feedback.required"),
        tooLong: t("feedback.tooLong"),
        rateLimited: t("feedback.rateLimited"),
        dailyCap: t("feedback.dailyCap"),
        failed: t("feedback.failed"),
      };
    }
    return copies[currentLanguage()];
  };
  let copy = buildCopy();

  const $ = (id) => document.getElementById(id);
  const message = $("feedback-message");
  const contact = $("feedback-contact");
  const context = $("feedback-context");
  const error = $("feedback-error");
  const status = $("feedback-status");
  const submit = $("feedback-submit");
  const cancel = $("feedback-cancel");
  const open = $("feedback-open");
  let sending = false;
  let sent = false;

  function normalizeText(value) {
    return (value || "").replace(/\s+/g, " ").trim();
  }

  function lengthOf(value) {
    return Array.from(value).length;
  }

  function setText(id, text) {
    const el = $(id);
    if (el) el.textContent = text;
  }

  function applyCopy() {
    setText("feedback-title", copy.title);
    setText("feedback-intro", copy.intro);
    setText("feedback-message-label", copy.messageLabel);
    setText("feedback-message-hint", copy.messageHint);
    setText("feedback-context-label", copy.contextLabel);
    setText("feedback-context-hint", copy.contextHint);
    setText("feedback-contact-label", copy.contactLabel);
    message.placeholder = copy.messagePlaceholder;
    contact.placeholder = copy.contactPlaceholder;
    cancel.textContent = copy.cancel;
    if (!sent) submit.textContent = copy.submit;
  }

  function reset() {
    form.reset();
    error.hidden = true;
    error.textContent = "";
    status.textContent = "";
    message.removeAttribute("aria-invalid");
    submit.disabled = false;
    cancel.disabled = false;
    sent = false;
    applyCopy();
  }

  function fillContext() {
    const path = location.pathname || "/";
    const match = path.match(/^\/r\/([0-9a-f]{32})$/);
    context.value = match ? `/r/${match[1]}` : path.split(/[?#]/)[0] || "/";
  }

  function showError(text) {
    error.textContent = text;
    error.hidden = false;
  }

  function errorFor(payload, response) {
    const code = payload && payload.code;
    if (code === "FEEDBACK_TOO_LONG") return copy.tooLong;
    if (code === "FEEDBACK_TOO_SHORT" || code === "VALIDATION_ERROR") return copy.required;
    if (code === "FEEDBACK_DAILY_CAP") return copy.dailyCap;
    if (response.status === 429) return copy.rateLimited;
    if (code === "FEEDBACK_UNAVAILABLE") return copy.failed;
    return copy.failed;
  }

  function openDialog() {
    copy = buildCopy();
    reset();
    fillContext();
    dialog.showModal();
    message.focus();
  }

  window.addEventListener("tl-languagechange", () => {
    if (!dialog.open) return;
    copy = buildCopy();
    applyCopy();
  });

  open?.addEventListener("click", openDialog);
  cancel?.addEventListener("click", () => dialog.close());
  dialog.addEventListener("cancel", (event) => {
    if (sending) event.preventDefault();
  });
  dialog.addEventListener("close", () => {
    if (!sending) reset();
  });

  message.addEventListener("input", () => {
    if (!sent) return;
    sent = false;
    status.textContent = "";
    submit.textContent = copy.submit;
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (sending) return;
    if (sent) {
      dialog.close();
      return;
    }

    const text = normalizeText(message.value);
    const length = lengthOf(text);
    if (length < 5) {
      showError(copy.required);
      message.setAttribute("aria-invalid", "true");
      message.focus();
      return;
    }
    if (length > 500) {
      showError(copy.tooLong);
      message.setAttribute("aria-invalid", "true");
      message.focus();
      return;
    }

    error.hidden = true;
    message.removeAttribute("aria-invalid");
    sending = true;
    submit.disabled = true;
    cancel.disabled = true;
    submit.textContent = copy.sending;

    const path = location.pathname || "/";
    const match = path.match(/^\/r\/([0-9a-f]{32})$/);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);

    try {
      const response = await fetch("/api/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          message: text,
          page: path.split(/[?#]/)[0] || "/",
          reportId: match ? match[1] : null,
          contact: normalizeText(contact.value),
          language: currentLanguage(),
          website: $("feedback-website").value,
        }),
        signal: controller.signal,
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(errorFor(payload, response));
      }

      sent = true;
      message.value = "";
      contact.value = "";
      status.textContent = copy.success;
      submit.textContent = copy.close;
      submit.disabled = false;
      cancel.disabled = false;
    } catch (err) {
      showError(err.name === "AbortError" ? copy.failed : err.message || copy.failed);
      submit.disabled = false;
      cancel.disabled = false;
      submit.textContent = copy.submit;
    } finally {
      clearTimeout(timer);
      sending = false;
    }
  });
})();
