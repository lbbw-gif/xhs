const url = 'https://ark.xiaohongshu.com/app-datacenter/note-data/goods';
const adUrl = 'https://chengfeng.xiaohongshu.com/cf/ad/new-customer-trial/create?type=standard';
const adManageUrl = 'https://chengfeng.xiaohongshu.com/cf/ad/manage?type=standard';
const r2AdUrl = 'https://chengfeng.xiaohongshu.com/cf/ad/r2/create?marketingDemand=1&from=manage';
const r2AdManageUrl = 'https://chengfeng.xiaohongshu.com/cf/ad/manage?type=increment';
const AD_JOB_KINDS = new Set(['ad_plan', 'ad_sync_plans', 'ad_append_notes']);
const host = 'com.xhs_assistant.qianfan';
let binding;
let running = false;
let wakePending = false;
let wakeAdPending = false;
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
  }
}

async function collect(pushed) {
  if (!binding) return;
  if (running) {
    wakePending ||= Boolean(pushed);
    return;
  }
  running = true;
  let tab;
  let job;
  try {
    job = await native('next');
    if (!job?.id) return;
    const window = await chrome.windows.getLastFocused({windowTypes: ['normal']}).catch(() => null);
    tab = await chrome.tabs.create({url, active: false, ...(window?.id >= 0 ? {windowId: window.id} : {})});
    const dispatch = {pushed: Boolean(pushed), tabOpenedAt: Date.now(),
      reusedWindow: window?.id >= 0 && tab.windowId === window.id};
    let result;
    for (let attempt = 0; attempt < 30; attempt++) {
      try {
        result = await chrome.tabs.sendMessage(tab.id, job);
        break;
      } catch {
        await new Promise(resolve => setTimeout(resolve, 500));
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
    if (tab) await chrome.tabs.remove(tab.id).catch(() => {});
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
    closeTab = job.kind === 'ad_sync_plans'
      ? payload.state === 'synced'
      : Boolean(job.submit) && payload.state === 'published';
    await native('ad_result', {id: job.id, result: payload});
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

function connect() {
  if (connection || !binding) return;
  const port = chrome.runtime.connectNative(host);
  connection = port;
  port.onMessage.addListener(job => {
    if (AD_JOB_KINDS.has(job?.kind) && job?.id) {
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

async function sendProduct(message) {
  const saved = await chrome.storage.local.get('binding');
  binding ??= saved.binding;
  if (!binding) return {state: 'unavailable', error: '请先在扩展设置中绑定小红书助手。'};
  const {method, store, product} = message;
  if (method === 'push_store') return native(method);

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
  if (!['push_store', 'push_product', 'push_status'].includes(message?.method) ||
      !sender.tab || sender.frameId !== 0 ||
      sender.url?.split(/[?#]/)[0] !== 'https://ark.xiaohongshu.com/app-item/list/shelf') return;
  sendProduct(message).then(reply, () => reply({
    state: 'unavailable', error: '无法连接小红书助手，请核对千帆扩展绑定。'
  }));
  return true;
});
