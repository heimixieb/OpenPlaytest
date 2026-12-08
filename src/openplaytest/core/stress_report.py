"""Self-contained interactive HTML dashboard generator for multi-client stress runs."""

from __future__ import annotations

import os
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import quote

from openplaytest.core.report import _LOGO_SVG, _SHIELD_OK_SVG
from openplaytest.types import Finding, Severity

_STRESS_CSS = """
:root {
  --font-sans: "Inter", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", "Segoe UI", -apple-system, BlinkMacSystemFont, system-ui, sans-serif;
  --font-mono: "JetBrains Mono", "Cascadia Code", "Fira Code", ui-monospace, SFMono-Regular, monospace;

  --bg: #0b0e14;
  --bg-elevated: #111622;
  --bg-card: #141a27;
  --bg-inset: #0d111a;
  --bg-hover: #1a2233;
  --border: #232d42;
  --border-strong: #32405c;
  --ink: #ecf2fc;
  --ink-secondary: #9fb0cc;
  --ink-muted: #6f82a3;

  --accent: #38bdf8;
  --accent-soft: rgba(56, 189, 248, 0.14);
  --ok: #10b981;
  --ok-soft: rgba(16, 185, 129, 0.14);
  --p0: #f43f5e;
  --p0-soft: rgba(244, 63, 94, 0.15);
  --p1: #f59e0b;
  --p1-soft: rgba(245, 158, 11, 0.15);
  --p2: #60a5fa;
  --p2-soft: rgba(96, 165, 250, 0.15);
  --info: #94a3b8;
  --info-soft: rgba(148, 163, 184, 0.14);

  --shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.35);
  --shadow-md: 0 10px 30px rgba(0, 0, 0, 0.42);
  --glass: rgba(11, 14, 20, 0.84);
  color-scheme: dark;
}

:root[data-theme="light"] {
  --bg: #f4f7fb;
  --bg-elevated: #ffffff;
  --bg-card: #ffffff;
  --bg-inset: #f8fafd;
  --bg-hover: #eef3fa;
  --border: #dde5f0;
  --border-strong: #c4d1e3;
  --ink: #0f172a;
  --ink-secondary: #475569;
  --ink-muted: #64748b;

  --accent: #0284c7;
  --accent-soft: rgba(2, 132, 199, 0.10);
  --ok: #059669;
  --ok-soft: rgba(5, 150, 105, 0.11);
  --p0: #e11d48;
  --p0-soft: rgba(225, 29, 72, 0.10);
  --p1: #d97706;
  --p1-soft: rgba(217, 119, 6, 0.12);
  --p2: #2563eb;
  --p2-soft: rgba(37, 99, 235, 0.10);
  --info: #64748b;
  --info-soft: rgba(100, 116, 139, 0.11);

  --shadow-sm: 0 1px 3px rgba(15, 23, 42, 0.06);
  --shadow-md: 0 12px 32px rgba(15, 23, 42, 0.10);
  --glass: rgba(244, 247, 251, 0.88);
  color-scheme: light;
}

*, *::before, *::after { box-sizing: border-box; }
[hidden] { display: none !important; }
body {
  margin: 0;
  font-family: var(--font-sans);
  font-size: 14px;
  line-height: 1.55;
  background: var(--bg);
  color: var(--ink);
  -webkit-font-smoothing: antialiased;
}
h1, h2, h3, p { margin: 0; }
code, pre, .mono { font-family: var(--font-mono); }
.num { font-variant-numeric: tabular-nums; }

.topbar {
  position: sticky;
  top: 0;
  z-index: 40;
  background: var(--glass);
  backdrop-filter: blur(14px);
  -webkit-backdrop-filter: blur(14px);
  border-bottom: 1px solid var(--border);
}
.topbar-inner {
  max-width: 1280px;
  margin: 0 auto;
  padding: 0.75rem clamp(1rem, 3vw, 2rem);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  flex-wrap: wrap;
}
.brand {
  display: flex;
  align-items: center;
  gap: 0.7rem;
}
.brand-icon { width: 30px; height: 30px; flex-shrink: 0; }
.brand-title { font-size: 1.02rem; font-weight: 700; letter-spacing: -0.02em; }
.brand-sub {
  font-size: 0.72rem;
  font-weight: 600;
  color: var(--accent);
  background: var(--accent-soft);
  padding: 0.16rem 0.52rem;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--accent) 28%, transparent);
}
.top-actions {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  flex-wrap: wrap;
}
.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.42rem;
  font-size: 0.76rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  padding: 0.34rem 0.75rem;
  border-radius: 999px;
}
.status-pill.pass {
  color: var(--ok);
  background: var(--ok-soft);
  border: 1px solid color-mix(in srgb, var(--ok) 35%, transparent);
}
.status-pill.fail {
  color: var(--p0);
  background: var(--p0-soft);
  border: 1px solid color-mix(in srgb, var(--p0) 35%, transparent);
}
.status-dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; }

.btn {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-card);
  color: var(--ink);
  font-family: inherit;
  font-size: 0.8rem;
  font-weight: 500;
  padding: 0.4rem 0.75rem;
  border-radius: 8px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  transition: border-color 140ms ease, background 140ms ease;
}
.btn:hover { background: var(--bg-hover); border-color: var(--border-strong); }

.wrap {
  max-width: 1280px;
  margin: 0 auto;
  padding: 1.5rem clamp(1rem, 3vw, 2rem) 3.5rem;
  display: flex;
  flex-direction: column;
  gap: 1.45rem;
}

.hero {
  background: linear-gradient(135deg, var(--bg-card) 0%, var(--bg-elevated) 100%);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 1.35rem 1.5rem;
  box-shadow: var(--shadow-sm);
  display: flex;
  flex-direction: column;
  gap: 1.1rem;
}
.hero-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 1rem;
  flex-wrap: wrap;
}
.hero-title { font-size: 1.35rem; font-weight: 700; letter-spacing: -0.025em; }
.hero-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem 1rem;
  margin-top: 0.35rem;
  color: var(--ink-secondary);
  font-size: 0.82rem;
}
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(185px, 1fr));
  gap: 0.85rem;
}
.kpi {
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 0.9rem 1rem;
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}
.kpi-label {
  font-size: 0.73rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--ink-muted);
}
.kpi-val {
  font-size: 1.55rem;
  font-weight: 700;
  letter-spacing: -0.03em;
  line-height: 1.15;
}
.kpi-sub { font-size: 0.78rem; color: var(--ink-secondary); }
.kpi-val.ok { color: var(--ok); }
.kpi-val.warn { color: var(--p1); }
.kpi-val.bad { color: var(--p0); }

.section-card {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 1.2rem 1.35rem;
  box-shadow: var(--shadow-sm);
  display: flex;
  flex-direction: column;
  gap: 1rem;
}
.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  flex-wrap: wrap;
}
.section-title { font-size: 1rem; font-weight: 700; letter-spacing: -0.015em; }
.section-sub { font-size: 0.8rem; color: var(--ink-muted); }

.chart-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 1rem;
}
.chart-box {
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 0.95rem 1rem;
}
.chart-title {
  font-size: 0.82rem;
  font-weight: 600;
  color: var(--ink-secondary);
  margin-bottom: 0.6rem;
  display: flex;
  justify-content: space-between;
}
.chart-svg { width: 100%; height: auto; display: block; }

.slots-table-wrap { overflow-x: auto; }
.slots-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.84rem;
}
.slots-table th {
  text-align: left;
  font-size: 0.72rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--ink-muted);
  padding: 0.65rem 0.75rem;
  border-bottom: 1px solid var(--border);
}
.slots-table td {
  padding: 0.72rem 0.75rem;
  border-bottom: 1px solid color-mix(in srgb, var(--border) 65%, transparent);
  vertical-align: middle;
}
.slots-table tr:last-child td { border-bottom: none; }
.slots-table tbody tr:hover { background: var(--bg-hover); }

.bar-track {
  width: 110px;
  height: 7px;
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 999px;
  overflow: hidden;
  display: inline-block;
  vertical-align: middle;
  margin-right: 0.45rem;
}
.bar-fill {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, var(--accent), var(--ok));
}
.bar-fill.fail { background: var(--p0); }

.badge {
  display: inline-flex;
  align-items: center;
  font-size: 0.72rem;
  font-weight: 700;
  padding: 0.16rem 0.52rem;
  border-radius: 6px;
  letter-spacing: 0.02em;
}
.badge.pass { color: var(--ok); background: var(--ok-soft); }
.badge.fail, .badge.p0 { color: var(--p0); background: var(--p0-soft); }
.badge.p1 { color: var(--p1); background: var(--p1-soft); }
.badge.p2 { color: var(--p2); background: var(--p2-soft); }
.badge.info { color: var(--info); background: var(--info-soft); }

.client-chip {
  display: inline-flex;
  align-items: center;
  font-size: 0.72rem;
  font-weight: 600;
  color: var(--accent);
  background: var(--accent-soft);
  padding: 0.12rem 0.45rem;
  border-radius: 6px;
  margin-right: 0.25rem;
}

.link-pill {
  color: var(--accent);
  text-decoration: none;
  font-weight: 600;
  font-size: 0.8rem;
  padding: 0.22rem 0.55rem;
  border-radius: 6px;
  border: 1px solid color-mix(in srgb, var(--accent) 30%, transparent);
  background: var(--accent-soft);
}
.link-pill:hover { text-decoration: underline; }

.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 0.6rem;
  align-items: center;
  justify-content: space-between;
}
.search-input {
  flex: 1 1 240px;
  max-width: 380px;
  background: var(--bg-inset);
  color: var(--ink);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0.46rem 0.75rem;
  font-family: inherit;
  font-size: 0.84rem;
}
.search-input:focus { outline: none; border-color: var(--accent); }
.filter-group { display: flex; flex-wrap: wrap; gap: 0.38rem; }
.chip-btn {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-inset);
  color: var(--ink-secondary);
  font-family: inherit;
  font-size: 0.76rem;
  font-weight: 600;
  padding: 0.3rem 0.62rem;
  border-radius: 999px;
  cursor: pointer;
}
.chip-btn.active {
  background: var(--accent-soft);
  color: var(--accent);
  border-color: color-mix(in srgb, var(--accent) 45%, transparent);
}

.finding-list { display: flex; flex-direction: column; gap: 0.65rem; }
details.finding {
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: 12px;
  overflow: hidden;
}
details.finding summary {
  list-style: none;
  cursor: pointer;
  padding: 0.82rem 1rem;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  flex-wrap: wrap;
}
details.finding summary::-webkit-details-marker { display: none; }
details.finding summary:hover { background: var(--bg-hover); }
.finding-left { display: flex; align-items: center; gap: 0.55rem; flex-wrap: wrap; }
.finding-title { font-weight: 600; font-size: 0.9rem; }
.finding-right {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  color: var(--ink-secondary);
  font-size: 0.78rem;
}
.tag {
  font-size: 0.72rem;
  color: var(--ink-secondary);
  background: var(--bg-card);
  border: 1px solid var(--border);
  padding: 0.1rem 0.45rem;
  border-radius: 6px;
}
.finding-body {
  padding: 0.85rem 1rem 1rem;
  border-top: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}
.diag-callout {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-left: 3px solid var(--accent);
  border-radius: 8px;
  padding: 0.65rem 0.8rem;
  font-size: 0.8rem;
  overflow-x: auto;
  white-space: pre-wrap;
  word-break: break-word;
}
.logs-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 0.75rem;
}
.log-box {
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0.65rem 0.75rem;
}
.log-box-title {
  font-size: 0.72rem;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--ink-muted);
  margin-bottom: 0.4rem;
}
.log-box pre {
  margin: 0;
  font-size: 0.76rem;
  color: var(--ink-secondary);
  max-height: 160px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
}

.empty-state {
  text-align: center;
  padding: 2.2rem 1rem;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.6rem;
  color: var(--ink-secondary);
}
.empty-icon { width: 48px; height: 48px; }
"""

_STRESS_JS = """
(() => {
  const root = document.documentElement;
  const themeBtn = document.getElementById('theme-toggle');
  const langBtn = document.getElementById('lang-toggle');
  const copyBtn = document.getElementById('copy-md-btn');
  const mdSource = document.getElementById('md-source');

  let currentLang = 'en';
  let copySuccessActive = false;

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
    if (copyBtn && !copySuccessActive) {
      copyBtn.textContent = currentLang === 'zh' ? '复制 Markdown' : 'Copy Markdown';
    }
  };

  const setTheme = (theme) => {
    root.setAttribute('data-theme', theme);
    try { localStorage.setItem('openplaytest-theme', theme); } catch (_) {}
    syncDynamicLabels();
  };
  let initial = 'dark';
  try {
    const saved = localStorage.getItem('openplaytest-theme');
    if (saved === 'light' || saved === 'dark') initial = saved;
  } catch (_) {}
  setTheme(initial);
  if (themeBtn) {
    themeBtn.addEventListener('click', () => {
      setTheme(root.getAttribute('data-theme') === 'light' ? 'dark' : 'light');
    });
  }

  if (copyBtn && mdSource) {
    copyBtn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(mdSource.textContent || '');
        copySuccessActive = true;
        copyBtn.textContent = currentLang === 'zh' ? '已复制 Markdown' : 'Copied Markdown';
        setTimeout(() => {
          copySuccessActive = false;
          syncDynamicLabels();
        }, 1600);
      } catch (_) {}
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
"""


def _rel_href(target: str, base_dir: Path) -> str:
    try:
        rel = os.path.relpath(Path(target).resolve(), base_dir.resolve()).replace("\\", "/")
    except ValueError:
        rel = Path(target).as_posix()
    return quote(rel, safe="/:@-._~")


def _render_latency_svg(slots: list[Any]) -> str:
    width, height = 520, 156
    pad_l, pad_r, pad_t, pad_b = 46, 16, 24, 28
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    max_sec = max((float(slot.elapsed_sec) for slot in slots), default=1.0)
    max_sec = max(max_sec, 0.1)
    n = max(len(slots), 1)
    slot_w = plot_w / n
    bar_w = min(46.0, slot_w * 0.56)

    bars: list[str] = []
    for idx, slot in enumerate(slots):
        val = float(slot.elapsed_sec)
        bh = max(3.0, (val / max_sec) * plot_h)
        cx = pad_l + (idx + 0.5) * slot_w
        x = cx - bar_w / 2
        y = pad_t + plot_h - bh
        fill = "var(--ok)" if slot.ok else "var(--p0)"
        bars.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" '
            f'rx="5" fill="{fill}" fill-opacity="0.86"/>'
            f'<text x="{cx:.1f}" y="{y - 6:.1f}" text-anchor="middle" '
            f'fill="var(--ink-secondary)" font-size="10" font-family="var(--font-mono)">'
            f"{val:.2f}s</text>"
            f'<text x="{cx:.1f}" y="{height - 8}" text-anchor="middle" '
            f'fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">'
            f"C{slot.client_id}</text>"
        )

    grid = (
        f'<line x1="{pad_l}" y1="{pad_t}" x2="{width - pad_r}" y2="{pad_t}" '
        f'stroke="var(--border)" stroke-dasharray="3 3"/>'
        f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{width - pad_r}" y2="{pad_t + plot_h}" '
        f'stroke="var(--border-strong)"/>'
        f'<text x="{pad_l - 6}" y="{pad_t + 4}" text-anchor="end" '
        f'fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">{max_sec:.2f}s</text>'
        f'<text x="{pad_l - 6}" y="{pad_t + plot_h + 3}" text-anchor="end" '
        f'fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">0s</text>'
    )
    return (
        f'<svg class="chart-svg" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="Client slot latency chart">{grid}{"".join(bars)}</svg>'
    )


def _render_findings_dist_svg(slots: list[Any]) -> str:
    width, height = 520, 156
    pad_l, pad_r, pad_t, pad_b = 46, 16, 24, 28
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    max_cnt = max((int(slot.findings_count) for slot in slots), default=1)
    max_cnt = max(max_cnt, 1)
    n = max(len(slots), 1)
    slot_w = plot_w / n
    bar_w = min(46.0, slot_w * 0.56)

    bars: list[str] = []
    for idx, slot in enumerate(slots):
        cnt = int(slot.findings_count)
        bh = 3.0 if cnt == 0 else max(6.0, (cnt / max_cnt) * plot_h)
        cx = pad_l + (idx + 0.5) * slot_w
        x = cx - bar_w / 2
        y = pad_t + plot_h - bh
        if slot.p0_count:
            fill = "var(--p0)"
        elif slot.p1_count:
            fill = "var(--p1)"
        elif cnt > 0:
            fill = "var(--p2)"
        else:
            fill = "var(--ok)"
        bars.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" '
            f'rx="5" fill="{fill}" fill-opacity="0.86"/>'
            f'<text x="{cx:.1f}" y="{y - 4:.1f}" text-anchor="middle" '
            f'fill="var(--ink-secondary)" font-size="10" font-family="var(--font-mono)">'
            f"{cnt}</text>"
            f'<text x="{cx:.1f}" y="{height - 8}" text-anchor="middle" '
            f'fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">'
            f"C{slot.client_id}</text>"
        )

    grid = (
        f'<line x1="{pad_l}" y1="{pad_t}" x2="{width - pad_r}" y2="{pad_t}" '
        f'stroke="var(--border)" stroke-dasharray="3 3"/>'
        f'<line x1="{pad_l}" y1="{pad_t + plot_h}" x2="{width - pad_r}" y2="{pad_t + plot_h}" '
        f'stroke="var(--border-strong)"/>'
        f'<text x="{pad_l - 6}" y="{pad_t + 4}" text-anchor="end" '
        f'fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">{max_cnt}</text>'
        f'<text x="{pad_l - 6}" y="{pad_t + plot_h + 3}" text-anchor="end" '
        f'fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">0</text>'
    )
    return (
        f'<svg class="chart-svg" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="Client findings distribution chart">{grid}{"".join(bars)}</svg>'
    )


def _render_finding_card(finding: Finding, open_default: bool = False) -> str:
    sev = finding.severity.value
    sev_cls = sev.lower()
    raw_clients = finding.meta.get("client_ids", []) if isinstance(finding.meta, dict) else []
    client_ids = [str(cid) for cid in raw_clients]
    client_chips = "".join(f'<span class="client-chip mono">C{escape(cid)}</span>' for cid in client_ids)
    search_blob = " ".join(
        [
            finding.title,
            finding.category.value,
            finding.source,
            finding.sample_message,
            " ".join(finding.client_context),
            " ".join(finding.server_context),
        ]
    )
    open_attr = " open" if open_default else ""
    client_ctx = "\n".join(finding.client_context) if finding.client_context else "(no client logs)"
    server_ctx = "\n".join(finding.server_context) if finding.server_context else "(no server logs)"
    return (
        f'<details class="finding" data-severity="{escape(sev, quote=True)}" '
        f'data-clients="{escape(",".join(client_ids), quote=True)}" '
        f'data-search="{escape(search_blob, quote=True)}"{open_attr}>'
        "<summary>"
        '<div class="finding-left">'
        f'<span class="badge {sev_cls}">{escape(sev)}</span>'
        f'<span class="finding-title">{escape(finding.title)}</span>'
        f'<span class="tag">{escape(finding.category.value)}</span>'
        f'<span class="tag">{escape(finding.source)}</span>'
        f"{client_chips}"
        "</div>"
        '<div class="finding-right mono num">'
        f"<span>×{finding.count}</span>"
        f'<span class="tag">{escape(finding.fingerprint[:10])}</span>'
        "</div>"
        "</summary>"
        '<div class="finding-body">'
        f'<div class="diag-callout mono">{escape(finding.sample_message or "—")}</div>'
        '<div class="logs-grid">'
        '<div class="log-box"><div class="log-box-title" data-zh="客户端上下文">Client Context</div>'
        f"<pre>{escape(client_ctx)}</pre></div>"
        '<div class="log-box"><div class="log-box-title" data-zh="服务端上下文">Server Context</div>'
        f"<pre>{escape(server_ctx)}</pre></div>"
        "</div>"
        "</div></details>"
    )


def render_stress_html(result: Any, output_dir: Path, markdown_summary: str) -> str:
    """Render a self-contained interactive HTML dashboard for a StressResult."""
    status_cls = "pass" if result.ok else "fail"
    status_label = "Passed" if result.ok else "Attention Required"
    status_label_zh = "全部通过" if result.ok else "存在异常"
    slots = list(result.slots)
    findings: list[Finding] = list(result.aggregated_findings)
    avg_elapsed = (
        sum(float(slot.elapsed_sec) for slot in slots) / len(slots) if slots else 0.0
    )
    max_elapsed = max((float(slot.elapsed_sec) for slot in slots), default=1.0) or 1.0
    p2_count = sum(1 for f in findings if f.severity == Severity.P2)
    total_occ = sum(f.count for f in findings)

    slot_rows: list[str] = []
    for slot in slots:
        slot_cls = "pass" if slot.ok else "fail"
        slot_label = "PASS" if slot.ok else "FAIL"
        slot_label_zh = "通过" if slot.ok else "失败"
        pct = min(100.0, max(4.0, (float(slot.elapsed_sec) / max_elapsed) * 100.0))
        report_link = "—"
        if slot.patrol_result and slot.patrol_result.report_paths.get("html"):
            href = escape(_rel_href(slot.patrol_result.report_paths["html"], output_dir), quote=True)
            report_link = f'<a class="link-pill" href="{href}" data-zh="查看报告">Open Report</a>'
        err_text = escape(slot.error) if slot.error else '<span style="color:var(--ink-muted)">—</span>'
        slot_rows.append(
            "<tr>"
            f'<td class="mono"><strong data-zh="客户端 #{slot.client_id}">Client #{slot.client_id}</strong></td>'
            f'<td class="mono num">127.0.0.1:{slot.port}</td>'
            f'<td><span class="badge {slot_cls}" data-zh="{slot_label_zh}">{slot_label}</span></td>'
            f'<td class="mono num">{slot.steps_passed}/{slot.steps_total}</td>'
            f'<td class="mono num">{slot.findings_count} '
            f'<span style="color:var(--ink-muted)">(P0:{slot.p0_count} P1:{slot.p1_count})</span></td>'
            f'<td class="mono num"><span class="bar-track">'
            f'<span class="bar-fill {slot_cls}" style="width:{pct:.1f}%"></span></span>'
            f"{slot.elapsed_sec:.2f}s</td>"
            f"<td>{err_text}</td>"
            f"<td>{report_link}</td>"
            "</tr>"
        )

    client_filter_btns = [
        '<button type="button" class="chip-btn active" data-client-filter="ALL" data-zh="全部客户端">All Clients</button>'
    ]
    for slot in slots:
        client_filter_btns.append(
            f'<button type="button" class="chip-btn mono" data-client-filter="{slot.client_id}">'
            f"C{slot.client_id}</button>"
        )

    if findings:
        cards_html = "".join(
            _render_finding_card(finding, open_default=(idx == 0))
            for idx, finding in enumerate(findings)
        )
        findings_section = (
            '<div class="toolbar">'
            '<input id="finding-search" class="search-input" type="search" '
            'placeholder="Filter by title, error, category, or log line..." '
            'data-zh-placeholder="按标题、报错、分类或日志内容筛选...">'
            '<div class="filter-group">'
            '<button type="button" class="chip-btn active" data-sev-filter="ALL" data-zh="全部">All</button>'
            '<button type="button" class="chip-btn" data-sev-filter="P0">P0</button>'
            '<button type="button" class="chip-btn" data-sev-filter="P1">P1</button>'
            '<button type="button" class="chip-btn" data-sev-filter="P2">P2</button>'
            "</div>"
            f'<div class="filter-group">{"".join(client_filter_btns)}</div>'
            "</div>"
            f'<div class="finding-list">{cards_html}</div>'
        )
    else:
        findings_section = (
            '<div class="empty-state">'
            f"{_SHIELD_OK_SVG}"
            '<h3 data-zh="零聚合缺陷">Zero Aggregated Findings</h3>'
            '<p data-zh="所有并发客户端均顺利完成测试，未触发任何黑匣子或哨兵异常。">'
            "All concurrent playtest clients completed cleanly without triggering any blackbox or sentinel faults.</p>"
            "</div>"
        )

    kpi_pass_cls = "ok" if result.clients_passed == result.clients_total else "bad"
    kpi_p0_cls = "bad" if result.p0_count else ("warn" if result.p1_count else "ok")
    safe_md_json = escape(markdown_summary)
    title_text = escape(f"{result.project_name} · Multi-Client Stress Report")

    return f"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title_text}</title>
<style>{_STRESS_CSS}</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      {_LOGO_SVG}
      <span class="brand-title">OpenPlaytest</span>
      <span class="brand-sub" data-zh="多端并发压测">Multi-Client Stress</span>
    </div>
    <div class="top-actions">
      <span class="status-pill {status_cls}"><span class="status-dot"></span><span data-zh="{status_label_zh}">{status_label}</span></span>
      <button type="button" class="btn" id="copy-md-btn">Copy Markdown</button>
      <button type="button" class="btn" id="lang-toggle" aria-label="切换为简体中文">中文</button>
      <button type="button" class="btn" id="theme-toggle">Light Mode</button>
    </div>
  </div>
</header>

<main class="wrap">
  <section class="hero">
    <div class="hero-head">
      <div>
        <h1 class="hero-title">{escape(result.project_name)}</h1>
        <div class="hero-meta mono">
          <span data-zh="运行: {escape(result.run_id)}">Run: {escape(result.run_id)}</span>
          <span data-zh="总耗时: {result.elapsed_sec:.2f}s">Wall Time: {result.elapsed_sec:.2f}s</span>
          <span data-zh="平均单端: {avg_elapsed:.2f}s">Avg Client: {avg_elapsed:.2f}s</span>
        </div>
      </div>
    </div>
    <div class="kpi-grid">
      <div class="kpi">
        <span class="kpi-label" data-zh="通过客户端">Clients Passed</span>
        <span class="kpi-val num {kpi_pass_cls}">{result.clients_passed}/{result.clients_total}</span>
        <span class="kpi-sub" data-zh="并发同步槽位">Concurrent synchronized slots</span>
      </div>
      <div class="kpi">
        <span class="kpi-label" data-zh="聚合去重缺陷">Aggregated Findings</span>
        <span class="kpi-val num">{len(findings)}</span>
        <span class="kpi-sub" data-zh="跨客户端累计出现 {total_occ} 次">{total_occ} total occurrences across clients</span>
      </div>
      <div class="kpi">
        <span class="kpi-label" data-zh="严重级别分布">Severity Breakdown</span>
        <span class="kpi-val num {kpi_p0_cls}">P0:{result.p0_count} · P1:{result.p1_count}</span>
        <span class="kpi-sub" data-zh="P2: {p2_count} · 按指纹跨端去重">P2: {p2_count} · Deduplicated by fingerprint</span>
      </div>
      <div class="kpi">
        <span class="kpi-label" data-zh="总计耗时">Wall-Clock Elapsed</span>
        <span class="kpi-val num">{result.elapsed_sec:.2f}s</span>
        <span class="kpi-sub" data-zh="单端平均耗时 {avg_elapsed:.2f}s">Mean slot runtime {avg_elapsed:.2f}s</span>
      </div>
    </div>
  </section>

  <section class="section-card">
    <div class="section-head">
      <div>
        <h2 class="section-title" data-zh="并发遥测分析">Concurrency Telemetry</h2>
        <p class="section-sub" data-zh="各客户端执行耗时与缺陷分布">Per-client execution latency and finding distribution</p>
      </div>
    </div>
    <div class="chart-grid">
      <div class="chart-box">
        <div class="chart-title"><span data-zh="槽位执行耗时">Slot Execution Time</span><span class="mono" data-zh="秒">seconds</span></div>
        {_render_latency_svg(slots)}
      </div>
      <div class="chart-box">
        <div class="chart-title"><span data-zh="各端缺陷数量">Findings per Client</span><span class="mono" data-zh="去重数量">unique count</span></div>
        {_render_findings_dist_svg(slots)}
      </div>
    </div>
  </section>

  <section class="section-card">
    <div class="section-head">
      <div>
        <h2 class="section-title" data-zh="并发客户端槽位矩阵">Client Slots Matrix</h2>
        <p class="section-sub" data-zh="独立端口、令牌、日志及单端巡检看板">Isolated ports, tokens, logs, and individual dashboard reports</p>
      </div>
    </div>
    <div class="slots-table-wrap">
      <table class="slots-table">
        <thead>
          <tr>
            <th data-zh="客户端">Client</th>
            <th data-zh="通信端口">Endpoint</th>
            <th data-zh="状态">Status</th>
            <th data-zh="步骤">Steps</th>
            <th data-zh="缺陷">Findings</th>
            <th data-zh="耗时">Latency</th>
            <th data-zh="异常">Error</th>
            <th data-zh="报告">Report</th>
          </tr>
        </thead>
        <tbody>{"".join(slot_rows)}</tbody>
      </table>
    </div>
  </section>

  <section class="section-card">
    <div class="section-head">
      <div>
        <h2 class="section-title" data-zh="跨端聚合缺陷列表">Aggregated Cross-Client Findings</h2>
        <p class="section-sub" data-zh="跨所有槽位去重并标注受影响客户端">Deduplicated across all slots with affected client attribution</p>
      </div>
      <span id="visible-findings-count" class="section-sub mono"></span>
    </div>
    {findings_section}
  </section>
</main>

<script type="text/plain" id="md-source">{safe_md_json}</script>
<script>{_STRESS_JS}</script>
</body>
</html>
"""


def write_stress_html(result: Any, output_dir: Path, markdown_summary: str) -> Path:
    """Write stress_report.html into output_dir and return its Path."""
    path = output_dir / "stress_report.html"
    path.write_text(render_stress_html(result, output_dir, markdown_summary), encoding="utf-8")
    return path
