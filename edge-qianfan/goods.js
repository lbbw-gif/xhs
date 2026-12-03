const url = 'https://ark.xiaohongshu.com/app-datacenter/note-data/goods';
const normalUrl = 'https://ark.xiaohongshu.com/app-datacenter/note-data/normal';
const text = node => node?.innerText?.trim() || '';
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const emptyList = /暂无(?:相关)?数据|暂无(?:普通|商品)?笔记/;

function exact(root, value, selector = 'button, label, span, div, td') {
  const candidates = [...root.querySelectorAll(selector)];
  return candidates.find(node => node.getClientRects().length && text(node) === value &&
    ![...node.children].some(child => text(child) === value));
}

function panel(normal = false) {
  for (const heading of normal ? ['普通笔记列表'] : ['商品笔记列表', '笔记列表']) {
    const label = exact(document, heading);
    for (let node = label; node; node = node.parentElement) {
      if (exact(node, '笔记信息') && exact(node, normal ? '发布时间' : '关联商品')) return node;
      if (normal && node.matches('.note-list') && emptyList.test(text(node))) return node;
    }
  }
  return null;
}

function listPublishFilter(root) {
  if (!root) return null;
  const filters = [...root.querySelectorAll('div, label, button, [role="combobox"]')].filter(node =>
    /^发布时间\s*(全部|近1日)$/.test(text(node)) &&
    ![...node.children].some(child => /^发布时间\s*(全部|近1日)$/.test(text(child))));
  return filters.length === 1 ? filters[0] : null;
}

function publishScope() {
  return text(listPublishFilter(panel())).match(/^发布时间\s*(全部|近1日)$/)?.[1];
}

async function selectRecentNotes(diagnostics) {
  const wrapper = listPublishFilter(panel())?.closest('.d-select-wrapper');
  if (!wrapper) return;
  let focusIn = false;
  function recordFocus() {
    focusIn = true;
  }
  wrapper.addEventListener('focusin', recordFocus, {once: true});
  wrapper.focus();
  wrapper.removeEventListener('focusin', recordFocus);
  if (diagnostics) {
    diagnostics.focusIn = focusIn;
    diagnostics.activeElement = document.activeElement === wrapper;
    diagnostics.documentFocused = document.hasFocus();
    diagnostics.visibility = document.visibilityState;
  }
  if (!focusIn && !document.hasFocus() && document.activeElement === wrapper) {
    wrapper.dispatchEvent(new FocusEvent('focusin', {bubbles: true, composed: true}));
  }
  for (let attempt = 0; attempt < 12; attempt++) {
    const options = [...document.querySelectorAll('.d-option-name')].filter(node =>
      text(node) === '近1日' && node.getClientRects().length && getComputedStyle(node).visibility === 'visible');
    if (diagnostics) diagnostics.visibleOptions = options.length;
    if (options.length > 1) break;
    if (options.length === 1) {
      options[0].click();
      return;
    }
    await pause(150);
  }
  wrapper.blur();
}

function check(job) {
  if (location.origin + location.pathname !== (job.normal ? normalUrl : url) || !exact(document, job.store)) {
    throw Error('店铺不符或登录失效。');
  }
}

function statDate() {
  let node = [...document.querySelectorAll('label, span, div, p')].find(element =>
    /^统计时间\s*[:：]?$/.test(text(element)));
  while (node && node !== document.body) {
    const dates = [...new Set(text(node).match(/\b\d{4}-\d{2}-\d{2}\b/g) || [])];
    if (dates.length === 1) return dates[0];
    if (dates.length > 1) break;
    node = node.parentElement;
  }
  return '';
}

async function waitForNoteList(target, normal) {
  let actual;
  let root;
  for (let attempt = 0; attempt <= 50; attempt++) {
    actual = statDate();
    root = panel(normal);
    if (actual === target && root) break;
    if (attempt < 50) await pause(500);
  }
  return {actual, root};
}

function calendarDay(target) {
  const [year, month, day] = target.split('-').map(Number);
  const choices = [...document.querySelectorAll('.calendar-dayCell')].filter(cell => {
    if (!cell.getClientRects().length || text(cell) !== String(day)) return false;
    const heading = cell.parentElement?.parentElement?.parentElement?.parentElement?.firstElementChild;
    const label = text(heading).match(/^(\d{4})\s*年\s*(\d{1,2})\s*月/);
    return Number(label?.[1]) === year && Number(label?.[2]) === month;
  });
  return choices.length === 1 ? choices[0] : null;
}

const notePath = /^\/discovery\/item\/([0-9a-f]{24})\/?$/;
const publicationTime = /\b\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\b/;

function noteGrids(root) {
  return [...root.querySelectorAll('.d-table')].filter(table =>
    table.getClientRects().length && [...table.children].some(cell =>
      cell.classList.contains('d-th') && text(cell) === '笔记信息'));
}

function parseNoteInfo(lines, noteId) {
  const noteLabel = lines.findIndex(line => /^笔记\s*ID\s*[:：]\s*[0-9a-f]{24}$/i.test(line)
    && line.toLowerCase().endsWith(noteId.toLowerCase()));
  if (noteLabel >= 2) {
    return {title: lines[0], account_name: lines[noteLabel - 1]};
  }
  if (noteLabel === 1) {
    const candidate = lines[0];
    if (candidate && !/^(笔记|商品|账号)\s*ID\s*[:：]/i.test(candidate)) {
      return {title: '', account_name: candidate};
    }
  }

  const extractName = line => {
    const name = /^(.+?)\s*ID\s*[:：]/.exec(line)?.[1].trim();
    return name && !/^(笔记|商品|账号)$/.test(name) ? name : '';
  };
  const names = lines.slice(1).map(extractName).filter(Boolean);
  if (names.length === 1) return {title: lines[0] || '', account_name: names[0]};
  if (!names.length && lines.length === 1) {
    const only = extractName(lines[0]);
    if (only) return {title: '', account_name: only};
  }
  throw Error('无法唯一核验发布账号昵称。');
}
function readPage(root, target, normal = false) {
  if (!root) throw Error('笔记列表在采集中消失。');
  const info = text(root);
  const pagination = info.match(/共\s*(\d+)\s*条[，,]\s*(\d+)\s*页/);
  const entries = [];
  const grids = noteGrids(root);
  if (grids.length > 1) throw Error('无法唯一定位笔记表格。');
  const grid = grids[0];
  if (normal && !grid && !emptyList.test(info)) throw Error('无法定位普通笔记表格。');
  const column = label => [...(grid?.children || [])].find(item =>
    item.classList.contains('d-th') && text(item) === label)?.style.gridColumnStart;
  const notes = [...(grid || root).querySelectorAll('a[href]')].filter(a =>
    notePath.test(a.pathname) && a.getClientRects().length);
  const ids = new Set();
  if (normal && grid && [...grid.children].filter(item => item.classList.contains('d-td') &&
      item.style.gridColumnStart === column('笔记信息')).length !== notes.length)
    throw Error('普通笔记列表存在无法核验的笔记 ID。');
  for (const anchor of notes) {
    const id = anchor.pathname.match(notePath)[1];
    if (ids.has(id)) throw Error('笔记列表包含重复笔记。');
    ids.add(id);
    let published;
    let productLinks = [];
    if (grid) {
      const cell = anchor.closest('.d-td');
      const row = cell?.style.gridRowStart;
      const cells = [...grid.children].filter(item =>
        item.classList.contains('d-td') && item.style.gridRowStart === row);
      const timeColumn = column('发布时间');
      const times = cells.filter(item => item.style.gridColumnStart === timeColumn);
      if (cell?.parentElement !== grid || !/^\d+$/.test(row || '') ||
          cell.style.gridColumnStart !== column('笔记信息') || !timeColumn ||
          times.length !== 1 ||
          cells.flatMap(item => [...item.querySelectorAll('a[href]')])
            .filter(link => notePath.test(link.pathname) && link.getClientRects().length).length !== 1)
        throw Error('笔记行无法独立核验。');
      published = text(times[0]).match(publicationTime);
      if (!normal) {
        const goods = cells.filter(item => item.style.gridColumnStart === column('关联商品'));
        if (goods.length !== 1) throw Error('笔记行无法独立核验。');
        productLinks = goods[0].querySelectorAll('a[href*="/good-data/detail/"]');
      }
    } else {
      let row = anchor.parentElement;
      while (row && row !== root && !row.querySelector('a[href*="/good-data/detail/"]')) row = row.parentElement;
      if (!row || row === root || row.querySelectorAll('a[href*="/discovery/item/"]').length !== 1)
        throw Error('笔记行无法独立核验。');
      published = text(row).match(publicationTime);
      productLinks = row.querySelectorAll('a[href*="/good-data/detail/"]');
    }
    if (!published) throw Error('发布时间无法核验。');
    if (target && !published[0].startsWith(target + ' ')) continue;
    const lines = text(anchor).split('\n').map(value => value.trim()).filter(Boolean);
    const products = [...productLinks].map(a =>
      a.pathname.match(/^\/app-datacenter\/good-data\/detail\/([0-9a-f]{24})\/goods\/holder$/)?.[1]);
    if (!lines.length || (!normal && !products.length) || products.some(product => !product))
      throw Error('标题、发布时间或商品 ID 无法核验。');
    const {title, account_name} = parseNoteInfo(lines, id);
    entries.push({id, account_name, title,
      published_at: published[0].replace(/\s+/, 'T'), products, ...(normal ? {kind: 'blue_link'} : {})});
  }
  return {entries, pagination, info, ids: [...ids], rowCount: ids.size};
}

function paginationNextControl(root) {
  const visible = element => Boolean(element.getClientRects().length);
  const explicit = [...root.querySelectorAll('[title="下一页"], [aria-label="下一页"]')].find(visible);
  if (explicit) return explicit;
  const pager = [...root.querySelectorAll('.d-pagination')].find(visible);
  if (pager) {
    const pages = [...pager.querySelectorAll('.d-pagination-page')].filter(visible);
    const tail = pages.length >= 2 ? pages[pages.length - 1] : null;
    if (tail && !tail.querySelector('.d-pagination-page-content') && tail.querySelector('svg')) {
      return tail;
    }
    const gotoInput = [...pager.querySelectorAll('.d-pagination-goto input')].find(visible);
    if (gotoInput) return gotoInput;
  }
  return [...root.querySelectorAll('.d-pagination-goto input')].find(visible) ||
    [...root.querySelectorAll('input')].find(input =>
      visible(input) && /跳至/.test(text(input.parentElement?.parentElement)));
}

function isControlDisabled(control) {
  return !control || Boolean(control.disabled) ||
    control.getAttribute('aria-disabled') === 'true' ||
    ['disabled', 'is-disabled', 'd-disabled', 'd-pagination-page-disabled']
      .some(name => control.classList.contains(name));
}

async function collect(job) {
  const normal = job.normal === true;
  if (job.history) {
    for (let count = 0; count < 20 && !panel(normal); count++) await pause(500);
    check(job);
    const custom = exact(document, '自定义');
    if (!custom) return {actual: statDate(), reason: '无法识别千帆自定义日期控件。'};
    custom.click();
    for (let attempt = 0; !calendarDay(job.target) && attempt < 4; attempt++) await pause(150);
    const start = calendarDay(job.target);
    if (start) {
      start.click();
      await pause(150);
      calendarDay(job.target)?.click();
    }
    const fields = ['开始时间', '截止时间'].map(label =>
      document.querySelector('input[placeholder="' + label + '"]'));
    if (!start && fields.some(input => !input))
      return {actual: statDate(), reason: '无法识别千帆自定义日期控件。'};
    for (const input of start ? [] : fields) {
      if (input.readOnly || input.disabled)
        return {actual: statDate(), reason: '自定义日期选择器需要真实页面适配。'};
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, job.target);
      input.dispatchEvent(new Event('input', {bubbles: true}));
      input.dispatchEvent(new Event('change', {bubbles: true}));
      input.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}));
      input.blur();
      await pause(500);
    }
    check(job);
    if (!start && fields.some(input => input.value !== job.target))
      return {actual: statDate(), reason: '自定义单日选择尚未生效。'};
    for (let attempt = 0; statDate() !== job.target && attempt < 12; attempt++) await pause(250);
    if (statDate() !== job.target)
      return {actual: statDate(), reason: '千帆统计日期未切换到指定日期。'};
    await pause(1200);
    check(job);
    const root = panel(normal);
    if (!root) return {actual: statDate(), reason: '自定义日期下无法读取笔记列表。'};
    const actual = statDate();
    if (actual !== job.target || !exact(document, '全部自营账号'))
      return {actual, reason: '历史预览的统计日期或账号范围无法核验。'};
    if (!job.includeNormal) {
      const page = readPage(root, job.target);
      const complete = page.pagination
        ? Number(page.pagination[1]) === page.rowCount && Number(page.pagination[2]) === 1
        : page.rowCount === 0 && emptyList.test(page.info);
      if (!complete) return {actual, entries: page.entries, reason: '历史首屏预览，列表总数或分页尚未核验。'};
      return {actual, entries: page.entries, reason: `历史预览：${job.target} 发布 ${page.entries.length} 篇商品笔记。`};
    }
  }
  const {actual, root} = await waitForNoteList(job.target, normal);
  check(job);
  if (actual !== job.target) return {actual, reason: '千帆统计日期尚未更新。'};
  if (!root) return {actual, reason: '统计日期已更新，但等候笔记列表加载超时。'};
  const diagnostics = job.diagnoseDropdown === true ? {focusIn: false} : undefined;
  if (!normal && !job.history && publishScope() === '全部') await selectRecentNotes(diagnostics);
  await pause(1200);
  check(job);
  const scope = normal ? undefined : publishScope();
  const hasScope = () => (normal || publishScope() === scope) && Boolean(exact(document, '全部自营账号')) &&
    !document.querySelector('input[placeholder="请输入笔记标题关键词/笔记ID"]')?.value.trim();
  if ((!normal && !job.history && !scope) || statDate() !== actual || !hasScope())
    return {actual, reason: '无法核验笔记列表的发布时间和账号范围。'};
  const first = readPage(panel(normal), job.target, normal);
  if (!first.pagination && !first.rowCount && emptyList.test(first.info))
    return {actual, entries: [], verified: true, publishScope: scope, diagnostics};
  if (!first.pagination) return {actual, entries: first.entries, reason: '列表总数未核验。'};
  const total = Number(first.pagination[1]);
  const pages = Number(first.pagination[2]);
  const entries = [...first.entries];
  const ids = new Set(first.ids);
  for (let number = 2; number <= pages; number++) {
    const root = panel(normal);
    const next = root && paginationNextControl(root);
    if (isControlDisabled(next))
      return {actual, entries, reason: '找不到可用的分页控件。'};
    if (next.tagName === 'INPUT') {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(next, String(number));
      next.dispatchEvent(new Event('input', {bubbles: true}));
      next.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}));
    } else {
      next.click();
    }
    let fresh;
    for (let retry = 0; retry < 16; retry++) {
      await pause(350);
      check(job);
      const list = panel(normal);
      if (!list) continue;
      const current = readPage(list, job.target, normal);
      if (current.ids.length && current.ids.every(id => !ids.has(id))) {
        fresh = current;
        break;
      }
    }
    if (!fresh || fresh.pagination?.[1] !== first.pagination[1] ||
        fresh.pagination?.[2] !== first.pagination[2] || statDate() !== actual || !hasScope())
      return {actual, entries, reason: '分页读取中断或数据范围变化。'};
    for (const id of fresh.ids) ids.add(id);
    entries.push(...fresh.entries);
  }
  if (ids.size !== total)
    return {actual, entries, reason: '分页条数和页面总数不一致。'};
  check(job);
  if (statDate() !== actual || !hasScope()) return {actual, entries, reason: '采集期间数据范围变化。'};
  return {actual, entries, verified: true, publishScope: scope, diagnostics};
}

chrome.runtime.onMessage.addListener((job, sender, send) => {
  if (sender.id !== chrome.runtime.id || !job.id) return;
  collect(job).then(send, error => send({reason: String(error)}));
  return true;
});
