(() => {
  const shareButton = document.getElementById("share-report");
  const status = document.getElementById("share-status");
  const printButton = document.getElementById("print-report");
  const deleteButton = document.getElementById("delete-report");
  const dialog = document.getElementById("delete-dialog");
  const zh = document.documentElement.lang.startsWith("zh");

  shareButton?.addEventListener("click", async () => {
    const reportId = shareButton.dataset.reportId;
    try {
      const response = await fetch(`/api/reports/${reportId}/share`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: true })
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error("share failed");
      const url = payload.shareUrl || `${location.origin}/r/${reportId}`;
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(url);
      else window.prompt(url, url);
      if (status) status.textContent = zh ? "公开只读链接已复制。" : "Public read-only link copied.";
      shareButton.dataset.shareEnabled = "1";
    } catch {
      if (status) status.textContent = zh ? "链接暂时无法复制，请稍后再试。" : "Could not copy the link. Try again.";
    }
  });

  printButton?.addEventListener("click", () => window.print());

  deleteButton?.addEventListener("click", () => dialog?.showModal());

  dialog?.addEventListener("close", async (event) => {
    if (event.target.returnValue !== "delete") return;
    const reportId = deleteButton.dataset.reportId;
    try {
      const response = await fetch(`/api/reports/${reportId}`, { method: "DELETE" });
      if (response.ok) window.location.assign("/");
    } catch {
      /* the report stays available; the user can retry */
    }
  });

  // Joint-audit tabs -------------------------------------------------
  const tabs = Array.from(document.querySelectorAll(".audit-tab"));
  const panels = Array.from(document.querySelectorAll(".audit-panel"));
  function activateAudit(id) {
    for (const tab of tabs) {
      const active = tab.dataset.audit === id;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", active ? "true" : "false");
      tab.tabIndex = active ? 0 : -1;
    }
    for (const panel of panels) panel.hidden = panel.dataset.audit !== id;
  }
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => activateAudit(tab.dataset.audit));
    tab.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
      event.preventDefault();
      const next = tabs[(index + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length];
      next.focus();
      activateAudit(next.dataset.audit);
    });
  });

  // Follow-up panel --------------------------------------------------
  const askPanel = document.getElementById("ask-panel");
  if (askPanel) {
    const reportId = askPanel.dataset.reportId;
    const language = askPanel.dataset.language === "zh" ? "zh" : "en";
    const labels =
      language === "zh"
        ? { rounds: "还可追问 {n} 轮", none: "追问轮次已用完", thinking: "体验官正在回想…", failed: "追问失败，未消耗轮次。" }
        : { rounds: "{n} follow-up rounds left", none: "No follow-up rounds left", thinking: "The reviewer is thinking…", failed: "The follow-up failed; no round was used." };
    const personaSelect = document.getElementById("ask-persona");
    const remainingEl = document.getElementById("ask-remaining");
    const messagesEl = document.getElementById("ask-messages");
    const form = document.getElementById("ask-form");
    const input = document.getElementById("ask-question");
    const errorEl = document.getElementById("ask-error");
    const submit = document.getElementById("ask-submit");
    let remaining = 0;

    function setRemaining(value) {
      remaining = Math.max(0, Number(value) || 0);
      if (remainingEl) remainingEl.textContent = remaining ? labels.rounds.replace("{n}", String(remaining)) : labels.none;
      if (input) input.disabled = remaining === 0;
      if (submit) submit.disabled = remaining === 0;
    }

    function showError(message) {
      if (!errorEl) return;
      errorEl.textContent = message || "";
      errorEl.hidden = !message;
    }

    function evidenceRow(items) {
      const row = document.createElement("div");
      row.className = "ask-evidence-row";
      for (const item of items || []) {
        const label = item.label || item.step;
        if (!label) continue;
        const button = document.createElement("button");
        button.type = "button";
        button.className = "ask-evidence";
        button.textContent = label;
        if (item.stepIndex) {
          button.addEventListener("click", () => {
            const activePanel = document.querySelector(".audit-panel:not([hidden])");
            const scope = activePanel || document;
            const step = scope.querySelectorAll(".journey li")[item.stepIndex - 1];
            if (!step) return;
            step.scrollIntoView({ behavior: "smooth", block: "center" });
            step.classList.add("highlight");
            window.setTimeout(() => step.classList.remove("highlight"), 2400);
          });
        }
        row.append(button);
      }
      return row;
    }

    function renderMessages(messages) {
      messagesEl.innerHTML = "";
      for (const item of messages) {
        const article = document.createElement("article");
        article.className = "ask-message";
        const question = document.createElement("p");
        question.className = "ask-question";
        question.textContent = item.question;
        const answer = document.createElement("p");
        answer.className = "ask-answer";
        answer.textContent = item.answer;
        article.append(question, answer, evidenceRow(item.evidence));
        messagesEl.append(article);
      }
    }

    async function loadHistory() {
      try {
        const personaId = personaSelect?.value || "";
        const response = await fetch(`/api/trials/${reportId}/ask${personaId ? `?personaId=${encodeURIComponent(personaId)}` : ""}`);
        if (!response.ok) return;
        const payload = await response.json();
        if (personaSelect && payload.personaId) personaSelect.value = payload.personaId;
        setRemaining(payload.remaining);
        renderMessages(payload.messages || []);
        messagesEl.scrollTop = messagesEl.scrollHeight;
      } catch {
        /* history is optional */
      }
    }

    personaSelect?.addEventListener("change", loadHistory);

    form?.addEventListener("submit", async (event) => {
      event.preventDefault();
      showError("");
      const question = (input?.value || "").trim();
      if (question.length < 3 || remaining === 0) return;
      submit.disabled = true;
      submit.textContent = labels.thinking;
      try {
        const response = await fetch(`/api/trials/${reportId}/ask`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ question, personaId: personaSelect?.value || null })
        });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) {
          showError(payload.detail || labels.failed);
          return;
        }
        input.value = "";
        setRemaining(payload.remaining);
        await loadHistory();
      } catch {
        showError(labels.failed);
      } finally {
        submit.textContent = language === "zh" ? "发送追问" : "Send follow-up";
        submit.disabled = remaining === 0;
      }
    });

    document.querySelectorAll(".ask-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        if (!input) return;
        input.value = chip.dataset.question || chip.textContent;
        form?.requestSubmit();
      });
    });

    loadHistory();
  }
})();
