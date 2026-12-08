(() => {
  const root = document.documentElement;
  const themeBtn = document.getElementById('theme-toggle');
  const langBtn = document.getElementById('lang-toggle');
  const copyBtn = document.getElementById('copy-md-btn');
  let lang = 'en';

  function syncButtons() {
    const isLight = root.getAttribute('data-theme') === 'light';
    if (themeBtn) {
      themeBtn.textContent = lang === 'zh'
        ? (isLight ? '暗色模式' : '浅色模式')
        : (isLight ? 'Dark Mode' : 'Light Mode');
    }
    if (langBtn) langBtn.textContent = lang === 'zh' ? 'EN' : '中文';
    if (copyBtn && !copyBtn.dataset.copied) {
      copyBtn.textContent = lang === 'zh' ? '复制摘要' : 'Copy Markdown';
    }
  }

  function applyLang(next) {
    lang = next;
    root.setAttribute('lang', lang === 'zh' ? 'zh-CN' : 'en');
    document.querySelectorAll('[data-zh]').forEach((el) => {
      if (!el.dataset.en) el.dataset.en = el.textContent;
      el.textContent = lang === 'zh' ? el.dataset.zh : el.dataset.en;
    });
    syncButtons();
  }

  function applyTheme(next) {
    root.setAttribute('data-theme', next);
    syncButtons();
  }

  if (themeBtn) {
    themeBtn.addEventListener('click', () => {
      applyTheme(root.getAttribute('data-theme') === 'light' ? 'dark' : 'light');
    });
  }
  if (langBtn) {
    langBtn.addEventListener('click', () => applyLang(lang === 'zh' ? 'en' : 'zh'));
  }
  if (copyBtn) {
    copyBtn.addEventListener('click', async () => {
      const mdEl = document.getElementById('trend-markdown-data');
      const text = mdEl ? mdEl.textContent : '';
      try {
        await navigator.clipboard.writeText(text);
        copyBtn.dataset.copied = '1';
        copyBtn.textContent = lang === 'zh' ? '已复制!' : 'Copied!';
        setTimeout(() => {
          delete copyBtn.dataset.copied;
          syncButtons();
        }, 1500);
      } catch (_) {}
    });
  }

  const filterBar = document.getElementById('run-status-filters');
  if (filterBar) {
    filterBar.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-status]');
      if (!btn) return;
      const target = btn.dataset.status;
      filterBar.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b === btn));
      document.querySelectorAll('#runs-tbody tr').forEach((tr) => {
        const match = target === 'ALL' || tr.dataset.status === target;
        tr.hidden = !match;
      });
    });
  }
  syncButtons();
})();
