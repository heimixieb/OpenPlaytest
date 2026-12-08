(() => {
  const root = document.documentElement;
  const themeBtn = document.getElementById("theme-toggle");
  const themeLabel = document.getElementById("theme-label");
  const langBtn = document.getElementById("lang-toggle");
  const copyBtn = document.getElementById("copy-summary");
  const toggleAllBtn = document.getElementById("toggle-all");

  const cards = Array.from(document.querySelectorAll("details.finding"));
  const sevButtons = Array.from(document.querySelectorAll("button[data-sev]"));
  const catSelect = document.getElementById("cat-filter");
  const searchInput = document.getElementById("finding-search");
  const visibleCount = document.getElementById("visible-count");
  const filterEmpty = document.getElementById("filter-empty");
  const resetBtn = document.getElementById("reset-filters");

  let currentLang = "en";
  let allExpanded = false;
  let copyFeedbackTimer = null;
  let copyFeedbackState = null; // null | "ok" | "fail"
  let activeSev = "ALL";

  function detectInitialLang() {
    try {
      const q = new URLSearchParams(window.location.search).get("lang");
      if (q === "zh" || q === "zh-CN") return "zh";
      if (q === "en") return "en";
    } catch (_) {}
    try {
      const saved = localStorage.getItem("openplaytest-lang");
      if (saved === "zh" || saved === "en") return saved;
    } catch (_) {}
    return "en";
  }

  function computeAllExpanded() {
    const visibleCards = cards.filter((c) => !c.hidden);
    if (visibleCards.length === 0) return false;
    return visibleCards.every((c) => c.open);
  }

  function syncDynamicLabels() {
    const theme = root.getAttribute("data-theme") || "dark";
    if (themeLabel) {
      themeLabel.textContent = currentLang === "zh"
        ? (theme === "light" ? "深色" : "浅色")
        : (theme === "light" ? "Dark" : "Light");
    }
    if (langBtn) {
      langBtn.textContent = currentLang === "zh" ? "EN" : "中文";
      langBtn.setAttribute(
        "aria-label",
        currentLang === "zh" ? "Switch to English" : "切换为简体中文"
      );
    }
    if (copyBtn) {
      if (copyFeedbackState === "ok") {
        copyBtn.textContent = currentLang === "zh" ? "已复制 ✓" : "Copied ✓";
      } else if (copyFeedbackState === "fail") {
        copyBtn.textContent = currentLang === "zh" ? "复制失败" : "Copy Failed";
      } else {
        copyBtn.textContent = currentLang === "zh" ? "复制摘要" : "Copy Summary";
      }
    }
    allExpanded = computeAllExpanded();
    if (toggleAllBtn) {
      toggleAllBtn.textContent = currentLang === "zh"
        ? (allExpanded ? "全部收起" : "全部展开")
        : (allExpanded ? "Collapse All" : "Expand All");
    }
  }

  function applyLang(lang, persist) {
    currentLang = lang === "zh" ? "zh" : "en";
    root.lang = currentLang === "zh" ? "zh-CN" : "en";
    document.querySelectorAll("[data-zh]").forEach((el) => {
      if (el.dataset.en === undefined) el.dataset.en = el.textContent;
      el.textContent = currentLang === "zh" ? el.dataset.zh : el.dataset.en;
    });
    document.querySelectorAll("[data-zh-placeholder]").forEach((el) => {
      if (el.dataset.enPlaceholder === undefined) el.dataset.enPlaceholder = el.placeholder || "";
      el.placeholder = currentLang === "zh" ? el.dataset.zhPlaceholder : el.dataset.enPlaceholder;
    });
    if (persist) {
      try { localStorage.setItem("openplaytest-lang", currentLang); } catch (_) {}
    }
    syncDynamicLabels();
  }

  function applyTheme(theme) {
    root.setAttribute("data-theme", theme);
    try { localStorage.setItem("openplaytest-theme", theme); } catch (_) {}
    syncDynamicLabels();
  }
  try {
    const saved = localStorage.getItem("openplaytest-theme");
    if (saved === "light" || saved === "dark") applyTheme(saved);
  } catch (_) {}
  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const next = root.getAttribute("data-theme") === "light" ? "dark" : "light";
      applyTheme(next);
    });
  }
  if (langBtn) {
    langBtn.addEventListener("click", () => {
      applyLang(currentLang === "zh" ? "en" : "zh", true);
    });
  }

  async function writeClipboard(text) {
    if (!navigator.clipboard || typeof navigator.clipboard.writeText !== "function") {
      throw new Error("Clipboard API unavailable");
    }
    await navigator.clipboard.writeText(text);
  }

  if (copyBtn) {
    copyBtn.addEventListener("click", async () => {
      const b64 = copyBtn.dataset.summaryB64 || "";
      if (copyFeedbackTimer) clearTimeout(copyFeedbackTimer);
      try {
        const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
        const text = new TextDecoder("utf-8").decode(bytes);
        await writeClipboard(text);
        copyFeedbackState = "ok";
      } catch (_) {
        copyFeedbackState = "fail";
      }
      syncDynamicLabels();
      copyFeedbackTimer = setTimeout(() => {
        copyFeedbackState = null;
        copyFeedbackTimer = null;
        syncDynamicLabels();
      }, 1800);
    });
  }

  function applyFilters() {
    const q = (searchInput ? searchInput.value : "").trim().toLowerCase();
    const cat = catSelect ? catSelect.value : "ALL";
    let shown = 0;
    cards.forEach((card) => {
      const sevOk = activeSev === "ALL" || card.dataset.severity === activeSev;
      const catOk = cat === "ALL" || card.dataset.category === cat;
      const hay = (card.dataset.search || "").toLowerCase();
      const qOk = !q || hay.includes(q);
      const visible = sevOk && catOk && qOk;
      card.hidden = !visible;
      if (visible) shown += 1;
    });
    if (visibleCount) visibleCount.textContent = shown + " / " + cards.length;
    if (filterEmpty) filterEmpty.hidden = cards.length === 0 || shown > 0;
    syncDynamicLabels();
  }

  sevButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      activeSev = btn.dataset.sev || "ALL";
      sevButtons.forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
      applyFilters();
    });
  });
  if (catSelect) catSelect.addEventListener("change", applyFilters);
  if (searchInput) searchInput.addEventListener("input", applyFilters);
  if (resetBtn) {
    resetBtn.addEventListener("click", () => {
      activeSev = "ALL";
      sevButtons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.sev === "ALL")));
      if (catSelect) catSelect.value = "ALL";
      if (searchInput) searchInput.value = "";
      applyFilters();
    });
  }
  cards.forEach((card) => {
    card.addEventListener("toggle", () => {
      syncDynamicLabels();
    });
  });
  if (toggleAllBtn) {
    toggleAllBtn.addEventListener("click", () => {
      const nextOpen = !computeAllExpanded();
      cards.forEach((c) => { if (!c.hidden) c.open = nextOpen; });
      syncDynamicLabels();
    });
  }

  const lightbox = document.getElementById("lightbox");
  const lbImg = document.getElementById("lightbox-img");
  const lbTitle = document.getElementById("lightbox-title");
  const lbClose = document.getElementById("lightbox-close");
  let lastTriggerEl = null;

  function closeLightbox() {
    if (lightbox) lightbox.hidden = true;
    if (lbImg) lbImg.removeAttribute("src");
    if (lastTriggerEl && typeof lastTriggerEl.focus === "function") {
      try { lastTriggerEl.focus(); } catch (_) {}
    }
    lastTriggerEl = null;
  }
  document.addEventListener("click", (ev) => {
    const target = ev.target instanceof Element ? ev.target : null;
    const thumb = target ? target.closest("button[data-lightbox-src]") : null;
    if (thumb && lightbox && lbImg) {
      lastTriggerEl = thumb;
      lbImg.src = thumb.dataset.lightboxSrc || "";
      if (lbTitle) {
        lbTitle.textContent = thumb.dataset.lightboxTitle || (currentLang === "zh" ? "捕获帧预览" : "Captured Frame");
      }
      lightbox.hidden = false;
      if (lbClose) {
        try { lbClose.focus(); } catch (_) {}
      }
    } else if (ev.target === lightbox) {
      closeLightbox();
    }
  });
  if (lbClose) lbClose.addEventListener("click", closeLightbox);
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && lightbox && !lightbox.hidden) closeLightbox();
  });

  applyLang(detectInitialLang(), false);
})();
