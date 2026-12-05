(() => {
  const params = new URLSearchParams(location.search);
  const stored = localStorage.getItem("tl_lang");
  const initial = params.get("lang") || stored || "en";
  const normalize = (value) => {
    const code = String(value || "").toLowerCase();
    if (code === "zh" || code === "zh-cn" || code === "zh-hans" || code === "zh-tw" || code === "zh-hant" || code === "zh-hk") return "zh";
    return "en";
  };
  const blocks = Array.from(document.querySelectorAll("[data-lang-block]"));
  const toggle = document.getElementById("legal-lang");

  function apply(next, persist = false) {
    const language = normalize(next);
    document.documentElement.lang = language === "zh" ? "zh-CN" : "en";
    for (const block of blocks) block.hidden = block.dataset.langBlock !== language;
    if (toggle) toggle.textContent = language === "zh" ? "English" : "中文";
    if (persist) localStorage.setItem("tl_lang", language);
  }

  apply(initial);
  toggle?.addEventListener("click", () => {
    apply(document.documentElement.lang.startsWith("zh") ? "en" : "zh", true);
  });

  const banner = document.getElementById("consent-banner");
  const consent = localStorage.getItem("tl_consent");
  if (banner && !consent) banner.hidden = false;
  document.getElementById("consent-accept")?.addEventListener("click", () => {
    localStorage.setItem("tl_consent", "accepted");
    if (banner) banner.hidden = true;
  });
  document.getElementById("consent-reject")?.addEventListener("click", () => {
    localStorage.setItem("tl_consent", "rejected");
    if (banner) banner.hidden = true;
  });
  document.getElementById("consent-settings")?.addEventListener("click", () => {
    if (banner) banner.hidden = false;
  });
})();
