(() => {
  if (window !== window.top) return;
  if (window.__xhsAssistantPeerNotesMainInstalled) return;
  window.__xhsAssistantPeerNotesMainInstalled = true;

  const CMD_EVENT = 'xhs-assistant-peer-cmd';
  const REPLY_EVENT = 'xhs-assistant-peer-reply';
  const NOTE_ID_RE = /^[a-f0-9]{24}$/i;

  function textOf(el) {
    return (el?.innerText || el?.textContent || '').trim();
  }

  function buildNoteUrl(noteId, xsecToken) {
    if (!NOTE_ID_RE.test(noteId || '') || typeof xsecToken !== 'string' || !xsecToken.trim()) {
      return '';
    }
    return (
      'https://www.xiaohongshu.com/discovery/item/' +
      encodeURIComponent(noteId) +
      '?xsec_token=' +
      encodeURIComponent(xsecToken.trim()) +
      '&xsec_source=pc_trdark'
    );
  }

  function findPeerCards(section) {
    const listEl = section.querySelector('.peer-notes__list');
    if (!listEl) return [];
    const root =
      document.querySelector('#ark-app-note-mount-container') ||
      section.closest('[data-v-app]');
    const vnodeRoot = root?._vnode;
    if (!vnodeRoot) return [];

    const seen = new Set();
    const cards = [];
    function walk(vnode) {
      if (!vnode || typeof vnode !== 'object' || seen.has(vnode)) return;
      seen.add(vnode);
      const comp = vnode.component;
      if (comp) {
        const name = comp.type?.name || comp.type?.__name || '';
        const el = comp.subTree?.el;
        if (name === 'PeerNoteCard' && comp.props?.note && (!el || listEl.contains(el))) {
          cards.push({note: comp.props.note, el});
        } else {
          walk(comp.subTree);
        }
      }
      if (Array.isArray(vnode.children)) {
        for (const child of vnode.children) walk(child);
      }
      if (vnode.suspense?.activeBranch) walk(vnode.suspense.activeBranch);
    }
    walk(vnodeRoot);
    return cards;
  }

  function readFilters(section) {
    const bizType = textOf(section.querySelector('.d-tabs-header.active'));
    const contentType = textOf(section.querySelector('.peer-notes__filters .d-segment-item.active'));
    const rankType = textOf(section.querySelector('.peer-notes__rank-filter .d-button.active'));
    return {bizType, contentType, rankType};
  }

  function inspect() {
    if (location.origin !== 'https://ark.xiaohongshu.com' ||
        !location.pathname.startsWith('/app-note/creation')) {
      return {error: '当前页面不是千帆「笔记经营」页面。'};
    }
    const bodyText = document.body?.innerText || '';
    if (bodyText.includes('当前页面已失效')) {
      return {error: '千帆提示当前页面已失效，请刷新页面或重新登录后再采集。'};
    }
    const section = document.querySelector('.peer-notes');
    if (!section) {
      return {ready: false};
    }
    if (section.getAttribute('aria-busy') === 'true') {
      return {busy: true};
    }

    const filters = readFilters(section);
    const listEl = section.querySelector('.peer-notes__list');
    const domCards = [...(listEl?.querySelectorAll('.peer-notes__card') || [])];
    const sectionText = textOf(section);
    if (!domCards.length) {
      if (sectionText.includes('同行笔记加载失败')) {
        return {error: '页面提示「同行笔记加载失败」，请先在网页刷新后再试。'};
      }
      if (sectionText.includes('暂无同行笔记')) {
        return {ready: true, empty: true, filters, currentPage: 1, pageCount: 0, total: 0, items: []};
      }
      return {ready: false};
    }

    const vueCards = findPeerCards(section);
    if (!vueCards.length || vueCards.length !== domCards.length) {
      return {busy: true};
    }

    const pager = section.querySelector('.peer-notes__pagination .d-pagination') ||
      section.querySelector('.d-pagination');
    let currentPage = 1;
    let pageCount = 1;
    let total = vueCards.length;
    if (pager) {
      const totalMatch = textOf(pager.querySelector('.d-pagination-total'))
        .match(/共\s*(\d+)\s*条[，,]\s*(\d+)\s*页/);
      const activeText = textOf(
        pager.querySelector('.d-pagination-page.--color-primary .d-pagination-page-content')
      );
      if (totalMatch) {
        total = Number(totalMatch[1]);
        pageCount = Number(totalMatch[2]);
      }
      if (/^\d+$/.test(activeText)) {
        currentPage = Number(activeText);
      }
    }

    const cardSignature = JSON.stringify(vueCards.map(({note}) => note.noteId || note.noteTitle || ''));
    let missingTokenCount = 0;
    const items = [];
    for (const {note} of vueCards) {
      const noteId = String(note.noteId || '').trim();
      const xsecToken = String(note.xsecToken || '').trim();
      const url = buildNoteUrl(noteId, xsecToken);
      if (!url) {
        missingTokenCount += 1;
        continue;
      }
      items.push({
        noteId,
        title: String(note.noteTitle || '').trim() || '无笔记标题',
        xsecToken,
        url,
        coverUrl: String(note.noteImage || '').trim(),
        rank: note.rank ?? null,
        noteType: note.noteType ?? null,
        author: String(note.userNickname || '').trim(),
        publishTime: String(note.notePublishTime || '').trim(),
      });
    }

    return {
      ready: true,
      empty: false,
      filters,
      currentPage,
      pageCount,
      total,
      cardCount: vueCards.length,
      cardSignature,
      missingTokenCount,
      items,
    };
  }

  function clickFirstPage() {
    const pager = document.querySelector('.peer-notes__pagination .d-pagination') ||
      document.querySelector('.peer-notes .d-pagination');
    if (!pager) return {error: '未找到分页栏。'};
    const pages = [...pager.querySelectorAll('.d-pagination-page')];
    const first = pages.find(el => textOf(el.querySelector('.d-pagination-page-content')) === '1');
    if (!first) return {error: '未找到第 1 页按钮。'};
    if (first.classList.contains('--color-primary')) return {ok: true, already: true};
    if (first.classList.contains('disabled')) return {error: '第 1 页按钮不可点击。'};
    first.click();
    return {ok: true};
  }

  function clickNextPage() {
    const pager = document.querySelector('.peer-notes__pagination .d-pagination') ||
      document.querySelector('.peer-notes .d-pagination');
    if (!pager) return {error: '未找到分页栏。'};
    const pages = [...pager.querySelectorAll('.d-pagination-page')];
    const next = pages.at(-1);
    if (!next || !next.querySelector('svg')) {
      return {error: '未找到下一页按钮。'};
    }
    if (next.classList.contains('disabled') || next.classList.contains('--color-text-disabled')) {
      return {error: '已到达最后一页，下一页按钮不可点击。'};
    }
    next.click();
    return {ok: true};
  }

  document.addEventListener(CMD_EVENT, event => {
    let payload;
    try {
      payload = typeof event.detail === 'string' ? JSON.parse(event.detail) : event.detail;
    } catch {
      return;
    }
    if (!payload || !payload.reqId) return;
    let data;
    try {
      if (payload.action === 'inspect') data = inspect();
      else if (payload.action === 'go_first') data = clickFirstPage();
      else if (payload.action === 'go_next') data = clickNextPage();
      else data = {error: '不支持的指令：' + payload.action};
    } catch (error) {
      data = {error: String(error)};
    }
    document.dispatchEvent(new CustomEvent(REPLY_EVENT, {
      detail: JSON.stringify({reqId: payload.reqId, data}),
    }));
  });
})();
