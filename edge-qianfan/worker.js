const url = 'https://ark.xiaohongshu.com/app-datacenter/note-data/goods';
const normalUrl = 'https://ark.xiaohongshu.com/app-datacenter/note-data/normal';
const adUrl = 'https://chengfeng.xiaohongshu.com/cf/ad/new-customer-trial/create?type=standard';
const adManageUrl = 'https://chengfeng.xiaohongshu.com/cf/ad/manage?type=standard';
const r2AdUrl = 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create?marketingDemand=1&from=manage';
const r2AdManageUrl = 'https://chengfeng.xiaohongshu.com/cf/ad/manage?type=increment';
const AD_JOB_KINDS = new Set(['ad_plan', 'ad_sync_plans', 'ad_append_notes']);
const featuredUrl = 'https://ark.xiaohongshu.com/app-item/material/management';
const PEER_SOURCE_PATTERNS = {
  note_creation: 'https://ark.xiaohongshu.com/app-note/creation*',
  content_square: 'https://chengfeng.xiaohongshu.com/microapp/creativity/inspire*',
};
const host = 'com.xhs_assistant.qianfan';
let binding;
let running = false;
let wakePending = false;
let wakeAdPending = false;
let wakePeerPending = false;
let wakeFeaturedPending = false;
let featuredTask;
let connection;
let pushStorage = Promise.resolve();

function native(method, fields) {
  return chrome.runtime.sendNativeMessage(host, {method, extension: chrome.runtime.id, binding, ...fields});
}

function drainPending() {
  if (wakePending) {
    wakePending = false;
    void collect(true);
  } else if (wakeAdPending) {
    wakeAdPending = false;
    void runAdPlan(true);
  } else if (wakePeerPending) {
    wakePeerPending = false;
    void runPeerCollect(true);
  } else if (wakeFeaturedPending) {
    wakeFeaturedPending = false;
    void runFeatured(true);
  }
}

async function collectNoteTab(target, job, window, dispatch) {
  const tab = await chrome.tabs.create({url: target, active: false,
    ...(window?.id >= 0 ? {windowId: window.id} : {})});
  dispatch.tabOpenedAt ??= Date.now();
  dispatch.reusedWindow = window?.id >= 0 && tab.windowId === window.id;
  try {
    for (let attempt = 0; attempt < 30; attempt++) {
      try {
        return await chrome.tabs.sendMessage(tab.id, job);
      } catch {
        await new Promise(resolve => setTimeout(resolve, 500));
      }
    }
    return {reason: '千帆页面无法读取，请检查 Edge 登录。'};
  } finally {
    await chrome.tabs.remove(tab.id).catch(() => {});
  }
}

async function collect(pushed) {
  if (!binding) return;
  if (running) {
    wakePending ||= Boolean(pushed);
    return;
  }
  running = true;
  let job;
  try {
    job = await native('next');
    if (!job?.id) return;
    const window = await chrome.windows.getLastFocused({windowTypes: ['normal']}).catch(() => null);
    const dispatch = {pushed: Boolean(pushed)};
    let result = await collectNoteTab(url, job, window, dispatch);
    if (job.includeNormal) {
      const verified = page => page?.verified === true && page.actual === job.target &&
        !page.reason && Array.isArray(page.entries);
      if (!verified(result)) {
        result = {reason: '商品笔记：' + (result?.reason || '采集范围未通过核验。')};
      } else {
        const normal = await collectNoteTab(normalUrl, {...job, normal: true}, window, dispatch)
          .catch(error => ({reason: String(error)}));
        result = verified(normal)
          ? {actual: job.target, verified: true, includesNormal: true, entries: [...result.entries, ...normal.entries]}
          : {actual: job.target, goodsVerified: true, entries: result.entries,
            reason: '普通笔记：' + (normal?.reason || '采集范围未通过核验。')};
      }
    }
    await native('result', {id: job.id,
      result: {...(result || {reason: '千帆页面无法读取，请检查 Edge 登录。'}), dispatch}});
  } catch (error) {
    if (job?.id) {
      await native('result', {id: job.id, result: {reason: String(error)}})
        .catch(() => {});
    }
  } finally {
    running = false;
    drainPending();
  }
}

async function runAdPlan(pushed) {
  if (!binding) return;
  if (running) {
    wakeAdPending ||= Boolean(pushed);
    return;
  }
  running = true;
  let tab;
  let job;
  let closeTab = false;
  try {
    job = await native('ad_next');
    if (!job?.id) return;
    let targetUrl = adUrl;
    if (job.kind === 'ad_sync_plans') {
      targetUrl = job.scope === 'r2' ? r2AdManageUrl : adManageUrl;
    } else if (job.kind === 'ad_append_notes') {
      const defaultEditUrl = job.delivery_mode === '全域推广'
        ? `https://chengfeng.xiaohongshu.com/cf/ad/r2/create/${job.remote_plan_id}?from=manage`
        : `https://chengfeng.xiaohongshu.com/cf/ad/create/${job.remote_plan_id}?from=manage`;
      targetUrl = job.edit_url || defaultEditUrl;
    } else {
      const isR2 = job.config?.ad_mode === 'r2' || job.config?.delivery_mode === '全域推广';
      targetUrl = isR2 ? r2AdUrl : adUrl;
    }
    const window = await chrome.windows.getLastFocused({windowTypes: ['normal']}).catch(() => null);
    tab = await chrome.tabs.create({url: targetUrl, active: true, ...(window?.id >= 0 ? {windowId: window.id} : {})});
    const dispatch = {pushed: Boolean(pushed), tabOpenedAt: Date.now(),
      reusedWindow: window?.id >= 0 && tab.windowId === window.id};
    let ready = false;
    for (let attempt = 0; attempt < 40; attempt++) {
      try {
        const ping = await chrome.tabs.sendMessage(tab.id, {kind: 'ad_ping'});
        if (ping?.ready) {
          ready = true;
          break;
        }
      } catch {
        // Content script not injected yet; wait and retry handshake only.
      }
      await new Promise(resolve => setTimeout(resolve, 500));
    }
    let result;
    if (!ready) {
      result = {state: 'failed', reason: '乘风推广页面无法连接，请检查 Edge 登录状态并重载扩展。'};
    } else {
      try {
        result = await chrome.tabs.sendMessage(tab.id, job);
      } catch {
        result = {
          state: job.kind === 'ad_sync_plans' ? 'failed' : 'uncertain',
          reason: job.kind === 'ad_sync_plans'
            ? '乘风计划列表页面在同步期间断开连接，请检查登录状态后重试。'
            : '乘风推广页面在执行期间断开连接或发生跳转，未能确认最终结果，请在千帆推广管理核实后再决定是否重跑。',
        };
      }
    }
    const fallback = job.kind === 'ad_sync_plans'
      ? {state: 'failed', reason: '乘风计划列表页未返回同步结果。'}
      : {state: 'uncertain', reason: '乘风推广页面未返回执行结果，请在千帆推广管理核实。'};
    const payload = {...(result || fallback), dispatch};
    let accepted = false;
    for (let attempt = 0; attempt < 3 && !accepted; attempt++) {
      if (attempt) await new Promise(resolve => setTimeout(resolve, 400 * attempt));
      const receipt = await native('ad_result', {id: job.id, result: payload}).catch(() => null);
      accepted = receipt?.accepted === true;
    }
    closeTab = accepted && (job.kind === 'ad_sync_plans'
      ? payload.state === 'synced'
      : Boolean(job.submit) && payload.state === 'published');
  } catch (error) {
    if (job?.id) {
      await native('ad_result', {id: job.id, result: {state: 'failed', reason: String(error)}})
        .catch(() => {});
    }
  } finally {
    if (tab && closeTab) await chrome.tabs.remove(tab.id).catch(() => {});
    running = false;
    drainPending();
  }
}

async function runPeerCollect(pushed) {
  if (!binding) return;
  if (running) {
    wakePeerPending ||= Boolean(pushed);
    return;
  }
  running = true;
  let job;
  try {
    job = await native('peer_next');
    if (!job?.id) return;
    const pattern = PEER_SOURCE_PATTERNS[job.source];
    if (!pattern) {
      await native('peer_result', {
        id: job.id,
        result: {state: 'failed', reason: `暂不支持自动采集该入口：${job.source}`},
      });
      return;
    }
    const tabs = await chrome.tabs.query({url: pattern});
    const isSquare = job.source === 'content_square';
    const name = isSquare ? '内容广场' : '笔记经营';
    const focused = await chrome.windows.getLastFocused({windowTypes: ['normal']}).catch(() => null);
    const activeTab = tabs.find(t => focused?.id >= 0 && t.windowId === focused.id && t.active);
    const activeMatches = tabs.filter(t => t.active);
    const targetTab = isSquare ? (
      activeTab || (activeMatches.length === 1 ? activeMatches[0] : null) || (tabs.length === 1 ? tabs[0] : null)
    ) : (
      activeTab || tabs.find(t => t.active) ||
      tabs.slice().sort((a, b) => (b.lastAccessed || 0) - (a.lastAccessed || 0))[0]
    );
    if (!targetTab) {
      await native('peer_result', {
        id: job.id,
        result: {
          state: 'failed',
          reason: isSquare
            ? (tabs.length ? '检测到多个「内容广场」标签页，请先切到要采集的页面。'
              : '请先在 Edge 打开「内容广场」并选好筛选条件，再点击开始采集。')
            : '未检测到已打开的「笔记经营」网页。请先在 Edge 打开“笔记经营”并选好筛选条件，再点击开始采集。',
        },
      });
      return;
    }
    if (isSquare && !targetTab.active) {
      await chrome.tabs.update(targetTab.id, {active: true});
    }
    let ready = false;
    for (let attempt = 0; attempt < 6; attempt++) {
      try {
        const ping = await chrome.tabs.sendMessage(targetTab.id, {kind: 'peer_ping', source: job.source});
        if (ping?.ready) {
          ready = true;
          break;
        }
      } catch {}
      await new Promise(resolve => setTimeout(resolve, 250));
    }

    let result;
    if (!ready) {
      result = {
        state: 'failed',
        reason: `已找到「${name}」标签页，但扩展脚本尚未生效。请刷新该网页后重新采集。`,
      };
    } else {
      try {
        result = await chrome.tabs.sendMessage(targetTab.id, {
          kind: 'peer_collect',
          id: job.id,
          source: job.source,
          ...(isSquare ? {maxItems: job.max_items ?? 0} : {}),
        });
      } catch (error) {
        result = {
          state: 'failed',
          ...(isSquare ? {interrupted: true} : {}),
          reason: `「${name}」页面在采集期间断开连接或被刷新，请重试。`,
        };
      }
    }
    await native('peer_result', {
      id: job.id,
      result: result || {state: 'failed', reason: '页面未返回采集结果。'},
    });
  } catch (error) {
    if (job?.id) {
      await native('peer_result', {
        id: job.id,
        result: {state: 'failed', reason: String(error?.message || error)},
      }).catch(() => {});
    }
  } finally {
    running = false;
    drainPending();
  }
}

async function runFeatured(pushed) {
  if (!binding) return;
  if (running) {
    wakeFeaturedPending ||= Boolean(pushed);
    return;
  }
  running = true;
  let job, tab;
  try {
    job = await native('featured_next');
    if (!job?.id) return;
    tab = await chrome.tabs.create({url: featuredUrl, active: false});
    featuredTask = {id: job.id, tab: tab.id};
    const deadline = Date.now() + 25000;
    let ready = false;
    while (!ready && Date.now() < deadline) {
      try {
        ready = (await chrome.tabs.sendMessage(tab.id, {kind: 'featured_ping'}))?.ready === true;
      } catch {}
      if (!ready) await new Promise(resolve => setTimeout(resolve, 300));
    }
    if (!ready) throw new Error('未能打开精选笔记工作页。请确认千帆已登录并重载扩展。');
    const result = await chrome.tabs.sendMessage(tab.id, job);
    if (!result?.status) throw new Error('精选笔记工作页未返回结果。');
    await native('featured_finish', {id: job.id, event: result});
  } catch (error) {
    if (job?.id) await native('featured_finish', {
      id: job.id, event: {status: 'failed', reason: String(error?.message || error)},
    }).catch(() => {});
  } finally {
    featuredTask = undefined;
    if (tab?.id !== undefined) {
      const live = await chrome.tabs.get(tab.id).catch(() => null);
      if (live?.url?.split(/[?#]/)[0] === featuredUrl) await chrome.tabs.remove(tab.id).catch(() => {});
    }
    running = false;
    drainPending();
  }
}

function connect() {
  if (connection || !binding) return;
  const port = chrome.runtime.connectNative(host);
  connection = port;
  port.onMessage.addListener(job => {
    if (job?.kind === 'featured_notes' && job?.id) {
      void runFeatured(true);
    } else if (job?.kind === 'peer_collect' && job?.id) {
      void runPeerCollect(true);
    } else if (AD_JOB_KINDS.has(job?.kind) && job?.id) {
      void runAdPlan(true);
    } else if (job?.id) {
      void collect(true);
    }
  });
  port.onDisconnect.addListener(() => {
    void chrome.runtime.lastError;
    if (connection === port) connection = undefined;
  });
  port.postMessage({method: 'subscribe', extension: chrome.runtime.id, binding});
}

function schedule() {
  chrome.alarms.create('qianfan', {periodInMinutes: 0.5});
  connect();
}
chrome.alarms.onAlarm.addListener(alarm => {
  if (alarm.name !== 'qianfan') return;
  if (!connection) {
    wakeAdPending = true;
    wakePeerPending = true;
    wakeFeaturedPending = true;
    void collect();
    connect();
  }
});
chrome.runtime.onInstalled.addListener(schedule);
chrome.runtime.onStartup.addListener(schedule);
chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== 'local' || !changes.binding) return;
  binding = changes.binding.newValue;
  const previous = connection;
  connection = undefined;
  previous?.disconnect();
  connect();
});
chrome.storage.local.get('binding').then(saved => {
  binding ??= saved.binding;
  connect();
});

function updatePushStorage(work) {
  const result = pushStorage.then(work);
  pushStorage = result.catch(() => {});
  return result;
}

async function readPushStore() {
  // The desktop receiver publishes its readiness on a five-second timer.
  for (let attempt = 0; ; attempt++) {
    const result = await native('push_store').catch(() => null);
    if (result?.state && result.state !== 'unavailable') return result;
    if (attempt === 6) return result?.state ? result : {
      state: 'unavailable', error: '无法连接小红书助手，请核对千帆扩展绑定。'
    };
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
}

async function sendProduct(message) {
  const saved = await chrome.storage.local.get('binding');
  binding ??= saved.binding;
  if (!binding) return {state: 'unavailable', error: '请先在扩展设置中绑定小红书助手。'};
  const {method, store, product} = message;
  if (method === 'push_store') return readPushStore();

  const productId = method === 'push_product' ? product?.id : message.productId;
  if (typeof store !== 'string' || !store || !/^[a-f0-9]{24}$/.test(productId)) {
    return {state: 'failed', error: '推送商品或店铺信息无效，请重新选择商品。'};
  }
  const key = `qianfan-push:${store}:${productId}`;
  const id = method === 'push_product' ? await updatePushStorage(async () => {
    const pending = (await chrome.storage.local.get(key))[key];
    if (/^[a-f0-9]{32}$/.test(pending)) return pending;
    const created = crypto.randomUUID().replaceAll('-', '');
    await chrome.storage.local.set({[key]: created});
    return created;
  }) : message.id;

  if (!/^[a-f0-9]{32}$/.test(id)) return {state: 'unknown', error: '暂未查到推送结果，请再次推送。'};
  const result = await native(method, {id, store, product});
  if (result?.state === 'done' || result?.state === 'failed') {
    await updatePushStorage(async () => {
      if ((await chrome.storage.local.get(key))[key] === id) await chrome.storage.local.remove(key);
    });
  }
  return {...result, id};
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (['featured_heartbeat', 'featured_intent', 'featured_outcome'].includes(message?.method)) {
    if (!featuredTask || sender.tab?.id !== featuredTask.tab || message.id !== featuredTask.id ||
        sender.frameId !== 0 || sender.url?.split(/[?#]/)[0] !== featuredUrl) return;
    native(message.method, {id: message.id, event: message.event})
      .then(reply, () => reply({accepted: false}));
    return true;
  }
  if (message?.method === 'peer_progress' && sender.tab && sender.frameId === 0) {
    native('peer_progress', {id: message.id, progress: message.progress})
      .then(reply, () => reply({cancelled: false}));
    return true;
  }
  if (!['push_store', 'push_product', 'push_status'].includes(message?.method) ||
      !sender.tab || sender.frameId !== 0 ||
      sender.url?.split(/[?#]/)[0] !== 'https://ark.xiaohongshu.com/app-item/list/shelf') return;
  sendProduct(message).then(reply, () => reply({
    state: 'unavailable', error: '无法连接小红书助手，请核对千帆扩展绑定。'
  }));
  return true;
});
