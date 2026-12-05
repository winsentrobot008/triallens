(() => {
  const loginPanel = document.getElementById("login-panel");
  const panel = document.getElementById("admin-panel");
  const error = document.getElementById("admin-error");
  const status = document.getElementById("admin-status");
  const statsGrid = document.getElementById("stats-grid");
  const reportsList = document.getElementById("admin-reports");

  function showError(message) {
    if (!error) return;
    error.textContent = message;
    error.hidden = !message;
  }

  function showPanel() {
    if (loginPanel) loginPanel.hidden = true;
    if (panel) panel.hidden = false;
    loadAll();
  }

  async function loadStats() {
    const response = await fetch("/api/admin/stats");
    if (response.status === 403) {
      if (loginPanel) loginPanel.hidden = false;
      if (panel) panel.hidden = true;
      return false;
    }
    const payload = await response.json();
    if (!response.ok) throw new Error("stats failed");
    if (statsGrid) {
      statsGrid.innerHTML = "";
      for (const [key, value] of Object.entries(payload.stats)) {
        const card = document.createElement("article");
        card.className = "how-card";
        const label = document.createElement("p");
        label.className = "hint";
        label.textContent = key.replaceAll("_", " ");
        const number = document.createElement("h3");
        number.textContent = String(value);
        card.append(label, number);
        statsGrid.append(card);
      }
    }
    return true;
  }

  async function loadReports() {
    const response = await fetch("/api/admin/reports");
    if (!response.ok) return;
    const payload = await response.json();
    if (!reportsList) return;
    reportsList.innerHTML = "";
    for (const report of payload.reports) {
      const row = document.createElement("div");
      row.className = "report-row";
      const main = document.createElement("div");
      const pill = document.createElement("span");
      pill.className = `status-pill ${report.status}`;
      pill.textContent = report.status;
      const link = document.createElement("a");
      link.href = `/r/${report.id}`;
      link.textContent = report.url;
      const meta = document.createElement("p");
      meta.className = "report-meta";
      meta.textContent = `${report.createdAt.slice(0, 19).replace("T", " ")} · ${report.persona} · ${report.language}${report.score ? ` · ${report.score}/100` : ""}`;
      main.append(pill, link, meta);
      row.append(main);
      reportsList.append(row);
    }
    if (status) status.textContent = `${payload.reports.length} report(s) loaded.`;
  }

  async function loadAll() {
    try {
      if (await loadStats()) await loadReports();
    } catch {
      if (status) status.textContent = "Could not load admin data.";
    }
  }

  document.getElementById("admin-login-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    showError("");
    const username = document.getElementById("admin-username").value.trim();
    const password = document.getElementById("admin-password").value;
    try {
      const response = await fetch("/api/admin/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password })
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        showError(payload.detail || "Sign-in failed.");
        return;
      }
      document.getElementById("admin-password").value = "";
      showPanel();
    } catch {
      showError("Sign-in failed.");
    }
  });

  document.getElementById("refresh-stats")?.addEventListener("click", loadAll);
  document.getElementById("admin-logout")?.addEventListener("click", async () => {
    await fetch("/api/admin/logout", { method: "POST" }).catch(() => {});
    if (panel) panel.hidden = true;
    if (loginPanel) loginPanel.hidden = false;
  });

  async function loadSession() {
    try {
      const response = await fetch("/api/admin/session");
      const payload = await response.json();
      if (response.ok && payload.admin) showPanel();
      else {
        if (loginPanel) loginPanel.hidden = false;
        if (panel) panel.hidden = true;
      }
    } catch {
      if (loginPanel) loginPanel.hidden = false;
    }
  }

  loadSession();
})();
