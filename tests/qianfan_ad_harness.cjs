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

function buildSyntheticChengfengDom({availableProducts, availableNotes, failPublish = false, formErrorText = '', staticHelpText = ''}) {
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
          if (matchedNow.length) {
            matchedHost.innerText = '已命中：' + matchedNow.join(' ');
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
      if (failPublish) {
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

function runContentScript(dom, job) {
  let listener;
  const chrome = {
    runtime: {
      id: 'a'.repeat(32),
      onMessage: {addListener: fn => { listener = fn; }},
    },
  };
  const context = {
    __AD_FAST_TEST__: true,
    chrome,
    document: dom.document,
    location: {
      href: 'https://chengfeng.xiaohongshu.com/cf/ad/new-customer-trial/create?type=standard',
      pathname: '/cf/ad/new-customer-trial/create',
    },
    getComputedStyle: () => ({display: 'block', visibility: 'visible'}),
    HTMLInputElement: {prototype: {}},
    HTMLTextAreaElement: {prototype: {}},
    Event: class { constructor(type, opts = {}) { this.type = type; this.bubbles = Boolean(opts.bubbles); } },
    KeyboardEvent: class { constructor(type, opts = {}) { this.type = type; Object.assign(this, opts); } },
    setTimeout,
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
  await tick();
  await tick();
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

  // Scenario 7: Worker ad_plan dispatch, ping handshake, no-retry disconnect guard, alarm fallback & tab closing
  await testWorkerAdPlanFlow();
}

main().catch(err => {
  console.error(err);
  process.exitCode = 1;
});
