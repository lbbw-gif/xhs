(() => {
  if (window !== window.top || window.__xhsAssistantContentSquareInstalled) return;
  window.__xhsAssistantContentSquareInstalled = true;

  const pagePath = '/microapp/creativity/inspire';
  const cardSelector = '.waterfall-container section.note-card';
  const loadingMessage = '内容广场仍在加载结果，请等页面加载完成后再采集。';
  const changedMessage = '采集期间页面结果或筛选条件发生变化，请等页面稳定后再采集。';
  const filterLabels = new Set([
    '所属行业', '类目', '流量场域', '内容类型', '内容来源', '营销目标', '题材',
    '创作者类型', '创作者报价', '创作者粉丝', '高潜笔记类型', '全部', '不限',
  ]);
  let collecting = false;

  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  const text = node => (node?.innerText || '').replace(/\s+/g, ' ').trim();
  const visible = node => Boolean(node?.getClientRects().length) && getComputedStyle(node).visibility === 'visible';
  const onSquare = () => location.pathname.replace(/\/$/, '') === pagePath;

  function readFilters(requireControls = false) {
    const tab = document.querySelector('.square-tabs-item.active h6');
    const right = document.querySelector('.search-filter-right');
    const left = document.querySelector('.search-filter-items');
    if (!visible(tab) || (requireControls && (!left || !right)) ||
        (right && !visible(right)) || (left && !visible(left))) return null;
    const values = Array.from(left?.querySelectorAll('.dropdown-trigger') || [])
      .filter(element => visible(element) && !element.classList.contains('dropdown-trigger--empty'))
      .map(text).filter(value => value && !filterLabels.has(value));
    const contentType = values.find(value => /^(图文|视频)(笔记)?$/.test(value)) || '';
    const [rankType = '', period = ''] = Array.from(right?.querySelectorAll('.dropdown-trigger') || [])
      .filter(visible).map(text);
    const keyword = document.querySelector('.square__search__container .search-content-wrapper input')?.value.trim();
    return {
      bizType: text(tab),
      contentType: contentType.replace(/笔记$/, ''),
      rankType,
      extra: [period, keyword && '关键词：' + keyword, ...values.filter(value => value !== contentType)]
        .filter(Boolean).join(' · '),
    };
  }

  function noteId(card) {
    try {
      const value = JSON.parse(card.getAttribute('data-track-impression'))?.attributes?.triggerValue;
      return typeof value === 'string' && /^[a-f\d]{24}$/i.test(value) ? value.toLowerCase() : '';
    } catch {
      return '';
    }
  }

  function readComponentNotes() {
    let entries = [];
    const receive = event => {
      try {
        const data = JSON.parse(event.detail);
        if (Array.isArray(data)) entries = data;
      } catch {}
    };
    document.addEventListener('xhs-assistant-square-data', receive);
    try {
      document.dispatchEvent(new CustomEvent('xhs-assistant-square-read'));
    } finally {
      document.removeEventListener('xhs-assistant-square-data', receive);
    }
    return new Map(entries.filter(item => item && typeof item.noteId === 'string').map(item => [item.noteId, item]));
  }

  function imageUrl(value) {
    if (typeof value !== 'string') return '';
    const url = value.trim();
    if (url.startsWith('//')) return 'https:' + url;
    return /^https?:\/\//i.test(url) ? url : '';
  }

  function readImage(img) {
    return [img.currentSrc, img.getAttribute('src'), img.dataset.src].map(imageUrl).find(Boolean) || '';
  }

  function firstImageUrl(card, selector) {
    for (const img of card.querySelectorAll(selector)) {
      const url = !img.closest('.note-avatar') && readImage(img);
      if (url) return url;
    }
    return '';
  }

  function readCover(card) {
    const image = firstImageUrl(card, '.note-covers .note-image-item img') || firstImageUrl(card, '.note-covers img');
    if (image) return image;
    const video = imageUrl(card.querySelector('.note-video-container video[poster]')?.getAttribute('poster')) ||
      firstImageUrl(card, '.note-video-container img');
    if (video) return video;
    for (const cover of card.querySelectorAll('.note-covers, .note-covers .note-image-item, .note-image-wrapper')) {
      const match = getComputedStyle(cover).backgroundImage.match(/^url\(["']?(.*?)["']?\)$/);
      const url = imageUrl(match?.[1]);
      if (url) return url;
    }
    return '';
  }

  function nativeNoteLink(value, id) {
    try {
      const url = new URL(value);
      if (url.origin === 'https://www.xiaohongshu.com' &&
          ['/explore/' + id, '/discovery/item/' + id].includes(url.pathname.toLowerCase())) return url.href;
    } catch {}
    return '';
  }

  function readNote(card, id, meta, old) {
    const item = {
      noteId: id,
      title: (typeof meta?.title === 'string' && meta.title.trim()) || old?.title || text(card.querySelector('.note-meta > span')),
      coverUrl: imageUrl(meta?.coverUrl) || old?.coverUrl || readCover(card),
      noteType: meta?.noteType === 1 || meta?.noteType === 2 ? meta.noteType : old?.noteType || null,
    };
    if (!item.noteType) {
      const icons = Array.from(card.querySelectorAll('.note-stats use'))
        .map(use => use.getAttribute('xlink:href') || use.getAttribute('href'));
      if (icons.includes('#icon-play')) item.noteType = 2;
      if (icons.includes('#icon-picture')) item.noteType = 1;
    }
    const url = nativeNoteLink(meta?.url, id) || old?.url;
    if (url) item.url = url;
    return item;
  }

  function scrollRoot(notes) {
    for (let node = notes; node; node = node.parentElement) {
      if (/^(auto|scroll|overlay)$/.test(getComputedStyle(node).overflowY) &&
          node.scrollHeight > node.clientHeight + 20) return node;
    }
    return document.scrollingElement || document.documentElement;
  }

  function pageError() {
    if (!onSquare()) return '已离开内容广场页面。';
    const messages = document.querySelectorAll(
      '.d-result, .d-message, .d-notification, [role="alert"], [role="dialog"], [aria-modal="true"]'
    );
    for (const node of messages) {
      if (!visible(node) || node.closest(cardSelector)) continue;
      const msg = text(node);
      if (/登录失效|登录已失效|登录过期|请先登录|重新登录|验证码|安全验证|安全限制|操作频繁|频繁操作|访问受限|加载失败|请求失败/.test(msg)) {
        return '内容广场提示异常：' + msg.slice(0, 120);
      }
    }
    return '';
  }

  function busy(notes) {
    return notes.getAttribute('aria-busy') === 'true' ||
      Array.from(notes.querySelectorAll('.d-spinner, [aria-busy="true"], .waterfall-container > *'))
        .some(node => visible(node) && (node.matches('.d-spinner, [aria-busy="true"]') ||
          (!node.querySelector('.waterfall-column') && node.childElementCount <= 2 &&
            /^(正在加载|加载中)[….\s]*$/.test(text(node)))));
  }

  function endOfList(notes) {
    return Array.from(notes.querySelectorAll('.waterfall-container > *')).some(node =>
      node.childElementCount <= 2 && !node.querySelector('.waterfall-column') && visible(node) &&
      /没有更多|已加载全部|到底了/.test(text(node)));
  }

  function openingSnapshot() {
    const error = pageError();
    if (error) throw new Error(error);
    const notes = document.querySelector('.square__notes');
    const filters = readFilters();
    if (!visible(notes) || !filters?.bizType || busy(notes)) throw new Error(loadingMessage);
    const cards = Array.from(notes.querySelectorAll(cardSelector));
    const empty = Array.from(notes.querySelectorAll(':scope > .d-result')).some(node =>
      visible(node) && /暂无相关内容|暂无结果|暂无数据/.test(text(node)));
    if (!cards.length && !empty) throw new Error(loadingMessage);
    return {notes, cards, ids: cards.map(noteId), filters};
  }

  function ordered(a, b) {
    return Math.round(a.top / 40) - Math.round(b.top / 40) || a.left - b.left || a.top - b.top;
  }

  async function collect(job) {
    const target = Number.isInteger(job.maxItems) && job.maxItems > 0 ? job.maxItems : 0;
    const notes = document.querySelector('.square__notes');
    let scroller = scrollRoot(notes);
    const move = top => scroller.scrollTo({top, behavior: 'instant'});
    if (scroller.scrollTop > 0) {
      move(0);
      await sleep(300);
    }
    const before = openingSnapshot();
    await sleep(400);
    const opening = openingSnapshot();
    const filters = opening.filters;
    const filterSignature = JSON.stringify(filters);
    const requireControls = Boolean(document.querySelector('.search-filter-left, .search-filter-items') &&
      document.querySelector('.search-filter-right'));
    if (before.notes !== opening.notes || filterSignature !== JSON.stringify(before.filters) ||
        before.cards.length !== opening.cards.length ||
        before.cards.some((card, i) => card !== opening.cards[i] || before.ids[i] !== opening.ids[i])) {
      throw new Error(changedMessage);
    }
    if (!opening.cards.length) {
      return {state: 'complete', filters, pageCount: 0, total: 0, items: [], message: '当前筛选条件下暂无相关内容。'};
    }

    scroller = scrollRoot(opening.notes);
    const rows = new Map();
    const invalid = new WeakSet();
    let invalidCount = 0;
    let batches = 0;
    let lastReport = 0;
    let cancelled = false;

    function guard() {
      const error = pageError();
      if (error) throw new Error(error);
      const currentFilters = readFilters(requireControls);
      if (!opening.notes.isConnected || (currentFilters && JSON.stringify(currentFilters) !== filterSignature)) {
        throw new Error(changedMessage);
      }
    }

    function scan() {
      guard();
      const cards = opening.notes.querySelectorAll(cardSelector);
      if (!cards.length && busy(opening.notes)) return;
      if (scroller === document.scrollingElement || scroller.scrollHeight <= scroller.clientHeight + 20) {
        scroller = scrollRoot(opening.notes);
      }
      const metadata = readComponentNotes();
      const prior = rows.size;
      const candidates = [];
      for (const card of cards) {
        const id = noteId(card);
        if (!id) {
          if (!invalid.has(card)) {
            invalid.add(card);
            invalidCount++;
          }
          continue;
        }
        const rect = card.getBoundingClientRect();
        candidates.push({card, id, top: rect.top + scroller.scrollTop, left: rect.left});
      }
      candidates.sort(ordered);
      for (const entry of candidates) {
        const old = rows.get(entry.id);
        if (!old && target && rows.size >= target) continue;
        rows.set(entry.id, {...entry, item: readNote(entry.card, entry.id, metadata.get(entry.id), old?.item)});
      }
      if (rows.size > prior) batches++;
    }

    function payload(reason = '') {
      const items = Array.from(rows.values()).sort(ordered).map(row => row.item);
      const notice = invalidCount ? '有 ' + invalidCount + ' 张卡片缺少有效笔记 ID，已跳过。' : '';
      const detail = [reason, notice].filter(Boolean).join(' ');
      return {
        state: detail ? (items.length ? 'partial' : 'failed') : 'complete',
        filters, pageCount: batches, total: items.length + invalidCount, items,
        ...(detail ? {reason: detail} : {}),
        ...(cancelled ? {cancelled: true} : {}),
      };
    }

    async function report(force = false) {
      if (!force && Date.now() - lastReport < 900) return;
      lastReport = Date.now();
      const count = rows.size;
      const withCover = Array.from(rows.values()).filter(row => row.item.coverUrl).length;
      const progress = await chrome.runtime.sendMessage({method: 'peer_progress', id: job.id, progress: {
        collected: count, target, batch: batches, withCover,
        message: '正在滚动采集内容广场：已获取 ' + count + (target ? ' / ' + target : '') + ' 条（含封面 ' + withCover + ' 条）…',
        ...(count ? {checkpoint: payload('保留上次进度中的已采集笔记。')} : {}),
      }});
      if (progress?.cancelled) {
        cancelled = true;
        throw new Error('已手动停止，保留已采集的 ' + count + ' 条笔记。');
      }
    }

    function viewport() {
      if (scroller === document.scrollingElement) return {top: 0, bottom: scroller.clientHeight};
      const rect = scroller.getBoundingClientRect();
      return {top: rect.top, bottom: rect.top + scroller.clientHeight};
    }

    function waitingCover() {
      const {top, bottom} = viewport();
      return Array.from(rows.values()).some(row => {
        if (row.item.coverUrl || !row.card.isConnected) return false;
        const rect = row.card.getBoundingClientRect();
        return rect.bottom > top && rect.top < bottom;
      });
    }

    async function waitForCovers() {
      const until = Date.now() + 800;
      while (waitingCover() && Date.now() < until) {
        await sleep(150);
        scan();
        await report();
      }
    }

    const bottom = () => scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 120;

    async function waitForNext() {
      const count = rows.size;
      const height = scroller.scrollHeight;
      const deadline = Date.now() + 10000;
      for (let tries = 0; tries <= 3; tries++) {
        if (tries && !busy(opening.notes)) {
          const current = scroller.scrollTop;
          move(Math.max(0, current - 120));
          await sleep(120);
          guard();
          move(current + 120);
        }
        const until = Date.now() + 1200;
        do {
          await sleep(150);
          scan();
          await report(rows.size > count);
          if (rows.size > count || scroller.scrollHeight > height + 1 || !bottom()) return true;
          if (!busy(opening.notes) && endOfList(opening.notes)) return false;
        } while (Date.now() < deadline && (Date.now() < until || busy(opening.notes)));
        if (Date.now() >= deadline && busy(opening.notes)) throw new Error('内容广场加载下一批超时。');
      }
      return false;
    }

    function targetCovered() {
      if (!target || rows.size < target) return false;
      const bottomEdge = viewport().bottom;
      return Array.from(rows.values()).every(row =>
        row.item.coverUrl || !row.card.isConnected || row.card.getBoundingClientRect().top < bottomEdge);
    }

    try {
      scan();
      await report(true);
      if (!rows.size) throw new Error('当前卡片中未提取到有效笔记 ID。');
      while (true) {
        await waitForCovers();
        if (targetCovered()) break;
        if (bottom()) {
          if (!busy(opening.notes) && endOfList(opening.notes)) break;
          if (!await waitForNext()) break;
          continue;
        }
        const prior = rows.size;
        const previousScroller = scroller;
        const previousTop = scroller.scrollTop;
        move(previousTop + Math.max(1, scroller.clientHeight * 0.65));
        await sleep(340);
        scan();
        if (prior === rows.size && previousScroller === scroller && previousTop === scroller.scrollTop && !bottom()) {
          throw new Error('内容广场页面无法继续向下滚动。');
        }
        await report(rows.size > prior);
      }

      const coverDeadline = Date.now() + 10000;
      for (const row of Array.from(rows.values()).sort(ordered)) {
        if (Date.now() >= coverDeadline) break;
        if (rows.get(row.id)?.item.coverUrl || !row.card.isConnected) continue;
        guard();
        row.card.scrollIntoView({block: 'center', behavior: 'instant'});
        const until = Math.min(coverDeadline, Date.now() + 500);
        do {
          await sleep(120);
          scan();
          await report();
        } while (!rows.get(row.id)?.item.coverUrl && Date.now() < until);
      }
      await report(true);
      return payload();
    } catch (error) {
      return payload(String(error?.message || error));
    } finally {
      if (onSquare() && scroller.isConnected) move(0);
    }
  }

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (message?.source !== 'content_square' || !onSquare()) return false;
    if (message.kind === 'peer_ping') {
      sendResponse({ready: true});
      return false;
    }
    if (message.kind !== 'peer_collect') return false;
    if (collecting) {
      sendResponse({state: 'failed', reason: '这个内容广场标签页正在采集。'});
      return false;
    }
    collecting = true;
    collect(message)
      .then(sendResponse, error => sendResponse({state: 'failed', reason: String(error?.message || error)}))
      .finally(() => { collecting = false; });
    return true;
  });
})();
