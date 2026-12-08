(() => {
  const root = document.documentElement;
  const themeBtn = document.getElementById('theme-toggle');
  const langBtn = document.getElementById('lang-toggle');
  const copyBtn = document.getElementById('copy-md-btn');
  const mdSource = document.getElementById('md-source');

  let currentLang = 'en';
  let copyFeedbackState = null; // null | "ok" | "fail"
  let copyFeedbackTimer = null;

  const detectInitialLang = () => {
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
  };

  const syncDynamicLabels = () => {
    const theme = root.getAttribute('data-theme') || 'dark';
    if (themeBtn) {
      themeBtn.textContent = currentLang === 'zh'
        ? (theme === 'light' ? '深色模式' : '浅色模式')
        : (theme === 'light' ? 'Dark Mode' : 'Light Mode');
    }
    if (langBtn) {
      langBtn.textContent = currentLang === 'zh' ? 'EN' : '中文';
      langBtn.setAttribute(
        'aria-label',
        currentLang === 'zh' ? 'Switch to English' : '切换为简体中文'
      );
    }
    if (copyBtn) {
      if (copyFeedbackState === 'ok') {
        copyBtn.textContent = currentLang === 'zh' ? '已复制 Markdown' : 'Copied Markdown';
      } else if (copyFeedbackState === 'fail') {
        copyBtn.textContent = currentLang === 'zh' ? '复制失败' : 'Copy Failed';
      } else {
        copyBtn.textContent = currentLang === 'zh' ? '复制 Markdown' : 'Copy Markdown';
      }
    }
  };

  const setTheme = (theme, persist) => {
    root.setAttribute('data-theme', theme);
    if (persist) {
      try { localStorage.setItem('openplaytest-theme', theme); } catch (_) {}
    }
    syncDynamicLabels();
  };
  let initial = 'dark';
  try {
    const saved = localStorage.getItem('openplaytest-theme');
    if (saved === 'light' || saved === 'dark') initial = saved;
  } catch (_) {}
  setTheme(initial, false);
  if (themeBtn) {
    themeBtn.addEventListener('click', () => {
      setTheme(root.getAttribute('data-theme') === 'light' ? 'dark' : 'light', true);
    });
  }

  if (copyBtn && mdSource) {
    copyBtn.addEventListener('click', async () => {
      if (copyFeedbackTimer) clearTimeout(copyFeedbackTimer);
      try {
        if (!navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') {
          throw new Error('Clipboard API unavailable');
        }
        await navigator.clipboard.writeText(mdSource.textContent || '');
        copyFeedbackState = 'ok';
      } catch (_) {
        copyFeedbackState = 'fail';
      }
      syncDynamicLabels();
      copyFeedbackTimer = setTimeout(() => {
        copyFeedbackState = null;
        copyFeedbackTimer = null;
        syncDynamicLabels();
      }, 1800);
    });
  }

  const searchInput = document.getElementById('finding-search');
  const sevButtons = Array.from(document.querySelectorAll('[data-sev-filter]'));
  const clientButtons = Array.from(document.querySelectorAll('[data-client-filter]'));
  const cards = Array.from(document.querySelectorAll('details.finding'));
  const countLabel = document.getElementById('visible-findings-count');
  let activeSev = 'ALL';
  let activeClient = 'ALL';

  const applyFilters = () => {
    const query = (searchInput?.value || '').trim().toLowerCase();
    let visible = 0;
    for (const card of cards) {
      const sev = card.getAttribute('data-severity') || '';
      const clients = (card.getAttribute('data-clients') || '').split(',').filter(Boolean);
      const blob = (card.getAttribute('data-search') || '').toLowerCase();
      const okSev = activeSev === 'ALL' || sev === activeSev;
      const okClient = activeClient === 'ALL' || clients.includes(activeClient);
      const okQuery = !query || blob.includes(query);
      const show = okSev && okClient && okQuery;
      card.hidden = !show;
      if (show) visible += 1;
    }
    if (countLabel) {
      countLabel.textContent = cards.length
        ? (currentLang === 'zh' ? `已显示 ${visible} / ${cards.length} 项` : `${visible} / ${cards.length} shown`)
        : '';
    }
  };

  const applyLang = (lang, persist) => {
    currentLang = lang === 'zh' ? 'zh' : 'en';
    root.lang = currentLang === 'zh' ? 'zh-CN' : 'en';
    document.querySelectorAll('[data-zh]').forEach((el) => {
      if (el.dataset.en === undefined) el.dataset.en = el.textContent;
      el.textContent = currentLang === 'zh' ? el.dataset.zh : el.dataset.en;
    });
    document.querySelectorAll('[data-zh-placeholder]').forEach((el) => {
      if (el.dataset.enPlaceholder === undefined) el.dataset.enPlaceholder = el.placeholder || '';
      el.placeholder = currentLang === 'zh' ? el.dataset.zhPlaceholder : el.dataset.enPlaceholder;
    });
    if (persist) {
      try { localStorage.setItem('openplaytest-lang', currentLang); } catch (_) {}
    }
    syncDynamicLabels();
    applyFilters();
  };

  if (langBtn) {
    langBtn.addEventListener('click', () => {
      applyLang(currentLang === 'zh' ? 'en' : 'zh', true);
    });
  }

  for (const btn of sevButtons) {
    btn.addEventListener('click', () => {
      activeSev = btn.getAttribute('data-sev-filter') || 'ALL';
      sevButtons.forEach((b) => b.classList.toggle('active', b === btn));
      applyFilters();
    });
  }
  for (const btn of clientButtons) {
    btn.addEventListener('click', () => {
      activeClient = btn.getAttribute('data-client-filter') || 'ALL';
      clientButtons.forEach((b) => b.classList.toggle('active', b === btn));
      applyFilters();
    });
  }
  if (searchInput) searchInput.addEventListener('input', applyFilters);
  applyLang(detectInitialLang(), false);
})();
