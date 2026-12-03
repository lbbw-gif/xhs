const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const FAST_TEST = typeof __AD_FAST_TEST__ !== 'undefined' && Boolean(__AD_FAST_TEST__);
const STEP_DELAY = FAST_TEST ? 60 : 550;
const SECTION_DELAY = FAST_TEST ? 80 : 750;
const clean = value => String(value || '').replace(/\s+/g, ' ').trim();
const compact = value => String(value || '').replace(/\s+/g, '');
const textOf = node => clean(node?.innerText ?? node?.textContent ?? '');

function normalizeDeliveryMode(value) {
  const c = compact(value).toLowerCase();
  if (c === '托管plus') return '托管plus';
  if (c === '托管') return '托管';
  if (['全域推广', '全域', 'r2', '简单投', '全站推广'].includes(c)) return '全域推广';
  return '';
}

function normalizeApiDeliveryMode(value) {
  const text = normalizeDeliveryMode(value);
  if (text) return text;
  const num = Number(value);
  if (num === 3) return '托管plus';
  if (num === 2) return '托管';
  return '';
}

function sameNumericValue(actual, expected) {
  const a = clean(actual);
  const b = clean(expected);
  if (a === b) return true;
  const na = Number(a);
  const nb = Number(b);
  return Number.isFinite(na) && Number.isFinite(nb) && a !== '' && b !== '' && na === nb;
}

function visible(node) {
  if (!node || !node.getClientRects) return false;
  if (!node.getClientRects().length) return false;
  const style = typeof getComputedStyle === 'function' ? getComputedStyle(node) : null;
  if (style && (style.display === 'none' || style.visibility === 'hidden')) return false;
  return true;
}

function isDisabled(node) {
  if (!node) return true;
  if (node.disabled) return true;
  if (node.getAttribute?.('aria-disabled') === 'true') return true;
  const cls = String(node.className || '');
  return /\bdisabled\b|\bd-disabled\b/.test(cls);
}

async function waitFor(fn, timeoutMs = 10000, stepMs = 200) {
  const effectiveTimeout = FAST_TEST ? Math.min(timeoutMs, 350) : timeoutMs;
  const effectiveStep = FAST_TEST ? Math.min(stepMs, 25) : stepMs;
  const deadline = Date.now() + effectiveTimeout;
  while (Date.now() <= deadline) {
    const value = fn();
    if (value) return value;
    await pause(effectiveStep);
  }
  return null;
}

function setInputValue(input, value) {
  const proto = input.tagName === 'TEXTAREA'
    ? HTMLTextAreaElement.prototype
    : HTMLInputElement.prototype;
  const descriptor = Object.getOwnPropertyDescriptor(proto, 'value');
  if (descriptor?.set) {
    descriptor.set.call(input, value);
  } else {
    input.value = value;
  }
  input.dispatchEvent(new Event('input', {bubbles: true}));
  input.dispatchEvent(new Event('change', {bubbles: true}));
}

function exactLeaves(root, label) {
  return [...root.querySelectorAll('*')].filter(node =>
    visible(node) && textOf(node) === label &&
    ![...node.children].some(child => textOf(child) === label));
}

function findButton(root, label, {allowPrefix = false} = {}) {
  const candidates = [...root.querySelectorAll('button, .d-button, [role="button"], a, span, div')]
    .filter(node => {
      if (!visible(node)) return false;
      const t = textOf(node);
      if (!t) return false;
      if (t === label) {
        return ![...node.children].some(child => visible(child) && textOf(child) === label);
      }
      if (allowPrefix && t.startsWith(label + ' ')) {
        if (label === '托管' && compact(t).toLowerCase().includes('plus')) return false;
        return node.tagName === 'BUTTON' || node.classList?.contains('d-button') || node.getAttribute?.('role') === 'button';
      }
      return false;
    });
  if (!candidates.length) return null;
  const exact = candidates.find(node => textOf(node) === label && (node.tagName === 'BUTTON' || node.classList?.contains('d-button')));
  return exact || candidates[0];
}

function isOptionSelected(node) {
  if (!node) return false;
  const container = node.closest?.('.d-button, button, [role="button"], label, .d-radio, [role="radio"], [class*="radio-button"], [class*="radio-item"]');
  const targets = [container, node].filter(Boolean);
  for (const el of targets) {
    const inputs = [...(el.querySelectorAll?.('input[type="checkbox"], input[type="radio"]') || [])];
    if (inputs.length === 1) return Boolean(inputs[0].checked);
  }
  for (const el of targets) {
    for (const attr of ['aria-checked', 'aria-selected', 'aria-pressed']) {
      const val = el.getAttribute?.(attr);
      if (val === 'true') return true;
      if (val === 'false') return false;
    }
  }
  for (const el of targets) {
    const cls = String(el.className || '');
    if (/\b(?:inactive|unselected|unchecked)\b/.test(cls)) continue;
    if (/(?:^|[\s_-])(?:active|selected|checked)(?:$|[\s_-])/.test(cls)) return true;
  }
  return false;
}

function revealElement(node, {block = 'center', inline = 'nearest', focus = false, force = false} = {}) {
  if (!node) return false;
  let scrolled = false;
  if (typeof node.scrollIntoView === 'function') {
    let needScroll = force;
    if (!needScroll) {
      if (typeof node.getBoundingClientRect === 'function' && typeof window !== 'undefined' && window.innerHeight > 0) {
        const rect = node.getBoundingClientRect();
        const topMargin = Math.min(96, Math.floor(window.innerHeight * 0.12));
        const bottomMargin = Math.min(128, Math.floor(window.innerHeight * 0.18));
        const inVert = rect.height > 0 && rect.top >= topMargin && rect.bottom <= window.innerHeight - bottomMargin;
        const inHoriz = !(window.innerWidth > 0) || (rect.left >= 0 && rect.right <= window.innerWidth);
        needScroll = !inVert || !inHoriz;
      } else {
        needScroll = true;
      }
    }
    if (needScroll) {
      try {
        node.scrollIntoView({behavior: FAST_TEST ? 'auto' : 'smooth', block, inline});
        scrolled = true;
      } catch {
        try {
          node.scrollIntoView(true);
          scrolled = true;
        } catch {
          // Ignore scroll errors in minimal DOM stubs.
        }
      }
    }
  }
  if (focus && typeof node.focus === 'function') {
    try {
      node.focus({preventScroll: true});
    } catch {
      try {
        node.focus();
      } catch {
        // Ignore focus errors in minimal DOM stubs.
      }
    }
  }
  return scrolled;
}

function triggerClick(node) {
  const target = node?.closest?.('button, .d-button, [role="button"], label, .d-radio, [role="radio"], a') || node;
  if (!target) return;
  const fire = el => {
    try {
      if (typeof MouseEvent === 'function') {
        el.dispatchEvent(new MouseEvent('mousedown', {bubbles: true, cancelable: true, view: typeof window !== 'undefined' ? window : undefined}));
        el.dispatchEvent(new MouseEvent('mouseup', {bubbles: true, cancelable: true, view: typeof window !== 'undefined' ? window : undefined}));
      }
    } catch {
      // Ignore synthetic MouseEvent construction errors in isolated test harnesses.
    }
    el.click();
  };
  fire(target);
}

async function confirmModalIfAny(timeoutMs = 1500, labels = ['确认切换', '确认修改', '确定']) {
  const compactLabels = new Set(labels.map(compact));
  const findTarget = () => {
    const dialogs = [...document.querySelectorAll('[role="dialog"], .d-modal, [class*="modal"], [class*="dialog"]')]
      .filter(visible);
    for (const dialog of dialogs) {
      for (const label of labels) {
        const btn = findButton(dialog, label);
        if (btn && !isDisabled(btn)) return btn;
      }
      const anyMatch = [...dialog.querySelectorAll('button, .d-button, [role="button"], span, div')]
        .filter(node => visible(node) && !isDisabled(node) && compactLabels.has(compact(textOf(node))) &&
          ![...node.children].some(child => visible(child) && compactLabels.has(compact(textOf(child)))));
      if (anyMatch.length) return anyMatch[anyMatch.length - 1];
    }
    const buttons = [...document.querySelectorAll('button, .d-button, [role="button"]')].filter(visible);
    const direct = buttons.find(btn => !isDisabled(btn) && compactLabels.has(compact(textOf(btn))));
    if (direct) return direct;
    const leaves = [...document.querySelectorAll('span, div, a')].filter(node =>
      visible(node) && !isDisabled(node) && compactLabels.has(compact(textOf(node))) &&
      ![...node.children].some(child => visible(child) && compactLabels.has(compact(textOf(child)))));
    return leaves.length ? leaves[leaves.length - 1] : null;
  };

  const ok = await waitFor(findTarget, timeoutMs, 120);
  if (!ok) return false;

  await pause(180);
  for (let attempt = 0; attempt < 3; attempt++) {
    const current = findTarget();
    if (!current) return true;
    triggerClick(current);
    await pause(350);
    if (!findTarget()) return true;
    // Fallback: click inner leaf directly in case listener is bound on inner element
    if (current !== (current.closest?.('button, .d-button, [role="button"], a') || current)) {
      current.click();
      await pause(350);
      if (!findTarget()) return true;
    }
  }
  return !findTarget();
}

function findFormByHeading(heading) {
  for (const form of document.querySelectorAll('form')) {
    if (!visible(form)) continue;
    const title = form.querySelector('h5, h4, h3');
    if (title && textOf(title) === heading) return form;
  }
  return null;
}

function findSectionByHeading(heading) {
  const form = findFormByHeading(heading);
  if (form) return form;
  const headings = [...document.querySelectorAll('h5, h4, h3')].filter(el => visible(el) && textOf(el) === heading);
  for (const h of headings) {
    let box = h.parentElement;
    while (box && box !== document.body && !box.querySelector('input, button, .d-checkbox')) {
      box = box.parentElement;
    }
    if (box && box !== document.body) return box;
  }
  return null;
}

function findRowContainer(root, label) {
  const leaves = exactLeaves(root, label);
  for (const leaf of leaves) {
    let node = leaf.parentElement;
    for (let depth = 0; depth < 5 && node && node !== root; depth++) {
      if (node.querySelector('button, .d-button, input, textarea, .d-checkbox')) {
        return node;
      }
      node = node.parentElement;
    }
  }
  return null;
}

async function selectRowOption(root, rowLabel, optionLabel, {allowPrefix = false, confirm = false, optional = false, verify = false} = {}) {
  const row = findRowContainer(root, rowLabel);
  if (!row) {
    if (optional) return false;
    throw Error(`找不到「${rowLabel}」设置行。`);
  }
  const target = findButton(row, optionLabel, {allowPrefix});
  if (!target) {
    if (optional) return false;
    throw Error(`在「${rowLabel}」下找不到选项「${optionLabel}」。`);
  }
  if (isDisabled(target)) {
    if (optional) return false;
    throw Error(`「${rowLabel}」的选项「${optionLabel}」当前不可选。`);
  }
  if (!isOptionSelected(target)) {
    triggerClick(target);
    if (confirm) await confirmModalIfAny(1500);
    await pause(STEP_DELAY);
  }
  if (verify) {
    let refreshedRow = findRowContainer(root, rowLabel) || row;
    let refreshedTarget = findButton(refreshedRow, optionLabel, {allowPrefix}) || target;
    if (!isOptionSelected(refreshedTarget)) {
      // Retry once directly on inner leaf / radio input in case outer wrapper didn't handle click
      const radio = refreshedTarget.closest?.('label, .d-radio, [role="radio"]')?.querySelector?.('input[type="radio"], input[type="checkbox"]');
      if (radio) radio.click();
      else refreshedTarget.click();
      if (confirm) await confirmModalIfAny(1500);
      await pause(STEP_DELAY);
      refreshedRow = findRowContainer(root, rowLabel) || row;
      refreshedTarget = findButton(refreshedRow, optionLabel, {allowPrefix}) || target;
    }
    if (!isOptionSelected(refreshedTarget)) {
      const container = refreshedTarget.closest?.('.d-button, button, label, .d-radio, [role="radio"]') || refreshedTarget;
      throw Error(`「${rowLabel}」未能确认选中「${optionLabel}」（${container.tagName}.${String(container.className || '')}）。`);
    }
  }
  return true;
}

function isSwitchChecked(el) {
  if (!el) return false;
  if (el.tagName === 'INPUT') return Boolean(el.checked);
  const innerInput = el.querySelector?.('input[type="checkbox"]');
  if (innerInput) return Boolean(innerInput.checked);
  if (el.getAttribute?.('aria-checked') === 'true') return true;
  if (el.getAttribute?.('aria-checked') === 'false') return false;
  const cls = String(el.className || '');
  if (/\bunchecked\b|\binactive\b/.test(cls)) return false;
  return /\bchecked\b|\bd-switch-checked\b|\bd-switch-on\b|\bactive\b|\bselected\b|\bis-checked\b|--checked/.test(cls);
}

function makeControlPair(el) {
  if (!el) return null;
  if (el.tagName === 'INPUT') {
    const clickable = el.closest?.('.d-switch, [role="switch"], .d-checkbox, label')
      || el.closest?.('[class*="checkbox"], [class*="switch"]')
      || el;
    return {control: el, clickable, readChecked: () => Boolean(el.checked)};
  }
  const innerInput = el.querySelector?.('input[type="checkbox"]');
  return {
    control: innerInput || el,
    clickable: el,
    readChecked: () => (innerInput ? Boolean(innerInput.checked) : isSwitchChecked(el)),
  };
}

function collectControlsIn(container) {
  const switches = [...container.querySelectorAll('[role="switch"], .d-switch, [class*="switch"]')]
    .filter(el => visible(el) && !el.querySelector('[role="switch"], .d-switch'));
  if (switches.length) return switches;
  return [...container.querySelectorAll('input[type="checkbox"]')];
}

function findCheckboxPairNear(root, labelText) {
  let leaves = exactLeaves(root, labelText);
  if (!leaves.length) {
    leaves = [...root.querySelectorAll('*')].filter(node => {
      if (!visible(node)) return false;
      const t = textOf(node);
      if (!t.startsWith(labelText) || t.length > labelText.length + 12) return false;
      return ![...node.children].some(child => visible(child) && textOf(child).startsWith(labelText));
    });
  }
  for (const leaf of leaves) {
    // 1) Ancestor container holding exactly 1 checkbox or switch
    let node = leaf;
    for (let depth = 0; depth < 5 && node && node !== root; depth++) {
      const switches = [...node.querySelectorAll('[role="switch"], .d-switch, [class*="switch"]')]
        .filter(el => visible(el) && !el.querySelector('[role="switch"], .d-switch'));
      if (switches.length === 1) return makeControlPair(switches[0]);
      const inputs = [...node.querySelectorAll('input[type="checkbox"]')];
      if (inputs.length === 1) return makeControlPair(inputs[0]);
      node = node.parentElement;
    }

    // 2) CSS Grid .d-table row (sibling .d-td cells sharing the same gridRowStart)
    const td = leaf.closest?.('.d-td');
    const grid = td?.parentElement;
    const rowStart = td?.style?.gridRowStart;
    if (td && grid && rowStart) {
      const rowCells = [...grid.children].filter(
        c => c.classList?.contains('d-td') && c.style?.gridRowStart === rowStart
      );
      const rowControls = rowCells.flatMap(cell => collectControlsIn(cell));
      if (rowControls.length === 1) return makeControlPair(rowControls[0]);
    }

    // 3) Native <tr> row
    const tr = leaf.closest?.('tr');
    if (tr) {
      const rowControls = collectControlsIn(tr);
      if (rowControls.length === 1) return makeControlPair(rowControls[0]);
    }

    // 4) Visual geometry fallback: switch/checkbox aligned on the same horizontal line (left of label)
    if (typeof leaf.getBoundingClientRect === 'function') {
      const lr = leaf.getBoundingClientRect();
      if (lr && lr.height > 0) {
        const lcy = lr.top + lr.height / 2;
        const candidates = collectControlsIn(root)
          .map(ctrl => {
            const box = ctrl.tagName === 'INPUT'
              ? (ctrl.closest?.('.d-switch, [role="switch"], .d-checkbox, label') || ctrl)
              : ctrl;
            const r = typeof box.getBoundingClientRect === 'function' ? box.getBoundingClientRect() : null;
            if (!r || (!r.width && !r.height)) return null;
            const cy = r.top + r.height / 2;
            const dy = Math.abs(cy - lcy);
            const dx = lr.left - r.right;
            return dy <= 28 && dx >= -12 && dx <= 320 ? {ctrl, dy, dx: Math.abs(dx)} : null;
          })
          .filter(Boolean)
          .sort((a, b) => (a.dy - b.dy) || (a.dx - b.dx));
        if (candidates.length) return makeControlPair(candidates[0].ctrl);
      }
    }
  }
  return null;
}

async function setCheckboxByLabel(root, labelText, desired, {optional = false} = {}) {
  const pair = findCheckboxPairNear(root, labelText);
  if (!pair) {
    if (optional) return false;
    throw Error(`找不到开关「${labelText}」。`);
  }
  const want = Boolean(desired);
  if (isDisabled(pair.control) || isDisabled(pair.clickable)) {
    if (pair.readChecked() === want || optional) return pair.readChecked() === want;
    throw Error(`开关「${labelText}」当前不可修改，无法设为${want ? '开启' : '关闭'}。`);
  }
  if (pair.readChecked() !== want) {
    triggerClick(pair.clickable);
    await pause(STEP_DELAY);
  }
  if (pair.readChecked() !== want) {
    if (optional) return false;
    throw Error(`开关「${labelText}」未能确认切换为${want ? '开启' : '关闭'}。`);
  }
  return true;
}

function findVisibleOverlay(titleText, mustContainText) {
  const headings = [...document.querySelectorAll('h6, h5, h4, [class*="header"], [class*="title"]')]
    .filter(el => visible(el) && textOf(el) === titleText);
  for (const heading of headings) {
    let node = heading.parentElement;
    while (node && node !== document.body) {
      const t = textOf(node);
      if (t.includes(mustContainText) && (node.className?.includes?.('drawer') || node.className?.includes?.('modal') || node.getAttribute?.('role') === 'dialog' || node.parentElement === document.body)) {
        return node;
      }
      node = node.parentElement;
    }
  }
  // Fallback: smallest visible container holding both titleText and mustContainText
  for (const heading of headings) {
    let node = heading.parentElement;
    while (node && node !== document.body) {
      if (textOf(node).includes(mustContainText)) return node;
      node = node.parentElement;
    }
  }
  return null;
}

async function ensureStandardMode() {
  const ready = await waitFor(() =>
    document.body && (textOf(document.body).includes('新建标准推广') || textOf(document.body).includes('标准推广')),
    15000, 250);
  if (!ready) {
    throw Error('乘风新建推广页面未加载完成，请检查 Edge 登录状态。');
  }
  const findBasic = () => findFormByHeading('基础信息') || findSectionByHeading('基础信息');
  if (!textOf(document.body).includes('新建标准推广') || !findBasic()) {
    const alreadyOpen = await confirmModalIfAny(300, ['确认切换']);
    if (!alreadyOpen) {
      const tab = findButton(document, '标准推广');
      if (!tab) throw Error('找不到「标准推广」切换入口。');
      triggerClick(tab);
      await pause(250);
      await confirmModalIfAny(4000, ['确认切换', '确定']);
    }
    const switched = await waitFor(() => findBasic(), 10000, 200);
    if (!switched) {
      const stillModal = textOf(document.body).includes('切换投放方式');
      const hint = stillModal ? '（切换确认弹窗未能点掉）' : '（已切换但未找到基础信息表单）';
      throw Error(`未能切换到「标准推广」表单${hint}。`);
    }
  }
  const basic = await waitFor(() => findBasic(), 8000, 200);
  if (!basic) throw Error('找不到「基础信息」表单。');
  return basic;
}

function dispatchEnter(input) {
  const opts = {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true, composed: true};
  input.dispatchEvent(new KeyboardEvent('keydown', opts));
  input.dispatchEvent(new KeyboardEvent('keypress', opts));
  input.dispatchEvent(new KeyboardEvent('keyup', opts));
}

async function fillBatchNoteIds(modal, noteIds) {
  const textarea = modal.querySelector('textarea');
  if (textarea && visible(textarea)) {
    textarea.focus?.();
    setInputValue(textarea, noteIds.join('\n'));
    await pause(STEP_DELAY);
    return;
  }

  const getRowInputs = () =>
    [...modal.querySelectorAll('input[type="text"], input:not([type])')].filter(visible);

  const firstInput = getRowInputs()[0];
  if (!firstInput) {
    throw Error('「批量添加」弹窗中找不到笔记 ID 输入框。');
  }

  const tryPaste = async () => {
    const target = getRowInputs()[0];
    if (!target) return false;
    target.focus?.();
    setInputValue(target, '');
    await pause(120);
    const payload = noteIds.join('\n');
    try {
      const dt = typeof DataTransfer === 'function' ? new DataTransfer() : null;
      if (dt) dt.setData('text/plain', payload);
      const evt = typeof ClipboardEvent === 'function'
        ? new ClipboardEvent('paste', {bubbles: true, cancelable: true, clipboardData: dt || undefined})
        : new Event('paste', {bubbles: true, cancelable: true});
      if (!evt.clipboardData) {
        Object.defineProperty(evt, 'clipboardData', {
          value: {getData: type => (type === 'text/plain' || type === 'text' ? payload : '')},
        });
      }
      target.dispatchEvent(evt);
    } catch {
      return false;
    }
    const splitOk = await waitFor(() => {
      const vals = getRowInputs().map(el => clean(el.value)).filter(Boolean);
      return vals.length === noteIds.length && noteIds.every(id => vals.includes(id));
    }, 2000, 150);
    return Boolean(splitOk);
  };

  let pasted = false;
  for (let i = 0; i < noteIds.length; i++) {
    const nid = noteIds[i];
    const inputs = getRowInputs();
    const rowInput = inputs[i] || inputs[inputs.length - 1];
    if (!rowInput) throw Error(`「批量添加」弹窗第 ${i + 1} 行输入框未出现。`);
    rowInput.focus?.();
    setInputValue(rowInput, nid);
    await pause(180);
    if (i < noteIds.length - 1) {
      const beforeCount = getRowInputs().length;
      dispatchEnter(rowInput);
      const addedRow = await waitFor(() => getRowInputs().length > beforeCount, 1200, 120);
      if (!addedRow) {
        // Fallback: some batch inputs only split multiple lines on clipboard paste.
        if (await tryPaste()) {
          pasted = true;
          break;
        }
        throw Error(`「批量添加」输入第 ${i + 1} 条笔记 ID 后回车未新增下一行输入框。`);
      }
    }
  }

  if (!pasted) {
    await pause(STEP_DELAY);
  }
  const actualValues = getRowInputs().map(el => clean(el.value)).filter(Boolean);
  if (actualValues.length !== noteIds.length || !noteIds.every(id => actualValues.includes(id))) {
    throw Error(`「批量添加」笔记 ID 逐行填写校验失败：期望 ${noteIds.length} 行，实际 ${actualValues.length} 行。`);
  }
}

async function addProducts(items, {expectNewContentSection = true, requireContentForm = true} = {}) {
  const goodsForm = findFormByHeading('选择商品');
  if (!goodsForm) throw Error('找不到「选择商品」区块。');
  const openBtn = findButton(goodsForm, '添加商品');
  if (!openBtn) throw Error('找不到「添加商品」按钮。');
  triggerClick(openBtn);

  const drawer = await waitFor(
    () => {
      const el = document.querySelector('.good-select-drawer');
      return (el && visible(el) ? el : null) || findVisibleOverlay('添加商品', '确认添加');
    },
    8000, 200);
  if (!drawer) throw Error('「添加商品」抽屉未能打开。');

  const findProductRow = pid => {
    const rows = [...drawer.querySelectorAll('tr, .d-tr, [class*="row"], [class*="item"]')]
      .filter(el => visible(el) && textOf(el).includes(pid) && el.querySelector('input[type="checkbox"]'));
    return rows.length ? rows[rows.length - 1] : null;
  };

  const added = [];
  for (const item of items) {
    const pid = item.product_id;
    const searchInput = drawer.querySelector('input[placeholder*="搜索商品ID"], input[placeholder*="商品ID"], input[type="search"], input[type="text"]');
    if (!searchInput) throw Error('「添加商品」抽屉中找不到商品 ID 搜索框。');
    searchInput.focus?.();
    setInputValue(searchInput, pid);
    await pause(220);
    dispatchEnter(searchInput);

    let row = await waitFor(() => findProductRow(pid), 2500, 200);
    if (!row) {
      const box = searchInput.closest?.('.d-input, .d-input-wrapper, [class*="input"], [class*="search"]') || searchInput.parentElement;
      const searchIcon = box?.querySelector?.('.d-icon, [class*="search"], svg, button');
      if (searchIcon && searchIcon !== searchInput && visible(searchIcon)) {
        triggerClick(searchIcon);
      }
      searchInput.focus?.();
      dispatchEnter(searchInput);
      row = await waitFor(() => findProductRow(pid), 6000, 200);
    }
    if (!row) throw Error(`在乘风商品列表中未找到商品 ID：${pid}`);

    const input = row.querySelector('input[type="checkbox"]');
    const wrapper = input?.closest('.d-checkbox, label, [class*="checkbox"]') || input;
    if (!input.checked) {
      if (isDisabled(input) || isDisabled(wrapper)) {
        throw Error(`商品 ${pid} 当前不可选（可能已在全域推广中、已下架或0库存）。`);
      }
      triggerClick(wrapper);
      await pause(STEP_DELAY);
    }
    if (!input.checked) throw Error(`勾选商品 ${pid} 失败。`);
    added.push(pid);
  }

  const confirmBtn = findButton(drawer, '确认添加');
  if (!confirmBtn || isDisabled(confirmBtn)) throw Error('「添加商品」抽屉中的「确认添加」不可点击。');
  triggerClick(confirmBtn);

  const isAttached = el => {
    let cur = el;
    while (cur) {
      if (cur === document.body) return true;
      cur = cur.parentElement;
    }
    return false;
  };
  const drawerClosed = await waitFor(
    () => !findVisibleOverlay('添加商品', '确认添加') && (!isAttached(drawer) || !visible(drawer)),
    8000,
    200,
  );
  if (!drawerClosed) throw Error('「添加商品」抽屉点击确认后未能关闭。');

  if (!expectNewContentSection || !requireContentForm) {
    const goodsUpdated = await waitFor(
      () => added.every(pid => textOf(findFormByHeading('选择商品') || goodsForm).includes(pid)),
      4000,
      200,
    );
    if (!goodsUpdated) {
      throw Error(`已点击「确认添加」，但「选择商品」区块未出现新增商品（${added.join('、')}），已中止以防误改。`);
    }
  }
  if (!requireContentForm) {
    await pause(SECTION_DELAY);
    return {contentForm: null, added};
  }
  const contentForm = await waitFor(() => findFormByHeading('投放内容'), expectNewContentSection ? 10000 : 4000, 250);
  if (!contentForm) throw Error('添加商品后未出现「投放内容」区块。');
  await pause(SECTION_DELAY);
  return {contentForm, added};
}

async function addNotesForProducts(
  contentForm,
  items,
  smartNotes,
  {touchSmartNotes = true, selectProductInDrawer = null, containerHeading = '投放内容'} = {},
) {
  const beforeContentText = textOf(findFormByHeading(containerHeading) || contentForm);
  if (touchSmartNotes) {
    await setCheckboxByLabel(contentForm, '智能优选账户笔记', Boolean(smartNotes), {optional: true});
  }
  const openBtn = findButton(contentForm, '添加笔记');
  if (!openBtn) throw Error('找不到「添加笔记」按钮。');
  triggerClick(openBtn);

  const drawer = await waitFor(() => findVisibleOverlay('添加笔记', 'ID批量添加'), 10000, 200);
  if (!drawer) throw Error('「添加笔记」抽屉未能打开。');
  await pause(SECTION_DELAY);

  const shouldSelectProduct = selectProductInDrawer !== null ? Boolean(selectProductInDrawer) : items.length > 1;
  const rawReports = [];
  for (const item of items) {
    const pid = item.product_id;
    if (shouldSelectProduct) {
      const candidates = [...drawer.querySelectorAll('div, li, button, span, p')].filter(
        el => visible(el) && textOf(el).includes(pid) &&
          ![...el.children].some(child => visible(child) && textOf(child).includes(pid))
      );
      const productCard = candidates[0];
      if (!productCard) throw Error(`在「添加笔记」左侧列表中找不到商品 ${pid}。`);
      triggerClick(productCard);
      await pause(SECTION_DELAY);
    }

    const batchBtn = findButton(drawer, 'ID批量添加');
    if (!batchBtn) throw Error('「添加笔记」抽屉中找不到「ID批量添加」按钮。');
    triggerClick(batchBtn);

    const modal = await waitFor(() => findVisibleOverlay('批量添加', '已选择笔记 ID'), 8000, 200);
    if (!modal) throw Error('「批量添加」笔记弹窗未能打开。');
    await pause(STEP_DELAY);

    await fillBatchNoteIds(modal, item.note_ids);

    const searchBtn = findButton(modal, '搜索');
    if (!searchBtn) throw Error('「批量添加」弹窗中找不到「搜索」按钮。');
    triggerClick(searchBtn);

    const confirmBatch = await waitFor(() => {
      const btn = findButton(modal, '确认添加');
      if (btn && !isDisabled(btn)) return btn;
      const body = textOf(modal);
      if (/个ID搜索失败/.test(body) && /\b0\s*项/.test(body)) return 'EMPTY';
      if (/未找到|无匹配|共\s*0\s*项/.test(body) && !body.includes('请先在左侧输入')) return 'EMPTY';
      return null;
    }, 10000, 250);

    if (!confirmBatch || confirmBatch === 'EMPTY') {
      throw Error(`商品 ${pid} 的关联笔记 ID 在千帆批量搜索中未命中可投笔记。`);
    }

    const modalText = textOf(modal);
    const failedMatch = modalText.match(/(\d+)\s*个\s*ID\s*搜索失败/);
    const hitMatch = modalText.match(/共\s*(\d+)\s*项/);
    rawReports.push({
      product_id: pid,
      note_ids: [...item.note_ids],
      modalFailedCount: failedMatch ? Number(failedMatch[1]) : null,
      modalHitCount: hitMatch ? Number(hitMatch[1]) : null,
      modalHasFailBanner: /搜索失败/.test(modalText),
      modalMentioned: item.note_ids.filter(nid => modalText.includes(nid)),
    });

    await pause(STEP_DELAY);
    triggerClick(confirmBatch);
    const batchClosed = await waitFor(() => !findVisibleOverlay('批量添加', '已选择笔记 ID'), 8000, 200);
    if (!batchClosed) throw Error('「批量添加」弹窗点击确认后未能关闭。');
    await pause(SECTION_DELAY);
  }

  const confirmDrawer = findButton(drawer, '确认添加');
  if (!confirmDrawer || isDisabled(confirmDrawer)) throw Error('「添加笔记」抽屉的「确认添加」不可点击。');
  triggerClick(confirmDrawer);
  const drawerClosed = await waitFor(() => !findVisibleOverlay('添加笔记', 'ID批量添加'), 10000, 200);
  if (!drawerClosed) throw Error('「添加笔记」抽屉点击确认后未能关闭。');
  await pause(SECTION_DELAY);

  const liveContentText = textOf(findFormByHeading(containerHeading) || contentForm);
  const noteReport = rawReports.map(({product_id, note_ids, modalFailedCount, modalHitCount, modalHasFailBanner, modalMentioned}) => {
    let matched = [];
    let missing = [];
    let matchedCount = 0;
    let missingCount = 0;
    const domMatched = note_ids.filter(nid => liveContentText.includes(nid) && !beforeContentText.includes(nid));

    if (modalFailedCount === 0 || (modalHitCount !== null && modalHitCount >= note_ids.length && (modalFailedCount === null || modalFailedCount === 0))) {
      matched = [...note_ids];
      matchedCount = note_ids.length;
    } else if (domMatched.length > 0) {
      matched = domMatched;
      matchedCount = modalHitCount !== null ? Math.max(domMatched.length, Math.min(note_ids.length, modalHitCount)) : domMatched.length;
      missingCount = modalFailedCount !== null ? modalFailedCount : Math.max(0, note_ids.length - matchedCount);
      if (note_ids.length - domMatched.length === missingCount) {
        missing = note_ids.filter(nid => !domMatched.includes(nid));
      }
    } else if (modalMentioned.length > 0) {
      if (
        modalFailedCount !== null &&
        modalFailedCount > 0 &&
        modalHasFailBanner &&
        modalMentioned.length === modalFailedCount &&
        (modalHitCount === null || modalMentioned.length !== modalHitCount)
      ) {
        missing = [...modalMentioned];
        matched = note_ids.filter(nid => !modalMentioned.includes(nid));
        missingCount = missing.length;
        matchedCount = matched.length;
      } else if (modalHitCount === null || modalMentioned.length === modalHitCount) {
        matched = modalMentioned;
        missing = note_ids.filter(nid => !modalMentioned.includes(nid));
        matchedCount = matched.length;
        missingCount = missing.length;
      } else if (modalFailedCount !== null) {
        missingCount = modalFailedCount;
        matchedCount = Math.max(0, note_ids.length - modalFailedCount);
      } else {
        matchedCount = Math.min(note_ids.length, modalHitCount);
        missingCount = Math.max(0, note_ids.length - matchedCount);
      }
    } else if (modalFailedCount !== null) {
      missingCount = modalFailedCount;
      matchedCount = Math.max(0, note_ids.length - modalFailedCount);
    } else if (modalHitCount !== null) {
      matchedCount = Math.min(note_ids.length, modalHitCount);
      missingCount = Math.max(0, note_ids.length - matchedCount);
    } else {
      matched = [...note_ids];
      matchedCount = note_ids.length;
    }

    return {
      product_id,
      requested: note_ids.length,
      matched,
      missing,
      matched_count: matchedCount,
      missing_count: missingCount,
    };
  });
  return noteReport;
}

function findBudgetInput(form, excludedInput = null) {
  const inputSelector = 'input[type="text"], input[type="number"], input[type="tel"], input:not([type])';
  const labelLeaf = exactLeaves(form, '日预算')[0];
  const roiRow = findRowContainer(form, '目标整体投入产出比');
  const roiInputs = new Set(roiRow ? [...roiRow.querySelectorAll(inputSelector)] : []);
  const pickVisible = container => {
    if (!container) return null;
    const inputs = [...container.querySelectorAll(inputSelector)].filter(el => {
      if (!visible(el) || el === excludedInput) return false;
      if (labelLeaf && typeof labelLeaf.compareDocumentPosition === 'function') {
        return Boolean(labelLeaf.compareDocumentPosition(el) & 4);
      }
      return !roiInputs.has(el);
    });
    return inputs[0] || null;
  };
  const row = findRowContainer(form, '日预算');
  if (row) {
    const direct = pickVisible(row);
    if (direct) return direct;
    let cur = row;
    for (let depth = 0; depth < 3 && cur && cur !== form; depth++) {
      const sibling = cur.nextElementSibling;
      if (sibling && visible(sibling)) {
        const sibInput = pickVisible(sibling);
        if (sibInput) return sibInput;
      }
      const parent = cur.parentElement;
      if (parent && parent !== form && !textOf(parent).includes('出价') && !textOf(parent).includes('快投设置')) {
        const parentInput = pickVisible(parent);
        if (parentInput) return parentInput;
      }
      cur = parent;
    }
  }
  if (labelLeaf && typeof labelLeaf.compareDocumentPosition === 'function') {
    return pickVisible(form);
  }
  return null;
}

async function fillDeliveryConfig(config, bid) {
  const form = findFormByHeading('投放设置');
  if (!form) throw Error('找不到「投放设置」表单。');

  await selectRowOption(form, '推广目标', config.promote_goal, {verify: true});
  await selectRowOption(form, '投放方式', config.bidding_way, {verify: true});

  if (bid) {
    const bidRow = findRowContainer(form, '出价');
    const bidInput = bidRow?.querySelector('input[type="text"], input[type="number"], input:not([type])');
    if (!bidInput || !visible(bidInput)) throw Error('找不到「出价」输入框。');
    bidInput.focus?.();
    setInputValue(bidInput, String(bid));
    await pause(STEP_DELAY);
    if (!sameNumericValue(bidInput.value, bid)) {
      throw Error(`「出价」回读不一致：期望「${bid}」，实际「${bidInput.value}」。`);
    }
  }

  if (textOf(form).includes('快投设置')) {
    await setCheckboxByLabel(form, '直播快投', Boolean(config.fast_live));
    await setCheckboxByLabel(form, '搜索快投', Boolean(config.fast_search));
    await setCheckboxByLabel(form, '新客快投', Boolean(config.fast_new_customer));
  }

  await selectRowOption(form, '投放时间', '从今天起长期投放', {verify: true});

  await selectRowOption(form, '日预算', config.budget_mode, {verify: true});
  if (config.budget_mode === '自定义预算') {
    const budgetInput = await waitFor(() => findBudgetInput(form), 4000, 150);
    if (!budgetInput) throw Error('选择自定义预算后找不到日预算输入框。');
    budgetInput.focus?.();
    setInputValue(budgetInput, String(config.daily_budget));
    await pause(STEP_DELAY);
    if (!sameNumericValue(budgetInput.value, config.daily_budget)) {
      throw Error(`「日预算」回读不一致：期望「${config.daily_budget}」，实际「${budgetInput.value}」。`);
    }
    if (config.delivery_speed) {
      await selectRowOption(form, '投放速率', config.delivery_speed, {verify: true});
    }
  }

  await setCheckboxByLabel(form, '一键起量', Boolean(config.one_click_boost), {optional: !config.one_click_boost});
  await pause(SECTION_DELAY);
}

async function fillTargeting(config) {
  const form = findFormByHeading('定向设置');
  if (!form) throw Error('找不到「定向设置」表单。');

  await selectRowOption(form, '人群定向', config.crowd_mode || '智能定向', {verify: true});
  await selectRowOption(form, '性别', config.gender || '不限', {verify: true});

  if (config.age_mode === '自定义' && Array.isArray(config.ages) && config.ages.length) {
    const ageRow = findRowContainer(form, '年龄');
    if (!ageRow) throw Error('找不到「年龄」定向行。');
    const desiredAges = new Set(config.ages);
    const clickAge = async (age, wantSelected) => {
      let row = findRowContainer(form, '年龄') || ageRow;
      let btn = findButton(row, age);
      if (wantSelected) {
        if (!btn) throw Error(`在「年龄」下找不到选项「${age}」。`);
        if (isDisabled(btn)) throw Error(`「年龄」的选项「${age}」当前不可选。`);
      } else if (!btn || isDisabled(btn)) {
        return;
      }
      if (isOptionSelected(btn) !== wantSelected) {
        triggerClick(btn);
        await pause(STEP_DELAY);
        row = findRowContainer(form, '年龄') || ageRow;
        btn = findButton(row, age) || btn;
        if (isOptionSelected(btn) !== wantSelected) {
          const input = btn.closest?.('label, .d-checkbox, .d-radio, [role="radio"]')?.querySelector?.('input[type="checkbox"], input[type="radio"]');
          if (input) input.click();
          else btn.click();
          await pause(STEP_DELAY);
          row = findRowContainer(form, '年龄') || ageRow;
          btn = findButton(row, age) || btn;
        }
      }
      if (isOptionSelected(btn) !== wantSelected) {
        throw Error(`「年龄」未能确认${wantSelected ? '选中' : '取消选中'}「${age}」。`);
      }
    };
    for (const age of ['18-22', '23-27', '28-32', '>32']) {
      await clickAge(age, desiredAges.has(age));
    }
  } else {
    await selectRowOption(form, '年龄', '不限', {verify: true});
  }

  if (config.delivery_mode === '托管plus' && config.targeting_expansion) {
    await selectRowOption(form, '定向拓展', config.targeting_expansion, {verify: true});
  }
}

async function fillPlanName(planName) {
  const form = findFormByHeading('计划信息');
  if (!form) throw Error('找不到「计划信息」表单。');
  const nameRow = findRowContainer(form, '计划名称');
  const input = (nameRow || form).querySelector('input[type="text"], input:not([type])');
  if (!input || !visible(input)) throw Error('找不到「计划名称」输入框。');
  setInputValue(input, planName);
  await pause(150);
  if (input.value !== planName) {
    throw Error(`计划名称回读不一致：期望「${planName}」，实际「${input.value}」。`);
  }
  return input.value;
}

function findCreativeSection() {
  const byHeading = findSectionByHeading('创意信息');
  if (byHeading && (textOf(byHeading).includes('组件位置') || textOf(byHeading).includes('已选创意'))) {
    return byHeading;
  }
  const posLeaves = exactLeaves(document, '组件位置');
  for (const leaf of posLeaves) {
    let node = leaf.parentElement;
    while (node && node !== document.body) {
      const t = textOf(node);
      if (t.includes('创意信息') && (t.includes('转化组件') || t.includes('已选创意'))) {
        return node;
      }
      node = node.parentElement;
    }
  }
  return byHeading;
}

function findCreativeTabs(section) {
  const byIndex = new Map();
  // Prefer leaf text nodes like "创意1", "创意2" so clicking never hits the trailing close icon "×".
  const leafMatches = [...section.querySelectorAll('span, div, p, button, a, li')].filter(node => {
    if (!visible(node)) return false;
    const t = textOf(node);
    if (!/^创意\s*\d+$/.test(t)) return false;
    return ![...node.children].some(child => visible(child) && /^创意\s*\d+$/.test(textOf(child)));
  });
  for (const node of leafMatches) {
    const num = Number(textOf(node).match(/^创意\s*(\d+)$/)[1]);
    if (!byIndex.has(num)) byIndex.set(num, node);
  }
  if (!byIndex.size) {
    const tabNodes = [...section.querySelectorAll('[role="tab"], .d-tab, .d-tabs-header-item, [class*="tab"]')].filter(node =>
      visible(node) && /^创意\s*\d+/.test(textOf(node))
    );
    for (const node of tabNodes) {
      const num = Number(textOf(node).match(/^创意\s*(\d+)/)[1]);
      if (!byIndex.has(num)) byIndex.set(num, node);
    }
  }
  return [...byIndex.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([index, node]) => ({index, node}));
}

async function setPinCommentForCurrentCreative(section, desired, label, {optional = false} = {}) {
  const posRow = await waitFor(() => findRowContainer(section, '组件位置'), optional ? 1200 : 4000, 150);
  const scope = posRow || section;
  const pair = findCheckboxPairNear(scope, '置顶评论区');
  const want = Boolean(desired);
  if (pair) {
    if (isDisabled(pair.control) || isDisabled(pair.clickable)) {
      if (pair.readChecked() === want || optional) return pair.readChecked() === want;
      throw Error(`${label}的「置顶评论区」当前不可修改，无法设为${want ? '开启' : '关闭'}。`);
    }
    if (revealElement(pair.clickable || posRow || scope, {block: 'center', inline: 'nearest', focus: true})) {
      await pause(FAST_TEST ? 10 : 200);
    }
    if (pair.readChecked() !== want) {
      triggerClick(pair.clickable);
      await pause(STEP_DELAY);
    }
    if (pair.readChecked() !== want) {
      if (optional) return false;
      throw Error(`${label}未能确认将「置顶评论区」设为${want ? '开启' : '关闭'}。`);
    }
    return true;
  }
  const btn = findButton(scope, '置顶评论区');
  if (!btn) {
    if (optional) return false;
    throw Error(`${label}中找不到「置顶评论区」选项。`);
  }
  if (isDisabled(btn)) {
    if (isOptionSelected(btn) === want || optional) return isOptionSelected(btn) === want;
    throw Error(`${label}的「置顶评论区」当前不可选。`);
  }
  if (revealElement(btn, {block: 'center', inline: 'nearest', focus: true})) {
    await pause(FAST_TEST ? 10 : 200);
  }
  if (isOptionSelected(btn) !== want) {
    triggerClick(btn);
    await pause(STEP_DELAY);
  }
  if (isOptionSelected(btn) !== want) {
    if (optional) return false;
    throw Error(`${label}未能确认将「置顶评论区」设为${want ? '开启' : '关闭'}。`);
  }
  return true;
}

function tabHostOf(node) {
  return node?.closest?.('[role="tab"], .d-tab, .d-tabs-header-item, [class*="tab"]') || node;
}

function hasDetectableActiveTab(tabs) {
  return tabs.some(tab => isOptionSelected(tabHostOf(tab.node)));
}

async function fillCreativeComponents(config, {onlyIndices = null} = {}) {
  const desired = Boolean(config.pin_comment_component);
  if (onlyIndices !== null) {
    if (!desired || !onlyIndices.length) {
      return {pin_comment_component: desired, creatives_updated: 0};
    }
  }
  const section = await waitFor(() => findCreativeSection(), desired ? 6000 : 1500, 200);
  if (!section) {
    if (desired) throw Error('找不到「创意信息」区块，无法勾选「置顶评论区」。');
    return {pin_comment_component: false, creatives_updated: 0};
  }
  const initialTabs = findCreativeTabs(section);
  // When pin_comment_component is disabled (platform default), avoid clicking through every creative tab
  // unless the currently visible creative actually has 置顶评论区 checked.
  if (!desired) {
    const posRow = findRowContainer(section, '组件位置');
    const scope = posRow || section;
    const pair = findCheckboxPairNear(scope, '置顶评论区');
    const btn = pair ? null : findButton(scope, '置顶评论区');
    const activeChecked = pair ? pair.readChecked() : (btn ? isOptionSelected(btn) : false);
    if (!activeChecked) {
      return {pin_comment_component: false, creatives_updated: 0};
    }
  }
  if (initialTabs.length) {
    const filterSet = onlyIndices !== null ? new Set(onlyIndices) : null;
    const indices = initialTabs.map(t => t.index).filter(idx => !filterSet || filterSet.has(idx));
    if (!indices.length) {
      return {pin_comment_component: desired, creatives_updated: 0};
    }
    if (revealElement(section, {block: 'start', inline: 'nearest', force: true})) {
      await pause(FAST_TEST ? 10 : 250);
    }
    const trackTabActive = hasDetectableActiveTab(initialTabs);
    let updated = 0;
    for (const tabIndex of indices) {
      const liveSection = findCreativeSection() || section;
      const liveTabs = findCreativeTabs(liveSection);
      const liveTab = liveTabs.find(t => t.index === tabIndex);
      if (!liveTab) {
        if (!desired) continue;
        throw Error(`找不到「创意${tabIndex}」标签页，无法勾选「置顶评论区」。`);
      }
      if (revealElement(tabHostOf(liveTab.node), {block: 'center', inline: 'center', focus: true})) {
        await pause(FAST_TEST ? 10 : 180);
      }
      // Click the text leaf ("创意N") directly to avoid hitting the trailing close icon "×".
      triggerClick(liveTab.node);
      await pause(STEP_DELAY);
      if (trackTabActive && liveTabs.length > 1) {
        const refreshedTabs = findCreativeTabs(findCreativeSection() || liveSection);
        const refreshedTab = refreshedTabs.find(t => t.index === tabIndex);
        if (refreshedTab && !isOptionSelected(tabHostOf(refreshedTab.node))) {
          revealElement(tabHostOf(refreshedTab.node), {block: 'center', inline: 'center', focus: true});
          refreshedTab.node.click();
          await pause(STEP_DELAY);
          const checkAgain = findCreativeTabs(findCreativeSection() || liveSection).find(t => t.index === tabIndex);
          if (checkAgain && !isOptionSelected(tabHostOf(checkAgain.node))) {
            if (!desired) continue;
            throw Error(`未能切换到「创意${tabIndex}」标签页。`);
          }
        }
      }
      const changed = await setPinCommentForCurrentCreative(
        findCreativeSection() || liveSection,
        desired,
        `创意${tabIndex}`,
        {optional: !desired},
      );
      if (changed) updated += 1;
    }
    return {pin_comment_component: desired, creatives_updated: updated};
  }
  if (findRowContainer(section, '组件位置') || desired) {
    if (revealElement(section, {block: 'start', inline: 'nearest', force: true})) {
      await pause(FAST_TEST ? 10 : 250);
    }
    const changed = await setPinCommentForCurrentCreative(section, desired, '当前创意', {optional: !desired});
    return {pin_comment_component: desired, creatives_updated: changed ? 1 : 0};
  }
  return {pin_comment_component: false, creatives_updated: 0};
}

async function fillAiOptimize(config) {
  const section = findSectionByHeading('AI智能优化');
  if (!section) return;
  const controls = collectControlsIn(section);
  const masterPair = controls.length ? makeControlPair(controls[0]) : null;
  const wantMaster = Boolean(config.ai_optimize);
  if (masterPair && !isDisabled(masterPair.control) && !isDisabled(masterPair.clickable)) {
    if (masterPair.readChecked() !== wantMaster) {
      triggerClick(masterPair.clickable);
      await pause(STEP_DELAY);
      if (masterPair.readChecked() !== wantMaster) {
        masterPair.clickable.click();
        await pause(STEP_DELAY);
      }
      if (masterPair.readChecked() !== wantMaster) {
        throw Error(`「AI智能优化」总开关未能确认切换为${wantMaster ? '开启' : '关闭'}。`);
      }
    }
  }
  if (wantMaster) {
    await setCheckboxByLabel(section, 'AI智能笔记', Boolean(config.ai_smart_note), {optional: true});
    await setCheckboxByLabel(section, '封面优化', Boolean(config.ai_cover_optimize), {optional: true});
    await setCheckboxByLabel(section, '标题优化', Boolean(config.ai_title_optimize), {optional: true});
  }
}

function collectValidationErrors() {
  const selectors = '.d-form-item-error, .d-form-error, [class*="error-msg"], [class*="error-tip"]';
  const errors = [...document.querySelectorAll(selectors)]
    .filter(visible)
    .map(textOf)
    .filter(Boolean);
  return [...new Set(errors)];
}

function collectNotices(ignore = null) {
  const selectors = '[role="alert"], [role="dialog"], .d-message, .d-modal, [class*="toast"], [class*="notice"], [class*="result"], [class*="success"]';
  return [...document.querySelectorAll(selectors)]
    .filter(node => visible(node) && (!ignore || !ignore(node)))
    .map(textOf)
    .filter(Boolean);
}

const PRE_AUDIT_CONFIRM_MODAL = {
  match: dialog => Boolean(
    dialog.classList?.contains('risk-notes-modal')
    || dialog.querySelector?.('.note-pre-audit-submit-modal__footer')
    || (/是否继续提交/.test(textOf(dialog)) && /预检存在合规风险|预检结果不影响本次提交|一键剔除并提交/.test(textOf(dialog)))
  ),
  buttonLabel: '确认继续',
  retryDelayMs: 800,
};

async function submitPromotion({
  buttonLabels = ['发布推广'],
  successReason = '页面提示推广计划发布成功。',
  redirectReason = '已发布推广计划并跳转结果页。',
  confirmModalMatch = null,
  confirmRetryDelayMs = 0,
  timeoutMs = 15000,
  isRedirected = startUrl => location.href !== startUrl && !location.pathname.includes('/create'),
} = {}) {
  const startUrl = location.href;
  let publishBtn = null;
  for (const label of buttonLabels) {
    const candidate = findButton(document, label);
    if (candidate && !isDisabled(candidate)) {
      publishBtn = candidate;
      break;
    }
  }
  if (!publishBtn) {
    throw Error(`找不到可用的「${buttonLabels[0]}」按钮。`);
  }
  const confirmSpecs = [
    PRE_AUDIT_CONFIRM_MODAL,
    ...(confirmModalMatch ? [{
      match: dialog => confirmModalMatch.test(textOf(dialog)),
      buttonLabel: '确认',
      retryDelayMs: confirmRetryDelayMs,
    }] : []),
  ];
  const isReadyConfirmButton = (dialog, btn) => Boolean(
    dialog && btn && visible(dialog) && visible(btn) && !isDisabled(btn)
    && btn.getAttribute('aria-busy') !== 'true'
    && dialog.getAttribute('aria-busy') !== 'true'
    && !/\bloading\b/.test(String(btn.className || ''))
  );
  const visibleConfirmDialogs = () => [...document.querySelectorAll('.d-modal, [role="dialog"], [class*="modal"], [class*="dialog"]')]
    .filter(dialog => visible(dialog) && confirmSpecs.some(spec => spec.match(dialog)));
  const isInsideKnownConfirmDialog = node => visibleConfirmDialogs()
    .some(dialog => dialog === node || dialog.contains(node) || node.contains(dialog));

  const existingNotices = new Set(collectNotices(isInsideKnownConfirmDialog));
  const handledButtons = new WeakSet();
  const findConfirmDialogAction = () => {
    const dialogs = [...document.querySelectorAll('.d-modal, [role="dialog"], [class*="modal"], [class*="dialog"]')]
      .filter(visible);
    for (const dialog of dialogs) {
      for (const spec of confirmSpecs) {
        if (!spec.match(dialog)) continue;
        const raw = findButton(dialog, spec.buttonLabel);
        const btn = raw?.closest?.('button, .d-button, [role="button"]') || raw;
        if (!btn || handledButtons.has(btn) || !isReadyConfirmButton(dialog, btn)) continue;
        return {dialog, btn, retryDelayMs: spec.retryDelayMs || 0};
      }
    }
    return null;
  };
  triggerClick(publishBtn);

  const readOutcome = () => {
    if (isRedirected(startUrl)) {
      const current = new URL(location.href);
      const original = new URL(startUrl);
      const id = current.searchParams.get('campaignId');
      const remotePlanId = current.origin === original.origin && current.pathname.startsWith('/cf/ad/')
        && /^[1-9][0-9]{0,31}$/.test(id || '') && id !== original.searchParams.get('campaignId') ? id : '';
      return {state: 'published', reason: redirectReason, remotePlanId};
    }
    const errors = collectValidationErrors();
    if (errors.length) {
      return {state: 'failed', reason: '提交校验未通过：' + errors.join('；')};
    }
    const freshNotices = collectNotices(isInsideKnownConfirmDialog).filter(msg => !existingNotices.has(msg));
    const failNotice = freshNotices.find(msg => /失败|错误|不能为空|不能小于|不能大于|请填写|不足|禁投笔记|风险笔记/.test(msg));
    if (failNotice) {
      return {state: 'failed', reason: '平台提示：' + failNotice};
    }
    const okNotice = freshNotices.find(msg => /发布成功|创建成功|新建成功|计划创建成功|继续新建|修改成功|编辑成功|保存成功|更新成功/.test(msg));
    if (okNotice) {
      return {state: 'published', reason: successReason};
    }
    return null;
  };

  let outcome = await waitFor(() => {
    const result = readOutcome();
    if (result) return result;
    const action = findConfirmDialogAction();
    return action ? {confirmAction: action} : null;
  }, timeoutMs, 300);

  for (let round = 0; round < 4 && outcome?.confirmAction; round++) {
    const {dialog, btn, retryDelayMs} = outcome.confirmAction;
    handledButtons.add(btn);
    triggerClick(btn);
    const retryAt = Date.now() + (FAST_TEST ? Math.min(retryDelayMs, 50) : retryDelayMs);
    let canRetry = retryDelayMs > 0;
    outcome = await waitFor(() => {
      const result = readOutcome();
      if (result) return result;
      const nextAction = findConfirmDialogAction();
      if (nextAction) return {confirmAction: nextAction};
      if (canRetry && !isReadyConfirmButton(dialog, btn)) {
        canRetry = false;
      }
      if (canRetry && Date.now() >= retryAt) {
        canRetry = false;
        triggerClick(btn);
      }
      return null;
    }, timeoutMs, 300);
  }

  return outcome?.state ? outcome : {
    state: 'uncertain',
    reason: `已点击「${textOf(publishBtn) || buttonLabels[0]}」，但未确认平台返回结果，请在千帆推广管理核实。`,
  };
}

const R2_SUBMIT_OPTIONS = {
  confirmModalMatch: /点击确认按钮则视为同意|产品功能服务协议/,
  confirmRetryDelayMs: 800,
  timeoutMs: 30000,
};

function isR2CreateRedirect(startUrl) {
  if (location.href === startUrl) return false;
  const current = new URL(location.href);
  const original = new URL(startUrl);
  if (current.origin !== original.origin || !current.pathname.startsWith('/cf/ad/')) return false;
  if (!current.pathname.includes('/create')) return true;

  const campaignId = current.searchParams.get('campaignId') || '';
  return (current.pathname === original.pathname
      || /^\/cf\/ad\/(?:r2|new-customer-trial)\/create(?:\/|$)/.test(current.pathname))
    && /^[1-9]\d*$/.test(campaignId)
    && campaignId !== original.searchParams.get('campaignId');
}

async function ensureR2Mode() {
  const forms = await waitFor(() => {
    const goalForm = findFormByHeading('营销目标');
    const goalBtn = goalForm ? findButton(goalForm, '商品推广', {allowPrefix: true}) : null;
    const goodsForm = findFormByHeading('选择商品');
    const addGoodsBtn = goodsForm ? findButton(goodsForm, '添加商品') : null;
    const deliveryForm = findFormByHeading('投放设置');
    const roiRow = deliveryForm
      ? (findRowContainer(deliveryForm, '目标整体投入产出比') || findRowContainer(deliveryForm, '目标7日整体投入产出比'))
      : null;
    return goalForm && goalBtn && (isOptionSelected(goalBtn) || !isDisabled(goalBtn)) && goodsForm && addGoodsBtn && deliveryForm && roiRow
      ? {goalForm, goalBtn, goodsForm, deliveryForm}
      : null;
  }, 15000, 250);
  if (!forms) {
    throw Error('乘风全域推广页面未加载完成，请检查 Edge 登录状态。');
  }
  if (isDisabled(forms.goalBtn)) {
    await waitFor(() => {
      const btn = findButton(forms.goalForm, '商品推广', {allowPrefix: true});
      return btn && !isDisabled(btn);
    }, FAST_TEST ? 80 : 3000, 150);
  }
  return forms;
}

async function runR2AdJob(job, evidence) {
  const config = job.config || {};
  if (!location.pathname.startsWith('/cf/ad/r2/create')) {
    return {state: 'failed', reason: '未进入乘风全域推广新建页，请检查登录状态。', evidence};
  }
  if (!Array.isArray(job.items) || job.items.length !== 1) {
    return {state: 'failed', reason: '全域推广仅支持单品计划。', evidence};
  }

  const {goalForm, goalBtn: initialGoalBtn, deliveryForm: initialDeliveryForm} = await ensureR2Mode();
  const goalBtn = findButton(goalForm, '商品推广', {allowPrefix: true}) || initialGoalBtn;
  if (!goalBtn) throw Error('在「营销目标」下找不到「商品推广」按钮。');
  if (!isOptionSelected(goalBtn)) {
    let targetGoalBtn = goalBtn;
    if (isDisabled(targetGoalBtn)) {
      targetGoalBtn = await waitFor(() => {
        const btn = findButton(goalForm, '商品推广', {allowPrefix: true});
        return btn && (isOptionSelected(btn) || !isDisabled(btn)) ? btn : null;
      }, 5000, 200);
      if (!targetGoalBtn || (!isOptionSelected(targetGoalBtn) && isDisabled(targetGoalBtn))) {
        throw Error('「商品推广」当前不可选。');
      }
    }
    if (!isOptionSelected(targetGoalBtn)) {
      triggerClick(targetGoalBtn);
      await confirmModalIfAny(1500);
      await pause(STEP_DELAY);
      const refreshedGoalBtn = findButton(goalForm, '商品推广', {allowPrefix: true}) || targetGoalBtn;
      if (!isOptionSelected(refreshedGoalBtn)) {
        throw Error('未能确认选中「商品推广」营销目标。');
      }
    }
  }

  const {added} = await addProducts(job.items, {expectNewContentSection: false, requireContentForm: false});
  evidence.products = added;

  const deliveryForm = findFormByHeading('投放设置') || initialDeliveryForm;
  if (!deliveryForm) throw Error('找不到「投放设置」表单。');

  const roiRow = findRowContainer(deliveryForm, '目标整体投入产出比') || findRowContainer(deliveryForm, '目标7日整体投入产出比');
  const roiInput = (roiRow || deliveryForm).querySelector('input[type="text"], input[type="number"], input:not([type])');
  if (!roiInput || !visible(roiInput)) throw Error('找不到「目标整体投入产出比」输入框。');
  if (clean(roiInput.value) === '0' || clean(roiInput.value) === '') {
    await waitFor(() => {
      const val = clean(roiInput.value);
      return val !== '' && val !== '0';
    }, FAST_TEST ? 100 : 2500, 150);
  }
  roiInput.focus?.();
  setInputValue(roiInput, String(job.bid));
  roiInput.blur?.();
  await pause(STEP_DELAY);
  if (!sameNumericValue(roiInput.value, job.bid)) {
    await pause(STEP_DELAY);
    roiInput.focus?.();
    setInputValue(roiInput, String(job.bid));
    roiInput.blur?.();
    await pause(STEP_DELAY);
  }
  if (!sameNumericValue(roiInput.value, job.bid)) {
    throw Error(`「目标整体投入产出比」回读不一致：期望「${job.bid}」，实际「${roiInput.value}」。`);
  }
  evidence.roi_verified = roiInput.value;

  const budgetMode = config.budget_mode || '不限';
  await selectRowOption(deliveryForm, '日预算', budgetMode, {verify: true});
  if (budgetMode === '自定义预算') {
    const budgetInput = await waitFor(() => findBudgetInput(deliveryForm, roiInput), 4000, 150);
    if (!budgetInput) throw Error('选择自定义预算后找不到日预算输入框。');
    budgetInput.focus?.();
    setInputValue(budgetInput, String(config.daily_budget));
    budgetInput.blur?.();
    await pause(STEP_DELAY);
    if (!sameNumericValue(budgetInput.value, config.daily_budget)) {
      throw Error(`「日预算」回读不一致：期望「${config.daily_budget}」，实际「${budgetInput.value}」。`);
    }
  }

  await setCheckboxByLabel(deliveryForm, '新客快投', Boolean(config.fast_new_customer));
  if (!findButton(deliveryForm, '添加笔记')) {
    await setCheckboxByLabel(deliveryForm, '手动上传笔记', true);
  }

  const addNoteBtn = await waitFor(() => findButton(deliveryForm, '添加笔记'), 5000, 150);
  if (!addNoteBtn) throw Error('开启「手动上传笔记」后找不到「添加笔记」按钮。');
  evidence.notes = await addNotesForProducts(deliveryForm, job.items, false, {
    touchSmartNotes: false,
    selectProductInDrawer: false,
    containerHeading: '投放设置',
  });
  await pause(300);

  const errors = collectValidationErrors();
  if (errors.length) {
    return {state: 'failed', reason: '表单校验未通过：' + errors.join('；'), evidence};
  }

  const missingCount = evidence.notes.reduce(
    (sum, entry) => sum + (typeof entry.missing_count === 'number' ? entry.missing_count : (entry.missing?.length || 0)),
    0,
  );
  const missingSuffix = missingCount
    ? `（注意：有 ${missingCount} 篇笔记未在千帆批量搜索中命中，已跳过）`
    : '';

  if (!job.submit) {
    return {state: 'filled', reason: '已按全域计划包预填完成，停在「发布推广」前。' + missingSuffix, evidence};
  }

  const submitted = await submitPromotion({
    ...R2_SUBMIT_OPTIONS,
    buttonLabels: ['发布推广', '立即投放'],
    isRedirected: isR2CreateRedirect,
  });
  if (submitted.remotePlanId) evidence.remote_plan_id = submitted.remotePlanId;
  const reason = submitted.state === 'published'
    ? (submitted.reason || '') + missingSuffix
    : submitted.reason;
  return {...submitted, reason, evidence};
}

async function runAdJob(job) {
  const config = job.config || {};
  const evidence = {
    plan_id: job.plan_id,
    plan_name: job.plan_name,
    bid: job.bid || '',
    products: [],
    notes: [],
  };

  if (config.ad_mode === 'r2' || normalizeDeliveryMode(config.delivery_mode) === '全域推广') {
    return runR2AdJob(job, evidence);
  }

  if (!location.pathname.startsWith('/cf/ad/new-customer-trial/create')) {
    return {state: 'failed', reason: '未进入乘风标准推广新建页，请检查登录状态。', evidence};
  }

  const basic = await ensureStandardMode();
  await selectRowOption(basic, '营销目标', '商品推广', {allowPrefix: true, confirm: true, verify: true});
  await selectRowOption(basic, '营销场景', '日常销售', {allowPrefix: true, confirm: true, verify: true});
  await selectRowOption(basic, '广告类型', '通投广告', {allowPrefix: true, confirm: true, verify: true});
  await selectRowOption(basic, '投放模式', config.delivery_mode || '托管plus', {allowPrefix: true, confirm: true, verify: true});
  await pause(350);

  const {contentForm, added} = await addProducts(job.items || []);
  evidence.products = added;

  evidence.notes = await addNotesForProducts(contentForm, job.items || [], config.smart_notes);

  await fillDeliveryConfig(config, job.bid);
  await fillTargeting(config);
  evidence.plan_name_verified = await fillPlanName(job.plan_name);
  evidence.creative_components = await fillCreativeComponents(config);
  await fillAiOptimize(config);
  await pause(300);

  const errors = collectValidationErrors();
  if (errors.length) {
    return {state: 'failed', reason: '表单校验未通过：' + errors.join('；'), evidence};
  }

  const missingCount = evidence.notes.reduce(
    (sum, entry) => sum + (typeof entry.missing_count === 'number' ? entry.missing_count : (entry.missing?.length || 0)),
    0,
  );
  const missingSuffix = missingCount
    ? `（注意：有 ${missingCount} 篇笔记未在千帆批量搜索中命中，已跳过）`
    : '';

  if (!job.submit) {
    return {state: 'filled', reason: '已按计划包预填完成，停在「发布推广」前。' + missingSuffix, evidence};
  }

  const submitted = await submitPromotion();
  if (submitted.remotePlanId) evidence.remote_plan_id = submitted.remotePlanId;
  const reason = submitted.state === 'published'
    ? (submitted.reason || '') + missingSuffix
    : submitted.reason;
  return {...submitted, reason, evidence};
}

const HEX24_RE = /^[0-9a-f]{24}$/;

async function fetchCampaignDetail(campaignId) {
  if (typeof fetch !== 'function') return null;
  const resp = await fetch(`/api/wind/ad/detail?campaignId=${encodeURIComponent(String(campaignId))}`, {
    credentials: 'include',
  });
  if (!resp || !resp.ok) return null;
  const payload = await resp.json();
  if (!payload || typeof payload !== 'object') return null;
  if (payload.success === false) return null;
  if (payload.code !== undefined && payload.code !== 0 && payload.code !== 200) return null;
  const data = payload.data && typeof payload.data === 'object' ? payload.data : payload;
  if (!data.baseConfig && !data.creativityConfig) return null;
  const base = data.baseConfig || {};
  const creatives = Array.isArray(data?.creativityConfig?.creativityList)
    ? data.creativityConfig.creativityList
    : [];
  const spuIds = [];
  const productNotes = {};
  const noteIds = [];
  const seenNotes = new Set();
  const registerSpu = rawSpu => {
    const s = String(rawSpu || '').trim();
    if (!HEX24_RE.test(s)) return '';
    if (!spuIds.includes(s)) spuIds.push(s);
    if (!productNotes[s]) productNotes[s] = [];
    return s;
  };
  for (const list of [data?.productList, data?.spuList, data?.baseConfig?.spuIdList, data?.spuConfig?.spuList]) {
    if (!Array.isArray(list)) continue;
    for (const entry of list) {
      registerSpu(typeof entry === 'string' ? entry : (entry?.spuId || entry?.productId || entry?.id));
    }
  }
  for (const item of creatives) {
    const itemSpus = [];
    const primarySpu = registerSpu(item?.spuId);
    if (primarySpu) itemSpus.push(primarySpu);
    if (Array.isArray(item?.multiSpuList)) {
      for (const entry of item.multiSpuList) {
        const s = registerSpu(typeof entry === 'string' ? entry : (entry?.spuId || entry?.productId || entry?.id));
        if (s && !itemSpus.includes(s)) itemSpus.push(s);
      }
    }
    const rawNote = String(item?.noteId || '').trim();
    if (HEX24_RE.test(rawNote)) {
      if (!seenNotes.has(rawNote)) {
        seenNotes.add(rawNote);
        noteIds.push(rawNote);
      }
      for (const spu of itemSpus) {
        if (!productNotes[spu].includes(rawNote)) {
          productNotes[spu].push(rawNote);
        }
      }
    }
  }
  return {
    campaignId: String(base.campaignId || campaignId),
    campaignName: clean(base.campaignName || ''),
    deliveryMode: base.deliveryMode,
    productId: spuIds[0] || '',
    productIds: spuIds,
    productCount: spuIds.length,
    productNotes,
    noteIds,
    noteCount: noteIds.length,
  };
}

function readManageTableSnapshot() {
  const tables = [...document.querySelectorAll('table')].filter(visible);
  let headerCells = [];
  let dataRows = [];
  for (const table of tables) {
    const ths = [...table.querySelectorAll('th')].map(el => clean(textOf(el)));
    if (ths.includes('计划名称') && ths.includes('投放模式')) {
      headerCells = ths;
      const ownBodyRows = [...table.querySelectorAll('tr')].filter(tr => {
        const t = textOf(tr);
        return visible(tr) && t && !/^合计\s*\d+\s*条记录/.test(t) && tr.querySelectorAll('td').length >= 4;
      });
      if (ownBodyRows.length) {
        dataRows = ownBodyRows;
        break;
      }
    }
  }
  if (headerCells.length && !dataRows.length) {
    for (const table of tables) {
      if (table.querySelector('th')) continue;
      const trs = [...table.querySelectorAll('tr')].filter(tr => {
        const t = textOf(tr);
        return visible(tr) && t && !/^合计\s*\d+\s*条记录/.test(t) && tr.querySelectorAll('td').length >= 4;
      });
      if (trs.length) {
        dataRows = trs;
        break;
      }
    }
  }

  const colIndex = label => headerCells.indexOf(label);
  const nameIdx = colIndex('计划名称');
  const opIdx = colIndex('操作');
  const statusIdx = colIndex('计划状态');
  const modeIdx = colIndex('投放模式');
  const createdIdx = colIndex('计划创建时间');

  const rows = [];
  for (const tr of dataRows) {
    const tds = [...tr.querySelectorAll('td')];
    if (!tds.length) continue;
    const cellText = idx => (idx >= 0 && idx < tds.length ? clean(textOf(tds[idx])) : '');
    const editLink = [...tr.querySelectorAll('a[href]')].find(a =>
      /\/cf\/ad\/create\/\d+/.test(a.getAttribute('href') || '')
    );
    const href = editLink?.getAttribute('href') || '';
    const hrefId = href.match(/\/cf\/ad\/create\/(\d+)/)?.[1] || '';
    const nameCell = cellText(nameIdx >= 0 ? nameIdx : 0);
    const textId = nameCell.match(/(?<![A-Z])ID\s*[:：]\s*(\d+)/)?.[1]
      || textOf(tr).match(/(?<![A-Z])ID\s*[:：]\s*(\d+)/)?.[1]
      || '';
    const remotePlanId = hrefId || textId;
    if (!remotePlanId) continue;
    const planName = clean(nameCell.replace(/(?<![A-Z])ID\s*[:：]\s*\d+.*$/, '')) || `计划 ${remotePlanId}`;
    const deliveryMode = cellText(modeIdx);
    const status = cellText(statusIdx);
    const createdAt = cellText(createdIdx);
    let editUrl = `https://chengfeng.xiaohongshu.com/cf/ad/create/${remotePlanId}?from=manage`;
    if (href) {
      try {
        const parsed = new URL(href, location.origin);
        const expectedPath = `/cf/ad/create/${remotePlanId}`;
        if (
          parsed.origin === 'https://chengfeng.xiaohongshu.com' &&
          (parsed.pathname === expectedPath || parsed.pathname.startsWith(expectedPath + '/'))
        ) {
          editUrl = parsed.href;
        }
      } catch {
        // keep default template
      }
    }
    rows.push({
      remote_plan_id: remotePlanId,
      plan_name: planName,
      delivery_mode: deliveryMode,
      status,
      created_at: createdAt,
      edit_url: editUrl,
      op_text: cellText(opIdx),
    });
  }

  const bodyText = textOf(document.body);
  const pagination = readManagePagination(bodyText, rows.length);
  const empty = /合计\s*0\s*条记录|暂无数据|暂无计划/.test(bodyText) && rows.length === 0;
  return {headerReady: headerCells.length > 0, rows, ...pagination, empty};
}

function readManagePagination(bodyText, rowCount) {
  const pagers = [...document.querySelectorAll('.d-pagination')].filter(visible);
  const pagerText = pagers.flatMap(pager => [
    textOf(pager), pager.parentElement !== document.body ? textOf(pager.parentElement) : '',
  ]);
  const readTotal = text => text.match(/共\s*(\d+)\s*条[，,]\s*(\d+)\s*页/)
    || text.match(/合计\s*(\d+)\s*条记录/)
    || text.match(/共\s*(\d+)\s*条(?![\p{L}]|\s*(?:未读|通知|消息))/u);
  const totalMatch = pagerText.map(readTotal).find(Boolean) || readTotal(bodyText);
  if (totalMatch?.[2]) {
    return {total: Number(totalMatch[1]), pages: Number(totalMatch[2]), hasReportedTotal: true};
  }
  const total = totalMatch ? Number(totalMatch[1]) : rowCount;
  let maxPageNum = 0;
  for (const pager of pagers) {
    for (const item of pager.querySelectorAll('.d-pagination-page')) {
      if (!visible(item)) continue;
      const content = item.querySelector('.d-pagination-page-content');
      const raw = textOf(content || item);
      if (/^\d+$/.test(raw)) {
        maxPageNum = Math.max(maxPageNum, Number(raw));
      }
    }
  }
  const pages = maxPageNum > 1
    ? maxPageNum
    : (rowCount > 0 && total > rowCount ? Math.ceil(total / rowCount) : (rowCount ? 1 : 0));
  return {total, pages, hasReportedTotal: Boolean(totalMatch)};
}

function findNextPageButton(targetPage = null, {allowGoto = true} = {}) {
  const candidates = [
    ...document.querySelectorAll('[title="下一页"], [aria-label="下一页"], .d-pagination-next, button, a, li'),
  ].filter(el => {
    if (!visible(el) || isDisabled(el)) return false;
    const title = el.getAttribute?.('title') || '';
    const aria = el.getAttribute?.('aria-label') || '';
    const cls = String(el.className || '');
    const t = textOf(el);
    return title === '下一页' || aria === '下一页' || /\bd-pagination-next\b/.test(cls) || t === '下一页';
  });
  if (candidates.length) return candidates[0];

  for (const pager of document.querySelectorAll('.d-pagination')) {
    if (!visible(pager)) continue;
    const pageItems = [...pager.querySelectorAll('.d-pagination-page')].filter(visible);
    const tail = pageItems.length >= 2 ? pageItems[pageItems.length - 1] : null;
    if (tail && !tail.querySelector('.d-pagination-page-content') && tail.querySelector('svg')) {
      if (!isDisabled(tail)) return tail;
    }
    if (Number.isInteger(targetPage) && targetPage >= 2) {
      const targetStr = String(targetPage);
      const numBtn = pageItems.find(item => {
        if (isDisabled(item) || isOptionSelected(item)) return false;
        const content = item.querySelector('.d-pagination-page-content');
        return textOf(content || item) === targetStr;
      });
      if (numBtn) return numBtn;
    }
  }

  if (allowGoto && Number.isInteger(targetPage) && targetPage >= 2) {
    const gotoInputs = [...document.querySelectorAll('.d-pagination-goto')]
      .flatMap(box => [...box.querySelectorAll('input')])
      .filter(el => visible(el) && !isDisabled(el));
    if (gotoInputs.length) return gotoInputs[0];
  }
  return null;
}

const SYSTEM_RECOMMENDED_NOTE_REC_TYPES = new Set([5, 8, 9, 10, 20]);

async function fetchR2CampaignDetail(campaignId) {
  if (typeof fetch !== 'function') return null;
  const numericId = Number(campaignId);
  const resp = await fetch('/api/wind/r2/ad/detail', {
    method: 'POST',
    credentials: 'include',
    cache: 'no-store',
    headers: {'content-type': 'application/json'},
    body: JSON.stringify({
      campaignId: Number.isFinite(numericId) && numericId > 0 ? numericId : String(campaignId),
    }),
  });
  if (!resp || !resp.ok) return null;
  const payload = await resp.json();
  if (!payload || typeof payload !== 'object') return null;
  if (payload.success === false) return null;
  if (payload.code !== undefined && payload.code !== 0 && payload.code !== 200) return null;
  const data = payload.data && typeof payload.data === 'object' ? payload.data : payload;
  const detailData = data.detailData && typeof data.detailData === 'object' ? data.detailData : data;
  if (!detailData || typeof detailData !== 'object') return null;

  const spuIds = [];
  const registerSpu = rawSpu => {
    const s = String(rawSpu || '').trim();
    if (HEX24_RE.test(s) && !spuIds.includes(s)) spuIds.push(s);
  };
  registerSpu(detailData.ecomBizSpuId);
  registerSpu(detailData.spuId);
  for (const list of [detailData.ecomBizSpuIds, detailData.spuIds]) {
    if (Array.isArray(list)) list.forEach(registerSpu);
  }

  const noteIds = [];
  const seenNotes = new Set();
  const addNote = rawNid => {
    const n = String(rawNid || '').trim();
    if (HEX24_RE.test(n) && !seenNotes.has(n)) {
      seenNotes.add(n);
      noteIds.push(n);
    }
  };
  const r2Materials = Array.isArray(detailData.r2MaterialSetting) ? detailData.r2MaterialSetting : [];
  for (const entry of r2Materials) {
    const settings = Array.isArray(entry?.noteSetting) ? entry.noteSetting : [];
    for (const ns of settings) {
      const recType = ns?.noteRecType;
      if (recType !== undefined && recType !== null && SYSTEM_RECOMMENDED_NOTE_REC_TYPES.has(Number(recType))) {
        continue;
      }
      addNote(ns?.noteId);
    }
  }
  if (Array.isArray(detailData.manualNoteIds)) {
    detailData.manualNoteIds.forEach(addNote);
  }
  const pid = spuIds[0] || '';
  return {
    campaignId: String(detailData.campaignId || campaignId),
    productId: pid,
    productIds: spuIds,
    productCount: spuIds.length,
    productNotes: pid ? {[pid]: [...noteIds]} : {},
    noteIds,
    noteCount: noteIds.length,
    hasNoteInventory: Array.isArray(detailData.r2MaterialSetting) || Array.isArray(detailData.manualNoteIds),
  };
}

function readR2ManageTableSnapshot() {
  const tables = [...document.querySelectorAll('table')].filter(visible);
  let headerCells = [];
  let dataRows = [];
  for (const table of tables) {
    const ths = [...table.querySelectorAll('th')].map(el => clean(textOf(el)));
    if (ths.includes('商品信息') && ths.includes('推广状态')) {
      headerCells = ths;
      const ownBodyRows = [...table.querySelectorAll('tr')].filter(tr => {
        const t = textOf(tr);
        return visible(tr) && t && !/^合计\s*\d+\s*条记录/.test(t) && tr.querySelectorAll('td').length >= 4;
      });
      if (ownBodyRows.length) {
        dataRows = ownBodyRows;
        break;
      }
    }
  }
  if (headerCells.length && !dataRows.length) {
    for (const table of tables) {
      if (table.querySelector('th')) continue;
      const trs = [...table.querySelectorAll('tr')].filter(tr => {
        const t = textOf(tr);
        return visible(tr) && t && !/^合计\s*\d+\s*条记录/.test(t) && tr.querySelectorAll('td').length >= 4;
      });
      if (trs.length) {
        dataRows = trs;
        break;
      }
    }
  }

  const colIndex = label => headerCells.indexOf(label);
  const infoIdx = colIndex('商品信息');
  const opIdx = colIndex('操作');
  const statusIdx = colIndex('推广状态');
  const createdIdx = colIndex('创建时间');
  const planId = /计划\s*ID\s*[:：]\s*(\d+)(?![0-9a-f])/i;
  const genericId = /(?<!商品\s*)(?<![a-z])ID\s*[:：]\s*(\d+)(?![0-9a-f])/i;

  const rows = [];
  for (const tr of dataRows) {
    const tds = [...tr.querySelectorAll('td')];
    if (!tds.length) continue;
    const cellText = idx => (idx >= 0 && idx < tds.length ? clean(textOf(tds[idx])) : '');
    const editLink = [...tr.querySelectorAll('a[href]')].find(a =>
      /\/cf\/ad\/r2\/create\/\d+/.test(a.getAttribute('href') || '')
    );
    const href = editLink?.getAttribute('href') || '';
    const hrefId = href.match(/\/cf\/ad\/r2\/create\/(\d+)/)?.[1] || '';
    const infoCell = cellText(infoIdx >= 0 ? infoIdx : 0);
    const rowText = textOf(tr);
    const textId = infoCell.match(planId)?.[1]
      || rowText.match(planId)?.[1]
      || infoCell.match(genericId)?.[1]
      || rowText.match(genericId)?.[1]
      || '';
    const remotePlanId = hrefId || textId;
    if (!remotePlanId) continue;
    const productId = infoCell.match(/(?<![0-9a-f])([0-9a-f]{24})(?![0-9a-f])/)?.[1]
      || rowText.match(/(?<![0-9a-f])([0-9a-f]{24})(?![0-9a-f])/)?.[1]
      || '';
    const productName = clean(
      infoCell
        .replace(/(?:商品)?ID\s*[:：]?\s*[0-9a-f]{24}.*$/i, '')
        .replace(/(?<![A-Z])ID\s*[:：]\s*\d+.*$/, ''),
    );
    const planName = productName ? `全域_${productName}` : (productId ? `全域_${productId.slice(-6)}` : `全域计划 ${remotePlanId}`);
    const status = cellText(statusIdx);
    const createdAt = cellText(createdIdx);
    let editUrl = `https://chengfeng.xiaohongshu.com/cf/ad/r2/create/${remotePlanId}?from=manage`;
    if (href) {
      try {
        const parsed = new URL(href, location.origin);
        const expectedPath = `/cf/ad/r2/create/${remotePlanId}`;
        if (
          parsed.origin === 'https://chengfeng.xiaohongshu.com' &&
          (parsed.pathname === expectedPath || parsed.pathname.startsWith(expectedPath + '/'))
        ) {
          editUrl = parsed.href;
        }
      } catch {
        // keep default template
      }
    }
    rows.push({
      remote_plan_id: remotePlanId,
      plan_name: planName,
      product_id: productId,
      product_name: productName,
      delivery_mode: '全域推广',
      status,
      created_at: createdAt,
      edit_url: editUrl,
      op_text: cellText(opIdx),
    });
  }

  const bodyText = textOf(document.body);
  const pagination = readManagePagination(bodyText, rows.length);
  const empty = /合计\s*0\s*条记录|暂无内容|请尽快创建全站推广计划|暂无数据|暂无计划/.test(bodyText) && rows.length === 0;
  return {headerReady: headerCells.length > 0, rows, ...pagination, empty};
}

function findManageTableScroller() {
  const candidates = [
    ...document.querySelectorAll('.d-table__content, .d-table-body, .d-table-v2'),
  ].filter(el => visible(el) && el.scrollHeight > el.clientHeight + 2);
  if (candidates.length) return candidates[0];
  const tables = [...document.querySelectorAll('table')].filter(visible);
  const bodyTable = tables.find(t => !t.querySelector('th')) || tables[0];
  let cur = bodyTable?.parentElement;
  while (cur && cur !== document.body) {
    if (cur.scrollHeight > cur.clientHeight + 2) return cur;
    cur = cur.parentElement;
  }
  return null;
}

async function collectVisiblePageWithScroll(readSnapshot, collectRows, scroller = findManageTableScroller()) {
  let added = collectRows(readSnapshot().rows);
  if (!scroller) return added;
  const settleMs = FAST_TEST ? 15 : 200;
  const step = Math.max(160, Math.floor((scroller.clientHeight || 400) * 0.7));
  const fireScroll = () => {
    const evt = typeof Event === 'function' ? new Event('scroll') : {type: 'scroll'};
    scroller.dispatchEvent(evt);
  };
  if (scroller.scrollTop > 0) {
    scroller.scrollTop = 0;
    fireScroll();
    await pause(settleMs);
    added += collectRows(readSnapshot().rows);
  }
  let prevTop = -1;
  for (let iter = 0; iter < 40; iter++) {
    const maxTop = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
    if (maxTop <= 2 || scroller.scrollTop >= maxTop - 2) break;
    const nextTop = Math.min(maxTop, scroller.scrollTop + step);
    if (nextTop === prevTop) break;
    prevTop = nextTop;
    scroller.scrollTop = nextTop;
    fireScroll();
    await pause(settleMs);
    added += collectRows(readSnapshot().rows);
  }
  scroller.scrollTop = 0;
  fireScroll();
  await pause(FAST_TEST ? 10 : 80);
  return added;
}

async function scanAllManagePages(readSnapshot, loaded) {
  const allRows = [];
  const seenIds = new Set();
  const collectRows = rows => {
    let added = 0;
    for (const row of rows) {
      if (!seenIds.has(row.remote_plan_id)) {
        seenIds.add(row.remote_plan_id);
        allRows.push(row);
        added += 1;
      }
    }
    return added;
  };

  collectRows(loaded.rows);
  await collectVisiblePageWithScroll(readSnapshot, collectRows);
  let truncated = loaded.pages > 50;
  const advancePage = async (targetPage, nextBtn) => {
    const prevIds = new Set(seenIds);
    if (!nextBtn) return false;
    if (nextBtn.tagName === 'INPUT') {
      setInputValue(nextBtn, String(targetPage));
      const keyEvt = typeof KeyboardEvent === 'function'
        ? new KeyboardEvent('keydown', {key: 'Enter', bubbles: true})
        : {type: 'keydown', key: 'Enter', bubbles: true};
      nextBtn.dispatchEvent(keyEvt);
    } else {
      triggerClick(nextBtn);
    }
    const nextSnap = await waitFor(() => {
      const snap = readSnapshot();
      if (snap.rows.length && snap.rows.some(r => !prevIds.has(r.remote_plan_id))) return snap;
      return null;
    }, 8000, 250);
    if (!nextSnap) return false;
    let added = collectRows(nextSnap.rows);
    added += await collectVisiblePageWithScroll(readSnapshot, collectRows);
    return added > 0;
  };

  if (loaded.hasReportedTotal) {
    // The jump-to-page input can still be enabled when all plans have been read.
    for (let page = 2; page <= 50 && allRows.length < loaded.total; page++) {
      if (!(await advancePage(page, findNextPageButton(page)))) break;
    }
    return {allRows, truncated: allRows.length < loaded.total};
  }

  for (let page = 2; page <= 51; page++) {
    const allowGoto = page <= Math.max(loaded.pages, readSnapshot().pages);
    const nextBtn = findNextPageButton(page, {allowGoto});
    if (!nextBtn || page > 50) {
      truncated ||= allowGoto || Boolean(nextBtn);
      break;
    }
    if (!(await advancePage(page, nextBtn))) {
      truncated = true;
      break;
    }
  }
  return {allRows, truncated};
}

async function runSyncR2PlansJob(job) {
  if (!location.pathname.startsWith('/cf/ad/manage')) {
    return {state: 'failed', reason: '未进入乘风全域推广列表页，请检查 Edge 登录状态。', plans: []};
  }
  const loaded = await waitFor(() => {
    const snap = readR2ManageTableSnapshot();
    if (!snap.headerReady) return null;
    if (snap.rows.length > 0 || snap.empty) return snap;
    return null;
  }, 15000, 300);

  if (!loaded) {
    return {state: 'failed', reason: '乘风全域推广列表加载超时，请检查 Edge 登录状态。', plans: []};
  }

  const {allRows, truncated} = await scanAllManagePages(readR2ManageTableSnapshot, loaded);

  if (truncated || (loaded.total > 0 && allRows.length < loaded.total)) {
    return {
      state: 'failed',
      reason: `乘风全域计划列表分页未完整加载（仅扫描 ${allRows.length}/${loaded.total} 条），已中止以避免覆盖本地缓存，请重试。`,
      plans: [],
    };
  }

  const plans = new Array(allRows.length);
  let detailFailedCount = 0;
  let cursor = 0;
  const workerCount = Math.min(4, allRows.length);
  await Promise.all(
    Array.from({length: workerCount}, async () => {
      while (cursor < allRows.length) {
        const index = cursor++;
        const row = allRows[index];
        let detail = null;
        try {
          detail = await fetchR2CampaignDetail(row.remote_plan_id);
        } catch {
          detail = null;
        }
        const detailOk = Boolean(detail);
        if (!detailOk) detailFailedCount += 1;
        const pid = detail?.productId || row.product_id || '';
        const pids = detail?.productIds?.length ? detail.productIds : (pid ? [pid] : []);
        const noteIds = detail?.noteIds || [];
        const productNotes = detail?.productNotes && Object.keys(detail.productNotes).length
          ? detail.productNotes
          : (pid ? {[pid]: [...noteIds]} : {});
        plans[index] = {
          remote_plan_id: row.remote_plan_id,
          plan_name: row.plan_name,
          product_id: pid,
          product_ids: pids,
          product_count: pids.length,
          product_notes: productNotes,
          delivery_mode: '全域推广',
          status: row.status,
          note_ids: noteIds,
          note_count: detail ? detail.noteCount : 0,
          detail_ok: detailOk,
          edit_url: row.edit_url,
          created_at: row.created_at,
        };
      }
    }),
  );

  if (allRows.length > 0 && detailFailedCount === allRows.length) {
    return {
      state: 'failed',
      reason: '无法读取乘风全域计划详情（接口异常或登录已失效），已中止以避免覆盖本地缓存，请检查登录后重试。',
      plans: [],
    };
  }

  const partialSuffix = detailFailedCount > 0
    ? `（另有 ${detailFailedCount} 条详情读取失败，已保留原缓存）`
    : '';
  return {
    state: 'synced',
    scope: 'r2',
    plans,
    total_scanned: allRows.length,
    detail_failed: detailFailedCount,
    reason: `已同步 ${plans.length} 条全域推广计划。${partialSuffix}`,
  };
}

async function runSyncPlansJob(job) {
  if (job?.scope === 'r2') {
    return runSyncR2PlansJob(job);
  }
  if (!location.pathname.startsWith('/cf/ad/manage')) {
    return {state: 'failed', reason: '未进入乘风标准推广列表页，请检查 Edge 登录状态。', plans: []};
  }
  const loaded = await waitFor(() => {
    const snap = readManageTableSnapshot();
    if (!snap.headerReady) return null;
    if (snap.rows.length > 0 || snap.empty) return snap;
    return null;
  }, 15000, 300);

  if (!loaded) {
    return {state: 'failed', reason: '乘风标准推广列表加载超时，请检查 Edge 登录状态。', plans: []};
  }

  const {allRows, truncated} = await scanAllManagePages(readManageTableSnapshot, loaded);

  if (truncated || (loaded.total > 0 && allRows.length < loaded.total)) {
    return {
      state: 'failed',
      reason: `乘风计划列表分页未完整加载（仅扫描 ${allRows.length}/${loaded.total} 条），已中止以避免覆盖本地缓存，请重试。`,
      plans: [],
    };
  }

  const targetRows = allRows
    .map(row => ({row, mode: normalizeDeliveryMode(row.delivery_mode)}))
    .filter(entry => Boolean(entry.mode));
  const plans = new Array(targetRows.length);
  let detailFailedCount = 0;
  let cursor = 0;
  const workerCount = Math.min(4, targetRows.length);
  await Promise.all(
    Array.from({length: workerCount}, async () => {
      while (cursor < targetRows.length) {
        const index = cursor++;
        const {row, mode} = targetRows[index];
        let detail = null;
        try {
          detail = await fetchCampaignDetail(row.remote_plan_id);
        } catch {
          detail = null;
        }
        const detailOk = Boolean(detail);
        if (!detailOk) detailFailedCount += 1;
        plans[index] = {
          remote_plan_id: row.remote_plan_id,
          plan_name: detail?.campaignName || row.plan_name,
          product_id: detail?.productId || '',
          product_ids: detail?.productIds || [],
          product_count: detail ? detail.productCount : 0,
          product_notes: detail?.productNotes || {},
          delivery_mode: mode,
          status: row.status,
          note_ids: detail?.noteIds || [],
          note_count: detail ? detail.noteCount : 0,
          detail_ok: detailOk,
          edit_url: row.edit_url,
          created_at: row.created_at,
        };
      }
    }),
  );

  if (targetRows.length > 0 && detailFailedCount === targetRows.length) {
    return {
      state: 'failed',
      reason: '无法读取乘风计划详情（接口异常或登录已失效），已中止以避免覆盖本地缓存，请检查登录后重试。',
      plans: [],
    };
  }

  const partialSuffix = detailFailedCount > 0
    ? `（另有 ${detailFailedCount} 条详情读取失败，已保留原缓存）`
    : '';
  const plusCount = plans.filter(p => p.delivery_mode === '托管plus').length;
  const managedCount = plans.filter(p => p.delivery_mode === '托管').length;

  return {
    state: 'synced',
    plans,
    total_scanned: allRows.length,
    detail_failed: detailFailedCount,
    reason: `已同步 ${plusCount} 条托管plus计划、${managedCount} 条托管计划（共扫描 ${allRows.length} 条标准推广计划）。${partialSuffix}`,
  };
}

function collectExistingNoteIdsFromDom(contentForm) {
  const found = new Set();
  const text = textOf(contentForm);
  const regex = /笔记\s*ID\s*[:：]\s*([0-9a-f]{24})/g;
  let m;
  while ((m = regex.exec(text)) !== null) {
    found.add(m[1]);
  }
  return found;
}

const R2_UPLOADED_COUNT = /已上传\s*(\d+)\s*篇笔记/;
const R2_RECOMMENDED_SECTION = /^(?:系统(?:智能)?推荐|智能推荐|智能优选)笔记/;
const R2_NOTE_LABEL = /笔记\s*ID\s*[:：]\s*[0-9a-f]{24}/;

function readR2EditorNotes() {
  const form = findFormByHeading('投放设置');
  if (!form) return null;
  const collect = (node, noteIds) => {
    const content = textOf(node);
    if (!visible(node) || R2_RECOMMENDED_SECTION.test(content)) return;
    const children = [...node.children];
    if (children.some(child => R2_NOTE_LABEL.test(textOf(child)))) {
      for (const child of children) collect(child, noteIds);
    } else {
      for (const id of collectExistingNoteIdsFromDom(node)) noteIds.add(id);
    }
  };
  const sections = [...form.querySelectorAll('section, fieldset, div')].filter(node => {
    const content = textOf(node);
    return visible(node) && !R2_RECOMMENDED_SECTION.test(content)
      && (/手动上传笔记/.test(content) || R2_UPLOADED_COUNT.test(content))
      && R2_NOTE_LABEL.test(content);
  });
  const scope = sections.find(node => !sections.some(child => child !== node && node.contains(child))) || form;
  const noteIds = new Set();
  collect(scope, noteIds);
  const count = (textOf(scope).match(R2_UPLOADED_COUNT) || textOf(form).match(R2_UPLOADED_COUNT))?.[1];
  return {form, scope, noteIds, count: count === undefined ? null : Number(count)};
}

async function scanR2EditorPages(editor) {
  // Only navigate a numbered paginator inside the identified manual note section.
  if (editor.scope === editor.form) return null;
  const readPages = ({scope}) => {
    const pager = [...scope.querySelectorAll('.d-pagination')].find(visible);
    return new Map([...pager?.querySelectorAll('.d-pagination-page') || []].filter(visible)
      .map(node => [Number(textOf(node.querySelector('.d-pagination-page-content') || node)), node])
      .filter(([page]) => Number.isInteger(page) && page > 0));
  };
  const pages = readPages(editor);
  const start = [...pages].find(([, node]) => isOptionSelected(node))?.[0];
  if (!start || pages.size < 2) return null;
  const selectPage = async (page, before) => {
    const target = readPages(before).get(page);
    if (!target) return null;
    if (isOptionSelected(target)) return before;
    if (isDisabled(target)) return null;
    triggerClick(target);
    return waitFor(() => {
      const next = readR2EditorNotes();
      const active = next && readPages(next).get(page);
      return active && isOptionSelected(active)
        && [...next.noteIds].some(id => !before.noteIds.has(id)) ? next : null;
    }, 3000, 150);
  };
  const ids = new Set(editor.noteIds);
  for (const page of pages.keys()) {
    if (page === start) continue;
    const next = await selectPage(page, editor);
    if (!next) {
      const current = readR2EditorNotes();
      if (current) await selectPage(start, current);
      return null;
    }
    editor = next;
    for (const id of editor.noteIds) ids.add(id);
  }
  const restored = await selectPage(start, editor);
  return restored && {...restored, noteIds: ids};
}

async function verifyR2EditorNotes(matches) {
  const ready = editor => editor && (editor.count === null || editor.count === editor.noteIds.size)
    && matches(editor.noteIds);
  const initial = await waitFor(() => {
    const editor = readR2EditorNotes();
    return ready(editor) || editor?.count > editor?.noteIds.size ? editor : null;
  }, 5000, 200);
  if (ready(initial)) return initial;
  if (initial) {
    const expand = ['展开全部笔记', '展开全部', '查看更多笔记']
      .map(label => findButton(initial.scope, label)).find(button => button && !isDisabled(button));
    if (expand) {
      triggerClick(expand);
      await pause(STEP_DELAY);
    }
    const editor = readR2EditorNotes();
    if (ready(editor)) return editor;
    if (editor) {
      const paged = await scanR2EditorPages(editor);
      if (ready(paged)) return paged;
      const scroller = [editor.scope, ...editor.scope.querySelectorAll('div, section')].find(node =>
        visible(node) && node.scrollHeight > node.clientHeight + 2
        && !R2_RECOMMENDED_SECTION.test(textOf(node)) && R2_NOTE_LABEL.test(textOf(node)));
      if (scroller) {
        const ids = new Set();
        await collectVisiblePageWithScroll(
          () => ({rows: readR2EditorNotes()?.noteIds || []}),
          rows => { for (const id of rows) ids.add(id); return 0; },
          scroller,
        );
        const scanned = {...editor, noteIds: ids};
        if (ready(scanned)) return scanned;
      }
    }
  }
  return waitFor(() => {
    const editor = readR2EditorNotes();
    return ready(editor) ? editor : null;
  }, 5000, 200);
}

async function runR2AppendNotesJob(job, evidence) {
  const remotePlanId = String(job.remote_plan_id || '').trim();
  const expectedPath = `/cf/ad/r2/create/${remotePlanId}`;
  if (
    !remotePlanId ||
    (location.pathname !== expectedPath && !location.pathname.startsWith(expectedPath + '/'))
  ) {
    return {
      state: 'failed',
      reason: `未进入目标全域计划编辑页（期望 /cf/ad/r2/create/${remotePlanId}），请检查 Edge 登录状态。`,
      evidence,
    };
  }

  const rawItems = Array.isArray(job.items) ? job.items : [];
  if (rawItems.length !== 1) {
    return {state: 'failed', reason: '追加任务仅支持单商品全域推广计划。', evidence};
  }
  const targetItem = rawItems[0];
  const targetPid = String(targetItem.product_id || '').trim();
  const requestedNotes = [...new Set((targetItem.note_ids || []).map(n => String(n).trim()).filter(Boolean))];
  if (!HEX24_RE.test(targetPid) || !requestedNotes.length || requestedNotes.some(n => !HEX24_RE.test(n))) {
    return {state: 'failed', reason: '追加任务缺少有效的商品 ID 或笔记 ID。', evidence};
  }
  const formsReady = await waitFor(() => {
    const goodsForm = findFormByHeading('选择商品');
    const deliveryForm = findFormByHeading('投放设置');
    const productIds = textOf(goodsForm).match(/(?<![0-9a-f])[0-9a-f]{24}(?![0-9a-f])/gi);
    return deliveryForm && productIds ? {deliveryForm, productIds} : null;
  }, 15000, 250);
  if (!formsReady) {
    return {state: 'failed', reason: '全域计划编辑页的商品信息未加载完成，请检查 Edge 登录状态。', evidence};
  }
  const {productIds} = formsReady;
  if (!productIds.some(pid => pid.toLowerCase() === targetPid)) {
    return {
      state: 'failed',
      reason: `编辑页商品 ID 与目标任务不一致（期望 ${targetPid}），已中止以防误改。`,
      evidence,
    };
  }

  let detail = null;
  try {
    detail = await fetchR2CampaignDetail(remotePlanId);
  } catch {
    detail = null;
  }
  const isTargetDetail = value => value?.campaignId === remotePlanId && value.productId === targetPid;
  if (!isTargetDetail(detail) || !detail.hasNoteInventory) {
    return {
      state: 'failed',
      reason: '无法核实目标全域计划及其原有手动笔记，已停止追加，未提交。',
      evidence,
    };
  }

  const existingNoteSet = new Set(detail.noteIds);
  const skippedExisting = requestedNotes.filter(nid => existingNoteSet.has(nid));
  const pendingNotes = requestedNotes.filter(nid => !existingNoteSet.has(nid));

  evidence.products = [targetPid];
  evidence.existing_note_ids = [...existingNoteSet];
  evidence.skipped_existing = skippedExisting;

  if (!pendingNotes.length) {
    return {
      state: 'published',
      reason: '所选笔记已全部存在于该线上全域计划中，无需重复追加。',
      evidence,
    };
  }

  const loadedEditor = await verifyR2EditorNotes(ids =>
    ids.size === existingNoteSet.size && [...existingNoteSet].every(nid => ids.has(nid)));
  if (!loadedEditor) {
    return {state: 'failed', reason: '编辑页手动笔记与线上原名单不一致，已停止追加，未提交。', evidence};
  }
  const {form: deliveryForm} = loadedEditor;

  // Append notes only: never touch ROI, 日预算, 新客快投, or 智能优惠券.
  if (!findButton(deliveryForm, '添加笔记')) {
    await setCheckboxByLabel(deliveryForm, '手动上传笔记', true);
  }
  const addNoteBtn = await waitFor(() => findButton(deliveryForm, '添加笔记'), 5000, 150);
  if (!addNoteBtn) {
    throw Error('开启「手动上传笔记」后找不到「添加笔记」按钮。');
  }
  const [searchReport] = await addNotesForProducts(
    deliveryForm,
    [{product_id: targetPid, note_ids: pendingNotes}],
    false,
    {touchSmartNotes: false, selectProductInDrawer: false, containerHeading: '投放设置'},
  );
  const minimumNewCount = Math.max(1, pendingNotes.length - searchReport.missing_count);
  const edited = await verifyR2EditorNotes(ids => [...existingNoteSet].every(nid => ids.has(nid))
    && pendingNotes.filter(nid => ids.has(nid)).length >= minimumNewCount);
  if (!edited || [...edited.noteIds].some(nid => !existingNoteSet.has(nid) && !pendingNotes.includes(nid))) {
    return {state: 'failed', reason: '追加后无法核实原有笔记完整保留及新笔记名单，已停止，未提交。', evidence};
  }

  const matched = pendingNotes.filter(nid => edited.noteIds.has(nid));
  const missing = pendingNotes.filter(nid => !edited.noteIds.has(nid));
  evidence.notes = [{
    product_id: targetPid, requested: pendingNotes.length, matched, missing,
    matched_count: matched.length, missing_count: missing.length,
  }];
  evidence.expected_note_ids = [...existingNoteSet, ...matched];

  const errors = collectValidationErrors();
  if (errors.length) {
    return {state: 'failed', reason: '表单校验未通过：' + errors.join('；'), evidence};
  }

  const missingCount = missing.length;
  const notesSuffixParts = [];
  if (skippedExisting.length) {
    notesSuffixParts.push(`已跳过计划内重复笔记 ${skippedExisting.length} 篇`);
  }
  if (missingCount) {
    notesSuffixParts.push(`有 ${missingCount} 篇笔记未在千帆批量搜索中命中`);
  }
  const detailSuffix = notesSuffixParts.length ? `（${notesSuffixParts.join('；')}）` : '';

  if (!job.submit) {
    return {
      state: 'filled',
      reason: '已在全域计划编辑页预填新增笔记，停在「发布推广」前（原ROI/预算/新客快投未改动）。' + detailSuffix,
      evidence,
    };
  }

  const submitted = await submitPromotion({
    ...R2_SUBMIT_OPTIONS,
    buttonLabels: ['发布推广', '保存修改', '确认修改', '保存计划', '保存'],
    successReason: '已为全域计划追加新笔记并保存。',
    redirectReason: '已为全域计划追加新笔记并跳转结果页。',
  });
  if (submitted.state === 'published') {
    for (let attempt = 0; attempt < 4; attempt++) {
      const saved = await fetchR2CampaignDetail(remotePlanId).catch(() => null);
      if (isTargetDetail(saved) && saved.hasNoteInventory) {
        evidence.saved_note_ids = saved.noteIds;
        const savedIds = new Set(saved.noteIds);
        if (savedIds.size === evidence.expected_note_ids.length
            && evidence.expected_note_ids.every(nid => savedIds.has(nid))) {
          return {...submitted, reason: submitted.reason + detailSuffix, evidence};
        }
      }
      if (attempt < 3) await pause(FAST_TEST ? 15 : 750);
    }
    return {
      state: 'uncertain',
      reason: '乘风已响应保存，但回读未能确认原有笔记及本次新增笔记完整保留，请核对线上计划。',
      evidence,
    };
  }
  return {...submitted, evidence};
}

async function runAppendNotesJob(job) {
  const remotePlanId = String(job.remote_plan_id || '').trim();
  const evidence = {
    plan_id: job.plan_id,
    remote_plan_id: remotePlanId,
    plan_name: job.plan_name || '',
    products: [],
    notes: [],
    skipped_existing: [],
  };

  if (normalizeDeliveryMode(job.delivery_mode) === '全域推广') {
    return runR2AppendNotesJob(job, evidence);
  }

  const expectedPath = `/cf/ad/create/${remotePlanId}`;
  if (
    !remotePlanId ||
    (location.pathname !== expectedPath && !location.pathname.startsWith(expectedPath + '/'))
  ) {
    return {
      state: 'failed',
      reason: `未进入目标计划编辑页（期望 /cf/ad/create/${remotePlanId}），请检查 Edge 登录状态。`,
      evidence,
    };
  }

  const formsReady = await waitFor(() => {
    const goodsForm = findFormByHeading('选择商品');
    const contentForm = findFormByHeading('投放内容');
    const planForm = findFormByHeading('计划信息');
    return goodsForm && contentForm && planForm ? {goodsForm, contentForm, planForm} : null;
  }, 15000, 250);

  if (!formsReady) {
    return {state: 'failed', reason: '计划编辑页表单未加载完成，请检查 Edge 登录状态。', evidence};
  }

  const {goodsForm, contentForm} = formsReady;
  const rawItems = Array.isArray(job.items) ? job.items : [];
  const isManaged = normalizeDeliveryMode(job.delivery_mode) === '托管';

  let detail = null;
  try {
    detail = await fetchCampaignDetail(remotePlanId);
  } catch {
    detail = null;
  }

  let normalizedItems = [];
  const existingProductIds = new Set();

  if (!isManaged) {
    const remoteMode = detail ? normalizeApiDeliveryMode(detail.deliveryMode) : '';
    if (remoteMode && remoteMode !== '托管plus') {
      return {
        state: 'failed',
        reason: `线上计划投放模式为「${remoteMode}」，与「托管plus」追加任务不一致，已中止以防误改。`,
        evidence,
      };
    }
    if (rawItems.length !== 1) {
      return {state: 'failed', reason: '追加任务仅支持单商品托管plus计划。', evidence};
    }
    const targetItem = rawItems[0];
    const targetPid = String(targetItem.product_id || '').trim();
    const requestedNotes = [...new Set((targetItem.note_ids || []).map(n => String(n).trim()).filter(Boolean))];
    if (!HEX24_RE.test(targetPid) || !requestedNotes.length) {
      return {state: 'failed', reason: '追加任务缺少有效的商品 ID 或笔记 ID。', evidence};
    }
    if (!textOf(goodsForm).includes(targetPid)) {
      return {
        state: 'failed',
        reason: `编辑页商品 ID 与目标任务不一致（期望 ${targetPid}），已中止以防误改。`,
        evidence,
      };
    }
    if (detail?.productIds?.length > 1) {
      return {
        state: 'failed',
        reason: `线上计划包含多个商品（${detail.productIds.length} 个），当前仅支持单商品托管plus计划追加，已中止以防误改。`,
        evidence,
      };
    }
    if (detail?.productId && detail.productId !== targetPid) {
      return {
        state: 'failed',
        reason: `线上计划商品 ID 校验不一致（线上 ${detail.productId}，期望 ${targetPid}），已中止以防误改。`,
        evidence,
      };
    }
    existingProductIds.add(targetPid);
    normalizedItems = [{product_id: targetPid, note_ids: requestedNotes}];
  } else {
    if (!rawItems.length || rawItems.length > 18) {
      return {state: 'failed', reason: `普通托管追加任务商品数须在 1 到 18 之间（实际 ${rawItems.length}）。`, evidence};
    }
    const seenPids = new Set();
    for (const rawItem of rawItems) {
      const pid = String(rawItem?.product_id || '').trim();
      const noteIds = [...new Set((rawItem?.note_ids || []).map(n => String(n).trim()).filter(Boolean))];
      if (!HEX24_RE.test(pid) || seenPids.has(pid) || !noteIds.length || noteIds.some(n => !HEX24_RE.test(n))) {
        return {state: 'failed', reason: '追加任务缺少有效的商品 ID 或笔记 ID。', evidence};
      }
      seenPids.add(pid);
      normalizedItems.push({product_id: pid, note_ids: noteIds});
    }
    if (!detail) {
      return {
        state: 'failed',
        reason: '未能读取线上托管计划详情（接口异常或登录已失效），无法确认当前商品数量与投放模式，已中止以防误改。',
        evidence,
      };
    }
    const remoteMode = normalizeApiDeliveryMode(detail.deliveryMode);
    if (remoteMode && remoteMode !== '托管') {
      return {
        state: 'failed',
        reason: `线上计划投放模式为「${remoteMode}」，与普通「托管」追加任务不一致，已中止以防误改。`,
        evidence,
      };
    }
    for (const pid of detail?.productIds || []) {
      if (HEX24_RE.test(pid)) existingProductIds.add(pid);
    }
    const goodsText = textOf(goodsForm);
    for (const match of goodsText.match(/(?<![0-9a-f])[0-9a-f]{24}(?![0-9a-f])/g) || []) {
      existingProductIds.add(match);
    }
  }

  const existingNoteSet = collectExistingNoteIdsFromDom(contentForm);
  if (detail?.noteIds) {
    for (const nid of detail.noteIds) existingNoteSet.add(nid);
  }
  const skippedExisting = [];
  const pendingItems = [];
  for (const item of normalizedItems) {
    const fresh = [];
    for (const nid of item.note_ids) {
      if (existingNoteSet.has(nid)) {
        if (!skippedExisting.includes(nid)) skippedExisting.push(nid);
      } else {
        fresh.push(nid);
      }
    }
    if (fresh.length) {
      pendingItems.push({product_id: item.product_id, note_ids: fresh});
    }
  }

  const newProductItems = isManaged
    ? pendingItems.filter(it => !existingProductIds.has(it.product_id))
    : [];
  if (isManaged && existingProductIds.size + newProductItems.length > 18) {
    return {
      state: 'failed',
      reason: `线上托管计划已有 ${existingProductIds.size} 个商品，本次新增 ${newProductItems.length} 个商品后将超过 18 个上限，已中止以防误改。`,
      evidence,
    };
  }

  evidence.products = pendingItems.length
    ? pendingItems.map(it => it.product_id)
    : normalizedItems.map(it => it.product_id);
  evidence.skipped_existing = skippedExisting;

  if (!pendingItems.length) {
    return {
      state: 'published',
      reason: '所选笔记已全部存在于该线上计划中，无需重复追加。',
      evidence,
    };
  }

  let creativeSectionBefore = findCreativeSection();
  if (job.pin_comment_component) {
    creativeSectionBefore = await waitFor(() => {
      const sec = findCreativeSection();
      if (!sec) return null;
      if (existingNoteSet.size === 0 || findCreativeTabs(sec).length > 0) return sec;
      return null;
    }, 5000, 200) || findCreativeSection();
  }
  const beforeIndices = new Set(
    creativeSectionBefore ? findCreativeTabs(creativeSectionBefore).map(t => t.index) : []
  );

  // Append products (when 托管 includes new products) & notes only: never touch budget, bid, targeting, plan name, AI optimize, or smart_notes.
  if (newProductItems.length) {
    const prodRes = await addProducts(newProductItems, {expectNewContentSection: false});
    evidence.added_products = prodRes.added;
  }
  const totalProductsAfter = new Set([
    ...existingProductIds,
    ...newProductItems.map(it => it.product_id),
  ]).size;
  evidence.notes = await addNotesForProducts(
    findFormByHeading('投放内容') || contentForm,
    pendingItems,
    false,
    {touchSmartNotes: false, selectProductInDrawer: totalProductsAfter > 1},
  );

  if (job.pin_comment_component) {
    const expectedAdded = evidence.notes.reduce(
      (sum, entry) => sum + (typeof entry.matched_count === 'number' ? entry.matched_count : (entry.matched?.length || 0)),
      0,
    );
    const resolveNewIndices = sec => {
      if (!sec) return [];
      const allIndices = findCreativeTabs(sec).map(t => t.index);
      if (beforeIndices.size > 0) {
        return allIndices.filter(idx => !beforeIndices.has(idx));
      }
      if (existingNoteSet.size > 0) {
        return allIndices.length >= existingNoteSet.size + expectedAdded
          ? allIndices.slice(-expectedAdded)
          : [];
      }
      return allIndices;
    };
    if (expectedAdded > 0) {
      const newIndices = await waitFor(() => {
        const sec = findCreativeSection();
        const fresh = resolveNewIndices(sec);
        return fresh.length >= expectedAdded ? fresh : null;
      }, 6000, 200) || resolveNewIndices(findCreativeSection());
      if (!newIndices.length) {
        return {
          state: 'failed',
          reason: '已添加新笔记，但未能安全定位本次新增创意标签，已中止提交以防误改或漏设「置顶评论区」。',
          evidence,
        };
      }
      evidence.creative_components = await fillCreativeComponents(
        {pin_comment_component: true},
        {onlyIndices: newIndices},
      );
    } else {
      evidence.creative_components = {pin_comment_component: true, creatives_updated: 0};
    }
  } else {
    evidence.creative_components = {pin_comment_component: false, creatives_updated: 0};
  }
  await pause(300);

  const errors = collectValidationErrors();
  if (errors.length) {
    return {state: 'failed', reason: '表单校验未通过：' + errors.join('；'), evidence};
  }

  const missingCount = evidence.notes.reduce(
    (sum, entry) => sum + (typeof entry.missing_count === 'number' ? entry.missing_count : (entry.missing?.length || 0)),
    0,
  );
  const notesSuffixParts = [];
  if (skippedExisting.length) {
    notesSuffixParts.push(`已跳过计划内重复笔记 ${skippedExisting.length} 篇`);
  }
  if (missingCount) {
    notesSuffixParts.push(`有 ${missingCount} 篇笔记未在千帆批量搜索中命中`);
  }
  const detailSuffix = notesSuffixParts.length ? `（${notesSuffixParts.join('；')}）` : '';

  if (!job.submit) {
    return {
      state: 'filled',
      reason: '已在计划编辑页预填新增笔记，停在「发布推广」前（原预算/出价/定向未改动）。' + detailSuffix,
      evidence,
    };
  }

  const submitted = await submitPromotion({
    buttonLabels: ['发布推广', '保存修改', '确认修改', '保存计划', '保存'],
    successReason: '已追加新笔记并保存计划。',
    redirectReason: '已追加新笔记并跳转结果页。',
  });
  const reason = submitted.state === 'published'
    ? (submitted.reason || '已追加新笔记并保存计划。') + detailSuffix
    : submitted.reason;
  return {...submitted, reason, evidence};
}

const handledJobIds = new Set();

chrome.runtime.onMessage.addListener((job, sender, send) => {
  if (sender.id !== chrome.runtime.id) return;
  if (job?.kind === 'ad_ping') {
    send({ready: true});
    return;
  }
  if (!job?.id) return;
  if (!['ad_plan', 'ad_sync_plans', 'ad_append_notes'].includes(job?.kind)) return;
  if (handledJobIds.has(job.id)) {
    send({
      state: job.kind === 'ad_sync_plans' ? 'failed' : 'uncertain',
      reason: '检测到重复派发同一推广任务，已阻止重复执行，请在千帆推广管理核实。',
    });
    return;
  }
  handledJobIds.add(job.id);
  const runner = job.kind === 'ad_sync_plans'
    ? runSyncPlansJob
    : job.kind === 'ad_append_notes'
      ? runAppendNotesJob
      : runAdJob;
  runner(job).then(send, error => send({state: 'failed', reason: error?.message || String(error)}));
  return true;
});
