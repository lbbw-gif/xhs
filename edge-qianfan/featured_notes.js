(() => {
  if (window !== window.top || window.__xhsFeaturedInstalled) return;
  window.__xhsFeaturedInstalled = true;
  const route = '/app-item/material/management';
  const drawerSelector = '.note-material-relate-drawer';
  const rowSelector = '.note-list tbody.d-table__body tr';
  const noteIdPattern = /^[a-f0-9]{24}$/i;
  const categories = ['商品笔记', '普通笔记'];
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  const text = el => (el?.innerText || '').trim();
  const visible = el => Boolean(el?.getClientRects().length) && getComputedStyle(el).visibility === 'visible';
  const all = (root, selector) => [...root.querySelectorAll(selector)].filter(visible);
  const exact = (root, selector, label) => all(root, selector).find(el => text(el) === label);
  const action = (root, label) => exact(root, 'button, a, .d-link', label);
  const activeDrawer = () => all(document, drawerSelector)[0];
  const correctPage = () => location.origin === 'https://ark.xiaohongshu.com' && location.pathname === route;
  let running = false;
  let manualInteraction = false;

  class Stop extends Error {}
  class UnsafePage extends Error {}

  function guard() {
    if (!correctPage() || manualInteraction) throw new UnsafePage('工作标签页已离开目标页面或发生手动操作。');
    const auth = all(document, '[role="dialog"], .d-modal, .d-result').some(node =>
      /登录已失效|登录过期|请先登录|重新登录|安全验证|验证码/.test(text(node)));
    if (auth) throw new UnsafePage('千帆要求重新登录或验证。');
  }

  async function waitFor(read, message, timeout = 10000) {
    const deadline = Date.now() + timeout;
    do {
      guard();
      const value = read();
      if (value) return value;
      await sleep(120);
    } while (Date.now() < deadline);
    throw new Error(message);
  }

  function pagination(root, excludeDrawer = false) {
    const pagers = all(root, '.d-pagination').filter(node => !excludeDrawer || !node.closest(drawerSelector));
    if (pagers.length > 1) throw new Error('无法唯一定位分页控件。');
    const pager = pagers[0];
    if (!pager) return {number: 1, total: null, next: null, previous: null};
    const pages = all(pager, '.d-pagination-page');
    const selected = pages.find(el => el.classList.contains('--color-primary') || el.getAttribute('aria-current') === 'page');
    const number = Number(text(selected?.querySelector('.d-pagination-page-content')) || text(selected));
    const enabled = node => node && !node.classList.contains('disabled') && node.getAttribute('aria-disabled') !== 'true';
    const totalText = text(pager.querySelector('.d-pagination-total'));
    const total = /共\s*(\d+)\s*条/.exec(totalText);
    if (!number || pages.length < 3) throw new Error('分页位置无法识别。');
    return {number, total: total ? Number(total[1]) : null,
      next: enabled(pages.at(-1)) ? pages.at(-1) : null,
      previous: enabled(pages[0]) ? pages[0] : null};
  }

  function products() {
    const actions = all(document, 'tbody tr').filter(row => action(row, '管理精选笔记'));
    return actions.map(row => {
      const detail = row.querySelector('.product-info-cell') || row.cells[0];
      const id = /商品ID\s*[:：]\s*([a-f0-9]{24})\b/i.exec(text(detail))?.[1]?.toLowerCase();
      if (!id) throw new UnsafePage('精选笔记列表中的商品缺少可核对的 ID。');
      const associated = /已关联\s*[:：]\s*(\d+)\s*篇/.exec(text(row.cells[1]));
      return {id, title: text(detail.querySelector('.product-title')), open: action(row, '管理精选笔记'),
        minimumSelected: associated ? Number(associated[1]) : 0};
    });
  }

  function listState() {
    const entries = products();
    const pager = pagination(document, true);
    if (!entries.length && pager.total !== 0 && !all(document, '.d-table-empty, .d-empty, .d-result').some(
      node => !node.closest(drawerSelector) && /暂无数据|暂无商品/.test(text(node)) &&
        all(document, 'th').some(th => text(th) === '笔记关联状态'))) return null;
    return {...pager, entries, signature: entries.map(entry => entry.id).join(',')};
  }

  async function setup() {
    const heading = await waitFor(() => exact(document, 'h6.d-tabs-header-label, [role="tab"]', '精选笔记'),
      '未找到千帆「精选笔记」标签，请检查登录状态。');
    heading.click();
    await waitFor(listState, '精选笔记商品列表未就绪。');
    const reset = action(document, '重置');
    if (!reset) throw new UnsafePage('无法确认全店商品的筛选范围。');
    reset.click();
    await sleep(350);
    const search = all(document, 'input').find(input => input.placeholder.includes('商品名称/ID'));
    const scope = reset.parentElement?.parentElement;
    const selectors = scope ? all(scope, '.d-select-content') : [];
    if (search?.value.trim() || selectors.some(node => /^(?:已关联|未关联)(?:笔记)?$/.test(text(node)))) {
      throw new UnsafePage('商品列表仍带筛选条件，未开始操作。');
    }
    await waitFor(listState, '重置后未读到精选笔记商品列表。');
  }

  async function changeList(state, direction) {
    const button = state[direction];
    if (!button) throw new Error('没有可用的商品列表分页。');
    button.click();
    return waitFor(() => {
      const next = listState();
      return next && next.number !== state.number && next.signature !== state.signature && next;
    }, '未能确认商品列表已经切换页。');
  }

  async function moveList(page) {
    let state = await waitFor(listState, '商品列表未就绪。');
    while (state.number !== page) {
      state = await changeList(state, page < state.number ? 'previous' : 'next');
    }
    return state;
  }

  async function allProducts(tick) {
    const found = new Map();
    let state = await moveList(1);
    const total = state.total;
    while (true) {
      await tick('正在扫描全店商品…', {products: found.size});
      for (const product of state.entries) {
        if (!found.has(product.id)) found.set(product.id, {id: product.id, title: product.title, page: state.number});
      }
      if (!state.next) break;
      state = await changeList(state, 'next');
    }
    if (total !== null && found.size !== total) {
      throw new UnsafePage('商品列表总数与扫描到的商品 ID 数不一致，请重新运行。');
    }
    return [...found.values()];
  }

  function inspect() {
    let state;
    function receive(event) {
      try { state = JSON.parse(event.detail); } catch {}
    }
    document.addEventListener('xhs-featured-state', receive);
    try { document.dispatchEvent(new CustomEvent('xhs-featured-inspect')); }
    finally { document.removeEventListener('xhs-featured-state', receive); }
    return state;
  }

  function panelFor(product, drawer) {
    guard();
    if (activeDrawer() !== drawer) return null;
    const state = inspect();
    if (!state?.productId) return null;
    if (state.productId !== product.id) throw new UnsafePage('精选笔记面板的商品 ID 已变化。');
    const right = drawer.querySelector('.selected-list');
    if (!right || !Array.isArray(state.selected)) return null;
    const heading = text(right.querySelector('h6'));
    const count = /^已关联的笔记\s*[（(]\s*(\d+)\s*[）)]$/.exec(heading);
    const items = all(right, '.selected-list-item');
    const selected = new Set(state.selected.filter(id => noteIdPattern.test(id || '')));
    if (count) {
      if (selected.size !== Number(count[1]) || items.length !== selected.size) return null;
    } else if (heading !== '已关联的笔记' || state.selected.length || items.length ||
        !exact(right, 'div, span, p, h6', '暂无关联笔记') ||
        all(right, '.d-spin, .d-spinner, [aria-busy="true"]').length) {
      return null;
    }
    return {state, selected};
  }

  async function openProduct(product) {
    guard();
    if (activeDrawer()) throw new UnsafePage('无法确认上一个商品面板已经关闭。');
    let state = await moveList(product.page);
    let entry = state.entries.find(item => item.id === product.id);
    if (!entry) {
      state = await moveList(1);
      while (!entry) {
        entry = state.entries.find(item => item.id === product.id);
        if (entry || !state.next) break;
        state = await changeList(state, 'next');
      }
    }
    if (!entry) throw new Error('当前商品已不在精选笔记列表。');
    guard();
    if (!entry.open.isConnected || !products().some(item => item.id === product.id && item.open === entry.open)) {
      throw new UnsafePage('打开面板前商品行发生变化。');
    }
    entry.open.click();
    const drawer = await waitFor(activeDrawer, '设置精选笔记面板没有打开。');
    await selectCategory(product, drawer, categories[0]);
    const initial = await candidateState(product, drawer, categories[0], {minimumSelected: entry.minimumSelected});
    return {drawer, initial};
  }

  function categoryActive(drawer, category) {
    return Boolean(exact(drawer, '.d-segment-item.active', category));
  }

  async function selectCategory(product, drawer, category) {
    if (categoryActive(drawer, category)) return;
    const control = await waitFor(() => exact(drawer, '.d-segment-item', category), '未找到「' + category + '」分类。');
    const previous = panelFor(product, drawer)?.state;
    control.click();
    await candidateState(product, drawer, category, {previous});
  }

  function candidateState(product, drawer, category, {minimumSelected = 0, previous} = {}) {
    return waitFor(() => {
      const panel = panelFor(product, drawer);
      if (!panel || panel.selected.size < minimumSelected || !categoryActive(drawer, category)) return null;
      const list = drawer.querySelector('.note-list');
      if (!list || all(list, '.d-spin, .d-spinner, [aria-busy="true"]').length) return null;
      const {state} = panel;
      const domRows = [...drawer.querySelectorAll(rowSelector)];
      const listText = text(list.querySelector('.note-list-table') || list);
      const empty = listText.includes('暂无' + category) || listText.includes('暂无数据');
      if (state.loading || (!state.notes?.length && !empty && !domRows.some(row => row.querySelector('input[type="checkbox"]')))) return null;
      if (previous && !empty && state.revision === previous.revision &&
          state.notes?.join(',') === previous.notes?.join(',')) return null;
      const rows = domRows.flatMap((row, index) => {
        const checkbox = row.querySelector('input[type="checkbox"]');
        if (!checkbox || !visible(row)) return [];
        return [{row, checkbox, id: state.rows?.[index] || '', title: text(row.querySelector('.title-link-text'))}];
      });
      return {...panel, rows, list, empty};
    }, '无法完整核对' + category + '或原有关联。');
  }

  async function closeDrawer(drawer) {
    if (!drawer || !activeDrawer()) return;
    if (activeDrawer() !== drawer) throw new UnsafePage('无法安全关闭已变化的商品面板。');
    const cancel = action(drawer, '取消');
    if (!cancel || cancel.disabled) throw new UnsafePage('无法安全退出当前商品面板。');
    cancel.click();
    try {
      await waitFor(() => !activeDrawer(), '取消后面板仍然打开。', 4000);
    } catch (error) {
      throw new UnsafePage(error.message);
    }
  }

  function scrollNotes(list) {
    return [...list.querySelectorAll('.d-table__content, .note-list-table')].find(node =>
      /auto|scroll/.test(getComputedStyle(node).overflowY) && node.clientHeight);
  }

  async function changeNotePage(product, drawer, category, state, dir) {
    const page = pagination(state.list);
    const previous = (state.state.notes || []).join(',');
    page[dir].click();
    return waitFor(asyncCandidate, '候选笔记翻页后未确认新页。');

    function asyncCandidate() {
      const panel = panelFor(product, drawer);
      return panel && categoryActive(drawer, category) && pagination(state.list).number !== page.number && !panel.state.loading &&
        ((panel.state.notes || []).join(',') !== previous);
    }
  }

  async function walkNotes(product, drawer, category, tick, visit) {
    let state = await candidateState(product, drawer, category);
    while (pagination(state.list).previous) {
      await tick();
      await changeNotePage(product, drawer, category, state, 'previous');
      state = await candidateState(product, drawer, category);
    }
    while (true) {
      const scroller = scrollNotes(state.list);
      if (scroller) scroller.scrollTop = 0;
      let quiet = 0;
      const page = pagination(state.list);
      while (true) {
        await tick();
        state = await candidateState(product, drawer, category);
        const ids = state.state.notes?.length ? state.state.notes : state.rows.map(row => row.id);
        const signature = ids.join(',');
        const position = scroller?.scrollTop || 0;
        if (await visit(state, ids, page.number) === false) return;
        if (!scroller || scroller.scrollTop + scroller.clientHeight + 2 >= scroller.scrollHeight) {
          if (!scroller || ++quiet >= 3) break;
          await sleep(420);
          const updated = await candidateState(product, drawer, category);
          if ((updated.state.notes || []).join(',') !== signature ||
              scroller.scrollTop + scroller.clientHeight + 2 < scroller.scrollHeight) quiet = 0;
        } else {
          quiet = 0;
          scroller.scrollTop = position + Math.max(1, Math.floor(scroller.clientHeight * 0.75));
          await sleep(180);
          if (scroller.scrollTop === position) throw new Error('候选笔记列表无法继续滚动。');
        }
      }
      const livePage = pagination(state.list);
      if (!livePage.next) return;
      await changeNotePage(product, drawer, category, state, 'next');
      state = await candidateState(product, drawer, category);
    }
  }

  const contains = (actual, wanted) => [...wanted].every(id => actual.has(id));
  const same = (actual, wanted) => actual.size === wanted.size && contains(actual, wanted);
  const limitNotice = () => all(document, '.d-message, .d-notification, [role="alert"], .d-toast')
    .map(text).find(message => /最多|上限|数量已满|名额已满/.test(message));

  function confirmation() {
    const dialogs = all(document, '.d-popconfirm');
    if (!dialogs.length) return null;
    const dialog = dialogs[0];
    if (dialogs.length !== 1 || text(dialog.querySelector('.d-popconfirm-header')) !== '确定设置为精选笔记' ||
        !text(dialog).includes('设置后该笔记将在商品详情页作为「精选笔记」展示。')) {
      throw new UnsafePage('千帆显示了未识别的确认提示，需要人工复核。');
    }
    return dialog;
  }

  async function supplementCategory(product, drawer, category, tick, before, wanted, blocked, capped) {
    const candidates = new Map();
    const ambiguous = new Set();
    const unknown = new Map();
    const warn = message => blocked.push(category + '：' + message);
    await walkNotes(product, drawer, category, tick, (_state, ids, page) => {
      const perPage = new Map();
      unknown.set(page, Math.max(unknown.get(page) || 0, ids.filter(id => !noteIdPattern.test(id || '')).length));
      for (const id of ids) {
        if (!noteIdPattern.test(id || '')) continue;
        perPage.set(id, (perPage.get(id) || 0) + 1);
        const existing = candidates.get(id);
        if (existing && existing !== page) ambiguous.add(id);
        else if (!existing) candidates.set(id, page);
      }
      for (const [id, count] of perPage) if (count > 1) ambiguous.add(id);
    });
    const missing = id => !before.has(id) && !wanted.has(id);
    const remaining = new Set([...candidates.keys()].filter(id => missing(id) && !ambiguous.has(id)));
    const ambiguousCount = [...unknown.values()].reduce((sum, count) => sum + count, 0) +
      [...ambiguous].filter(missing).length;
    if (ambiguousCount) warn('有 ' + ambiguousCount + ' 篇候选身份不明确');

    if (capped) {
      if (remaining.size) warn('已达精选上限，还有 ' + remaining.size + ' 篇未补选');
      return {hasCandidates: candidates.size > 0, capped};
    }
    if (remaining.size) await walkNotes(product, drawer, category, tick, async initial => {
      let state = initial;
      let row;
      while ((row = state.rows.find(entry => remaining.has(entry.id)))) {
        await tick();
        const live = panelFor(product, drawer);
        const expected = new Set([...before, ...wanted]);
        if (!live || !same(live.selected, expected) || !categoryActive(drawer, category)) {
          throw new Error('原有关联或本次勾选发生变化，取消本件。');
        }
        const index = [...drawer.querySelectorAll(rowSelector)].indexOf(row.row);
        if (live.state.rows?.[index] !== row.id || !row.checkbox.isConnected) {
          throw new Error('待补选笔记的行已变化，取消本件。');
        }
        remaining.delete(row.id);
        if (row.checkbox.checked || row.checkbox.disabled ||
            row.checkbox.closest('.d-checkbox')?.classList.contains('disabled')) {
          warn(row.title + '：当前不可补选');
          continue;
        }
        const control = row.checkbox.closest('.d-checkbox') || row.checkbox;
        control.click();
        try {
          await waitFor(() => panelFor(product, drawer)?.selected.has(row.id), '勾选未生效。', 1200);
          wanted.add(row.id);
        } catch (error) {
          if (error instanceof UnsafePage) throw error;
          const cap = limitNotice();
          warn(row.title + '：' + (cap || error.message));
          if (cap) {
            capped = true;
            return false;
          }
        }
        state = await candidateState(product, drawer, category);
      }
      return remaining.size > 0;
    });
    if (remaining.size) warn('还有 ' + remaining.size + ' 篇未处理');
    return {hasCandidates: candidates.size > 0, capped};
  }

  async function process(product, tick, report, prior) {
    let drawer;
    let intent = prior;
    let before;
    let submitted = false;
    let savePrompt;
    let keepDrawer = false;
    let beforeCount = 0;
    let recovered = 0;
    const blocked = [];
    const result = (status, reason = '', added_count = 0) => ({
      product_id: product.id, title: product.title, status, reason, before_count: beforeCount, added_count,
      ...(status === 'review' && intent ? {intent} : {}),
    });

    try {
      const opened = await openProduct(product);
      drawer = opened.drawer;
      before = opened.initial.selected;
      beforeCount = before.size;
      if (prior?.wanted?.length) {
        if (!contains(before, prior.before || [])) {
          return result('review', '上次提交前的原有精选未全部保留，请人工复核。');
        }
        recovered = prior.wanted.filter(id => before.has(id)).length;
        intent = undefined;
      }
      const wanted = new Set();
      let hasCandidates = false;
      let capped = false;
      for (const category of categories) {
        await tick();
        await selectCategory(product, drawer, category);
        const expected = new Set([...before, ...wanted]);
        if (!same((await candidateState(product, drawer, category)).selected, expected)) {
          throw new Error('切换到「' + category + '」后关联项发生变化，取消本件。');
        }
        const scanned = await supplementCategory(product, drawer, category, tick, before, wanted, blocked, capped);
        hasCandidates ||= scanned.hasCandidates;
        capped ||= scanned.capped;
      }
      const recoveredText = recovered ? '上轮待复核中已查实 ' + recovered + ' 篇。' : '';
      if (!wanted.size) {
        if (blocked.length) return result('partial', blocked.join('；') + '。' + recoveredText);
        return result(hasCandidates ? 'selected' : 'empty', recoveredText);
      }

      await tick('正在核对待保存笔记…', {}, true);
      const expected = new Set([...before, ...wanted]);
      const verifyDraft = () => {
        const live = panelFor(product, drawer);
        if (!live || !same(live.selected, expected) || !categoryActive(drawer, categories.at(-1))) {
          throw new Error('保存前核对发现关联项变化，已取消本件。');
        }
      };
      verifyDraft();
      const save = action(drawer, '确定操作');
      if (!save || save.disabled) throw new Error('保存按钮当前不可用。');
      intent = {before: [...before], wanted: [...wanted]};
      const ticket = await report('intent', {...result('pending'), intent});
      if (ticket.cancelled) throw new Stop('已停止。');
      if (!ticket.accepted) throw new UnsafePage('未能持久保存提交意图。');
      verifyDraft();
      if (!save.isConnected || save !== action(drawer, '确定操作') || save.disabled) {
        throw new Error('保存按钮已变化，取消本件。');
      }
      submitted = true;
      save.click();
      savePrompt = await waitFor(() => !activeDrawer() ? true : confirmation(), '千帆没有返回保存响应。');
      if (savePrompt !== true) {
        submitted = false;
        await tick('千帆正在等待确认…', {}, true);
        verifyDraft();
        const confirm = action(savePrompt, '确定');
        if (confirmation() !== savePrompt || !confirm || confirm.disabled) {
          throw new UnsafePage('无法安全确认本次商品精选设置。');
        }
        submitted = true;
        confirm.click();
      }
      await waitFor(() => !activeDrawer(), '保存后面板未关闭，需复核线上结果。');
      drawer = null;
      const reopened = await openProduct(product);
      drawer = reopened.drawer;
      const readback = reopened.initial.selected;
      if (!contains(readback, before)) return result('review', '保存读回时原有精选不完整，请复核。');
      const added = [...wanted].filter(id => readback.has(id)).length;
      if (readback.size !== beforeCount + added) blocked.push('保存期间线上出现其他关联变化');
      if (added < wanted.size) blocked.push('有 ' + (wanted.size - added) + ' 篇提交后未生效');
      return result(blocked.length ? 'partial' : 'added', blocked.join('；') + recoveredText, added);
    } catch (error) {
      if (error instanceof Stop || error instanceof UnsafePage) {
        keepDrawer = error instanceof UnsafePage;
        if (intent && submitted) await report('outcome', result('review', error.message));
        if (error instanceof Stop && savePrompt instanceof Element && !submitted) {
          const cancel = action(savePrompt, '取消');
          if (!cancel) throw new UnsafePage('无法安全关闭千帆确认提示。');
          cancel.click();
          await waitFor(() => !visible(savePrompt), '取消后确认提示未关闭。');
          await report('outcome', result('partial', '已停止，本件尚未提交。'));
        }
        throw error;
      }
      return result('review', error.message);
    } finally {
      if (!keepDrawer && correctPage() && !manualInteraction) {
        // openProduct may fail after opening a drawer but before returning it.
        const live = activeDrawer();
        if (live && !drawer && inspect()?.productId !== product.id) throw new UnsafePage('不能确认当前产品面板，整轮暂停。');
        if (live) await closeDrawer(drawer || live);
      }
    }
  }

  async function run(job) {
    const report = (phase, event) => chrome.runtime.sendMessage({method: 'featured_' + phase, id: job.id, event});
    let last = 0;
    let total = 0;
    let message = '正在加载精选笔记工作页…';
    async function tick(next = message, patch = {}, force = false) {
      guard();
      message = next;
      if (!force && Date.now() - last < 700) return;
      const reply = await report('heartbeat', {message, products: total, ...patch});
      last = Date.now();
      if (reply?.cancelled) throw new Stop('已停止。');
      if (!reply?.accepted) throw new UnsafePage('已与桌面助手断开连接。');
    }

    try {
      await tick(message, {}, true);
      await setup();
      const entries = await allProducts(tick);
      total = entries.length;
      const known = new Set(job.known || []);
      const priority = new Set(job.priority || []);
      const score = entry => (priority.has(entry.id) || !known.has(entry.id)) ? 0 : 1;
      entries.sort((a, b) => score(a) - score(b));
      for (const [index, product] of entries.entries()) {
        await tick('正在检查 ' + (index + 1) + ' / ' + total + '：' + (product.title || product.id), {}, true);
        const outcome = await process(product, tick, report, job.recovery?.[product.id]);
        const receipt = await report('outcome', outcome);
        if (!receipt?.accepted) throw new UnsafePage('无法记录本件核对结果。');
        if (receipt.cancelled) throw new Stop('已停止。');
      }
      return {status: 'done', products: total};
    } catch (error) {
      return {status: error instanceof Stop ? 'stopped' : 'failed', reason: String(error?.message || error), products: total};
    }
  }

  chrome.runtime.onMessage.addListener((job, sender, reply) => {
    if (!correctPage()) return false;
    if (job?.kind === 'featured_ping') {
      reply({ready: true});
      return false;
    }
    if (job?.kind !== 'featured_notes' || running) return false;
    const onInput = event => { if (event.isTrusted) manualInteraction = true; };
    running = true;
    manualInteraction = false;
    document.addEventListener('pointerdown', onInput, true);
    document.addEventListener('keydown', onInput, true);
    run(job).then(reply).finally(() => {
      running = false;
      document.removeEventListener('pointerdown', onInput, true);
      document.removeEventListener('keydown', onInput, true);
    });
    return true;
  });
})();
