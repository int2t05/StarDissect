/* StarDissect 报告站交互：主题同步、阅读排版设置、首页筛选、按需 Mermaid 渲染 */
(() => {
  const root = document.documentElement;
  const THEME_KEY = 'sd-theme';
  const SIZE_KEY = 'sd-reader-size';
  const WIDTH_KEY = 'sd-reader-width';
  const LH_KEY = 'sd-reader-lh';

  const themeBtn = document.querySelector('[data-theme-toggle]');
  if (themeBtn) {
    themeBtn.addEventListener('click', () => {
      const next = root.dataset.theme === 'dark' ? 'light' : 'dark';
      localStorage.setItem(THEME_KEY, next);
      root.dataset.theme = next;
    });
  }

  let fontSize = Number(localStorage.getItem(SIZE_KEY) || 16);
  if (Number.isNaN(fontSize) || fontSize < 14 || fontSize > 22) fontSize = 16;
  const applyFont = () => {
    root.style.setProperty('--sd-font-size', `${fontSize}px`);
    localStorage.setItem(SIZE_KEY, String(fontSize));
  };
  applyFont();

  const savedWidth = localStorage.getItem(WIDTH_KEY) || 'normal';
  root.dataset.readerWidth = savedWidth;
  const savedLh = localStorage.getItem(LH_KEY) || '1.75';
  root.dataset.readerLh = savedLh;

  document.querySelector('[data-font-dec]')?.addEventListener('click', () => {
    fontSize = Math.max(14, fontSize - 1);
    applyFont();
  });
  document.querySelector('[data-font-inc]')?.addEventListener('click', () => {
    fontSize = Math.min(22, fontSize + 1);
    applyFont();
  });

  const widthSel = document.querySelector('[data-width-select]');
  if (widthSel) {
    widthSel.value = savedWidth;
    widthSel.addEventListener('change', () => {
      root.dataset.readerWidth = widthSel.value;
      localStorage.setItem(WIDTH_KEY, widthSel.value);
    });
  }

  const lhSel = document.querySelector('[data-lh-select]');
  if (lhSel) {
    lhSel.value = savedLh;
    lhSel.addEventListener('change', () => {
      root.dataset.readerLh = lhSel.value;
      localStorage.setItem(LH_KEY, lhSel.value);
    });
  }

  /* 首页仓库搜索 */
  const search = document.querySelector('[data-report-search]');
  const rows = Array.from(document.querySelectorAll('[data-report-row]'));
  const groups = Array.from(document.querySelectorAll('[data-month-group]'));
  if (search && rows.length > 0) {
    search.addEventListener('input', () => {
      const q = search.value.trim().toLowerCase();
      for (const r of rows) {
        const ok = !q || (r.dataset.search || '').toLowerCase().includes(q);
        r.classList.toggle('is-hidden', !ok);
      }
      for (const g of groups) {
        const hasVisible = g.querySelector('[data-report-row]:not(.is-hidden)') !== null;
        g.classList.toggle('is-hidden', !hasVisible);
      }
    });
  }

  /* 页面包含 Mermaid 图表时按需加载 Mermaid 渲染，无图表时零开销 */
  const mermaidNodes = document.querySelectorAll('.mermaid');
  if (mermaidNodes.length > 0) {
    import('https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs')
      .then(({ default: mermaid }) => {
        mermaid.initialize({
          startOnLoad: false,
          theme: root.dataset.theme === 'dark' ? 'dark' : 'neutral',
          securityLevel: 'strict',
        });
        mermaid.run({ nodes: mermaidNodes });
      })
      .catch(() => {
        /* 离线环境降级保留原始 Mermaid 源码文本 */
      });
  }
})();
