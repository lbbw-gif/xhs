const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

class FakeClassList {
  constructor(el) {
    this.el = el;
  }
  _set() {
    return new Set(String(this.el.className || '').split(/\s+/).filter(Boolean));
  }
  _save(set) {
    this.el.className = [...set].join(' ');
  }
  contains(name) {
    return this._set().has(name);
  }
  add(...names) {
    const s = this._set();
    names.forEach(n => s.add(n));
    this._save(s);
  }
  remove(...names) {
    const s = this._set();
    names.forEach(n => s.delete(n));
    this._save(s);
  }
}

class FakeElement {
  constructor(tagName, {text = '', className = '', attrs = {}, type = '', value = '', checked = false, disabled = false, hidden = false} = {}) {
    this.tagName = tagName.toUpperCase();
    this._text = text;
    this.className = className;
    this.attrs = {...attrs};
    this.type = type;
    this.value = value;
    this.checked = checked;
    this.disabled = disabled;
    this.hidden = hidden;
    this.children = [];
    this.parentElement = null;
    this.listeners = {};
    this.style = {};
    this.classList = new FakeClassList(this);
    this.scrollCalls = [];
    this.focusCalls = [];
  }
  append(...nodes) {
    for (const n of nodes) {
      n.parentElement = this;
      this.children.push(n);
    }
    return this;
  }
  remove() {
    if (!this.parentElement) return;
    const idx = this.parentElement.children.indexOf(this);
    if (idx >= 0) this.parentElement.children.splice(idx, 1);
    this.parentElement = null;
  }
  get nextElementSibling() {
    if (!this.parentElement) return null;
    const siblings = this.parentElement.children;
    const idx = siblings.indexOf(this);
    return idx >= 0 && idx + 1 < siblings.length ? siblings[idx + 1] : null;
  }
  contains(node) {
    for (; node; node = node.parentElement) {
      if (node === this) return true;
    }
    return false;
  }
  get innerText() {
    if (this.hidden) return '';
    if (!this.children.length) return this._text;
    const parts = [];
    if (this._text) parts.push(this._text);
    for (const c of this.children) {
      const t = c.innerText;
      if (t) parts.push(t);
    }
    return parts.join(' ');
  }
  set innerText(v) {
    this._text = String(v);
  }
  get textContent() {
    return this.innerText;
  }
  get placeholder() {
    return this.attrs.placeholder || '';
  }
  getAttribute(name) {
    return this.attrs[name] ?? null;
  }
  setAttribute(name, val) {
    this.attrs[name] = String(val);
  }
  getClientRects() {
    let cur = this;
    while (cur) {
      if (cur.hidden) return [];
      cur = cur.parentElement;
    }
    if (this.tagName === 'INPUT' && this.type === 'checkbox') {
      // Simulate real Chengfeng 0x0 hidden native checkbox input
      return [];
    }
    return [{width: 20, height: 20}];
  }
  addEventListener(type, fn) {
    (this.listeners[type] ||= []).push(fn);
  }
  dispatchEvent(event) {
    for (const fn of this.listeners[event.type] || []) fn(event);
    if (event.bubbles && this.parentElement) this.parentElement.dispatchEvent(event);
    return true;
  }
  click() {
    if (this.disabled) return;
    this.dispatchEvent({type: 'click', bubbles: true, target: this});
  }
  scrollIntoView(opts) {
    this.scrollCalls.push(opts ?? true);
  }
  focus(opts) {
    this.focusCalls.push(opts ?? true);
  }
  closest(selector) {
    let cur = this;
    while (cur) {
      if (matchesSimple(cur, selector)) return cur;
      cur = cur.parentElement;
    }
    return null;
  }
  querySelectorAll(selector) {
    const out = [];
    const walk = node => {
      for (const child of node.children) {
        if (matchesSimple(child, selector)) out.push(child);
        walk(child);
      }
    };
    walk(this);
    return out;
  }
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }
}

function matchesSingle(el, sel) {
  sel = sel.trim();
  if (!sel) return false;
  if (sel === '*') return true;
  const attrRegex = /\[([^\]=*^$]+)(?:([*^$]?=)["']?([^"'\]]+)["']?)?\]/g;
  let rest = sel;
  let m;
  while ((m = attrRegex.exec(sel))) {
    const [, attr, op, val] = m;
    const actual = attr === 'type' ? el.type : el.getAttribute(attr);
    if (op === undefined) {
      if (actual === null || actual === '') return false;
    } else if (op === '=') {
      if (actual !== val) return false;
    } else if (op === '*=') {
      if (!String(actual || '').includes(val)) return false;
    }
    rest = rest.replace(m[0], '');
  }
  if (rest.includes(':not([type])')) {
    if (el.type) return false;
    rest = rest.replace(':not([type])', '');
  }
  const parts = rest.split('.');
  const tag = parts[0];
  const classes = parts.slice(1).filter(Boolean);
  if (tag && el.tagName !== tag.toUpperCase()) return false;
  for (const cls of classes) {
    if (!el.classList.contains(cls)) return false;
  }
  return true;
}

function matchesSimple(el, selectorList) {
  return selectorList.split(',').some(part => matchesSingle(el, part));
}

function buildSyntheticChengfengDom({availableProducts, availableNotes, failPublish = false, formErrorText = '', staticHelpText = '', hideModalNoteIds = false, failedIdsInModal = false, skipDomNoteIds = false, onPublish = null}) {
  const state = {
    modeTab: 'all_site',
    selectedProducts: [],
    selectedNotes: {},
    submitted: false,
    values: {},
    clicks: [],
  };

  const body = new FakeElement('body');
  const doc = {
    body,
    querySelectorAll: s => body.querySelectorAll(s),
    querySelector: s => body.querySelector(s),
  };

  function el(tag, opts, ...kids) {
    const node = new FakeElement(tag, opts);
    if (kids.length) node.append(...kids);
    return node;
  }

  function makeCheckbox(labelText, initialChecked = false, disabled = false) {
    const input = el('input', {type: 'checkbox', checked: initialChecked, disabled});
    const wrapper = el('div', {className: 'd-checkbox d-checkbox-main'}, input);
    wrapper.addEventListener('click', () => {
      if (!input.disabled) input.checked = !input.checked;
    });
    const row = el('div', {className: 'check-row'}, wrapper, el('span', {text: labelText}));
    return {row, input, wrapper};
  }

  function makeOptionRow(rowLabel, options, defaultSelected, {onSelect, allowConfirm = false, cardMode = false} = {}) {
    const buttons = [];
    const container = el('div', {className: 'form-row'}, el('span', {text: rowLabel}));
    const btnGroup = el('div', {className: 'btn-group'});
    for (const opt of options) {
      const label = typeof opt === 'string' ? opt : opt.label;
      const desc = typeof opt === 'string' ? '' : (opt.desc || '');
      const text = desc ? `${label} ${desc}` : label;
      const btn = el(cardMode ? 'div' : 'button', {
        className: 'd-button bold --color-primary' + (label === defaultSelected ? ' active' : ''),
        text,
      });
      btn.addEventListener('click', () => {
        const apply = () => {
          buttons.forEach(b => b.classList.remove('active'));
          btn.classList.add('active');
          state.values[rowLabel] = label;
          onSelect?.(label);
        };
        if (allowConfirm && state.values[rowLabel] !== label && state.selectedProducts.length > 0) {
          showConfirmModal('确认要修改吗？', '确认修改', apply);
        } else {
          apply();
        }
      });
      buttons.push(btn);
      btnGroup.append(btn);
    }
    state.values[rowLabel] = defaultSelected;
    container.append(btnGroup);
    return {container, buttons};
  }

  function showConfirmModal(title, confirmText, onConfirm) {
    // Use div.d-button to match real Chengfeng D-UI modal buttons (not only native <button>)
    const okBtn = el('div', {className: 'd-button d-button-primary', attrs: {role: 'button'}, text: confirmText});
    const modal = el('div', {className: 'd-modal', attrs: {role: 'dialog'}},
      el('h6', {text: title}),
      el('div', {className: 'd-button', text: '取消'}),
      okBtn
    );
    okBtn.addEventListener('click', () => {
      modal.remove();
      onConfirm();
    });
    body.append(modal);
  }

  function renderStandardPage() {
    body.children.slice().forEach(c => c.remove());
    state.modeTab = 'standard';
    body.append(el('div', {text: '新建标准推广'}));

    // 1. Basic form
    const basicForm = el('form', {}, el('h5', {text: '基础信息'}));
    basicForm.append(
      makeOptionRow('营销目标', [{label: '商品推广', desc: '引导下单'}], '商品推广', {cardMode: true}).container,
      makeOptionRow('营销场景', [
        {label: '日常销售', desc: '满足日常销售'},
        {label: '笔记加热', desc: '加热'},
        {label: '新客转化', desc: '新客'},
      ], '日常销售', {cardMode: true}).container,
      makeOptionRow('广告类型', ['通投广告', '搜索广告'], '通投广告', {cardMode: true}).container,
      makeOptionRow('投放模式', [
        {label: '托管plus', desc: '成本稳 拿量多 推荐'},
        {label: '托管'},
      ], '托管plus', {cardMode: true}).container,
    );
    body.append(basicForm);

    // 2. Goods form
    const goodsForm = el('form', {}, el('h5', {text: '选择商品'}));
    const addGoodsBtn = el('button', {text: '添加商品'});
    goodsForm.append(addGoodsBtn);
    body.append(goodsForm);

    // Dynamic content & AI sections (hidden until products added)
    const contentForm = el('form', {hidden: true}, el('h5', {text: '投放内容'}));
    const smartNotesCb = makeCheckbox('智能优选账户笔记', true);
    const addNotesBtn = el('button', {text: '添加笔记'});
    contentForm.append(smartNotesCb.row, addNotesBtn);
    body.append(contentForm);

    state.creativePinComments = [];
    const creativeSection = el('div', {hidden: true}, el('h5', {text: '创意信息'}));
    const creativeHeader = el('div', {text: '已选创意'});
    const creativeTabsHost = el('div', {className: 'creative-tabs'});
    const creativeBodyHost = el('div', {className: 'creative-body'});
    creativeSection.append(creativeHeader, creativeTabsHost, creativeBodyHost);
    body.append(creativeSection);

    function renderCreativeSection() {
      const allSelectedNotes = Object.values(state.selectedNotes).flat();
      state.creativePinComments = allSelectedNotes.map(() => false);
      creativeTabsHost.children.slice().forEach(c => c.remove());
      creativeBodyHost.children.slice().forEach(c => c.remove());
      if (!allSelectedNotes.length) {
        creativeSection.hidden = true;
        return;
      }
      creativeSection.hidden = false;
      creativeHeader.innerText = `已选创意 (${allSelectedNotes.length})`;
      let activeIndex = 0;
      const renderActiveCreative = () => {
        creativeBodyHost.children.slice().forEach(c => c.remove());
        const capsuleCb = makeCheckbox('互动胶囊区', true, true);
        const pinCb = makeCheckbox('置顶评论区', state.creativePinComments[activeIndex]);
        pinCb.wrapper.addEventListener('click', () => {
          state.creativePinComments[activeIndex] = pinCb.input.checked;
        });
        const posRow = el('div', {className: 'form-row'},
          el('span', {text: '组件位置'}),
          capsuleCb.row,
          pinCb.row
        );
        creativeBodyHost.append(
          el('div', {text: '转化组件'}),
          posRow
        );
      };
      const tabs = [];
      allSelectedNotes.forEach((_, idx) => {
        const labelNode = el('span', {text: `创意${idx + 1}`});
        const closeBtn = el('span', {className: 'close-icon', text: '×'});
        const tabEl = el('div', {
          className: 'd-tab' + (idx === 0 ? ' active' : ''),
          attrs: {role: 'tab', 'aria-selected': idx === 0 ? 'true' : 'false'},
        }, labelNode, closeBtn);
        tabEl.addEventListener('click', () => {
          activeIndex = idx;
          tabs.forEach((t, i) => {
            t.setAttribute('aria-selected', i === idx ? 'true' : 'false');
            if (i === idx) t.classList.add('active');
            else t.classList.remove('active');
          });
          renderActiveCreative();
        });
        tabs.push(tabEl);
        creativeTabsHost.append(tabEl);
      });
      renderActiveCreative();
    }

    const aiSection = el('div', {hidden: true}, el('h5', {text: 'AI智能优化'}));
    const aiMasterSw = el('div', {
      className: 'd-switch d-switch-checked',
      attrs: {role: 'switch', 'aria-checked': 'true'},
    });
    aiMasterSw.addEventListener('click', () => {
      const next = aiMasterSw.getAttribute('aria-checked') !== 'true';
      aiMasterSw.setAttribute('aria-checked', String(next));
      if (next) aiMasterSw.classList.add('d-switch-checked');
      else aiMasterSw.classList.remove('d-switch-checked');
    });
    const aiMasterRow = el('div', {className: 'check-row'}, aiMasterSw, el('span', {text: '开启后，系统将为您自动优化创意内容'}));
    const aiNote = makeCheckbox('AI智能笔记', true);
    const aiCover = makeCheckbox('封面优化', true);
    const aiTitle = makeCheckbox('标题优化', true);
    aiSection.append(aiMasterRow, aiNote.row, aiCover.row, aiTitle.row);
    body.append(aiSection);

    // Product picker drawer
    addGoodsBtn.addEventListener('click', () => {
      const searchInput = el('input', {type: 'text', attrs: {placeholder: '搜索商品ID'}});
      const listHost = el('div', {className: 'goods-list'});
      const confirmBtn = el('button', {text: '确认添加'});
      const drawer = el('div', {className: 'd-drawer d-drawer-right good-select-drawer'},
        el('h6', {text: '添加商品'}),
        searchInput,
        listHost,
        confirmBtn
      );
      const checkedSet = new Set();
      const renderRows = query => {
        listHost.children.slice().forEach(c => c.remove());
        for (const pid of availableProducts) {
          if (query && !pid.includes(query)) continue;
          const cb = makeCheckbox(`商品ID ${pid}`, checkedSet.has(pid));
          cb.wrapper.addEventListener('click', () => {
            if (cb.input.checked) checkedSet.add(pid);
            else checkedSet.delete(pid);
          });
          listHost.append(el('div', {className: 'd-tr'}, cb.row));
        }
      };
      searchInput.addEventListener('keydown', e => {
        if (e.key === 'Enter') renderRows(searchInput.value.trim());
      });
      confirmBtn.addEventListener('click', () => {
        state.selectedProducts = [...checkedSet];
        drawer.remove();
        if (state.selectedProducts.length) {
          contentForm.hidden = false;
          aiSection.hidden = false;
        }
      });
      renderRows('');
      body.append(drawer);
    });

    // Notes picker drawer
    addNotesBtn.addEventListener('click', () => {
      let currentPid = state.selectedProducts[0];
      const leftList = el('div', {className: 'left-goods'});
      for (const pid of state.selectedProducts) {
        const card = el('div', {text: `商品ID：${pid}`});
        card.addEventListener('click', () => { currentPid = pid; });
        leftList.append(card);
      }
      const batchBtn = el('button', {text: 'ID批量添加'});
      const confirmDrawerBtn = el('button', {text: '确认添加'});
      const drawer = el('div', {className: 'd-drawer', attrs: {role: 'dialog'}},
        el('h6', {text: '添加笔记'}),
        leftList,
        batchBtn,
        confirmDrawerBtn
      );
      batchBtn.addEventListener('click', () => {
        const rowsHost = el('div', {className: 'batch-id-rows'});
        const addRowInput = () => {
          const idx = rowsHost.children.length + 1;
          const inp = el('input', {type: 'text', attrs: {placeholder: '回车输入多个 ID，最多 100 条'}});
          inp.addEventListener('keydown', e => {
            if (e.key === 'Enter' && inp.value.trim()) {
              addRowInput();
            }
          });
          rowsHost.append(el('div', {className: 'id-row'}, el('span', {text: String(idx)}), inp));
          return inp;
        };
        addRowInput();
        const searchBtn = el('button', {text: '搜索'});
        const matchedHost = el('div', {text: '请先在左侧输入笔记 ID 并搜索'});
        const confirmBatchBtn = el('button', {text: '确认添加', disabled: true});
        const modal = el('div', {className: 'd-modal', attrs: {role: 'dialog'}},
          el('h6', {text: '批量添加'}),
          el('div', {text: '已选择笔记 ID'}),
          rowsHost,
          searchBtn,
          matchedHost,
          confirmBatchBtn
        );
        let matchedNow = [];
        searchBtn.addEventListener('click', () => {
          const ids = rowsHost.querySelectorAll('input').map(i => i.value.trim()).filter(Boolean);
          const pool = new Set(availableNotes[currentPid] || []);
          matchedNow = ids.filter(id => pool.has(id));
          const failedNow = ids.filter(id => !pool.has(id));
          const failCount = failedNow.length;
          if (matchedNow.length) {
            if (hideModalNoteIds) {
              if (failCount > 0) {
                matchedHost.innerText = failedIdsInModal
                  ? `共 ${matchedNow.length} 项 ${failCount}个ID搜索失败：${failedNow.join('、')}`
                  : `共 ${matchedNow.length} 项 ${failCount}个ID搜索失败`;
              } else {
                matchedHost.innerText = `共 ${matchedNow.length} 项 已选择笔记标题`;
              }
            } else {
              matchedHost.innerText = '已命中：' + matchedNow.join(' ');
            }
            confirmBatchBtn.disabled = false;
          } else {
            matchedHost.innerText = '未找到匹配笔记 共 0 项';
            confirmBatchBtn.disabled = true;
          }
        });
        confirmBatchBtn.addEventListener('click', () => {
          state.selectedNotes[currentPid] = [...matchedNow];
          modal.remove();
        });
        body.append(modal);
      });
      confirmDrawerBtn.addEventListener('click', () => {
        if (hideModalNoteIds && !skipDomNoteIds) {
          for (const pid of state.selectedProducts) {
            for (const nid of state.selectedNotes[pid] || []) {
              contentForm.append(el('div', {text: `已选笔记 笔记ID：${nid}`}));
            }
          }
        }
        drawer.remove();
        renderCreativeSection();
      });
      body.append(drawer);
    });

    // 3. Delivery config form
    const configForm = el('form', {}, el('h5', {text: '投放设置'}));
    const bidInput = el('input', {type: 'text', attrs: {placeholder: '请输入'}});
    bidInput.addEventListener('input', () => { state.values.bid = bidInput.value; });
    const makeGridSwitch = (rowNum, labelText, initialChecked = true) => {
      const sw = el('div', {
        className: 'd-switch' + (initialChecked ? ' d-switch-checked' : ''),
        attrs: {role: 'switch', 'aria-checked': String(initialChecked)},
      });
      sw.addEventListener('click', () => {
        const next = sw.getAttribute('aria-checked') !== 'true';
        sw.setAttribute('aria-checked', String(next));
        if (next) sw.classList.add('d-switch-checked');
        else sw.classList.remove('d-switch-checked');
      });
      const td1 = el('div', {className: 'd-td'}, sw);
      td1.style.gridRowStart = String(rowNum);
      const td2 = el('div', {className: 'd-td'}, el('span', {text: labelText}));
      td2.style.gridRowStart = String(rowNum);
      return {td1, td2, isChecked: () => sw.getAttribute('aria-checked') === 'true'};
    };
    const fastLive = makeGridSwitch(2, '直播快投', true);
    const fastSearch = makeGridSwitch(3, '搜索快投', true);
    const fastNew = makeGridSwitch(4, '新客快投', true);
    const fastGrid = el('div', {className: 'd-table'},
      fastLive.td1, fastLive.td2,
      fastSearch.td1, fastSearch.td2,
      fastNew.td1, fastNew.td2,
    );
    const budgetInput = el('input', {type: 'text', hidden: true, attrs: {placeholder: '请输入'}});
    budgetInput.addEventListener('input', () => { state.values.daily_budget = budgetInput.value; });
    const speedRow = makeOptionRow('投放速率', ['加速投放', '匀速投放'], '加速投放');
    speedRow.container.hidden = true;
    const budgetInputWrap = el('div', {className: 'budget-input-wrap', hidden: true}, budgetInput, el('span', {text: '元'}));
    const budgetRow = makeOptionRow('日预算', ['不限', '自定义预算'], '不限', {
      onSelect: val => {
        const show = val === '自定义预算';
        budgetInputWrap.hidden = !show;
        budgetInput.hidden = !show;
        speedRow.container.hidden = !show;
      },
    });
    const budgetBlock = el('div', {className: 'budget-block'}, budgetRow.container, budgetInputWrap);
    const oneClick = makeCheckbox('一键起量', false);
    configForm.append(
      makeOptionRow('推广目标', ['7日总支付ROI', '7日总支付订单量', '1日总支付ROI', '商品访客量'], '7日总支付ROI').container,
      makeOptionRow('投放方式', ['控成本投放', '放量投放'], '控成本投放').container,
      el('div', {className: 'form-row'}, el('span', {text: '出价'}), bidInput),
      el('div', {className: 'fast-bid'}, el('span', {text: '快投设置'}), fastGrid),
      makeOptionRow('投放时间', ['从今天起长期投放', '设置开始与结束日期'], '从今天起长期投放').container,
      budgetBlock,
      speedRow.container,
      oneClick.row
    );
    body.append(configForm);

    // 4. Targeting form
    const targetForm = el('form', {}, el('h5', {text: '定向设置'}));
    const ageContainer = el('div', {className: 'form-row'}, el('span', {text: '年龄'}));
    const ageGroup = el('div', {className: 'btn-group'});
    const ageButtons = new Map();
    state.selectedAges = new Set(['不限']);
    for (const label of ['不限', '18-22', '23-27', '28-32', '>32']) {
      const btn = el('button', {className: 'd-button' + (label === '不限' ? ' active' : ''), text: label});
      btn.addEventListener('click', () => {
        if (label === '不限') {
          state.selectedAges = new Set(['不限']);
        } else {
          state.selectedAges.delete('不限');
          if (state.selectedAges.has(label)) state.selectedAges.delete(label);
          else state.selectedAges.add(label);
        }
        for (const [k, b] of ageButtons.entries()) {
          if (state.selectedAges.has(k)) b.classList.add('active');
          else b.classList.remove('active');
        }
      });
      ageButtons.set(label, btn);
      ageGroup.append(btn);
    }
    ageContainer.append(ageGroup);
    targetForm.append(
      makeOptionRow('人群定向', ['智能定向', '高级定向'], '智能定向').container,
      makeOptionRow('性别', ['不限', '男', '女'], '不限').container,
      ageContainer,
      makeOptionRow('定向拓展', ['不开启', '开启'], '开启').container,
    );
    body.append(targetForm);

    // 5. Plan info form
    const nameInput = el('input', {type: 'text', value: '默认计划名'});
    nameInput.addEventListener('input', () => { state.values.plan_name = nameInput.value; });
    const infoForm = el('form', {},
      el('h5', {text: '计划信息'}),
      el('div', {className: 'form-row'}, el('span', {text: '计划名称'}), nameInput),
    );
    body.append(infoForm);

    if (formErrorText) {
      body.append(el('div', {className: 'd-form-item-error', text: formErrorText}));
    }
    if (staticHelpText) {
      body.append(el('div', {text: staticHelpText}));
    }

    const publishBtn = el('button', {text: '发布推广'});
    publishBtn.addEventListener('click', () => {
      state.submitted = true;
      if (onPublish) {
        onPublish(body);
      } else if (failPublish) {
        body.append(el('div', {className: 'd-message', attrs: {role: 'alert'}, text: '出价不能低于最低限制，发布失败'}));
      } else {
        body.append(el('div', {className: 'd-message', text: '计划创建成功'}));
      }
    });
    body.append(publishBtn);

    state.getCheckboxes = () => ({
      smartNotes: smartNotesCb.input.checked,
      fastLive: fastLive.isChecked(),
      fastSearch: fastSearch.isChecked(),
      fastNew: fastNew.isChecked(),
      oneClick: oneClick.input.checked,
      aiMaster: aiMasterSw.getAttribute('aria-checked') === 'true',
      aiNote: aiNote.input.checked,
      aiCover: aiCover.input.checked,
      aiTitle: aiTitle.input.checked,
    });
  }

  // Initial state: landed on 全域推广 tab -> clicking 标准推广 triggers 确认切换 modal
  body.append(el('div', {text: '新建全域推广'}));
  const stdTab = el('button', {text: '标准推广'});
  stdTab.addEventListener('click', () => {
    showConfirmModal('切换投放方式？', '确认切换', renderStandardPage);
  });
  body.append(stdTab);

  return {document: doc, state};
}

function runContentScript(dom, job, opts = {}) {
  let listener;
  const chrome = {
    runtime: {
      id: 'a'.repeat(32),
      onMessage: {addListener: fn => { listener = fn; }},
    },
  };
  const loc = opts.location || {
    origin: 'https://chengfeng.xiaohongshu.com',
    href: 'https://chengfeng.xiaohongshu.com/cf/ad/new-customer-trial/create?type=standard',
    pathname: '/cf/ad/new-customer-trial/create',
  };
  const context = {
    __AD_FAST_TEST__: true,
    chrome,
    document: dom.document,
    location: loc,
    URL,
    fetch: opts.fetch,
    getComputedStyle: () => ({display: 'block', visibility: 'visible'}),
    HTMLInputElement: {prototype: {}},
    HTMLTextAreaElement: {prototype: {}},
    Event: class { constructor(type, opts = {}) { this.type = type; this.bubbles = Boolean(opts.bubbles); } },
    KeyboardEvent: class { constructor(type, opts = {}) { this.type = type; Object.assign(this, opts); } },
    setTimeout: (fn, ms, ...args) => setTimeout(fn, Math.min(Number(ms) || 0, 25), ...args),
    clearTimeout,
    Date,
    Promise,
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../edge-qianfan/chengfeng_ad.js'), 'utf8'), context);
  return new Promise(resolve => {
    const handled = listener(job, {id: chrome.runtime.id}, resolve);
    assert.equal(handled, true);
  });
}

async function testWorkerAdPlanFlow() {
  const binding = '1'.repeat(32);
  const event = () => ({addListener: () => {}});
  const openedTabs = [];
  const closedTabs = [];
  const results = [];
  const sentAdJobs = [];
  let notify;
  let onAlarm;
  let onDisconnect;
  let pendingAd;
  let disconnectOnJobId = null;
  let lostReceipt;
  const port = {
    onMessage: {addListener: cb => { notify = cb; }},
    onDisconnect: {addListener: cb => { onDisconnect = cb; }},
    postMessage: () => {},
  };
  const chrome = {
    runtime: {
      id: 'a'.repeat(32),
      connectNative: () => port,
      onInstalled: event(),
      onStartup: event(),
      onMessage: event(),
      sendNativeMessage: async (_, msg) => {
        if (msg.method === 'ad_next') return pendingAd || {};
        if (msg.method === 'ad_result') {
          if (msg.id === 'ad-pub' && !lostReceipt) {
            lostReceipt = msg;
            throw new Error('temporary native transport failure');
          }
          results.push(msg);
          pendingAd = undefined;
          return {accepted: true};
        }
        return {};
      },
    },
    storage: {local: {get: async () => ({binding})}, onChanged: event()},
    alarms: {onAlarm: {addListener: cb => { onAlarm = cb; }}},
    windows: {getLastFocused: async () => ({id: 9})},
    tabs: {
      create: async opts => {
        const tab = {id: openedTabs.length + 1, windowId: 9, ...opts};
        openedTabs.push(tab);
        return tab;
      },
      sendMessage: async (_, msg) => {
        if (msg?.kind === 'ad_ping') return {ready: true};
        sentAdJobs.push(msg.id);
        if (msg.id === disconnectOnJobId) {
          throw new Error('The message port closed before a response was received.');
        }
        if (msg.kind === 'ad_sync_plans') {
          return {state: 'synced', plans: []};
        }
        return {state: msg.submit ? 'published' : 'filled', reason: 'ok'};
      },
      remove: async id => { closedTabs.push(id); },
    },
  };
  const tick = () => new Promise(r => setImmediate(r));
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../edge-qianfan/worker.js'), 'utf8'), {chrome, crypto, setTimeout});
  await tick();

  // 1) submit=false keeps tab open for user inspection
  pendingAd = {id: 'ad-fill', kind: 'ad_plan', submit: false};
  notify({id: 'ad-fill', kind: 'ad_plan'});
  await tick();
  await tick();
  assert.equal(results[0].result.state, 'filled');
  assert.deepEqual(closedTabs, []);

  // 2) submit=true + published closes tab cleanly
  pendingAd = {id: 'ad-pub', kind: 'ad_plan', submit: true};
  notify({id: 'ad-pub', kind: 'ad_plan'});
  await new Promise(resolve => setTimeout(resolve, 650));
  assert.deepEqual(results[1], lostReceipt);
  assert.equal(sentAdJobs.filter(id => id === 'ad-pub').length, 1);
  assert.equal(results[1].result.state, 'published');
  assert.deepEqual(closedTabs, [2]);

  // 3) Disconnect after ad_plan dispatch must NEVER retry and must report uncertain without closing tab
  disconnectOnJobId = 'ad-disconnect';
  pendingAd = {id: 'ad-disconnect', kind: 'ad_plan', submit: true};
  notify({id: 'ad-disconnect', kind: 'ad_plan'});
  await tick();
  await tick();
  assert.equal(sentAdJobs.filter(id => id === 'ad-disconnect').length, 1);
  assert.equal(results[2].result.state, 'uncertain');
  assert.deepEqual(closedTabs, [2]);

  // 4) Alarm fallback while disconnected must run ad_plan after collect() finishes
  disconnectOnJobId = null;
  onDisconnect();
  pendingAd = {id: 'ad-alarm', kind: 'ad_plan', submit: true};
  onAlarm({name: 'qianfan'});
  for (let i = 0; i < 6; i++) await tick();
  assert.equal(results[3].id, 'ad-alarm');
  assert.equal(results[3].result.state, 'published');

  // 5) ad_sync_plans opens manage?type=standard and closes tab when state === 'synced'
  pendingAd = {id: 'ad-sync-1', kind: 'ad_sync_plans'};
  notify({id: 'ad-sync-1', kind: 'ad_sync_plans'});
  await tick();
  await tick();
  const syncTab = openedTabs[openedTabs.length - 1];
  assert.equal(syncTab.url, 'https://chengfeng.xiaohongshu.com/cf/ad/manage?type=standard');
  assert.equal(results[results.length - 1].result.state, 'synced');
  assert.ok(closedTabs.includes(syncTab.id));

  // 6) ad_append_notes opens edit_url directly, keeps tab on filled
  pendingAd = {
    id: 'ad-append-1',
    kind: 'ad_append_notes',
    remote_plan_id: '238764762',
    edit_url: 'https://chengfeng.xiaohongshu.com/cf/ad/create/238764762?from=manage',
    submit: false,
  };
  notify({id: 'ad-append-1', kind: 'ad_append_notes'});
  await tick();
  await tick();
  const appendTab = openedTabs[openedTabs.length - 1];
  assert.equal(appendTab.url, 'https://chengfeng.xiaohongshu.com/cf/ad/create/238764762?from=manage');
  assert.equal(results[results.length - 1].result.state, 'filled');
  assert.ok(!closedTabs.includes(appendTab.id));

  // 7) R2 worker routing for ad_plan, ad_sync_plans (scope=r2), and ad_append_notes (全域推广)
  pendingAd = {id: 'r2-plan-1', kind: 'ad_plan', config: {ad_mode: 'r2', delivery_mode: '全域推广'}, submit: true};
  notify({id: 'r2-plan-1', kind: 'ad_plan'});
  await tick();
  await tick();
  assert.equal(openedTabs[openedTabs.length - 1].url, 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create?marketingDemand=1&from=manage');

  pendingAd = {id: 'r2-sync-1', kind: 'ad_sync_plans', scope: 'r2'};
  notify({id: 'r2-sync-1', kind: 'ad_sync_plans'});
  await tick();
  await tick();
  assert.equal(openedTabs[openedTabs.length - 1].url, 'https://chengfeng.xiaohongshu.com/cf/ad/manage?type=increment');

  pendingAd = {id: 'r2-append-1', kind: 'ad_append_notes', remote_plan_id: '880001', delivery_mode: '全域推广', submit: false};
  notify({id: 'r2-append-1', kind: 'ad_append_notes'});
  await tick();
  await tick();
  assert.equal(openedTabs[openedTabs.length - 1].url, 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create/880001?from=manage');
}

function makeDoc() {
  const body = new FakeElement('body');
  return {
    body,
    querySelectorAll: s => body.querySelectorAll(s),
    querySelector: s => body.querySelector(s),
  };
}

function el(tag, opts, ...kids) {
  const node = new FakeElement(tag, opts);
  if (kids.length) node.append(...kids);
  return node;
}

function buildSyntheticManageDom(pages, {storeName = '', breakPagination = false} = {}) {
  const doc = makeDoc();
  const body = doc.body;
  let currentPage = 0;

  if (storeName) {
    body.append(el('header', {}, el('span', {text: storeName})));
  }

  const headerTable = el('table', {className: 'd-new-table'},
    el('thead', {},
      el('tr', {},
        el('th', {text: '计划名称'}),
        el('th', {text: '操作'}),
        el('th', {text: '计划状态'}),
        el('th', {text: '投放模式'}),
        el('th', {text: '计划创建时间'}),
      ),
    ),
  );
  const tbody = el('tbody');
  const dataTable = el('table', {className: 'd-new-table'}, tbody);
  const totalCount = pages.reduce((s, p) => s + p.length, 0);
  const pager = el('div', {className: 'pagination'});
  const nextBtn = el('button', {text: '下一页', attrs: {title: '下一页'}});

  function renderPage() {
    tbody.children.length = 0;
    for (const row of pages[currentPage]) {
      const editLink = el('a', {text: '编辑', attrs: {href: `/cf/ad/create/${row.id}?from=manage`}});
      tbody.append(el('tr', {},
        el('td', {text: `${row.name} ID: ${row.id}`}),
        el('td', {}, el('span', {text: '详情'}), editLink),
        el('td', {text: row.status}),
        el('td', {text: row.mode}),
        el('td', {text: row.created}),
      ));
    }
    pager.children.length = 0;
    nextBtn.disabled = currentPage >= pages.length - 1;
    pager.append(el('span', {text: `共 ${totalCount} 条，${pages.length} 页`}), nextBtn);
  }

  nextBtn.addEventListener('click', () => {
    if (breakPagination) return;
    if (currentPage < pages.length - 1) {
      currentPage += 1;
      renderPage();
    }
  });

  body.append(el('h5', {text: '标准推广列表'}), headerTable, dataTable, pager);
  renderPage();
  return {document: doc};
}

function buildSyntheticEditDom({
  productId = '',
  productIds = null,
  availableProducts = [],
  planName = '通投-托管plus__20261126_01',
  existingNotes = [],
  existingPinStates = [false, true],
  availableNotes = [],
  notesByProduct = null,
  initialBid = '5',
  initialBudget = '300',
  initialGender = '不限',
  initialSmartNotes = true,
  hideInitialSingleTab = false,
  suppressNewCreativeTabs = false,
  suppressAddedGoodsRender = false,
}) {
  const initialProductIds = productIds ? [...productIds] : (productId ? [productId] : []);
  const doc = makeDoc();
  const body = doc.body;
  const state = {
    submitted: false,
    addedProducts: [],
    addedNotes: [],
    selectedProductInDrawer: null,
    selectedProductsInDrawer: [],
    creativePinComments: [...existingPinStates],
    untouchedChecks: {
      bidChanged: false,
      budgetChanged: false,
      genderChanged: false,
      smartNotesChanged: false,
      planNameChanged: false,
    },
  };

  // Goods form
  const goodsListDiv = el('div', {className: 'selected-goods'},
    ...initialProductIds.map(pid => el('div', {text: `测试商品 商品ID：${pid}`})),
  );
  const goodsForm = el('form', {},
    el('h5', {text: '选择商品'}),
    goodsListDiv,
  );
  const currentProducts = [...initialProductIds];
  if (availableProducts.length) {
    const addGoodsBtn = el('button', {text: '添加商品'});
    addGoodsBtn.addEventListener('click', () => {
      const searchInput = el('input', {type: 'text', attrs: {placeholder: '搜索商品ID'}});
      const listHost = el('div', {className: 'goods-list'});
      const confirmGoodsBtn = el('button', {text: '确认添加'});
      const drawer = el('div', {className: 'd-drawer d-drawer-right good-select-drawer'},
        el('h6', {text: '添加商品'}),
        searchInput,
        listHost,
        confirmGoodsBtn,
      );
      const checkedSet = new Set();
      const renderRows = query => {
        listHost.children.slice().forEach(c => c.remove());
        for (const pid of availableProducts) {
          if (query && !pid.includes(query)) continue;
          const label = el('label', {className: 'd-checkbox'});
          const cb = el('input', {type: 'checkbox', checked: checkedSet.has(pid)});
          const span = el('span', {text: `商品ID ${pid}`});
          label.append(cb, span);
          label.addEventListener('click', () => {
            cb.checked = !cb.checked;
            if (cb.checked) checkedSet.add(pid);
            else checkedSet.delete(pid);
          });
          listHost.append(el('div', {className: 'd-tr'}, label));
        }
      };
      searchInput.addEventListener('keydown', e => {
        if (e.key === 'Enter') renderRows(searchInput.value.trim());
      });
      confirmGoodsBtn.addEventListener('click', () => {
        for (const pid of checkedSet) {
          if (!currentProducts.includes(pid)) {
            currentProducts.push(pid);
            state.addedProducts.push(pid);
            if (!suppressAddedGoodsRender) {
              goodsListDiv.append(el('div', {text: `测试商品 商品ID：${pid}`}));
            }
          }
        }
        drawer.remove();
      });
      renderRows('');
      body.append(drawer);
    });
    goodsForm.append(addGoodsBtn);
  }
  body.append(goodsForm);

  // Content form
  const smartNotesCb = el('input', {type: 'checkbox', checked: initialSmartNotes});
  smartNotesCb.addEventListener('change', () => { state.untouchedChecks.smartNotesChanged = true; });
  const smartNotesLabel = el('label', {}, smartNotesCb, el('span', {text: '智能优选账户笔记'}));
  smartNotesLabel.addEventListener('click', () => {
    smartNotesCb.checked = !smartNotesCb.checked;
    state.untouchedChecks.smartNotesChanged = true;
  });

  const existingList = el('div', {}, ...existingNotes.map(nid => el('div', {text: `已有笔记 笔记ID：${nid}`})));
  const addNoteSpan = el('span', {text: '添加笔记'});
  const addNoteWrap = el('div', {className: 'add-block'}, addNoteSpan);
  const contentForm = el('form', {},
    el('h5', {text: '投放内容'}),
    smartNotesLabel,
    addNoteWrap,
    existingList,
  );
  body.append(contentForm);

  // Delivery & targeting & plan name forms (must stay untouched during append!)
  const bidInput = el('input', {type: 'text', value: initialBid});
  bidInput.addEventListener('input', () => { state.untouchedChecks.bidChanged = true; });
  const budgetInput = el('input', {type: 'text', value: initialBudget});
  budgetInput.addEventListener('input', () => { state.untouchedChecks.budgetChanged = true; });
  const deliveryForm = el('form', {},
    el('h5', {text: '投放设置'}),
    el('div', {}, el('span', {text: '出价'}), bidInput),
    el('div', {}, el('span', {text: '日预算'}), budgetInput),
  );
  const genderBtn = el('button', {text: initialGender, className: 'd-button active'});
  genderBtn.addEventListener('click', () => { state.untouchedChecks.genderChanged = true; });
  const targetingForm = el('form', {},
    el('h5', {text: '定向设置'}),
    el('div', {}, el('span', {text: '性别'}), genderBtn),
  );
  const nameInput = el('input', {type: 'text', value: planName});
  nameInput.addEventListener('input', () => { state.untouchedChecks.planNameChanged = true; });
  const planForm = el('form', {},
    el('h5', {text: '计划信息'}),
    el('div', {}, el('span', {text: '计划名称'}), nameInput),
  );
  body.append(deliveryForm, targetingForm, planForm);

  // Creative section with existing tabs + live pin state
  let activeCreativeIdx = 0;
  const creativeSection = el('section', {className: 'creative-section'});
  function renderCreatives() {
    creativeSection.children.length = 0;
    const tabsBar = el('div', {className: 'd-tabs-header'});
    const tabCount = suppressNewCreativeTabs ? existingPinStates.length : state.creativePinComments.length;
    const shouldRenderTabs = !(hideInitialSingleTab && tabCount <= 1);
    if (shouldRenderTabs) {
      for (let i = 0; i < tabCount; i++) {
        const label = el('span', {text: `创意${i + 1}`});
        const tab = el('div', {
          className: 'd-tab' + (i === activeCreativeIdx ? ' active' : ''),
          attrs: {role: 'tab', 'aria-selected': i === activeCreativeIdx ? 'true' : 'false'},
        }, label);
        label.addEventListener('click', () => {
          activeCreativeIdx = i;
          renderCreatives();
        });
        tabsBar.append(tab);
      }
    }
    const pinCb = el('input', {type: 'checkbox', checked: Boolean(state.creativePinComments[activeCreativeIdx])});
    const pinWrap = el('label', {className: 'd-checkbox'}, pinCb, el('span', {text: '置顶评论区'}));
    pinWrap.addEventListener('click', () => {
      state.creativePinComments[activeCreativeIdx] = !state.creativePinComments[activeCreativeIdx];
      pinCb.checked = state.creativePinComments[activeCreativeIdx];
    });
    creativeSection.append(
      el('h5', {text: '创意信息'}),
      el('h6', {text: '已选创意'}),
      tabsBar,
      el('div', {}, el('span', {text: '组件位置'}), pinWrap),
    );
  }
  renderCreatives();
  body.append(creativeSection);

  // Add notes drawer -> (optional product selector when multi-product) -> ID批量添加 -> modal
  addNoteWrap.addEventListener('click', () => {
    const drawer = el('div', {className: 'd-drawer', attrs: {role: 'dialog'}});
    let currentPid = currentProducts[0] || '';
    const leftList = el('div', {className: 'left-goods'});
    if (currentProducts.length > 1) {
      for (const pid of currentProducts) {
        const card = el('div', {text: `商品ID：${pid}`});
        card.addEventListener('click', () => {
          currentPid = pid;
          state.selectedProductInDrawer = pid;
          if (!state.selectedProductsInDrawer.includes(pid)) {
            state.selectedProductsInDrawer.push(pid);
          }
        });
        leftList.append(card);
      }
    }
    const batchBtn = el('button', {text: 'ID批量添加'});
    const confirmDrawer = el('button', {text: '确认添加', disabled: true});
    let staged = [];
    batchBtn.addEventListener('click', () => {
      const modal = el('div', {className: 'd-modal', attrs: {role: 'dialog'}});
      const ta = el('textarea');
      const resultBox = el('div', {text: '请先在左侧输入'});
      const confirmBatch = el('button', {text: '确认添加', disabled: true});
      const searchBtn = el('button', {text: '搜索'});
      searchBtn.addEventListener('click', () => {
        const ids = ta.value.split(/\s+/).filter(Boolean);
        const pool = notesByProduct ? (notesByProduct[currentPid] || []) : availableNotes;
        const hits = ids.filter(id => pool.includes(id));
        staged = staged.concat(hits);
        resultBox.innerText = hits.length ? `共 ${hits.length} 项 ${hits.join(' ')}` : '共 0 项 1个ID搜索失败';
        confirmBatch.disabled = hits.length === 0;
      });
      confirmBatch.addEventListener('click', () => {
        confirmDrawer.disabled = staged.length === 0;
        modal.remove();
      });
      modal.append(
        el('h6', {text: '批量添加'}),
        el('div', {text: '已选择笔记 ID'}),
        ta, searchBtn, resultBox, confirmBatch,
      );
      body.append(modal);
    });
    confirmDrawer.addEventListener('click', () => {
      state.addedNotes.push(...staged);
      for (const _ of staged) state.creativePinComments.push(false);
      renderCreatives();
      drawer.remove();
    });
    drawer.append(el('h6', {text: '添加笔记'}), leftList, batchBtn, confirmDrawer);
    body.append(drawer);
  });

  const publishBtn = el('button', {text: '发布推广'});
  publishBtn.addEventListener('click', () => {
    state.submitted = true;
    body.append(el('div', {className: 'd-message', text: '修改成功'}));
  });
  body.append(publishBtn);

  return {document: doc, state};
}

async function main() {
  const p1 = '6b03c2ba7f46d50015481f84';
  const p2 = '6af5b8f0de1d8200152f6e7b';
  const n1 = '6b06974c000000002a00e001';
  const n2 = '6b06974c000000002a00e002';
  const n3 = '6b05279f0000000023010c01';

  const baseJob = {
    id: 'job-1',
    kind: 'ad_plan',
    plan_id: 'plan-1',
    plan_name: '日常ROI_冰川魅蓝_20261126_01',
    bid: '4.5',
    config: {
      marketing_goal: '商品推广',
      marketing_scene: '日常销售',
      ad_type: '通投广告',
      delivery_mode: '托管',
      promote_goal: '7日总支付ROI',
      bidding_way: '控成本投放',
      fast_live: false,
      fast_search: false,
      fast_new_customer: true,
      delivery_time_mode: '从今天起长期投放',
      budget_mode: '自定义预算',
      daily_budget: '300',
      delivery_speed: '加速投放',
      one_click_boost: false,
      smart_notes: false,
      pin_comment_component: true,
      crowd_mode: '智能定向',
      gender: '女',
      age_mode: '不限',
      ages: [],
      targeting_expansion: '开启',
      ai_optimize: true,
      ai_smart_note: false,
      ai_cover_optimize: true,
      ai_title_optimize: true,
    },
    items: [
      {product_id: p1, note_ids: [n1, n2]},
      {product_id: p2, note_ids: [n3]},
    ],
    submit: true,
  };

  // Scenario 1: Multi-product auto-publish end-to-end
  const dom1 = buildSyntheticChengfengDom({
    availableProducts: [p1, p2],
    availableNotes: {[p1]: [n1, n2], [p2]: [n3]},
  });
  const res1 = await runContentScript(dom1, baseJob);
  assert.equal(res1.state, 'published');
  assert.equal(dom1.state.submitted, true);
  assert.deepEqual(dom1.state.selectedProducts, [p1, p2]);
  assert.deepEqual(dom1.state.selectedNotes, {[p1]: [n1, n2], [p2]: [n3]});
  assert.equal(dom1.state.values.bid, '4.5');
  assert.equal(dom1.state.values.daily_budget, '300');
  assert.equal(dom1.state.values.plan_name, baseJob.plan_name);
  assert.equal(dom1.state.values['性别'], '女');
  const checks = dom1.state.getCheckboxes();
  assert.equal(checks.smartNotes, false);
  assert.equal(checks.fastLive, false);
  assert.equal(checks.fastSearch, false);
  assert.equal(checks.fastNew, true);
  assert.equal(checks.aiNote, false);
  assert.equal(checks.aiCover, true);
  assert.deepEqual(dom1.state.creativePinComments, [true, true, true]);
  assert.equal(res1.evidence.creative_components.pin_comment_component, true);
  assert.equal(res1.evidence.creative_components.creatives_updated, 3);

  // Scenario 2: Dry-run fill_only stops before publish and keeps pin_comment_component=false
  const dom2 = buildSyntheticChengfengDom({
    availableProducts: [p1],
    availableNotes: {[p1]: [n1]},
  });
  const res2 = await runContentScript(dom2, {
    ...baseJob,
    config: {...baseJob.config, pin_comment_component: false},
    items: [{product_id: p1, note_ids: [n1]}],
    submit: false,
  });
  assert.equal(res2.state, 'filled');
  assert.equal(dom2.state.submitted, false);
  assert.deepEqual(dom2.state.creativePinComments, [false]);

  // Scenario 3: Visible form validation error prevents clicking publish
  const dom3 = buildSyntheticChengfengDom({
    availableProducts: [p1],
    availableNotes: {[p1]: [n1]},
    formErrorText: '出价超出范围',
  });
  const res3 = await runContentScript(dom3, {...baseJob, items: [{product_id: p1, note_ids: [n1]}], submit: true});
  assert.equal(res3.state, 'failed');
  assert.match(res3.reason, /表单校验未通过/);
  assert.equal(dom3.state.submitted, false);

  // Scenario 4: Static body text containing '继续新建' must NOT cause false positive publish on failure
  const dom4 = buildSyntheticChengfengDom({
    availableProducts: [p1],
    availableNotes: {[p1]: [n1]},
    failPublish: true,
    staticHelpText: '帮助说明：计划创建成功后可继续新建',
  });
  const res4 = await runContentScript(dom4, {...baseJob, id: 'job-4', items: [{product_id: p1, note_ids: [n1]}], submit: true});
  assert.equal(res4.state, 'failed');
  assert.match(res4.reason, /平台提示/);

  // Scenario 5: Strict option check fails instead of silently publishing with wrong default
  const dom5 = buildSyntheticChengfengDom({
    availableProducts: [p1],
    availableNotes: {[p1]: [n1]},
  });
  const res5 = await runContentScript(dom5, {
    ...baseJob,
    id: 'job-5',
    config: {...baseJob.config, bidding_way: '不存在的投放方式'},
    items: [{product_id: p1, note_ids: [n1]}],
    submit: true,
  });
  assert.equal(res5.state, 'failed');
  assert.match(res5.reason, /投放方式/);
  assert.equal(dom5.state.submitted, false);

  // Scenario 6: Custom ages + AI master switch off + partial missing notes warning in reason
  const nMissing = '6b06974c000000002a00e999';
  const dom6 = buildSyntheticChengfengDom({
    availableProducts: [p1],
    availableNotes: {[p1]: [n1]},
  });
  const res6 = await runContentScript(dom6, {
    ...baseJob,
    id: 'job-6',
    config: {
      ...baseJob.config,
      age_mode: '自定义',
      ages: ['23-27', '28-32'],
      ai_optimize: false,
      pin_comment_component: false,
    },
    items: [{product_id: p1, note_ids: [n1, nMissing]}],
    submit: true,
  });
  assert.equal(res6.state, 'published');
  assert.match(res6.reason, /1 篇笔记未在千帆批量搜索中命中/);
  assert.deepEqual([...dom6.state.selectedAges].sort(), ['23-27', '28-32']);
  assert.equal(dom6.state.getCheckboxes().aiMaster, false);

  // Scenario 7: Worker ad_plan / ad_sync_plans / ad_append_notes dispatch, handshake & tab closing
  await testWorkerAdPlanFlow();

  // Scenario 8: Sync active 托管plus plans across 2 pages via /api/wind/ad/detail
  const manageDom = buildSyntheticManageDom([
    [
      {id: '238764762', name: '通投-托管plus__20261126_01', status: '有效', mode: '托管plus', created: '2026-11-26 21:51:10'},
      {id: '238764763', name: '普通托管计划', status: '有效', mode: '托管', created: '2026-11-26 20:00:00'},
    ],
    [
      {id: '238764764', name: '通投-托管plus__20261125_02', status: '已暂停', mode: '托管plus', created: '2026-11-25 18:00:00'},
    ],
  ]);
  const detailMap = {
    '238764762': {
      baseConfig: {campaignId: 238764762, campaignName: '通投-托管plus__20261126_01', deliveryMode: 3},
      creativityConfig: {creativityList: [{spuId: p1, noteId: n1}, {spuId: p1, noteId: n2}]},
    },
    '238764763': {
      baseConfig: {campaignId: 238764763, campaignName: '普通托管计划', deliveryMode: 2},
      creativityConfig: {creativityList: [{spuId: p1, noteId: n1}, {spuId: p2, noteId: n3}]},
    },
    '238764764': {
      baseConfig: {campaignId: 238764764, campaignName: '通投-托管plus__20261125_02', deliveryMode: 3},
      creativityConfig: {creativityList: [{spuId: p2, noteId: n3}]},
    },
  };
  const fakeFetch = async url => {
    const id = String(url).match(/campaignId=(\d+)/)?.[1];
    return {ok: Boolean(detailMap[id]), json: async () => ({data: detailMap[id]})};
  };
  const syncRes = await runContentScript(
    manageDom,
    {id: 'sync-1', kind: 'ad_sync_plans'},
    {
      location: {
        origin: 'https://chengfeng.xiaohongshu.com',
        href: 'https://chengfeng.xiaohongshu.com/cf/ad/manage?type=standard',
        pathname: '/cf/ad/manage',
      },
      fetch: fakeFetch,
    },
  );
  assert.equal(syncRes.state, 'synced');
  assert.equal(syncRes.total_scanned, 3);
  assert.equal(syncRes.plans.length, 3);
  assert.equal(syncRes.plans[0].remote_plan_id, '238764762');
  assert.equal(syncRes.plans[0].delivery_mode, '托管plus');
  assert.equal(syncRes.plans[0].product_id, p1);
  assert.deepEqual([...syncRes.plans[0].note_ids], [n1, n2]);
  assert.equal(syncRes.plans[1].remote_plan_id, '238764763');
  assert.equal(syncRes.plans[1].delivery_mode, '托管');
  assert.deepEqual([...syncRes.plans[1].product_ids], [p1, p2]);
  assert.deepEqual([...syncRes.plans[1].product_notes[p2]], [n3]);
  assert.equal(syncRes.plans[2].remote_plan_id, '238764764');
  assert.equal(syncRes.plans[2].product_id, p2);

  // Scenario 9: Append notes to existing plan -> skips duplicate, touches ONLY new creatives, never alters budget/bid/targeting
  const nNew1 = '6b06974c000000002a00e011';
  const nNew2 = '6b06974c000000002a00e012';
  const editDom = buildSyntheticEditDom({
    productId: p1,
    existingNotes: [n1, n2],
    existingPinStates: [false, true],
    availableNotes: [nNew1, nNew2],
  });
  const editLocation = {
    origin: 'https://chengfeng.xiaohongshu.com',
    href: 'https://chengfeng.xiaohongshu.com/cf/ad/create/238764762?from=manage',
    pathname: '/cf/ad/create/238764762',
  };
  const appendRes = await runContentScript(
    editDom,
    {
      id: 'append-1',
      kind: 'ad_append_notes',
      plan_id: 'local-1',
      remote_plan_id: '238764762',
      plan_name: '通投-托管plus__20261126_01',
      items: [{product_id: p1, note_ids: [n1, nNew1, nNew2]}],
      pin_comment_component: true,
      submit: true,
    },
    {location: editLocation, fetch: fakeFetch},
  );
  assert.equal(appendRes.state, 'published');
  assert.equal(editDom.state.submitted, true);
  assert.deepEqual(editDom.state.addedNotes, [nNew1, nNew2]);
  assert.deepEqual([...appendRes.evidence.skipped_existing], [n1]);
  // Existing 创意1(false) & 创意2(true) untouched; ONLY new 创意3 & 创意4 turned true
  assert.deepEqual(editDom.state.creativePinComments, [false, true, true, true]);
  assert.equal(editDom.state.untouchedChecks.bidChanged, false);
  assert.equal(editDom.state.untouchedChecks.budgetChanged, false);
  assert.equal(editDom.state.untouchedChecks.genderChanged, false);
  assert.equal(editDom.state.untouchedChecks.smartNotesChanged, false);
  assert.equal(editDom.state.untouchedChecks.planNameChanged, false);

  // Scenario 10: Product ID mismatch on edit page aborts safely without touching anything
  const wrongDom = buildSyntheticEditDom({productId: p2, existingNotes: [n3], availableNotes: [nNew1]});
  const wrongRes = await runContentScript(
    wrongDom,
    {
      id: 'append-wrong',
      kind: 'ad_append_notes',
      plan_id: 'local-2',
      remote_plan_id: '238764762',
      items: [{product_id: p1, note_ids: [nNew1]}],
      pin_comment_component: false,
      submit: true,
    },
    {location: editLocation, fetch: fakeFetch},
  );
  assert.equal(wrongRes.state, 'failed');
  assert.match(wrongRes.reason, /商品 ID/);
  assert.equal(wrongDom.state.submitted, false);

  // Scenario 11: Real Chengfeng batch modal without raw 24-char note IDs in modalText
  const n4 = '6b06974c000000002a00e004';
  const n5 = '6b06974c000000002a00e005';
  const dom11a = buildSyntheticChengfengDom({
    availableProducts: [p1],
    availableNotes: {[p1]: [n1, n2, n4, n5]},
    hideModalNoteIds: true,
  });
  const res11a = await runContentScript(dom11a, {
    ...baseJob,
    id: 'job-11a',
    config: {...baseJob.config, pin_comment_component: false},
    items: [{product_id: p1, note_ids: [n1, n2, n4, n5]}],
    submit: true,
  });
  assert.equal(res11a.state, 'published');
  assert.equal(res11a.evidence.notes[0].missing_count, 0);
  assert.deepEqual([...res11a.evidence.notes[0].missing], []);
  assert.equal(res11a.reason.includes('未在千帆批量搜索中命中'), false);

  const dom11b = buildSyntheticChengfengDom({
    availableProducts: [p1],
    availableNotes: {[p1]: [n1, n2, n4]},
    hideModalNoteIds: true,
  });
  const res11b = await runContentScript(dom11b, {
    ...baseJob,
    id: 'job-11b',
    config: {...baseJob.config, pin_comment_component: false},
    items: [{product_id: p1, note_ids: [n1, n2, n4, nMissing]}],
    submit: true,
  });
  assert.equal(res11b.state, 'published');
  assert.equal(res11b.evidence.notes[0].missing_count, 1);
  assert.deepEqual([...res11b.evidence.notes[0].missing], [nMissing]);
  assert.match(res11b.reason, /1 篇笔记未在千帆批量搜索中命中/);

  // Scenario 12: Modal mentions ONLY the failed ID (never invert failed ID as matched)
  const dom12a = buildSyntheticChengfengDom({
    availableProducts: [p1],
    availableNotes: {[p1]: [n1, n2, n4]},
    hideModalNoteIds: true,
    failedIdsInModal: true,
  });
  const res12a = await runContentScript(dom12a, {
    ...baseJob,
    id: 'job-12a',
    config: {...baseJob.config, pin_comment_component: false},
    items: [{product_id: p1, note_ids: [n1, n2, n4, nMissing]}],
    submit: true,
  });
  assert.equal(res12a.state, 'published');
  assert.equal(res12a.evidence.notes[0].matched_count, 3);
  assert.equal(res12a.evidence.notes[0].missing_count, 1);
  assert.deepEqual([...res12a.evidence.notes[0].missing], [nMissing]);

  const dom12b = buildSyntheticChengfengDom({
    availableProducts: [p1],
    availableNotes: {[p1]: [n1, n2, n4]},
    hideModalNoteIds: true,
    failedIdsInModal: true,
    skipDomNoteIds: true,
  });
  const res12b = await runContentScript(dom12b, {
    ...baseJob,
    id: 'job-12b',
    config: {...baseJob.config, pin_comment_component: false},
    items: [{product_id: p1, note_ids: [n1, n2, n4, nMissing]}],
    submit: true,
  });
  assert.equal(res12b.state, 'published');
  assert.equal(res12b.evidence.notes[0].matched_count, 3);
  assert.equal(res12b.evidence.notes[0].missing_count, 1);
  assert.deepEqual([...res12b.evidence.notes[0].missing], [nMissing]);
  assert.deepEqual([...res12b.evidence.notes[0].matched], [n1, n2, n4]);

  // Scenario 13: Creative pin-comment safety during append
  // 13a: Single existing note hides tab bar initially; after append, only trailing new creative is enabled
  const editDom13a = buildSyntheticEditDom({
    productId: p1,
    existingNotes: [n1],
    existingPinStates: [false],
    availableNotes: [nNew1],
    hideInitialSingleTab: true,
  });
  const singleNoteFetch = async () => ({
    ok: true,
    json: async () => ({
      data: {
        baseConfig: {campaignId: 238764765, campaignName: '单创意计划', deliveryMode: 3},
        creativityConfig: {creativityList: [{spuId: p1, noteId: n1}]},
      },
    }),
  });
  const res13a = await runContentScript(
    editDom13a,
    {
      id: 'append-13a',
      kind: 'ad_append_notes',
      plan_id: 'local-13a',
      remote_plan_id: '238764765',
      items: [{product_id: p1, note_ids: [nNew1]}],
      pin_comment_component: true,
      submit: true,
    },
    {
      location: {
        origin: 'https://chengfeng.xiaohongshu.com',
        href: 'https://chengfeng.xiaohongshu.com/cf/ad/create/238764765?from=manage',
        pathname: '/cf/ad/create/238764765',
      },
      fetch: singleNoteFetch,
    },
  );
  assert.equal(res13a.state, 'published');
  assert.deepEqual(editDom13a.state.creativePinComments, [false, true]);

  // 13b: If new creative tabs fail to appear when pin_comment_component=true, abort safely before submit
  const editDom13b = buildSyntheticEditDom({
    productId: p1,
    existingNotes: [n1],
    existingPinStates: [false],
    availableNotes: [nNew1],
    suppressNewCreativeTabs: true,
  });
  const res13b = await runContentScript(
    editDom13b,
    {
      id: 'append-13b',
      kind: 'ad_append_notes',
      plan_id: 'local-13b',
      remote_plan_id: '238764762',
      items: [{product_id: p1, note_ids: [nNew1]}],
      pin_comment_component: true,
      submit: true,
    },
    {location: editLocation, fetch: fakeFetch},
  );
  assert.equal(res13b.state, 'failed');
  assert.match(res13b.reason, /置顶评论区/);
  assert.equal(editDom13b.state.submitted, false);

  // Scenario 14: Sync safety guards (account display agnostic, broken pagination, API failure)
  const manageLocation = {
    origin: 'https://chengfeng.xiaohongshu.com',
    href: 'https://chengfeng.xiaohongshu.com/cf/ad/manage?type=standard',
    pathname: '/cf/ad/manage',
  };
  const managePages = [
    [{id: '238764762', name: '通投-托管plus__20261126_01', status: '有效', mode: '托管plus', created: '2026-11-26 21:51:10'}],
    [{id: '238764764', name: '通投-托管plus__20261125_02', status: '已暂停', mode: '托管plus', created: '2026-11-25 18:00:00'}],
  ];

  // 14a: Chengfeng account name differing from Qianfan store name still syncs without false rejection
  const res14a = await runContentScript(
    buildSyntheticManageDom(managePages, {storeName: 'Sylux.寻光'}),
    {id: 'sync-14a', kind: 'ad_sync_plans', store: 'Sylux.寻光的店'},
    {location: manageLocation, fetch: fakeFetch},
  );
  assert.equal(res14a.state, 'synced');
  assert.equal(res14a.plans.length, 2);

  // 14b: Missing store label on Chengfeng header also syncs cleanly
  const res14b = await runContentScript(
    buildSyntheticManageDom(managePages),
    {id: 'sync-14b', kind: 'ad_sync_plans', store: 'Sylux.寻光的店'},
    {location: manageLocation, fetch: fakeFetch},
  );
  assert.equal(res14b.state, 'synced');
  assert.equal(res14b.plans.length, 2);

  // 14c: Broken pagination aborts instead of returning truncated list
  const res14c = await runContentScript(
    buildSyntheticManageDom(managePages, {storeName: 'Sylux.寻光的店', breakPagination: true}),
    {id: 'sync-14c', kind: 'ad_sync_plans', store: 'Sylux.寻光的店'},
    {location: manageLocation, fetch: fakeFetch},
  );
  assert.equal(res14c.state, 'failed');
  assert.match(res14c.reason, /分页/);
  assert.deepEqual([...res14c.plans], []);

  // 14d: All detail API calls return HTTP 200 {success: false} -> abort without overwriting cache
  const res14d = await runContentScript(
    buildSyntheticManageDom(managePages, {storeName: 'Sylux.寻光的店'}),
    {id: 'sync-14d', kind: 'ad_sync_plans', store: 'Sylux.寻光的店'},
    {
      location: manageLocation,
      fetch: async () => ({ok: true, json: async () => ({success: false, code: 401, msg: 'not login'})}),
    },
  );
  assert.equal(res14d.state, 'failed');
  assert.match(res14d.reason, /详情/);
  assert.deepEqual([...res14d.plans], []);

  // Scenario 15: Medium-priority DOM/boundary hardening
  // 15a: Manage table strips ID: even when plan name ends with digits/letters glued to ID:
  const gluedDom = buildSyntheticManageDom([
    [{id: '238764799', name: '通投-托管plus_01', status: '有效', mode: '托管plus', created: '2026-11-26 22:00:00'}],
  ]);
  const gluedTd = gluedDom.document.querySelectorAll('td')[0];
  gluedTd.innerText = '通投-托管plus_01ID:238764799';
  const res15a = await runContentScript(
    gluedDom,
    {id: 'sync-15a', kind: 'ad_sync_plans'},
    {
      location: manageLocation,
      fetch: async () => ({
        ok: true,
        json: async () => ({
          data: {
            baseConfig: {campaignId: 238764799, deliveryMode: 3},
            creativityConfig: {creativityList: [{spuId: p1, noteId: n1}]},
          },
        }),
      }),
    },
  );
  assert.equal(res15a.state, 'synced');
  assert.equal(res15a.plans[0].plan_name, '通投-托管plus_01');

  // 15b: Pathname boundary check rejects /cf/ad/create/2387647629 when remote_plan_id is 238764762
  const res15b = await runContentScript(
    buildSyntheticEditDom({productId: p1, existingNotes: [n1], availableNotes: [nNew1]}),
    {
      id: 'append-15b',
      kind: 'ad_append_notes',
      plan_id: 'local-15b',
      remote_plan_id: '238764762',
      items: [{product_id: p1, note_ids: [nNew1]}],
      pin_comment_component: false,
      submit: true,
    },
    {
      location: {
        origin: 'https://chengfeng.xiaohongshu.com',
        href: 'https://chengfeng.xiaohongshu.com/cf/ad/create/2387647629?from=manage',
        pathname: '/cf/ad/create/2387647629',
      },
      fetch: fakeFetch,
    },
  );
  assert.equal(res15b.state, 'failed');
  assert.match(res15b.reason, /未进入目标计划编辑页/);

  // 15c: Multi-SPU remote campaign aborts safely before touching notes
  const multiSpuEditDom = buildSyntheticEditDom({productId: p1, existingNotes: [n1], availableNotes: [nNew1]});
  const res15c = await runContentScript(
    multiSpuEditDom,
    {
      id: 'append-15c',
      kind: 'ad_append_notes',
      plan_id: 'local-15c',
      remote_plan_id: '238764762',
      items: [{product_id: p1, note_ids: [nNew1]}],
      pin_comment_component: false,
      submit: true,
    },
    {
      location: editLocation,
      fetch: async () => ({
        ok: true,
        json: async () => ({
          data: {
            baseConfig: {campaignId: 238764762, deliveryMode: 3},
            creativityConfig: {creativityList: [{spuId: p1, noteId: n1}, {spuId: p2, noteId: n3}]},
          },
        }),
      }),
    },
  );
  assert.equal(res15c.state, 'failed');
  assert.match(res15c.reason, /多个商品/);
  assert.equal(multiSpuEditDom.state.submitted, false);

  // 15d: Edit page submit button labeled '保存修改' succeeds with append-specific message
  const saveEditDom = buildSyntheticEditDom({
    productId: p1,
    existingNotes: [n1],
    existingPinStates: [false],
    availableNotes: [nNew1],
  });
  const publishButtonInSaveDom = saveEditDom.document.querySelectorAll('button').find(b => b.innerText === '发布推广');
  publishButtonInSaveDom.innerText = '保存修改';
  const res15d = await runContentScript(
    saveEditDom,
    {
      id: 'append-15d',
      kind: 'ad_append_notes',
      plan_id: 'local-15d',
      remote_plan_id: '238764765',
      items: [{product_id: p1, note_ids: [nNew1]}],
      pin_comment_component: false,
      submit: true,
    },
    {
      location: {
        origin: 'https://chengfeng.xiaohongshu.com',
        href: 'https://chengfeng.xiaohongshu.com/cf/ad/create/238764765?from=manage',
        pathname: '/cf/ad/create/238764765',
      },
      fetch: singleNoteFetch,
    },
  );
  assert.equal(res15d.state, 'published');
  assert.equal(saveEditDom.state.submitted, true);
  assert.match(res15d.reason, /已追加新笔记并保存计划/);

  // Scenario 16: Ordinary 「托管」 create disambiguation & multi-product / add-product append
  // 16a: Selecting '托管' must select '托管' (not '托管plus')
  const dom16a = buildSyntheticChengfengDom({
    availableProducts: [p1],
    availableNotes: {[p1]: [n1]},
  });
  const res16a = await runContentScript(dom16a, {
    ...baseJob,
    id: 'job-16a',
    items: [{product_id: p1, note_ids: [n1]}],
    submit: false,
  });
  assert.equal(res16a.state, 'filled');
  assert.equal(dom16a.state.values['投放模式'], '托管');

  // 16b: Single-item append targeting secondary product p2 inside a multi-product [p1, p2] 托管 plan
  //      must STILL click p2's card in the 添加笔记 drawer!
  const n3New = '6b05279f0000000023010c99';
  const managedEditDom = buildSyntheticEditDom({
    productIds: [p1, p2],
    planName: '普通托管计划',
    existingNotes: [n1, n3],
    existingPinStates: [false, false],
    notesByProduct: {[p1]: [nNew1], [p2]: [n3New]},
  });
  const managedEditLocation = {
    origin: 'https://chengfeng.xiaohongshu.com',
    href: 'https://chengfeng.xiaohongshu.com/cf/ad/create/238764763?from=manage',
    pathname: '/cf/ad/create/238764763',
  };
  const res16b = await runContentScript(
    managedEditDom,
    {
      id: 'append-16b',
      kind: 'ad_append_notes',
      plan_id: 'local-16b',
      remote_plan_id: '238764763',
      delivery_mode: '托管',
      items: [{product_id: p2, note_ids: [n3New]}],
      pin_comment_component: false,
      submit: true,
    },
    {location: managedEditLocation, fetch: fakeFetch},
  );
  assert.equal(res16b.state, 'published');
  assert.equal(managedEditDom.state.selectedProductInDrawer, p2);
  assert.deepEqual(managedEditDom.state.addedNotes, [n3New]);

  // 16c: Appending BOTH existing-product notes (p1) + a brand-new product (p3) + its notes in 1 托管 edit job
  const p3 = '6af5b8f0de1d8200152f6e7c';
  const nP3 = '6b06974c000000002a00f001';
  const managedAddProdDom = buildSyntheticEditDom({
    productIds: [p1, p2],
    availableProducts: [p1, p2, p3],
    planName: '普通托管计划',
    existingNotes: [n1, n3],
    existingPinStates: [false, false],
    notesByProduct: {[p1]: [nNew1], [p2]: [n3New], [p3]: [nP3]},
  });
  const res16c = await runContentScript(
    managedAddProdDom,
    {
      id: 'append-16c',
      kind: 'ad_append_notes',
      plan_id: 'local-16c',
      remote_plan_id: '238764763',
      delivery_mode: '托管',
      items: [
        {product_id: p1, note_ids: [nNew1]},
        {product_id: p3, note_ids: [nP3]},
      ],
      pin_comment_component: true,
      submit: true,
    },
    {location: managedEditLocation, fetch: fakeFetch},
  );
  assert.equal(res16c.state, 'published');
  assert.deepEqual(managedAddProdDom.state.addedProducts, [p3]);
  assert.deepEqual(managedAddProdDom.state.selectedProductsInDrawer, [p1, p3]);
  assert.deepEqual(managedAddProdDom.state.addedNotes, [nNew1, nP3]);
  assert.deepEqual(managedAddProdDom.state.creativePinComments, [false, false, true, true]);
  assert.equal(managedAddProdDom.state.untouchedChecks.bidChanged, false);
  assert.equal(managedAddProdDom.state.untouchedChecks.budgetChanged, false);
  assert.equal(managedAddProdDom.state.untouchedChecks.genderChanged, false);
  assert.equal(managedAddProdDom.state.untouchedChecks.planNameChanged, false);

  // 16d: Managed plan already at 18 products rejects adding a 19th product safely
  const full18Pids = Array.from({length: 18}, (_, i) => `6af5b8f0de1d8200152f${String(i).padStart(4, '0')}`);
  const full18Dom = buildSyntheticEditDom({
    productIds: full18Pids,
    availableProducts: [p3],
    existingNotes: [n1],
    existingPinStates: [false],
    notesByProduct: {[p3]: [nP3]},
  });
  const res16d = await runContentScript(
    full18Dom,
    {
      id: 'append-16d',
      kind: 'ad_append_notes',
      plan_id: 'local-16d',
      remote_plan_id: '238764790',
      delivery_mode: '托管',
      items: [{product_id: p3, note_ids: [nP3]}],
      pin_comment_component: false,
      submit: true,
    },
    {
      location: {
        origin: 'https://chengfeng.xiaohongshu.com',
        href: 'https://chengfeng.xiaohongshu.com/cf/ad/create/238764790?from=manage',
        pathname: '/cf/ad/create/238764790',
      },
      fetch: async () => ({
        ok: true,
        json: async () => ({
          data: {
            baseConfig: {campaignId: 238764790, deliveryMode: 2},
            creativityConfig: {creativityList: full18Pids.map(pid => ({spuId: pid, noteId: n1}))},
          },
        }),
      }),
    },
  );
  assert.equal(res16d.state, 'failed');
  assert.match(res16d.reason, /18 个上限/);
  assert.equal(full18Dom.state.submitted, false);

  // 16e: Delivery mode mismatch aborts in both directions (托管 vs 托管plus)
  const mismatchToPlusDom = buildSyntheticEditDom({
    productId: p1,
    existingNotes: [n1],
    availableNotes: [nNew1],
  });
  const res16e1 = await runContentScript(
    mismatchToPlusDom,
    {
      id: 'append-16e-1',
      kind: 'ad_append_notes',
      plan_id: 'local-16e-1',
      remote_plan_id: '238764762',
      delivery_mode: '托管',
      items: [{product_id: p1, note_ids: [nNew1]}],
      pin_comment_component: false,
      submit: true,
    },
    {location: editLocation, fetch: fakeFetch},
  );
  assert.equal(res16e1.state, 'failed');
  assert.match(res16e1.reason, /投放模式/);
  assert.equal(mismatchToPlusDom.state.submitted, false);

  const mismatchToManagedDom = buildSyntheticEditDom({
    productId: p1,
    existingNotes: [n1],
    availableNotes: [nNew1],
  });
  const res16e2 = await runContentScript(
    mismatchToManagedDom,
    {
      id: 'append-16e-2',
      kind: 'ad_append_notes',
      plan_id: 'local-16e-2',
      remote_plan_id: '238764763',
      delivery_mode: '托管plus',
      items: [{product_id: p1, note_ids: [nNew1]}],
      pin_comment_component: false,
      submit: true,
    },
    {location: managedEditLocation, fetch: fakeFetch},
  );
  assert.equal(res16e2.state, 'failed');
  assert.match(res16e2.reason, /投放模式/);
  assert.equal(mismatchToManagedDom.state.submitted, false);

  // 16f: detail === null in 托管 mode aborts safely instead of guessing product count from DOM
  const noDetailDom = buildSyntheticEditDom({
    productIds: [p1, p2],
    availableProducts: [p1, p2, p3],
    existingNotes: [n1, n3],
    notesByProduct: {[p3]: [nP3]},
  });
  const res16f = await runContentScript(
    noDetailDom,
    {
      id: 'append-16f',
      kind: 'ad_append_notes',
      plan_id: 'local-16f',
      remote_plan_id: '238764763',
      delivery_mode: '托管',
      items: [{product_id: p3, note_ids: [nP3]}],
      pin_comment_component: false,
      submit: true,
    },
    {
      location: managedEditLocation,
      fetch: async () => ({ok: false, json: async () => ({})}),
    },
  );
  assert.equal(res16f.state, 'failed');
  assert.match(res16f.reason, /详情/);
  assert.equal(noDetailDom.state.submitted, false);

  // 16g: Boundary-safe 24-hex regex ignores 32-char hex tokens in goodsForm
  const full17Pids = Array.from({length: 17}, (_, i) => `6af5b8f0de1d8200152f${String(i).padStart(4, '0')}`);
  const dom16g = buildSyntheticEditDom({
    productIds: full17Pids,
    availableProducts: [p3],
    existingNotes: [n1],
    existingPinStates: [false],
    notesByProduct: {[p3]: [nP3]},
  });
  dom16g.document.querySelector('.selected-goods').append(
    el('div', {text: '流水号：0123456789abcdef0123456789abcdef'}),
  );
  const res16g = await runContentScript(
    dom16g,
    {
      id: 'append-16g',
      kind: 'ad_append_notes',
      plan_id: 'local-16g',
      remote_plan_id: '238764791',
      delivery_mode: '托管',
      items: [{product_id: p3, note_ids: [nP3]}],
      pin_comment_component: false,
      submit: true,
    },
    {
      location: {
        origin: 'https://chengfeng.xiaohongshu.com',
        href: 'https://chengfeng.xiaohongshu.com/cf/ad/create/238764791?from=manage',
        pathname: '/cf/ad/create/238764791',
      },
      fetch: async () => ({
        ok: true,
        json: async () => ({
          data: {
            baseConfig: {campaignId: 238764791, deliveryMode: 2},
            creativityConfig: {creativityList: full17Pids.map(pid => ({spuId: pid, noteId: n1}))},
          },
        }),
      }),
    },
  );
  assert.equal(res16g.state, 'published');
  assert.deepEqual(dom16g.state.addedProducts, [p3]);

  // 16h: addProducts fails cleanly when newly added product does not render in 选择商品
  const dom16h = buildSyntheticEditDom({
    productIds: [p1, p2],
    availableProducts: [p1, p2, p3],
    existingNotes: [n1, n3],
    notesByProduct: {[p3]: [nP3]},
    suppressAddedGoodsRender: true,
  });
  const res16h = await runContentScript(
    dom16h,
    {
      id: 'append-16h',
      kind: 'ad_append_notes',
      plan_id: 'local-16h',
      remote_plan_id: '238764763',
      delivery_mode: '托管',
      items: [{product_id: p3, note_ids: [nP3]}],
      pin_comment_component: false,
      submit: true,
    },
    {location: managedEditLocation, fetch: fakeFetch},
  );
  assert.equal(res16h.state, 'failed');
  assert.match(res16h.reason, /选择商品/);
  assert.equal(dom16h.state.submitted, false);

  // 16i: fetchCampaignDetail traverses ALL entries of multiSpuList on a creative
  const multiSpuSyncDom = buildSyntheticManageDom([
    [{id: '238764792', name: '多品同创意托管计划', status: '有效', mode: '托管', created: '2026-11-27 12:00:00'}],
  ]);
  const res16i = await runContentScript(
    multiSpuSyncDom,
    {id: 'sync-16i', kind: 'ad_sync_plans'},
    {
      location: manageLocation,
      fetch: async () => ({
        ok: true,
        json: async () => ({
          data: {
            baseConfig: {campaignId: 238764792, campaignName: '多品同创意托管计划', deliveryMode: 2},
            creativityConfig: {
              creativityList: [
                {noteId: n1, multiSpuList: [{spuId: p1}, {spuId: p2}, {spuId: p3}]},
              ],
            },
          },
        }),
      }),
    },
  );
  assert.equal(res16i.state, 'synced');
  assert.equal(res16i.plans.length, 1);
  assert.equal(res16i.plans[0].product_count, 3);
  assert.deepEqual([...res16i.plans[0].product_ids], [p1, p2, p3]);
  assert.deepEqual([...res16i.plans[0].product_notes[p1]], [n1]);
  assert.deepEqual([...res16i.plans[0].product_notes[p2]], [n1]);
  assert.deepEqual([...res16i.plans[0].product_notes[p3]], [n1]);

  // A standard plan must not click an R2 protocol dialog or treat a query change as success.
  for (const deliveryMode of ['托管', '托管plus']) {
    const pathname = '/cf/ad/new-customer-trial/create';
    const location = {pathname, href: `https://chengfeng.xiaohongshu.com${pathname}?type=standard`};
    let confirmClicks = 0;
    const dom = buildSyntheticChengfengDom({
      availableProducts: [p1],
      availableNotes: {[p1]: [n1]},
      onPublish: body => {
        const confirmButton = el('button', {text: '确认'});
        confirmButton.addEventListener('click', () => { confirmClicks += 1; });
        body.append(el('div', {className: 'd-modal', attrs: {role: 'dialog'}},
          el('div', {text: '点击确认按钮则视为同意《产品功能服务协议》'}), confirmButton,
        ));
        location.href += '&campaignId=880001';
      },
    });
    const result = await runContentScript(dom, {
      ...baseJob,
      id: `standard-submit-${deliveryMode}`,
      config: {...baseJob.config, delivery_mode: deliveryMode},
      items: [{product_id: p1, note_ids: [n1]}],
    }, {location});
    assert.equal(dom.state.submitted, true);
    assert.equal(confirmClicks, 0);
    assert.equal(result.state, 'uncertain');
  }

  // Scenario 17: 全域推广 (R2) create, sync, and append DOM automation
  function buildSyntheticR2CreateDom({
    availableProducts,
    availableNotes,
    asyncSuggestRoi = '4.44',
    delayGoalButtonsMs = 0,
    goalInitiallyDisabled = false,
    disabledProducts = [],
    requireConfirmModal = false,
    onPublishSuccess = null,
    confirmIgnoredOnce = false,
    useSevenDayRoi = false,
  }) {
    const doc = makeDoc();
    const body = doc.body;
    const state = {
      selectedProducts: [],
      addedNotes: [],
      submitted: false,
      confirmModalAccepted: false,
      confirmClicks: 0,
      goalClicked: false,
      couponTouched: false,
      fastNewChecked: false,
      manualChecked: false,
      budgetMode: '不限',
      dailyBudget: '',
      roiValue: '0',
    };

    // Marketing goal form (supports async child mount & disabled+active card like real Vue page)
    const goodsGoalBtn = el('div', {
      className: goalInitiallyDisabled
        ? 'd-button create-page-card disabled active'
        : 'd-button create-page-card active',
      text: '商品推广 引导用户进入店铺下单',
    });
    goodsGoalBtn.addEventListener('click', () => { state.goalClicked = true; });
    const liveGoalBtn = el('div', {
      className: 'd-button create-page-card unactive',
      text: '直播推广 引导用户进入直播间下单',
    });
    const goalForm = el('form', {}, el('h5', {text: '营销目标'}));
    if (delayGoalButtonsMs > 0) {
      setTimeout(() => goalForm.append(goodsGoalBtn, liveGoalBtn), delayGoalButtonsMs);
    } else {
      goalForm.append(goodsGoalBtn, liveGoalBtn);
    }
    body.append(goalForm);

    // Goods form (NO 投放内容 section created!)
    const selectedGoodsHost = el('div', {className: 'r2-selected-goods'});
    const addGoodsBtn = el('span', {text: '添加商品'});
    const goodsForm = el('form', {}, el('h5', {text: '选择商品'}), selectedGoodsHost);
    if (delayGoalButtonsMs > 0) {
      setTimeout(() => goodsForm.append(addGoodsBtn), delayGoalButtonsMs);
    } else {
      goodsForm.append(addGoodsBtn);
    }
    body.append(goodsForm);

    // Delivery form (nested inner form + real d-switch wrapper like real page!)
    const roiInput = el('input', {type: 'text', value: '0', attrs: {placeholder: '请输入'}});
    roiInput.addEventListener('input', () => { state.roiValue = roiInput.value; });
    const budgetInput = el('input', {type: 'text', value: '300', hidden: true, attrs: {placeholder: '请输入'}});
    budgetInput.addEventListener('input', () => { state.dailyBudget = budgetInput.value; });
    const budgetInputWrap = el('div', {className: 'budget-wrap', hidden: true}, budgetInput, el('span', {text: '元/个商品'}));
    const btnUnlimited = el('button', {className: 'd-button active', text: '不限'});
    const btnCustom = el('button', {className: 'd-button', text: '自定义预算'});
    btnUnlimited.addEventListener('click', () => {
      btnUnlimited.classList.add('active');
      btnCustom.classList.remove('active');
      budgetInput.hidden = true;
      budgetInputWrap.hidden = true;
      state.budgetMode = '不限';
    });
    btnCustom.addEventListener('click', () => {
      btnCustom.classList.add('active');
      btnUnlimited.classList.remove('active');
      budgetInput.hidden = false;
      budgetInputWrap.hidden = false;
      state.budgetMode = '自定义预算';
    });
    const budgetLabel = el('span', {text: '日预算'});
    const budgetRow = el('div', {className: 'form-row'}, budgetLabel, btnUnlimited, btnCustom);
    const roiRow = el('div', {className: 'form-row'},
      el('span', {text: useSevenDayRoi ? '目标7日整体投入产出比' : '目标整体投入产出比'}), roiInput,
    );
    const budgetInnerForm = el('form');
    if (useSevenDayRoi) {
      budgetLabel.compareDocumentPosition = input => (input === roiInput || input === budgetInput ? 4 : 0);
      budgetInnerForm.append(budgetRow, roiRow, budgetInputWrap);
    } else {
      budgetRow.append(budgetInputWrap);
      budgetInnerForm.append(roiRow, budgetRow);
    }
    const fastNewInput = el('input', {type: 'checkbox', checked: false});
    const fastNewSim = el('span', {className: 'd-switch-simulator unchecked'}, fastNewInput);
    const fastNewSwitch = el('div', {className: 'd-switch'}, fastNewSim);
    fastNewSwitch.addEventListener('click', () => {
      fastNewInput.checked = !fastNewInput.checked;
      state.fastNewChecked = fastNewInput.checked;
      fastNewSim.className = fastNewInput.checked ? 'd-switch-simulator checked' : 'd-switch-simulator unchecked';
    });
    const couponInput = el('input', {type: 'checkbox', checked: false, disabled: true});
    const couponWrap = el('div', {className: 'd-switch disabled', attrs: {'aria-disabled': 'true'}},
      el('span', {className: 'd-switch-simulator unchecked disabled'}, couponInput),
    );
    couponWrap.addEventListener('click', () => { state.couponTouched = true; });

    const manualInput = el('input', {type: 'checkbox', checked: false});
    const manualWrap = el('div', {className: 'd-checkbox'}, el('span', {className: 'd-checkbox-simulator unchecked'}), manualInput);
    const addNoteBtn = el('button', {text: '添加笔记', hidden: true});
    const manualNotesHost = el('div', {className: 'r2-manual-notes'});
    manualWrap.addEventListener('click', () => {
      manualInput.checked = !manualInput.checked;
      state.manualChecked = manualInput.checked;
      addNoteBtn.hidden = !manualInput.checked;
    });

    const deliveryForm = el('form', {},
      el('h5', {text: '投放设置'}),
      budgetInnerForm,
      el('div', {className: 'check-row'}, el('span', {text: '新客快投'}), fastNewSwitch),
      el('div', {className: 'check-row'}, el('span', {text: '智能优惠券'}), couponWrap),
      el('div', {className: 'check-row'}, el('span', {text: '手动上传笔记'}), manualWrap, addNoteBtn),
      manualNotesHost,
    );
    body.append(deliveryForm);

    addGoodsBtn.addEventListener('click', () => {
      const searchInput = el('input', {type: 'text', attrs: {placeholder: '搜索商品ID'}});
      const listHost = el('div', {className: 'goods-list'});
      const confirmBtn = el('button', {text: '确认添加'});
      const drawer = el('div', {className: 'd-drawer good-select-drawer'},
        el('h6', {text: '添加商品'}), searchInput, listHost, confirmBtn,
      );
      const checkedSet = new Set();
      const disabledSet = new Set(disabledProducts);
      const renderRows = q => {
        listHost.children.length = 0;
        for (const pid of availableProducts) {
          if (q && !pid.includes(q)) continue;
          const rowDisabled = disabledSet.has(pid);
          const cb = el('input', {type: 'checkbox', checked: checkedSet.has(pid), disabled: rowDisabled});
          const wrap = el('label', {className: rowDisabled ? 'd-checkbox disabled' : 'd-checkbox'}, cb, el('span', {text: `商品ID ${pid}`}));
          wrap.addEventListener('click', () => {
            if (rowDisabled) return;
            cb.checked = !cb.checked;
            if (cb.checked) checkedSet.add(pid);
            else checkedSet.delete(pid);
          });
          listHost.append(el('div', {className: 'd-tr'}, wrap));
        }
      };
      searchInput.addEventListener('keydown', e => { if (e.key === 'Enter') renderRows(searchInput.value.trim()); });
      confirmBtn.addEventListener('click', () => {
        state.selectedProducts = [...checkedSet];
        selectedGoodsHost.children.length = 0;
        for (const pid of state.selectedProducts) {
          selectedGoodsHost.append(el('div', {text: `ID：${pid}`}));
        }
        drawer.remove();
        if (asyncSuggestRoi) {
          setTimeout(() => {
            roiInput.value = asyncSuggestRoi;
            state.roiValue = asyncSuggestRoi;
          }, 5);
        }
      });
      renderRows('');
      body.append(drawer);
    });

    addNoteBtn.addEventListener('click', () => {
      const pid = state.selectedProducts[0];
      const batchBtn = el('button', {text: 'ID批量添加'});
      const confirmDrawer = el('button', {text: '确认添加', disabled: true});
      const drawer = el('div', {className: 'd-drawer', attrs: {role: 'dialog'}},
        el('h6', {text: '添加笔记'}), batchBtn, confirmDrawer,
      );
      let staged = [];
      batchBtn.addEventListener('click', () => {
        const ta = el('textarea');
        const searchBtn = el('button', {text: '搜索'});
        const resultBox = el('div', {text: '请先在左侧输入'});
        const confirmBatch = el('button', {text: '确认添加', disabled: true});
        const modal = el('div', {className: 'd-modal', attrs: {role: 'dialog'}},
          el('h6', {text: '批量添加'}), el('div', {text: '已选择笔记 ID'}), ta, searchBtn, resultBox, confirmBatch,
        );
        searchBtn.addEventListener('click', () => {
          const ids = ta.value.split(/\s+/).filter(Boolean);
          const pool = new Set(availableNotes[pid] || []);
          staged = ids.filter(id => pool.has(id));
          resultBox.innerText = staged.length ? `共 ${staged.length} 项` : '共 0 项 1个ID搜索失败';
          confirmBatch.disabled = staged.length === 0;
        });
        confirmBatch.addEventListener('click', () => {
          confirmDrawer.disabled = staged.length === 0;
          modal.remove();
        });
        body.append(modal);
      });
      confirmDrawer.addEventListener('click', () => {
        state.addedNotes.push(...staged);
        for (const nid of staged) {
          manualNotesHost.append(el('div', {text: `笔记ID：${nid}`}));
        }
        drawer.remove();
      });
      body.append(drawer);
    });

    const publishBtn = el('button', {text: '发布推广'});
    publishBtn.addEventListener('click', () => {
      if (!requireConfirmModal) {
        state.submitted = true;
        body.append(el('div', {className: 'd-message', text: '计划创建成功'}));
        return;
      }
      const cancelModalBtn = el('button', {text: '取消'});
      const okModalBtn = el('button', {text: '确认'});
      const modal = el('div', {className: 'd-modal', attrs: {role: 'dialog'}},
        el('div', {text: '点击确认按钮则视为同意《"简单投"产品功能服务协议》并开启您选择的商品的「商品简单投」。'}),
        cancelModalBtn,
        okModalBtn,
      );
      okModalBtn.addEventListener('click', () => {
        state.confirmClicks += 1;
        if (confirmIgnoredOnce && state.confirmClicks === 1) return;
        state.confirmModalAccepted = true;
        state.submitted = true;
        modal.remove();
        if (onPublishSuccess) {
          onPublishSuccess();
        } else {
          body.append(el('div', {className: 'd-message', text: '计划创建成功'}));
        }
      });
      setTimeout(() => body.append(modal), 30);
    });
    body.append(publishBtn);
    return {document: doc, state};
  }

  const r2Loc = {
    origin: 'https://chengfeng.xiaohongshu.com',
    href: 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create?marketingDemand=1&from=manage',
    pathname: '/cf/ad/r2/create',
  };
  const r2Notes200 = Array.from({length: 200}, (_, i) => `6b06974c000000002a04${String(i).padStart(4, '0')}`);

  // 17a: R2 fill_only with disabled+active 商品推广, d-switch 新客快投, 自定义预算, async ROI override, delayed Vue mount
  const dom17a = buildSyntheticR2CreateDom({
    availableProducts: [p1],
    availableNotes: {[p1]: [n1, n2]},
    delayGoalButtonsMs: 12,
    goalInitiallyDisabled: true,
    useSevenDayRoi: true,
  });
  const res17a = await runContentScript(
    dom17a,
    {
      id: 'r2-17a',
      kind: 'ad_plan',
      plan_id: 'plan-r2-17a',
      plan_name: '全域_耳钉',
      bid: '5.25',
      config: {
        ad_mode: 'r2',
        delivery_mode: '全域推广',
        budget_mode: '自定义预算',
        daily_budget: '350',
        fast_new_customer: true,
        manual_notes: true,
      },
      items: [{product_id: p1, note_ids: [n1, n2]}],
      submit: false,
    },
    {location: r2Loc},
  );
  assert.equal(res17a.state, 'filled');
  assert.equal(dom17a.state.goalClicked, false);
  assert.equal(dom17a.state.roiValue, '5.25');
  assert.equal(dom17a.state.budgetMode, '自定义预算');
  assert.equal(dom17a.state.dailyBudget, '350');
  assert.equal(dom17a.state.fastNewChecked, true);
  assert.equal(dom17a.state.manualChecked, true);
  assert.equal(dom17a.state.couponTouched, false);
  assert.deepEqual(dom17a.state.addedNotes, [n1, n2]);
  assert.equal(dom17a.state.submitted, false);

  // 17b: R2 auto-publish with 200 notes, 不限 budget, and R2 protocol confirmation modal
  const r2TrialLoc = {...r2Loc};
  const dom17b = buildSyntheticR2CreateDom({
    availableProducts: [p1],
    availableNotes: {[p1]: r2Notes200},
    requireConfirmModal: true,
    confirmIgnoredOnce: true,
    onPublishSuccess: () => {
      r2TrialLoc.href += '&campaignId=880001';
    },
  });
  const res17b = await runContentScript(
    dom17b,
    {
      id: 'r2-17b',
      kind: 'ad_plan',
      plan_id: 'plan-r2-17b',
      plan_name: '全域_耳钉',
      bid: '4.1',
      config: {
        ad_mode: 'r2',
        delivery_mode: '全域推广',
        budget_mode: '不限',
        daily_budget: '',
        fast_new_customer: false,
        manual_notes: true,
      },
      items: [{product_id: p1, note_ids: r2Notes200}],
      submit: true,
    },
    {location: r2TrialLoc},
  );
  assert.equal(res17b.state, 'published');
  assert.equal(res17b.evidence.remote_plan_id, '880001');
  assert.equal(dom17b.state.confirmModalAccepted, true);
  assert.equal(dom17b.state.confirmClicks, 2);
  assert.equal(dom17b.state.budgetMode, '不限');
  assert.equal(dom17b.state.fastNewChecked, false);
  assert.equal(dom17b.state.addedNotes.length, 200);
  assert.equal(dom17b.state.submitted, true);

  // 17e: R2 disabled product in ProductSelectDrawer fails fast with clear error
  const dom17e = buildSyntheticR2CreateDom({
    availableProducts: [p1],
    availableNotes: {[p1]: [n1]},
    disabledProducts: [p1],
  });
  const res17e = await runContentScript(
    dom17e,
    {
      id: 'r2-17e',
      kind: 'ad_plan',
      plan_id: 'plan-r2-17e',
      plan_name: '全域_禁用商品',
      bid: '4.1',
      config: {ad_mode: 'r2', delivery_mode: '全域推广', budget_mode: '不限'},
      items: [{product_id: p1, note_ids: [n1]}],
      submit: false,
    },
    {location: r2Loc},
  );
  assert.equal(res17e.state, 'failed');
  assert.match(res17e.reason, /当前不可选/);

  // 17c: R2 manage sync (empty state + populated multi-page + /api/wind/r2/ad/detail excluding system notes)
  function buildSyntheticR2ManageDom(pages) {
    const doc = makeDoc();
    const body = doc.body;
    let currentPage = 0;
    const headerTable = el('table', {className: 'd-new-table'},
      el('thead', {}, el('tr', {},
        el('th', {text: '商品信息'}),
        el('th', {text: '操作'}),
        el('th', {text: '推广状态'}),
        el('th', {text: '创建时间'}),
      )),
    );
    const tbody = el('tbody');
    const dataTable = el('table', {className: 'd-new-table'}, tbody);
    const totalCount = pages.reduce((s, p) => s + p.length, 0);
    const pager = el('div', {className: 'pagination'});
    const nextBtn = el('button', {text: '下一页', attrs: {title: '下一页'}});
    function renderPage() {
      tbody.children.length = 0;
      const pageRows = pages[currentPage] || [];
      for (const row of pageRows) {
        const editLink = row.noEditLink ? [] : [el('a', {text: '编辑', attrs: {href: `/cf/ad/r2/create/${row.id}?from=manage`}})];
        tbody.append(el('tr', {},
          el('td', {text: `${row.productName} ${row.idsText ?? `商品ID：${row.productId} ID：${row.id}`}`}),
          el('td', {}, ...editLink),
          el('td', {text: row.status}),
          el('td', {text: row.created}),
        ));
      }
      pager.children.length = 0;
      nextBtn.disabled = currentPage >= pages.length - 1;
      pager.append(
        el('span', {text: totalCount === 0 ? '合计 0 条记录 暂无内容 请尽快创建全站推广计划 共 0 条，1 页' : `共 ${totalCount} 条，${pages.length} 页`}),
        nextBtn,
      );
    }
    nextBtn.addEventListener('click', () => {
      if (currentPage < pages.length - 1) {
        currentPage += 1;
        renderPage();
      }
    });
    body.append(el('h5', {text: '全域推广列表'}), headerTable, dataTable, pager);
    renderPage();
    return {document: doc};
  }

  const r2ManageLoc = {
    origin: 'https://chengfeng.xiaohongshu.com',
    href: 'https://chengfeng.xiaohongshu.com/cf/ad/manage?type=increment',
    pathname: '/cf/ad/manage',
  };
  const emptyR2Sync = await runContentScript(
    buildSyntheticR2ManageDom([[]]),
    {id: 'r2-sync-empty', kind: 'ad_sync_plans', scope: 'r2'},
    {location: r2ManageLoc},
  );
  assert.equal(emptyR2Sync.state, 'synced');
  assert.equal(emptyR2Sync.scope, 'r2');
  assert.deepEqual([...emptyR2Sync.plans], []);

  const r2SyncDom = buildSyntheticR2ManageDom([
    [{id: '880001', productId: p1, productName: '冰川耳钉', status: '有效', created: '2026-11-27 12:00:00'}],
    [
      {id: '880002', productId: p2, productName: '藤蔓耳环', status: '有效', created: '2026-11-27 13:00:00'},
      {id: '880003', productName: '水晶耳环', status: '有效', noEditLink: true,
        idsText: '商品ID：6b0571ab0000000026012901 ID：123 计划ID：880003'},
      {id: '880004', productName: '珐琅耳环', status: '有效', noEditLink: true,
        idsText: '商品 ID：123456789012345678901234 ID：6b0571ab0000000026012902 ID：880004'},
    ],
  ]);
  const r2SysNote = '6b06974c000000002a00eeee';
  const r2RequestedCampaigns = [];
  const r2SyncRes = await runContentScript(
    r2SyncDom,
    {id: 'r2-sync-pages', kind: 'ad_sync_plans', scope: 'r2'},
    {
      location: r2ManageLoc,
      fetch: async (url, init) => {
        assert.equal(url, '/api/wind/r2/ad/detail');
        assert.equal(init.method, 'POST');
        const body = JSON.parse(init.body);
        r2RequestedCampaigns.push(body.campaignId);
        const isFirst = String(body.campaignId) === '880001';
        return {
          ok: true,
          json: async () => ({
            code: 0,
            success: true,
            data: {
              detailData: {
                campaignId: body.campaignId,
                ecomBizSpuId: isFirst ? p1 : p2,
                r2MaterialSetting: [{
                  noteSetting: [
                    {noteId: isFirst ? n1 : n3, noteRecType: 0},
                    {noteId: r2SysNote, noteRecType: 10},
                  ],
                }],
              },
            },
          }),
        };
      },
    },
  );
  assert.equal(r2SyncRes.state, 'synced', r2SyncRes.reason);
  assert.deepEqual(r2RequestedCampaigns, [880001, 880002, 880003, 880004]);
  assert.deepEqual(Array.from(r2SyncRes.plans, plan => plan.remote_plan_id), ['880001', '880002', '880003', '880004']);
  assert.equal(r2SyncRes.plans[0].delivery_mode, '全域推广');
  assert.equal(r2SyncRes.plans[0].product_id, p1);
  assert.deepEqual([...r2SyncRes.plans[0].note_ids], [n1]);
  assert.ok(!r2SyncRes.plans[0].note_ids.includes(r2SysNote));
  assert.equal(r2SyncRes.plans[1].edit_url, 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create/880002?from=manage');

  // 17d: R2 append notes on /cf/ad/r2/create/{id} preserves ROI/budget/fastNew and deduplicates
  function buildSyntheticR2EditDom({
    productId, existingNotes = [], availableNotes = [], manualInitial = false, delayDetailMs = 0,
    replaceNotesOnConfirm = false, recommendedNotes = [], paginateNotes = false,
  }) {
    const doc = makeDoc();
    const body = doc.body;
    const state = {
      submitted: false,
      confirmModalAccepted: false,
      confirmClicks: 0,
      addedNotes: [],
      roiChanged: false,
      budgetChanged: false,
      fastNewChanged: false,
      couponTouched: false,
    };
    const goodsForm = el('form', {}, el('h5', {text: '选择商品'}));
    const roiInput = el('input', {type: 'text', value: '4.44'});
    roiInput.addEventListener('input', () => { state.roiChanged = true; });
    const budgetBtn = el('button', {className: 'd-button active', text: '不限'});
    budgetBtn.addEventListener('click', () => { state.budgetChanged = true; });
    const fastNewInput = el('input', {type: 'checkbox', checked: false});
    const fastNewWrap = el('label', {className: 'd-checkbox'}, fastNewInput);
    fastNewWrap.addEventListener('click', () => { state.fastNewChanged = true; });
    const couponInput = el('input', {type: 'checkbox', checked: false, disabled: true});
    const couponWrap = el('label', {className: 'd-checkbox d-disabled', attrs: {'aria-disabled': 'true'}}, couponInput);
    couponWrap.addEventListener('click', () => { state.couponTouched = true; });

    const manualInput = el('input', {type: 'checkbox', checked: manualInitial});
    const manualWrap = el('label', {className: 'd-checkbox'}, manualInput);
    const addNoteBtn = el('button', {text: '添加笔记', hidden: !manualInitial});
    manualWrap.addEventListener('click', () => {
      manualInput.checked = !manualInput.checked;
      addNoteBtn.hidden = !manualInput.checked;
    });
    const notesHost = el('div');
    const currentNotes = [...existingNotes];
    const noteRows = el('div');
    const notePager = el('div', {className: 'd-pagination'});
    const noteCount = el('span');
    let currentPage = 0;
    const renderNotes = () => {
      if (!paginateNotes) {
        notesHost.children.length = 0;
        notesHost.append(...currentNotes.map(nid => el('div', {text: `笔记ID：${nid}`})));
        return;
      }
      noteCount.innerText = `已上传 ${currentNotes.length} 篇笔记`;
      noteRows.children.length = 0;
      if (currentNotes[currentPage]) noteRows.append(el('div', {text: `笔记ID：${currentNotes[currentPage]}`}));
      notePager.children.length = 0;
      for (let i = 0; i < currentNotes.length; i++) {
        const button = el('button', {className: 'd-pagination-page', attrs: {'aria-selected': String(i === currentPage)}},
          el('span', {className: 'd-pagination-page-content', text: String(i + 1)}));
        button.addEventListener('click', () => {
          currentPage = i;
          renderNotes();
        });
        notePager.append(button);
      }
    };
    if (paginateNotes) notesHost.append(noteCount, noteRows, notePager);
    const renderDetail = () => {
      if (productId) goodsForm.append(el('div', {text: `ID：${productId}`}));
      renderNotes();
    };
    if (delayDetailMs) {
      setTimeout(renderDetail, delayDetailMs);
    } else {
      renderDetail();
    }
    const deliveryForm = el('form', {},
      el('h5', {text: '投放设置'}),
      el('div', {}, el('span', {text: '目标整体投入产出比'}), roiInput),
      el('div', {}, el('span', {text: '日预算'}), budgetBtn),
      el('div', {}, fastNewWrap, el('span', {text: '新客快投'})),
      el('div', {}, couponWrap, el('span', {text: '智能优惠券'})),
      el('div', {}, manualWrap, el('span', {text: '手动上传笔记'}), addNoteBtn),
      notesHost,
      el('div', {}, el('span', {text: '系统推荐笔记'}),
        ...recommendedNotes.map(nid => el('div', {text: `笔记ID：${nid}`}))),
    );
    addNoteBtn.addEventListener('click', () => {
      const batchBtn = el('button', {text: 'ID批量添加'});
      const confirmDrawer = el('button', {text: '确认添加', disabled: true});
      const drawer = el('div', {className: 'd-drawer', attrs: {role: 'dialog'}},
        el('h6', {text: '添加笔记'}), batchBtn, confirmDrawer,
      );
      let staged = [];
      batchBtn.addEventListener('click', () => {
        const ta = el('textarea');
        const searchBtn = el('button', {text: '搜索'});
        const resultBox = el('div', {text: '请先在左侧输入'});
        const confirmBatch = el('button', {text: '确认添加', disabled: true});
        const modal = el('div', {className: 'd-modal', attrs: {role: 'dialog'}},
          el('h6', {text: '批量添加'}), el('div', {text: '已选择笔记 ID'}), ta, searchBtn, resultBox, confirmBatch,
        );
        searchBtn.addEventListener('click', () => {
          const ids = ta.value.split(/\s+/).filter(Boolean);
          staged = ids.filter(id => availableNotes.includes(id));
          resultBox.innerText = staged.length ? `共 ${staged.length} 项` : '共 0 项 1个ID搜索失败';
          confirmBatch.disabled = staged.length === 0;
        });
        confirmBatch.addEventListener('click', () => {
          confirmDrawer.disabled = staged.length === 0;
          modal.remove();
        });
        body.append(modal);
      });
      confirmDrawer.addEventListener('click', () => {
        state.addedNotes.push(...staged);
        if (replaceNotesOnConfirm) currentNotes.length = 0;
        currentNotes.push(...staged);
        renderNotes();
        drawer.remove();
      });
      body.append(drawer);
    });
    const publishBtn = el('button', {text: '发布推广'});
    publishBtn.addEventListener('click', () => {
      const okModalBtn = el('button', {}, el('span', {text: '确认'}));
      const modal = el('div', {className: 'd-modal', attrs: {role: 'dialog'}},
        el('div', {text: '点击确认按钮则视为同意《"简单投"产品功能服务协议》并开启您选择的商品的「商品简单投」。'}),
        okModalBtn,
      );
      okModalBtn.addEventListener('click', () => {
        state.confirmClicks += 1;
        state.confirmModalAccepted = true;
        okModalBtn.setAttribute('aria-busy', 'true');
        setTimeout(() => {
          state.submitted = true;
          modal.remove();
          body.append(el('div', {className: 'd-message', text: '修改成功'}));
        }, 90);
      });
      body.append(modal);
    });
    body.append(goodsForm, deliveryForm, publishBtn);
    return {document: doc, state};
  }

  const r2EditLoc = {
    origin: 'https://chengfeng.xiaohongshu.com',
    href: 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create/880001?from=manage',
    pathname: '/cf/ad/r2/create/880001',
  };
  const r2DetailFetch = async (noteIds = [n1]) => ({
    ok: true,
    json: async () => ({
      code: 0,
      success: true,
      data: {
        detailData: {
          campaignId: 880001,
          ecomBizSpuId: p1,
          r2MaterialSetting: [{noteSetting: noteIds.map(noteId => ({noteId, noteRecType: 0}))}],
        },
      },
    }),
  });

  // Mismatched product aborts
  const dom17dMismatch = buildSyntheticR2EditDom({productId: p2, existingNotes: [n1], availableNotes: [n2]});
  const res17dMismatch = await runContentScript(
    dom17dMismatch,
    {
      id: 'r2-append-mismatch',
      kind: 'ad_append_notes',
      plan_id: 'local-r2-mismatch',
      remote_plan_id: '880001',
      delivery_mode: '全域推广',
      items: [{product_id: p1, note_ids: [n2]}],
      submit: true,
    },
    {location: r2EditLoc, fetch: () => r2DetailFetch()},
  );
  assert.equal(res17dMismatch.state, 'failed');
  assert.match(res17dMismatch.reason, /商品 ID 与目标任务不一致/);
  assert.equal(dom17dMismatch.state.submitted, false);

  const dom17dUnloaded = buildSyntheticR2EditDom({});
  const res17dUnloaded = await runContentScript(
    dom17dUnloaded,
    {
      id: 'r2-append-unloaded',
      kind: 'ad_append_notes',
      remote_plan_id: '880001',
      delivery_mode: '全域推广',
      items: [{product_id: p1, note_ids: [n2]}],
      submit: true,
    },
    {location: r2EditLoc},
  );
  assert.equal(res17dUnloaded.state, 'failed');
  assert.match(res17dUnloaded.reason, /商品信息未加载完成/);
  assert.equal(dom17dUnloaded.state.submitted, false);

  // Valid R2 append dedups n1, auto-enables 手动上传笔记, adds n2, keeps ROI/budget/fastNew untouched
  const dom17dOk = buildSyntheticR2EditDom({
    productId: p1,
    existingNotes: [n1],
    availableNotes: [n2],
    manualInitial: false,
    delayDetailMs: 30,
    recommendedNotes: ['f'.repeat(24)],
  });
  const res17dOk = await runContentScript(
    dom17dOk,
    {
      id: 'r2-append-ok',
      kind: 'ad_append_notes',
      plan_id: 'local-r2-ok',
      remote_plan_id: '880001',
      delivery_mode: '全域推广',
      items: [{product_id: p1, note_ids: [n1, n2]}],
      submit: true,
    },
    {location: r2EditLoc, fetch: () => r2DetailFetch(dom17dOk.state.submitted ? [n1, n2] : [n1])},
  );
  assert.equal(res17dOk.state, 'published', res17dOk.reason);
  assert.equal(dom17dOk.state.confirmModalAccepted, true);
  assert.equal(dom17dOk.state.confirmClicks, 1);
  assert.deepEqual([...res17dOk.evidence.skipped_existing], [n1]);
  assert.deepEqual(dom17dOk.state.addedNotes, [n2]);
  assert.equal(dom17dOk.state.roiChanged, false);
  assert.equal(dom17dOk.state.budgetChanged, false);
  assert.equal(dom17dOk.state.fastNewChanged, false);
  assert.equal(dom17dOk.state.couponTouched, false);
  assert.equal(dom17dOk.state.submitted, true);
  assert.deepEqual([...res17dOk.evidence.saved_note_ids], [n1, n2]);

  const pagedNote = 'd'.repeat(24);
  const pagedEditor = buildSyntheticR2EditDom({
    productId: p1, existingNotes: [n1, pagedNote], availableNotes: [n2],
    manualInitial: true, paginateNotes: true, recommendedNotes: ['f'.repeat(24)],
  });
  const pagedResult = await runContentScript(pagedEditor, {
    id: 'r2-append-paged-editor', kind: 'ad_append_notes', remote_plan_id: '880001', delivery_mode: '全域推广',
    items: [{product_id: p1, note_ids: [n2]}], submit: true,
  }, {location: r2EditLoc, fetch: () => r2DetailFetch(pagedEditor.state.submitted ? [n1, pagedNote, n2] : [n1, pagedNote])});
  assert.equal(pagedResult.state, 'published', pagedResult.reason);
  assert.deepEqual([...pagedResult.evidence.saved_note_ids], [n1, pagedNote, n2]);

  for (const [label, existingNotes, replaceNotesOnConfirm, savedNotes, expectedState, reason] of [
    ['old-notes-not-loaded', [], false, [n1, n2], 'failed', /编辑页手动笔记与线上原名单不一致/],
    ['old-notes-replaced-in-editor', [n1], true, [n1, n2], 'failed', /无法核实原有笔记/],
    ['old-notes-lost-after-submit', [n1], false, [n2], 'uncertain', /回读未能确认/],
  ]) {
    const dom = buildSyntheticR2EditDom({productId: p1, existingNotes, availableNotes: [n2], replaceNotesOnConfirm});
    const result = await runContentScript(dom, {
      id: `r2-append-${label}`, kind: 'ad_append_notes', remote_plan_id: '880001', delivery_mode: '全域推广',
      items: [{product_id: p1, note_ids: [n2]}], submit: true,
    }, {location: r2EditLoc, fetch: () => r2DetailFetch(dom.state.submitted ? savedNotes : [n1])});
    assert.equal(result.state, expectedState, result.reason);
    assert.match(result.reason, reason);
    assert.equal(dom.state.submitted, expectedState === 'uncertain');
  }

  // Scenario 18: Creative section, creative tabs, and 置顶评论区 scroll & focus into view when pin_comment_component=true
  const dom18Pin = buildSyntheticEditDom({
    productId: p1,
    existingNotes: [n1, n2],
    availableNotes: [nNew1, nNew2],
    existingPinStates: [false, true],
  });
  const revealLog = [];
  const origScroll = FakeElement.prototype.scrollIntoView;
  const origFocus = FakeElement.prototype.focus;
  FakeElement.prototype.scrollIntoView = function (opts) {
    revealLog.push({kind: 'scroll', tag: this.tagName, className: this.className, text: this.innerText, opts});
    return origScroll.call(this, opts);
  };
  FakeElement.prototype.focus = function (opts) {
    revealLog.push({kind: 'focus', tag: this.tagName, className: this.className, text: this.innerText, opts});
    return origFocus.call(this, opts);
  };
  try {
    const res18Pin = await runContentScript(
      dom18Pin,
      {
        id: 'append-18-pin',
        kind: 'ad_append_notes',
        plan_id: 'local-18-pin',
        remote_plan_id: '238764762',
        items: [{product_id: p1, note_ids: [nNew1, nNew2]}],
        pin_comment_component: true,
        submit: true,
      },
      {location: editLocation, fetch: fakeFetch},
    );
    assert.equal(res18Pin.state, 'published');
    assert.equal(res18Pin.evidence.creative_components.creatives_updated, 2);
    const creativeSection = dom18Pin.document.querySelector('.creative-section');
    assert.ok(creativeSection.scrollCalls.some(c => c && c.block === 'start'));
    for (const tabName of ['创意3', '创意4']) {
      assert.ok(revealLog.some(e => e.kind === 'scroll' && e.className.includes('d-tab') && e.text.includes(tabName) && e.opts?.inline === 'center'),
        `expected scrollIntoView on ${tabName}`);
      assert.ok(revealLog.some(e => e.kind === 'focus' && e.className.includes('d-tab') && e.text.includes(tabName)),
        `expected focus on ${tabName}`);
    }
    assert.ok(revealLog.filter(e => e.kind === 'scroll' && e.className.includes('d-checkbox') && e.text.includes('置顶评论区')).length >= 2);
    assert.ok(revealLog.filter(e => e.kind === 'focus' && e.className.includes('d-checkbox') && e.text.includes('置顶评论区')).length >= 2);

    // When pin_comment_component=false, creative section should not scroll unnecessarily
    revealLog.length = 0;
    const dom18NoPin = buildSyntheticEditDom({
      productId: p1,
      existingNotes: [n1, n2],
      availableNotes: [nNew1],
      existingPinStates: [false, false],
    });
    const res18NoPin = await runContentScript(
      dom18NoPin,
      {
        id: 'append-18-nopin',
        kind: 'ad_append_notes',
        plan_id: 'local-18-nopin',
        remote_plan_id: '238764762',
        items: [{product_id: p1, note_ids: [nNew1]}],
        pin_comment_component: false,
        submit: true,
      },
      {location: editLocation, fetch: fakeFetch},
    );
    assert.equal(res18NoPin.state, 'published');
    assert.equal(dom18NoPin.document.querySelector('.creative-section').scrollCalls.length, 0);
  } finally {
    FakeElement.prototype.scrollIntoView = origScroll;
    FakeElement.prototype.focus = origFocus;
  }

  // Scenario 19: Chengfeng manage sync supports Delight UI .d-pagination arrows, 合计 X 条记录, and .d-pagination-goto input
  function buildDelightManageDom(pages, {r2 = false, totalTextMode = 'summary', gotoOnly = false, banner = ''} = {}) {
    const doc = makeDoc();
    const body = doc.body;
    let currentPage = 0;
    const headerTable = el('table', {className: 'd-new-table'},
      el('thead', {}, el('tr', {},
        ...(r2
          ? [el('th', {text: '商品信息'}), el('th', {text: '操作'}), el('th', {text: '推广状态'}), el('th', {text: '创建时间'})]
          : [el('th', {text: '计划名称'}), el('th', {text: '操作'}), el('th', {text: '计划状态'}), el('th', {text: '投放模式'}), el('th', {text: '计划创建时间'})]),
      )),
    );
    const tbody = el('tbody');
    const dataTable = el('table', {className: 'd-new-table'}, tbody);
    const totalCount = pages.reduce((s, p) => s + p.length, 0);
    const pager = el('div', {className: 'd-pagination'});

    function renderPage() {
      tbody.children.length = 0;
      for (const row of pages[currentPage]) {
        if (r2) {
          tbody.append(el('tr', {},
            el('td', {text: `${row.productName} 商品ID：${row.productId} ID：${row.id}`}),
            el('td', {}, el('a', {text: '编辑', attrs: {href: `/cf/ad/r2/create/${row.id}?from=manage`}})),
            el('td', {text: row.status}),
            el('td', {text: row.created}),
          ));
        } else {
          tbody.append(el('tr', {},
            el('td', {text: `${row.name} ID: ${row.id}`}),
            el('td', {}, el('a', {text: '编辑', attrs: {href: `/cf/ad/create/${row.id}?from=manage`}})),
            el('td', {text: row.status}),
            el('td', {text: row.mode}),
            el('td', {text: row.created}),
          ));
        }
      }
      pager.children.length = 0;
      if (totalTextMode === 'summary') {
        pager.append(el('span', {text: `合计 ${totalCount} 条记录`}));
      }
      if (!gotoOnly) {
        const prevBtn = el('div', {className: 'd-pagination-page' + (currentPage === 0 ? ' disabled' : '')},
          el('span', {className: 'd-icon'}, el('svg')));
        const pageNums = pages.map((_, idx) => el('div', {
          className: 'd-pagination-page' + (idx === currentPage ? ' active' : ''),
          attrs: {'aria-selected': idx === currentPage ? 'true' : 'false'},
        }, el('span', {className: 'd-pagination-page-content', text: String(idx + 1)})));
        const nextBtn = el('div', {className: 'd-pagination-page' + (currentPage >= pages.length - 1 ? ' disabled' : '')},
          el('span', {className: 'd-icon'}, el('svg')));
        nextBtn.addEventListener('click', () => {
          if (currentPage < pages.length - 1) {
            currentPage += 1;
            renderPage();
          }
        });
        pager.append(prevBtn, ...pageNums, nextBtn);
      }
      const gotoInput = el('input', {type: 'text'});
      gotoInput.addEventListener('keydown', evt => {
        if (evt.key === 'Enter') {
          const target = Number(gotoInput.value) - 1;
          if (Number.isInteger(target) && target >= 0 && target < pages.length) {
            currentPage = target;
            renderPage();
          }
        }
      });
      pager.append(el('div', {className: 'd-pagination-goto'}, el('div', {className: 'd-input'}, el('div', {className: 'd-input-number-main'}, gotoInput))));
    }
    body.append(el('aside', {text: banner}), el('h5', {text: r2 ? '全域推广列表' : '标准推广列表'}), headerTable, dataTable, pager);
    renderPage();
    return {document: doc};
  }

  const delightStdDom = buildDelightManageDom([
    [{id: '238764762', name: '托管plus_p1', status: '有效', mode: '托管plus', created: '2026-11-27 12:00:00'}],
    [{id: '238764763', name: '托管_1_20261127', status: '有效', mode: '托管', created: '2026-11-27 14:55:00'}],
  ], {totalTextMode: 'summary', banner: '共 99 条未读'});
  const delightStdRes = await runContentScript(
    delightStdDom,
    {id: 'sync-19-std', kind: 'ad_sync_plans'},
    {location: manageLocation, fetch: fakeFetch},
  );
  assert.equal(delightStdRes.state, 'synced');
  assert.equal(delightStdRes.total_scanned, 2);
  assert.equal(delightStdRes.plans.length, 2);
  assert.equal(delightStdRes.plans[1].delivery_mode, '托管');

  const delightR2Dom = buildDelightManageDom([
    [{id: '880001', productName: '商品1', productId: p1, status: '投放中', created: '2026-11-27 12:00:00'}],
    [{id: '880002', productName: '商品2', productId: p2, status: '投放中', created: '2026-11-27 15:00:00'}],
  ], {r2: true, totalTextMode: 'none'});
  const delightR2Res = await runContentScript(
    delightR2Dom,
    {id: 'sync-19-r2', kind: 'ad_sync_plans', scope: 'r2'},
    {
      location: r2ManageLoc,
      fetch: async (_url, opts) => {
        const cid = String(JSON.parse(opts.body).campaignId);
        const pid = cid === '880001' ? p1 : p2;
        return {ok: true, json: async () => ({code: 0, data: {campaignId: Number(cid), spuId: pid, manualNoteIds: [n1]}})};
      },
    },
  );
  assert.equal(delightR2Res.state, 'synced');
  assert.equal(delightR2Res.total_scanned, 2);
  assert.equal(delightR2Res.plans.length, 2);

  for (const r2 of [false, true]) {
    const dom = buildDelightManageDom([[
      {id: r2 ? '880001' : '238764762', name: '托管plus_耳钉', mode: '托管plus', productName: '商品1',
        productId: p1, status: '有效', created: '2026-11-27 12:00:00'},
    ]], {r2, totalTextMode: 'none', banner: '共 99 条未读'});
    const res = await runContentScript(
      dom, {id: `sync-no-total-${r2}`, kind: 'ad_sync_plans', scope: r2 ? 'r2' : 'standard'},
      {location: r2 ? r2ManageLoc : manageLocation, fetch: r2 ? () => r2DetailFetch([n1]) : fakeFetch},
    );
    assert.equal(res.state, 'synced', res.reason);
    assert.equal(res.total_scanned, 1);
  }

  // A single full page can still display the jump-to-page input.
  const singleR2Page = Array.from({length: 10}, (_, index) => ({
    id: String(880010 + index),
    productName: `商品${index + 1}`,
    productId: p1,
    status: '投放中',
    created: '2026-11-27 12:00:00',
  }));
  const singleR2Res = await runContentScript(
    buildDelightManageDom([singleR2Page], {r2: true}),
    {id: 'sync-19-r2-single-page', kind: 'ad_sync_plans', scope: 'r2'},
    {
      location: r2ManageLoc,
      fetch: async (_url, opts) => {
        const {campaignId} = JSON.parse(opts.body);
        return {ok: true, json: async () => ({code: 0, data: {campaignId, spuId: p1, manualNoteIds: [n1]}})};
      },
    },
  );
  assert.equal(singleR2Res.state, 'synced', singleR2Res.reason);
  assert.equal(singleR2Res.total_scanned, 10);
  assert.equal(singleR2Res.plans.length, 10);

  const gotoStdDom = buildDelightManageDom([
    [{id: '238764762', name: '托管plus_p1', status: '有效', mode: '托管plus', created: '2026-11-27 12:00:00'}],
    [{id: '238764763', name: '托管_1_20261127', status: '有效', mode: '托管', created: '2026-11-27 14:55:00'}],
  ], {totalTextMode: 'summary', gotoOnly: true});
  const gotoStdRes = await runContentScript(
    gotoStdDom,
    {id: 'sync-19-goto', kind: 'ad_sync_plans'},
    {location: manageLocation, fetch: fakeFetch},
  );
  assert.equal(gotoStdRes.state, 'synced');
  assert.equal(gotoStdRes.total_scanned, 2);
  assert.equal(gotoStdRes.plans.length, 2);

  // Scenario 20: Virtualized .d-table__content only mounts bottom rows after scrolling
  const virtDoc = makeDoc();
  let virtPage = 0;
  const virtPages = [
    [
      {id: '238764762', name: '托管plus_p1', status: '有效', mode: '托管plus', created: '2026-11-27 12:00:00'},
      {id: '238764763', name: '托管_1_20261127', status: '有效', mode: '托管', created: '2026-11-27 14:55:00'},
    ],
    [
      {id: '238764764', name: '托管plus_p2', status: '有效', mode: '托管plus', created: '2026-11-27 15:00:00'},
    ],
  ];
  const virtTbody = el('tbody');
  const virtScroller = el('div', {className: 'd-table__content'}, el('table', {className: 'd-new-table'}, virtTbody));
  virtScroller.clientHeight = 300;
  virtScroller.scrollHeight = 900;
  virtScroller.scrollTop = 0;
  const virtPager = el('div', {className: 'd-pagination'});
  function renderVirtPage() {
    virtTbody.children.length = 0;
    const rows = virtPages[virtPage];
    const slice = virtPage === 0
      ? (virtScroller.scrollTop >= 200 ? [rows[1]] : [rows[0]])
      : rows;
    for (const row of slice) {
      virtTbody.append(el('tr', {},
        el('td', {text: `${row.name} ID: ${row.id}`}),
        el('td', {}, el('a', {text: '编辑', attrs: {href: `/cf/ad/create/${row.id}?from=manage`}})),
        el('td', {text: row.status}),
        el('td', {text: row.mode}),
        el('td', {text: row.created}),
      ));
    }
    virtPager.children.length = 0;
    const prevArrow = el('div', {className: 'd-pagination-page' + (virtPage === 0 ? ' disabled' : '')}, el('span', {className: 'd-icon'}, el('svg')));
    const n1Btn = el('div', {className: 'd-pagination-page'}, el('span', {className: 'd-pagination-page-content', text: '1'}));
    const n2Btn = el('div', {className: 'd-pagination-page'}, el('span', {className: 'd-pagination-page-content', text: '2'}));
    const nextArrow = el('div', {className: 'd-pagination-page' + (virtPage >= 1 ? ' disabled' : '')}, el('span', {className: 'd-icon'}, el('svg')));
    nextArrow.addEventListener('click', () => {
      if (virtPage === 0) {
        virtPage = 1;
        virtScroller.scrollTop = 0;
        renderVirtPage();
      }
    });
    virtPager.append(el('span', {text: '共 3 条，2 页'}), prevArrow, n1Btn, n2Btn, nextArrow);
  }
  virtScroller.addEventListener('scroll', renderVirtPage);
  virtDoc.body.append(
    el('h5', {text: '标准推广列表'}),
    el('table', {className: 'd-new-table'}, el('thead', {}, el('tr', {},
      el('th', {text: '计划名称'}), el('th', {text: '操作'}), el('th', {text: '计划状态'}),
      el('th', {text: '投放模式'}), el('th', {text: '计划创建时间'}),
    ))),
    virtScroller,
    virtPager,
  );
  renderVirtPage();
  const virtRes = await runContentScript(
    {document: virtDoc},
    {id: 'sync-20-virt', kind: 'ad_sync_plans'},
    {location: manageLocation, fetch: fakeFetch},
  );
  assert.equal(virtRes.state, 'synced');
  assert.equal(virtRes.total_scanned, 3);
  assert.equal(virtRes.plans.length, 3);
  assert.equal(virtScroller.scrollTop, 0);

  // Scenario 21: Pre-audit compliance risk modal (是否继续提交 -> 确认继续) after clicking 发布推广
  const riskClicks = {continueCount: 0, removeCount: 0, cancelCount: 0};
  const dom21 = buildSyntheticChengfengDom({
    availableProducts: [p1],
    availableNotes: {[p1]: [n1]},
    onPublish: body => {
      const removeLink = el('a', {className: 'd-text d-link', text: '一键剔除并提交'});
      const cancelBtn = el('button', {className: 'd-button', text: '取消'});
      const continueBtn = el('button', {className: 'd-button --color-bg-primary', text: '确认继续'});
      const modal = el('div', {className: 'd-modal d-modal-centered risk-notes-modal'},
        el('div', {className: 'd-modal-header', text: '是否继续提交'}),
        el('div', {className: 'd-modal-content'},
          el('div', {className: 'risk-notes-modal__body'},
            el('div', {attrs: {role: 'alert'}, text: '以下笔记预检存在合规风险，提交后可能无法通过广告审核、影响投放效果，建议剔除或更换笔记。预检结果不影响本次提交。'}),
            el('div', {className: 'risk-notes-modal__table-wrap', text: `${n1} 笔记正文：预检失败，证明材料不足，请删除相关描述`}),
          ),
        ),
        el('div', {className: 'd-modal-footer'},
          el('div', {className: 'note-pre-audit-submit-modal__footer'}, removeLink, cancelBtn, continueBtn),
        ),
      );
      const mask = el('div', {className: 'd-modal-mask'}, modal);
      removeLink.addEventListener('click', () => { riskClicks.removeCount += 1; });
      cancelBtn.addEventListener('click', () => { riskClicks.cancelCount += 1; });
      continueBtn.addEventListener('click', () => {
        riskClicks.continueCount += 1;
        continueBtn.setAttribute('aria-busy', 'true');
        setTimeout(() => {
          mask.remove();
          body.append(el('div', {className: 'd-message', text: '计划创建成功'}));
        }, 60);
      });
      body.append(mask);
    },
  });
  const res21 = await runContentScript(dom21, {
    ...baseJob,
    id: 'ad-21-pre-audit-modal',
    plan_id: 'plan-21',
    plan_name: '预检确认测试计划',
    items: [{product_id: p1, note_ids: [n1]}],
    submit: true,
  });
  assert.equal(res21.state, 'published', res21.reason);
  assert.equal(riskClicks.continueCount, 1);
  assert.equal(riskClicks.removeCount, 0);
  assert.equal(riskClicks.cancelCount, 0);

  // Scenario 21b: Chained R2 agreement modal (确认) followed by pre-audit risk modal (确认继续)
  const dom21b = buildSyntheticR2EditDom({
    productId: p1,
    existingNotes: [n1],
    availableNotes: [n2],
  });
  let r2RiskContinue = 0;
  const r2Pub = [...dom21b.document.querySelectorAll('button')].find(b => b.innerText === '发布推广');
  r2Pub.listeners.click = [() => {
    const okAgreement = el('button', {}, el('span', {text: '确认'}));
    const agreementModal = el('div', {className: 'd-modal', attrs: {role: 'dialog'}},
      el('div', {text: '点击确认按钮则视为同意《"简单投"产品功能服务协议》'}),
      okAgreement,
    );
    okAgreement.addEventListener('click', () => {
      dom21b.state.confirmClicks += 1;
      agreementModal.remove();
      const continueBtn = el('button', {className: 'd-button', text: '确认继续'});
      const riskModal = el('div', {className: 'd-modal risk-notes-modal'},
        el('div', {className: 'd-modal-header', text: '是否继续提交'}),
        el('div', {className: 'd-modal-content', text: '以下笔记预检存在合规风险，预检结果不影响本次提交。'}),
        el('div', {className: 'note-pre-audit-submit-modal__footer'}, continueBtn),
      );
      continueBtn.addEventListener('click', () => {
        r2RiskContinue += 1;
        dom21b.state.submitted = true;
        riskModal.remove();
        dom21b.document.body.append(el('div', {className: 'd-message', text: '修改成功'}));
      });
      dom21b.document.body.append(riskModal);
    });
    dom21b.document.body.append(agreementModal);
  }];
  const res21b = await runContentScript(dom21b, {
    id: 'r2-21b-chained-modals',
    kind: 'ad_append_notes',
    remote_plan_id: '880001',
    delivery_mode: '全域推广',
    items: [{product_id: p1, note_ids: [n2]}],
    submit: true,
  }, {location: r2EditLoc, fetch: () => r2DetailFetch(dom21b.state.submitted ? [n1, n2] : [n1])});
  assert.equal(res21b.state, 'published', res21b.reason);
  assert.equal(dom21b.state.confirmClicks, 1);
  assert.equal(r2RiskContinue, 1);
}

main().catch(err => {
  console.error(err);
  process.exitCode = 1;
});
