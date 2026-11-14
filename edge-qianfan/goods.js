const url = 'https://ark.xiaohongshu.com/app-datacenter/note-data/goods';
const text = node => node?.innerText?.trim() || '';
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

function exact(root, value, selector = 'button, label, span, div, td') {
  const candidates = [...root.querySelectorAll(selector)];
  return candidates.find(node => node.getClientRects().length && text(node) === value &&
    ![...node.children].some(child => text(child) === value));
}

function panel() {
  for (let node = exact(document, '笔记列表'); node; node = node.parentElement) {
    if (exact(node, '笔记信息') && exact(node, '关联商品')) return node;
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
  if (location.origin + location.pathname !== url || !exact(document, job.store)) {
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

function readPage(root) {
  const info = text(root);
  const pagination = info.match(/共\s*(\d+)\s*条[，,]\s*(\d+)\s*页/);
  const entries = [];
  const notes = [...root.querySelectorAll('a[href]')].filter(a =>
    /\/discovery\/item\/[0-9a-f]{24}/.test(a.pathname));
  for (const anchor of notes) {
    const id = anchor.pathname.split('/').pop();
    let row = anchor.parentElement;
    while (row && row !== root && !row.querySelector('a[href*="/good-data/detail/"]')) row = row.parentElement;
    if (!row || row === root || row.querySelectorAll('a[href*="/discovery/item/"]').length !== 1)
      throw Error('笔记行无法独立核验。');
    const account = text(anchor).match(/([^\n]+?)\s*ID\s*[:：]\s*(\d+)/);
    const published = text(row).match(/\b\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\b/);
    const title = text(anchor).split('\n').map(value => value.trim()).filter(Boolean)[0];
    const products = [...row.querySelectorAll('a[href*="/good-data/detail/"]')].map(a =>
      a.pathname.match(/^\/app-datacenter\/good-data\/detail\/([0-9a-f]{24})\/goods\/holder$/)?.[1]);
    if (!account || !published || !title || products.some(product => !product))
      throw Error('标题、账号、发布时间或商品 ID 无法核验。');
    entries.push({id, account_id: account[2], account_name: account[1].trim(), title,
      published_at: published[0].replace(' ', 'T'), products});
  }
  return {entries, pagination, info};
}

async function collect(job) {
  for (let count = 0; count < 20 && !panel(); count++) await pause(500);
  check(job);
  if (job.history) {
    const custom = exact(document, '自定义');
    const fields = ['开始时间', '截止时间'].map(label =>
      document.querySelector('input[placeholder="' + label + '"]'));
    if (!custom || fields.some(input => !input))
      return {actual: statDate(), reason: '无法识别千帆自定义日期控件。'};
    custom.click();
    for (const input of fields) {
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
    if (fields.some(input => input.value !== job.target))
      return {actual: statDate(), reason: '自定义单日选择尚未生效。'};
    const root = panel();
    if (!root) return {actual: statDate(), reason: '自定义日期下无法读取笔记列表。'};
    return {actual: statDate(), entries: readPage(root).entries,
      reason: '历史首屏预览。统计覆盖与历史分页仍待验收。'};
  }
  let actual = statDate();
  for (let attempt = 0; !actual && attempt < 12; attempt++) {
    await pause(250);
    actual = statDate();
  }
  if (actual !== job.target) return {actual, reason: '千帆统计日期尚未更新。'};
  const root = panel();
  if (!root) return {actual, reason: '找不到笔记列表。'};
  const diagnostics = job.diagnoseDropdown === true ? {focusIn: false} : undefined;
  if (publishScope() === '全部') await selectRecentNotes(diagnostics);
  await pause(1200);
  check(job);
  const scope = publishScope();
  const hasScope = () => publishScope() === scope && Boolean(exact(document, '全部自营账号'));
  if (!scope || statDate() !== actual || !hasScope())
    return {actual, reason: '无法核验笔记列表的发布时间和账号范围。'};
  const first = readPage(panel());
  if (!first.pagination && !first.entries.length && /暂无数据|暂无笔记/.test(first.info))
    return {actual, entries: [], verified: true, publishScope: scope, diagnostics};
  if (!first.pagination) return {actual, entries: first.entries, reason: '列表总数未核验。'};
  const total = Number(first.pagination[1]);
  const pages = Number(first.pagination[2]);
  const entries = [...first.entries];
  const ids = new Set(entries.map(entry => entry.id));
  for (let number = 2; number <= pages; number++) {
    const root = panel();
    const next = root.querySelector('[title="下一页"], [aria-label="下一页"]') ||
      [...root.querySelectorAll('input')].find(input =>
        /跳至/.test(text(input.parentElement.parentElement)));
    if (!next || next.disabled || next.getAttribute('aria-disabled') === 'true')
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
      const current = readPage(panel());
      if (current.entries.length && current.entries.every(entry => !ids.has(entry.id))) {
        fresh = current;
        break;
      }
    }
    if (!fresh || fresh.pagination?.[1] !== first.pagination[1] ||
        fresh.pagination?.[2] !== first.pagination[2] || statDate() !== actual || !hasScope())
      return {actual, entries, reason: '分页读取中断或数据范围变化。'};
    for (const entry of fresh.entries) ids.add(entry.id);
    entries.push(...fresh.entries);
  }
  if (entries.length !== total || ids.size !== total)
    return {actual, entries, reason: '分页条数和页面总数不一致。'};
  const publishedOnTarget = entries.filter(entry => entry.published_at.startsWith(job.target + 'T'));
  return {actual, entries: publishedOnTarget, verified: true, publishScope: scope, diagnostics};
}

chrome.runtime.onMessage.addListener((job, sender, send) => {
  if (sender.id !== chrome.runtime.id || !job.id) return;
  collect(job).then(send, error => send({reason: String(error)}));
  return true;
});
