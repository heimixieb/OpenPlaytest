(function() {
  const root = document.documentElement;
  const themeBtn = document.getElementById('theme-toggle');
  const langBtn = document.getElementById('lang-toggle');
  const copyBtn = document.getElementById('copy-md-btn');
  const mdDataEl = document.getElementById('diff-markdown-data');
  let currentLang = 'en';
  let copyFeedbackState = null; // null | "ok" | "fail"
  let copyFeedbackTimer = null;

  function detectInitialLang() {
    try {
      const q = new URLSearchParams(window.location.search).get('lang');
      if (q === 'zh' || q === 'zh-CN') return 'zh';
      if (q === 'en') return 'en';
    } catch (e) {}
    try {
      const saved = localStorage.getItem('openplaytest-lang');
      if (saved === 'zh' || saved === 'en') return saved;
    } catch (e) {}
    return 'en';
  }

  function syncDynamicLabels() {
    const t = root.getAttribute('data-theme') || 'dark';
    if (themeBtn) {
      themeBtn.textContent = currentLang === 'zh'
        ? (t === 'light' ? '深色模式' : '浅色模式')
        : (t === 'light' ? 'Dark Mode' : 'Light Mode');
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
        copyBtn.textContent = currentLang === 'zh' ? '已复制！' : 'Copied!';
      } else if (copyFeedbackState === 'fail') {
        copyBtn.textContent = currentLang === 'zh' ? '复制失败' : 'Copy Failed';
      } else {
        copyBtn.textContent = currentLang === 'zh' ? '复制 Markdown' : 'Copy Markdown';
      }
    }
  }

  function applyTheme(t, persist) {
    root.setAttribute('data-theme', t);
    if (persist) {
      try { localStorage.setItem('openplaytest-theme', t); } catch (e) {}
    }
    syncDynamicLabels();
  }
  try {
    const saved = localStorage.getItem('openplaytest-theme') || localStorage.getItem('openplaytest-diff-theme');
    if (saved === 'light' || saved === 'dark') {
      applyTheme(saved, false);
    } else {
      syncDynamicLabels();
    }
  } catch (e) {
    syncDynamicLabels();
  }
  if (themeBtn) {
    themeBtn.addEventListener('click', function() {
      applyTheme(root.getAttribute('data-theme') === 'light' ? 'dark' : 'light', true);
    });
  }

  const mdText = mdDataEl ? (mdDataEl.textContent || '') : '';
  if (copyBtn) {
    copyBtn.addEventListener('click', async function() {
      if (copyFeedbackTimer) clearTimeout(copyFeedbackTimer);
      try {
        if (!navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') {
          throw new Error('Clipboard API unavailable');
        }
        await navigator.clipboard.writeText(mdText);
        copyFeedbackState = 'ok';
        copyBtn.classList.add('copied');
      } catch (e) {
        copyFeedbackState = 'fail';
        copyBtn.classList.remove('copied');
      }
      syncDynamicLabels();
      copyFeedbackTimer = setTimeout(function() {
        copyFeedbackState = null;
        copyFeedbackTimer = null;
        copyBtn.classList.remove('copied');
        syncDynamicLabels();
      }, 1800);
    });
  }

  let activeStatus = 'all';
  let activeSev = 'all';
  const cards = Array.from(document.querySelectorAll('#finding-list details.finding'));
  const searchInput = document.getElementById('search-input');
  const counter = document.getElementById('shown-counter');
  const emptyState = document.getElementById('empty-state');

  function updateFilters() {
    const q = searchInput ? (searchInput.value || '').trim().toLowerCase() : '';
    let shown = 0;
    cards.forEach(function(card) {
      const okStatus = activeStatus === 'all' || card.dataset.status === activeStatus;
      const okSev = activeSev === 'all' || card.dataset.severity === activeSev;
      const okSearch = !q || (card.dataset.search || '').toLowerCase().includes(q);
      const visible = okStatus && okSev && okSearch;
      card.hidden = !visible;
      if (visible) shown++;
    });
    if (counter && cards.length > 0) {
      counter.textContent = currentLang === 'zh'
        ? ('已显示 ' + shown + ' / ' + cards.length + ' 项')
        : (shown + ' / ' + cards.length + ' shown');
    }
    if (emptyState) {
      emptyState.hidden = shown > 0;
    }
  }

  function applyLang(lang, persist) {
    currentLang = lang === 'zh' ? 'zh' : 'en';
    root.lang = currentLang === 'zh' ? 'zh-CN' : 'en';
    document.querySelectorAll('[data-zh]').forEach(function(el) {
      if (el.dataset.en === undefined) el.dataset.en = el.textContent;
      el.textContent = currentLang === 'zh' ? el.dataset.zh : el.dataset.en;
    });
    document.querySelectorAll('[data-zh-placeholder]').forEach(function(el) {
      if (el.dataset.enPlaceholder === undefined) el.dataset.enPlaceholder = el.placeholder || '';
      el.placeholder = currentLang === 'zh' ? el.dataset.zhPlaceholder : el.dataset.enPlaceholder;
    });
    if (emptyState) {
      const h3 = emptyState.querySelector('h3');
      if (h3 && !h3.hasAttribute('data-zh')) {
        if (h3.dataset.en === undefined) h3.dataset.en = h3.textContent;
        const zhMap = {
          'Zero Findings Across Both Runs': '两次运行均零缺陷',
          'No Matching Findings': '无匹配缺陷'
        };
        h3.textContent = currentLang === 'zh' ? (zhMap[h3.dataset.en] || h3.dataset.en) : h3.dataset.en;
      }
    }
    if (persist) {
      try { localStorage.setItem('openplaytest-lang', currentLang); } catch (e) {}
    }
    syncDynamicLabels();
    updateFilters();
  }

  if (langBtn) {
    langBtn.addEventListener('click', function() {
      applyLang(currentLang === 'zh' ? 'en' : 'zh', true);
    });
  }

  document.querySelectorAll('#status-filters .pill-btn').forEach(function(btn) {
    btn.addEventListener('click', function() {
      document.querySelectorAll('#status-filters .pill-btn').forEach(function(b) { b.classList.remove('active'); });
      btn.classList.add('active');
      activeStatus = btn.dataset.status || 'all';
      updateFilters();
    });
  });

  document.querySelectorAll('#sev-filters .pill-btn').forEach(function(btn) {
    btn.addEventListener('click', function() {
      document.querySelectorAll('#sev-filters .pill-btn').forEach(function(b) { b.classList.remove('active'); });
      btn.classList.add('active');
      activeSev = btn.dataset.sev || 'all';
      updateFilters();
    });
  });

  if (searchInput) {
    searchInput.addEventListener('input', updateFilters);
  }

  // Visual Snapshot Diff interactions: Split Slider, Heatmap, Side-by-Side
  document.querySelectorAll('.vdiff-card').forEach(function(card) {
    // Reuse embedded Data URIs from Split Slider inside Side-by-Side without duplicating Base64 in HTML
    const splitBaseImg = card.querySelector('.vdiff-base-img');
    const splitCandImg = card.querySelector('.vdiff-cand-img');
    const mirrorBase = card.querySelector('img[data-mirror-role="base"]');
    const mirrorCand = card.querySelector('img[data-mirror-role="cand"]');
    if (splitBaseImg && mirrorBase && !mirrorBase.getAttribute('src')) {
      mirrorBase.src = splitBaseImg.getAttribute('src') || '';
    }
    if (splitCandImg && mirrorCand && !mirrorCand.getAttribute('src')) {
      mirrorCand.src = splitCandImg.getAttribute('src') || '';
    }

    const tabs = Array.from(card.querySelectorAll('.vdiff-tab'));
    const views = Array.from(card.querySelectorAll('.vdiff-view'));
    const splitHint = card.querySelector('.vdiff-split-hint');
    tabs.forEach(function(tab) {
      tab.addEventListener('click', function() {
        const mode = tab.dataset.view;
        tabs.forEach(function(t) { t.classList.toggle('active', t === tab); });
        views.forEach(function(v) { v.hidden = v.dataset.view !== mode; });
        if (splitHint) splitHint.hidden = mode !== 'split';
      });
    });

    const stage = card.querySelector('.split-stage');
    const range = card.querySelector('.split-range');
    const readout = card.querySelector('.split-pct');
    if (stage && range) {
      function parsePos(raw, fallback) {
        if (raw === '' || raw === null || raw === undefined) return fallback;
        const n = Number(raw);
        return Number.isFinite(n) ? n : fallback;
      }
      function setPos(pct) {
        const clamped = Math.max(0, Math.min(100, parsePos(pct, 50)));
        stage.style.setProperty('--split-pos', clamped + '%');
        range.value = String(Math.round(clamped));
        if (readout) readout.textContent = Math.round(clamped) + '%';
      }
      range.addEventListener('input', function() { setPos(range.value); });
      let dragging = false;
      function updateFromClientX(clientX) {
        const rect = stage.getBoundingClientRect();
        if (rect.width <= 0) return;
        const pct = ((clientX - rect.left) / rect.width) * 100;
        setPos(pct);
      }
      stage.addEventListener('pointerdown', function(ev) {
        dragging = true;
        if (stage.setPointerCapture) {
          try { stage.setPointerCapture(ev.pointerId); } catch (e) {}
        }
        updateFromClientX(ev.clientX);
      });
      stage.addEventListener('pointermove', function(ev) {
        if (!dragging) return;
        updateFromClientX(ev.clientX);
      });
      stage.addEventListener('pointerup', function() { dragging = false; });
      stage.addEventListener('pointercancel', function() { dragging = false; });
      stage.addEventListener('keydown', function(ev) {
        const cur = parsePos(range.value, 50);
        if (ev.key === 'ArrowLeft') { ev.preventDefault(); setPos(cur - (ev.shiftKey ? 10 : 2)); }
        else if (ev.key === 'ArrowRight') { ev.preventDefault(); setPos(cur + (ev.shiftKey ? 10 : 2)); }
        else if (ev.key === 'Home') { ev.preventDefault(); setPos(0); }
        else if (ev.key === 'End') { ev.preventDefault(); setPos(100); }
      });
      const resetBtn = card.querySelector('.split-reset');
      if (resetBtn) {
        resetBtn.addEventListener('click', function() { setPos(50); });
      }
      setPos(50);
    }
  });

  applyLang(detectInitialLang(), false);
})();
