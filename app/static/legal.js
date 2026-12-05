(() => {
  const params = new URLSearchParams(location.search);
  const stored = localStorage.getItem("tl_lang");
  const requested = params.get("lang") || stored || "en";
  const LANGUAGE_NAMES = {
    en: "English",
    sv: "Svenska",
    de: "Deutsch",
    fr: "Français",
    es: "Español",
    pt: "Português",
    ja: "日本語",
    "zh-cn": "简体中文",
    "zh-tw": "繁體中文",
    "zh-hant": "繁體中文"
  };
  // Legal pages ship English and Simplified Chinese blocks. Everything else
  // stays on English, with an explicit notice instead of a silent fallback.
  const normalize = (value) => {
    const code = String(value || "").toLowerCase();
    if (code === "zh" || code === "zh-cn" || code === "zh-hans") return "zh";
    if (code === "zh-tw" || code === "zh-hant" || code === "zh-hk") return "zh-tw";
    return code === "en" ? "en" : code || "en";
  };
  const requestedCode = normalize(requested);
  const language = requestedCode === "zh" || requestedCode === "zh-tw" ? "zh" : "en";
  const untranslated = requestedCode !== "en" && requestedCode !== "zh";
  const blocks = Array.from(document.querySelectorAll("[data-lang-block]"));
  const toggle = document.getElementById("legal-lang");
  const notice = document.getElementById("legal-lang-notice");

  function noticeText(code) {
    const name = LANGUAGE_NAMES[code] || code;
    if (language === "zh") {
      return `本文件目前仅提供简体中文版本；${name}尚未翻译，现显示简体中文。`;
    }
    return `This legal document is available in English and Simplified Chinese only. Showing English because ${name} is not translated yet.`;
  }

  function apply(next, persist = false) {
    const code = normalize(next);
    const shown = code === "zh" || code === "zh-tw" ? "zh" : "en";
    document.documentElement.lang = shown === "zh" ? "zh-CN" : "en";
    const title = document.documentElement.dataset[shown === "zh" ? "titleZh" : "titleEn"];
    if (title) document.title = title;
    const heading = document.getElementById("legal-title");
    if (heading) {
      const label = document.documentElement.dataset[shown === "zh" ? "h1Zh" : "h1En"];
      if (label) heading.textContent = label;
      heading.lang = shown === "zh" ? "zh-CN" : "en";
    }
    for (const block of blocks) block.hidden = block.dataset.langBlock !== shown;
    if (toggle) toggle.textContent = shown === "zh" ? "English" : "中文";
    if (notice) {
      const showNotice = code !== "en" && code !== "zh";
      notice.hidden = !showNotice;
      notice.textContent = showNotice ? noticeText(code) : "";
    }
    if (persist) localStorage.setItem("tl_lang", shown === "zh" ? "zh-CN" : "en");
  }

  apply(requested);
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
