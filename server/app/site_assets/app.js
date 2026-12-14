/* 报告站交互:主题、阅读排版、首页筛选/检索/键盘/刷新列表、报告页大纲/已读/进度/删除、Mermaid 按需渲染。
   页面是构建期生成的静态 HTML,这里只做增强;接口不可用时页面仍然可读、可跳转。 */
(() => {
  const root = document.documentElement;
  const THEME_KEY = 'sd-theme';
  const READER_KEY = 'sd-reader';
  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));
  const json = (url, options = {}) =>
    fetch(url, { cache: 'no-store', ...options }).then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    });
  const patchState = (id, body) =>
    json(`/api/reports/${id}/state`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });

  /* ---- 主题:浅色默认,深色是显式选择 ---- */
  $('[data-theme-toggle]')?.addEventListener('click', () => {
    const next = root.dataset.theme === 'dark' ? 'light' : 'dark';
    root.dataset.theme = next;
    try { localStorage.setItem(THEME_KEY, next); } catch { /* 隐私模式:本次会话内有效 */ }
    window.dispatchEvent(new CustomEvent('sd-theme', { detail: next }));
  });

  /* ---- Mermaid:页面有图才加载本地脚本;逐张渲染,某张语法有误就只留它的源码文本 ---- */
  const diagrams = $$('.mermaid');
  let mermaidReady = null;
  let paintSeq = 0;
  const paintMermaid = async () => {
    if (!diagrams.length || !mermaidReady) return;
    const seq = ++paintSeq;  // 主题切换会重画:旧一轮的结果作废
    let mermaid;
    try { mermaid = await mermaidReady; } catch { return; }  // 脚本加载失败:保留源码文本
    mermaid.initialize({ startOnLoad: false, theme: root.dataset.theme === 'dark' ? 'dark' : 'neutral', securityLevel: 'strict' });
    for (const [i, node] of diagrams.entries()) {
      if (node.dataset.src === undefined) node.dataset.src = node.textContent;
      node.textContent = node.dataset.src;
      const id = `sd-mermaid-${i}`;
      try {
        const { svg } = await mermaid.render(id, node.dataset.src);
        if (seq !== paintSeq) return;
        node.innerHTML = svg;
      } catch {
        // 渲染失败:Mermaid 会把「Syntax error」报错图留在 body 的临时容器 #d<id> 里,先清掉;节点退回源码文本
        document.getElementById(`d${id}`)?.remove();
      }
    }
  };
  if (diagrams.length) {
    mermaidReady = new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = '/reports/assets/vendor/mermaid.min.js';
      script.onload = () => (window.mermaid ? resolve(window.mermaid) : reject(new Error('mermaid 未就绪')));
      script.onerror = () => reject(new Error('mermaid 加载失败'));
      document.head.appendChild(script);
    });
    mermaidReady.then(paintMermaid, () => {});
    window.addEventListener('sd-theme', paintMermaid);
  }

  /* ================= 首页 ================= */
  const listing = $('[data-listing]');
  if (listing) {
    const rows = $$('[data-row]', listing);
    const months = $$('[data-month]', listing);
    const flags = new Map(rows.map((r) => [r.dataset.id, { read: r.dataset.read === '1', favorited: r.dataset.fav === '1' }]));
    const view = { filter: 'all', active: -1 };

    const visibleRows = () => rows.filter((r) => !r.classList.contains('is-hidden'));
    const paintFlags = () => {
      rows.forEach((r) => {
        const f = flags.get(r.dataset.id);
        r.classList.toggle('is-unread', !f.read);
        r.classList.toggle('is-fav', !!f.favorited);
      });
      const unread = rows.filter((r) => !flags.get(r.dataset.id).read).length;
      const stat = $('[data-unread-stat]');
      if (stat) stat.textContent = ` · ${unread} 篇未读`;
    };
    const paintFilter = () => {
      let shown = 0;
      rows.forEach((r) => {
        const f = flags.get(r.dataset.id);
        const ok = view.filter === 'all' || (view.filter === 'unread' ? !f.read : !!f.favorited);
        r.classList.toggle('is-hidden', !ok);
        if (ok) shown += 1;
      });
      months.forEach((m) => m.classList.toggle('is-hidden', !$('[data-row]:not(.is-hidden)', m)));
      $('[data-empty]')?.classList.toggle('is-hidden', shown > 0);
      const count = $('[data-listing-count]');
      if (count) count.textContent = `${shown} 篇`;
      if (view.active >= 0 && rows[view.active]?.classList.contains('is-hidden')) view.active = -1;
      rows.forEach((r, i) => r.classList.toggle('is-active', i === view.active));
    };
    const move = (step) => {
      const list = visibleRows();
      if (!list.length) return;
      const at = list.indexOf(rows[view.active]);
      const next = at < 0 ? (step > 0 ? 0 : list.length - 1) : Math.min(list.length - 1, Math.max(0, at + step));
      view.active = rows.indexOf(list[next]);
      rows.forEach((r, i) => r.classList.toggle('is-active', i === view.active));
      list[next].scrollIntoView({ block: 'nearest' });
    };
    const toggle = async (field) => {
      if (view.active < 0) return;
      const row = rows[view.active];
      const f = flags.get(row.dataset.id);
      const before = f[field];
      f[field] = !before;
      paintFlags();
      paintFilter();
      try {
        await patchState(row.dataset.id, { [field]: f[field] });
      } catch {
        f[field] = before;  // 失败回滚,界面不撒谎
        paintFlags();
        paintFilter();
      }
    };

    $$('.chip').forEach((c) => c.addEventListener('click', () => {
      view.filter = c.dataset.state;
      view.active = -1;
      $$('.chip').forEach((x) => x.classList.toggle('is-active', x === c));
      paintFilter();
    }));

    // 已读/收藏以库为准:构建时的标记可能已过期,且浏览器后退(bfcache)时重新拉取
    const syncEntries = () =>
      json('/api/entries')
        .then((entries) => {
          entries.forEach((e) => {
            const f = flags.get(String(e.id));
            if (f) { f.read = !!e.read; f.favorited = !!e.favorited; }
          });
          paintFlags();
          paintFilter();
        })
        .catch(() => { /* 降级:沿用构建时的已读标记 */ });
    syncEntries();
    window.addEventListener('pageshow', (e) => { if (e.persisted) syncEntries(); });

    /* ---- 流水线进度:有任务在排队/生成时显示数量,有新报告时刷新页面 ---- */
    const total = rows.length;
    const pollStatus = async () => {
      let s;
      try { s = await json('/api/status'); } catch { return; }
      const el = $('[data-pipeline-stat]');
      if (el) {
        const parts = [];
        if (s.queued) parts.push(`${s.queued} 个仓库排队`);
        if (s.running) parts.push(`${s.running} 份生成中`);
        el.textContent = parts.length ? ` · ${parts.join(',')}` : '';
      }
      if (s.reports > total) { location.reload(); return; }
      if (s.queued + s.running > 0) setTimeout(pollStatus, 5000);
    };
    pollStatus();

    /* ---- 刷新列表:后端同步 star 与 Trending,补排缺报告的仓库;轮询到结束后给出结果 ---- */
    const refreshBtn = $('[data-refresh]');
    const note = $('[data-refresh-note]');
    const say = (text) => {
      if (!note) return;
      note.textContent = text;
      note.classList.remove('is-hidden');
    };
    const waitRefresh = async () => {
      for (let i = 0; i < 90; i++) {  // 最多等 3 分钟
        await new Promise((r) => setTimeout(r, 2000));
        let state;
        try { state = await json('/api/refresh'); } catch { continue; }
        if (state.running) continue;
        const last = state.last || {};
        if (last.errors && last.errors.length) say(`刷新没完成:${last.errors.join('、')}。稍后再试。`);
        else say(`已刷新:star 新增 ${last.stars ?? 0},榜单新增 ${last.trending ?? 0},${last.queued ?? 0} 个仓库排队生成。`);
        refreshBtn.disabled = false;
        pollStatus();  // 刷新后才有排队任务,进度从这里开始跟
        return;
      }
      say('刷新还在进行,稍后刷新页面看看。');
      refreshBtn.disabled = false;
    };
    refreshBtn?.addEventListener('click', async () => {
      refreshBtn.disabled = true;
      try {
        await json('/api/refresh', { method: 'POST' });
        say('正在刷新:同步 star 与 Trending…');
        waitRefresh();
      } catch {
        say('刷新没有启动,请检查 GITHUB_TOKEN 配置。');
        refreshBtn.disabled = false;
      }
    });

    /* ---- 全文检索:防抖 200ms,结果按「报告 / 仓库」分组,↑↓ 环绕,回车跳转 ---- */
    const input = $('[data-search-input]');
    const panel = $('[data-search-panel]');
    let hits = [];
    let hitActive = -1;
    let timer = null;
    const hitUrl = (h) => {
      if (h.version_id) {
        const base = `/reports/${h.full_name.replace('/', '__')}/${h.version_id}/`;
        return h.seq !== null && h.seq !== undefined ? `${base}#sec-${h.seq}` : base;
      }
      const matched = rows.find((r) => r.dataset.name === h.full_name);
      return matched ? ($('a', matched)?.getAttribute('href') || '/reports/') : '/reports/';
    };
    const paintHitActive = () => {
      $$('.hit', panel).forEach((b) => b.classList.toggle('is-active', Number(b.dataset.index) === hitActive));
      $$('.hit.is-active', panel)[0]?.scrollIntoView({ block: 'nearest' });
    };
    const paintHits = () => {
      if (!panel) return;
      panel.textContent = '';
      if (!hits.length) {
        const empty = document.createElement('p');
        empty.className = 'search-empty';
        empty.textContent = '没有找到相关内容';
        panel.appendChild(empty);
        return;
      }
      const groups = new Map();
      hits.forEach((h) => {
        const key = h.kind === 'repo' ? '仓库' : `${h.full_name} · 报告`;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(h);
      });
      for (const [name, items] of groups) {
        const label = document.createElement('div');
        label.className = 'search-group';
        label.textContent = name;
        panel.appendChild(label);
        for (const h of items) {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'hit';
          btn.dataset.index = String(hits.indexOf(h));
          const title = document.createElement('span');
          title.className = 'hit-title';
          title.textContent = h.title || h.full_name;
          const snip = document.createElement('span');
          snip.className = 'hit-snip';
          snip.innerHTML = h.snippet || '';  // 服务端已转义,只保留 <mark>
          btn.append(title, snip);
          btn.addEventListener('click', () => location.assign(hitUrl(h)));
          panel.appendChild(btn);
        }
      }
      paintHitActive();
    };
    const search = (q) => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        hitActive = -1;
        if (!q) { hits = []; panel?.classList.add('is-hidden'); return; }
        try {
          hits = await json(`/api/search?q=${encodeURIComponent(q)}&limit=20`);
        } catch {
          hits = [];
        }
        paintHits();
        panel?.classList.remove('is-hidden');
      }, 200);
    };
    input?.addEventListener('input', () => search(input.value.trim()));
    input?.addEventListener('keydown', (e) => {
      if (e.isComposing) return;  // 输入法组词的回车不算跳转
      if (e.key === 'ArrowDown' && hits.length) { e.preventDefault(); hitActive = (hitActive + 1) % hits.length; paintHitActive(); }
      else if (e.key === 'ArrowUp' && hits.length) { e.preventDefault(); hitActive = (hitActive - 1 + hits.length) % hits.length; paintHitActive(); }
      else if (e.key === 'Enter' && hits.length) { e.preventDefault(); location.assign(hitUrl(hits[hitActive >= 0 ? hitActive : 0])); }
      else if (e.key === 'Escape') { input.value = ''; hits = []; panel?.classList.add('is-hidden'); input.blur(); }
    });
    document.addEventListener('click', (e) => {
      if (panel && !panel.classList.contains('is-hidden') && !e.target.closest?.('[data-search]')) {
        panel.classList.add('is-hidden');
      }
    });

    /* ---- 键盘:j/k 移动,o/Enter 打开,m 已读,f 收藏,/ 搜索,? 帮助 ---- */
    const help = $('[data-help]');
    let gPending = false;
    window.addEventListener('keydown', (e) => {
      const tag = e.target instanceof HTMLElement ? e.target.tagName : '';
      if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tag) || e.isComposing || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === 'Escape') { help?.classList.add('is-hidden'); return; }
      if (gPending) {
        gPending = false;
        if (e.key === 'g') window.scrollTo({ top: 0, behavior: 'smooth' });
        return;
      }
      if (e.key === 'g') { gPending = true; setTimeout(() => { gPending = false; }, 800); return; }
      if (e.key === 'G') window.scrollTo({ top: document.body.scrollHeight });
      else if (e.key === '/') { e.preventDefault(); input?.focus(); }
      else if (e.key === '?') help?.classList.toggle('is-hidden');
      else if (e.key === 'j') move(1);
      else if (e.key === 'k') move(-1);
      else if ((e.key === 'o' || e.key === 'Enter') && view.active >= 0) $('a', rows[view.active])?.click();
      else if (e.key === 'm') toggle('read');
      else if (e.key === 'f') toggle('favorited');
    });
    help?.addEventListener('click', () => help.classList.add('is-hidden'));

    paintFlags();
    paintFilter();
  }

  /* ================= 报告页 ================= */
  const reader = $('.reader');
  if (reader) {
    /* ---- 阅读排版:字号 15–21,行宽三档,行高三档;记在本地 ---- */
    const prefs = { size: 17, width: 'normal', lh: '1.8' };
    try { Object.assign(prefs, JSON.parse(localStorage.getItem(READER_KEY) || '{}')); } catch { /* 用默认值 */ }
    if (!(prefs.size >= 15 && prefs.size <= 21)) prefs.size = 17;
    if (!['narrow', 'normal', 'wide'].includes(prefs.width)) prefs.width = 'normal';
    if (!['1.6', '1.8', '2.0'].includes(prefs.lh)) prefs.lh = '1.8';
    const paintPrefs = () => {
      root.style.setProperty('--sd-font-size', `${prefs.size}px`);
      root.dataset.readerWidth = prefs.width;
      root.dataset.readerLh = prefs.lh;
      const value = $('[data-font-value]');
      if (value) value.textContent = String(prefs.size);
      const width = $('[data-width-select]');
      if (width) width.value = prefs.width;
      const lh = $('[data-lh-select]');
      if (lh) lh.value = prefs.lh;
      try { localStorage.setItem(READER_KEY, JSON.stringify(prefs)); } catch { /* 隐私模式 */ }
    };
    paintPrefs();
    $('[data-font-dec]')?.addEventListener('click', () => { prefs.size = Math.max(15, prefs.size - 1); paintPrefs(); });
    $('[data-font-inc]')?.addEventListener('click', () => { prefs.size = Math.min(21, prefs.size + 1); paintPrefs(); });
    $('[data-width-select]')?.addEventListener('change', (e) => { prefs.width = e.target.value; paintPrefs(); });
    $('[data-lh-select]')?.addEventListener('change', (e) => { prefs.lh = e.target.value; paintPrefs(); });

    // 报告 id 取自路径 /reports/{slug}/{id}/
    const id = location.pathname.split('/').filter((p) => /^\d+$/.test(p)).pop();

    /* ---- 已读 / 收藏:以库为准,写库失败则回滚(aria-pressed 严格使用 true/false 与 CSS 匹配) ---- */
    const setPressed = (btn, on) => {
      if (!btn) return;
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    };
    const bindToggle = (sel, field) => {
      const btn = $(sel);
      if (!btn || !id) return;
      btn.addEventListener('click', async () => {
        const on = btn.getAttribute('aria-pressed') !== 'true';
        setPressed(btn, on);
        try {
          await patchState(id, { [field]: on });
        } catch {
          setPressed(btn, !on);
        }
      });
    };
    bindToggle('[data-read-toggle]', 'read');
    bindToggle('[data-fav-toggle]', 'favorited');
    const syncState = () => {
      if (!id) return;
      json(`/api/reports/${id}/state`)
        .then((s) => {
          setPressed($('[data-read-toggle]'), !!s.read);
          setPressed($('[data-fav-toggle]'), !!s.favorited);
        })
        .catch(() => { /* 取不到就沿用构建时的标记 */ });
    };
    syncState();
    window.addEventListener('pageshow', (e) => { if (e.persisted) syncState(); });

    /* ---- 删除报告:点两次确认;后端连同仓库列表里的对应项一起删 ---- */
    const del = $('[data-delete-report]');
    if (del && id) {
      let armed = 0;
      const disarm = () => { clearTimeout(armed); armed = 0; del.textContent = '删除'; };
      del.addEventListener('click', async () => {
        if (!armed) {
          del.textContent = '再点一次确认删除';
          armed = setTimeout(disarm, 4000);
          return;
        }
        disarm();
        del.disabled = true;
        try {
          await json(`/api/reports/${id}`, { method: 'DELETE' });
          location.assign('/reports/');
        } catch {
          del.disabled = false;
          del.textContent = '删除失败,重试';
        }
      });
    }

    /* ---- 大纲高亮 + 阅读进度(高水位由服务端保证不回退) ---- */
    const links = $$('.rail .toc-link');
    const headings = links.map((l) => document.getElementById(`sec-${l.dataset.seq}`)).filter(Boolean);
    const inlineToc = $('.toc-inline');
    let current = -1;
    const spy = () => {
      let idx = -1;
      headings.forEach((h, i) => { if (h.getBoundingClientRect().top <= 120) idx = i; });
      if (idx !== current) {
        current = idx;
        links.forEach((l, i) => l.classList.toggle('is-active', i === idx));
      }
    };
    window.addEventListener('scroll', spy, { passive: true });
    spy();
    $$('.toc-link').forEach((l) => l.addEventListener('click', () => inlineToc?.removeAttribute('open')));

    let lastSeq = -1;
    let lastTop = -1;
    let saveTimer = null;
    const save = () => {
      if (!id) return;
      const max = document.documentElement.scrollHeight - window.innerHeight;
      const top = max > 0 ? Math.round((window.scrollY / max) * 1000) / 10 : 0;
      const seq = current >= 0 ? Number(headings[current].dataset.seq) : 0;
      if (seq === lastSeq && Math.abs(top - lastTop) < 5) return;
      lastSeq = seq;
      lastTop = top;
      json(`/api/reports/${id}/progress`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ anchor_seq: seq, top_percent: top, bottom_percent: top }),
      }).catch(() => { /* 进度上报失败不影响阅读 */ });
    };
    window.addEventListener('scroll', () => { clearTimeout(saveTimer); saveTimer = setTimeout(save, 1200); }, { passive: true });

    /* ---- 续读:进入默认在开头,有进度时给出「继续上次阅读」 ---- */
    if (id) {
      json(`/api/reports/${id}/progress`)
        .then((p) => {
          if (!p || (p.anchor_seq === 0 && p.top_percent < 5)) return;
          const target = document.getElementById(`sec-${p.anchor_seq}`);
          const chip = $('[data-resume]');
          if (!target || !chip) return;
          chip.href = `#sec-${p.anchor_seq}`;
          chip.textContent = `继续上次阅读 · ${target.textContent.trim().slice(0, 18)}`;
          chip.classList.remove('is-hidden');
          chip.addEventListener('click', () => chip.classList.add('is-hidden'));
        })
        .catch(() => {});
    }

    /* ---- 左右侧栏卡片拖拽拉升宽度（双击恢复默认） ---- */
    const attachRailResize = (rail, side, cssVar, storageKey, defaultW, minW, maxW) => {
      if (!rail) return;
      try {
        const saved = Number(localStorage.getItem(storageKey) || '');
        if (saved >= minW && saved <= maxW) root.style.setProperty(cssVar, `${saved}px`);
      } catch { /* ignore */ }
      const handle = document.createElement('div');
      handle.className = `rail-resizer rail-resizer--${side}`;
      handle.setAttribute('role', 'separator');
      handle.setAttribute('aria-orientation', 'vertical');
      handle.title = '拖动调整宽度（双击恢复默认）';
      rail.appendChild(handle);
      handle.addEventListener('dblclick', () => {
        root.style.setProperty(cssVar, `${defaultW}px`);
        try { localStorage.removeItem(storageKey); } catch { /* ignore */ }
      });
      handle.addEventListener('pointerdown', (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        const startX = e.clientX;
        const startW = rail.getBoundingClientRect().width;
        handle.classList.add('is-resizing');
        document.body.classList.add('is-resizing-rail');
        handle.setPointerCapture(e.pointerId);
        const onMove = (ev) => {
          const delta = side === 'left' ? ev.clientX - startX : startX - ev.clientX;
          const next = Math.round(Math.min(maxW, Math.max(minW, startW + delta)));
          root.style.setProperty(cssVar, `${next}px`);
        };
        const onUp = () => {
          handle.classList.remove('is-resizing');
          document.body.classList.remove('is-resizing-rail');
          handle.removeEventListener('pointermove', onMove);
          handle.removeEventListener('pointerup', onUp);
          handle.removeEventListener('pointercancel', onUp);
          const cur = Math.round(rail.getBoundingClientRect().width);
          try { localStorage.setItem(storageKey, String(cur)); } catch { /* ignore */ }
        };
        handle.addEventListener('pointermove', onMove);
        handle.addEventListener('pointerup', onUp);
        handle.addEventListener('pointercancel', onUp);
      });
    };
    attachRailResize($('.rail-left'), 'left', '--sd-rail-left', 'sd-rail-left', 204, 160, 360);
    attachRailResize($('.rail-right'), 'right', '--sd-rail-right', 'sd-rail-right', 196, 150, 380);
  }
})();
