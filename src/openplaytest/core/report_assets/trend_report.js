(() => {
  const root = document.documentElement;
  const themeBtn = document.getElementById('theme-toggle');
  const langBtn = document.getElementById('lang-toggle');
  const copyBtn = document.getElementById('copy-md-btn');
  let lang = 'en';
  let copyFeedbackState = null; // null | "ok" | "fail"
  let copyFeedbackTimer = null;

  function detectInitialLang() {
    try {
      const q = new URLSearchParams(window.location.search).get('lang');
      if (q === 'zh' || q === 'zh-CN') return 'zh';
      if (q === 'en') return 'en';
    } catch (_) {}
    try {
      const saved = localStorage.getItem('openplaytest-lang');
      if (saved === 'zh' || saved === 'en') return saved;
    } catch (_) {}
    return 'en';
  }

  function syncButtons() {
    const isLight = root.getAttribute('data-theme') === 'light';
    if (themeBtn) {
      themeBtn.textContent = lang === 'zh'
        ? (isLight ? '深色模式' : '浅色模式')
        : (isLight ? 'Dark Mode' : 'Light Mode');
    }
    if (langBtn) {
      langBtn.textContent = lang === 'zh' ? 'EN' : '中文';
      langBtn.setAttribute(
        'aria-label',
        lang === 'zh' ? 'Switch to English' : '切换为简体中文'
      );
    }
    if (copyBtn) {
      if (copyFeedbackState === 'ok') {
        copyBtn.textContent = lang === 'zh' ? '已复制!' : 'Copied!';
      } else if (copyFeedbackState === 'fail') {
        copyBtn.textContent = lang === 'zh' ? '复制失败' : 'Copy Failed';
      } else {
        copyBtn.textContent = lang === 'zh' ? '复制摘要' : 'Copy Markdown';
      }
    }
  }

  function applyLang(next, persist) {
    lang = next === 'zh' ? 'zh' : 'en';
    root.setAttribute('lang', lang === 'zh' ? 'zh-CN' : 'en');
    document.querySelectorAll('[data-zh]').forEach((el) => {
      if (el.dataset.en === undefined) el.dataset.en = el.textContent;
      el.textContent = lang === 'zh' ? el.dataset.zh : el.dataset.en;
    });
    if (persist) {
      try { localStorage.setItem('openplaytest-lang', lang); } catch (_) {}
    }
    syncButtons();
  }

  function applyTheme(next, persist) {
    root.setAttribute('data-theme', next);
    if (persist) {
      try { localStorage.setItem('openplaytest-theme', next); } catch (_) {}
    }
    syncButtons();
  }

  try {
    const savedTheme = localStorage.getItem('openplaytest-theme');
    if (savedTheme === 'light' || savedTheme === 'dark') {
      applyTheme(savedTheme, false);
    }
  } catch (_) {}

  if (themeBtn) {
    themeBtn.addEventListener('click', () => {
      applyTheme(root.getAttribute('data-theme') === 'light' ? 'dark' : 'light', true);
    });
  }
  if (langBtn) {
    langBtn.addEventListener('click', () => applyLang(lang === 'zh' ? 'en' : 'zh', true));
  }
  if (copyBtn) {
    copyBtn.addEventListener('click', async () => {
      const mdEl = document.getElementById('trend-markdown-data');
      const text = mdEl ? (mdEl.textContent || '') : '';
      if (copyFeedbackTimer) clearTimeout(copyFeedbackTimer);
      try {
        if (!navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') {
          throw new Error('Clipboard API unavailable');
        }
        await navigator.clipboard.writeText(text);
        copyFeedbackState = 'ok';
      } catch (_) {
        copyFeedbackState = 'fail';
      }
      syncButtons();
      copyFeedbackTimer = setTimeout(() => {
        copyFeedbackState = null;
        copyFeedbackTimer = null;
        syncButtons();
      }, 1800);
    });
  }

  const filterBar = document.getElementById('run-status-filters');
  if (filterBar) {
    filterBar.addEventListener('click', (e) => {
      const targetEl = e.target instanceof Element ? e.target : null;
      const btn = targetEl ? targetEl.closest('button[data-status]') : null;
      if (!btn) return;
      const target = btn.dataset.status || 'ALL';
      filterBar.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b === btn));
      document.querySelectorAll('#runs-tbody tr').forEach((tr) => {
        const match = target === 'ALL' || tr.dataset.status === target;
        tr.hidden = !match;
      });
    });
  }
  applyLang(detectInitialLang(), false);
})();
