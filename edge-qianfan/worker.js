const url = 'https://ark.xiaohongshu.com/app-datacenter/note-data/goods';
const host = 'com.xhs_assistant.qianfan';
let binding;
let running = false;
let wakePending = false;
let connection;

function native(method, fields) {
  return chrome.runtime.sendNativeMessage(host, {method, extension: chrome.runtime.id, binding, ...fields});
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
    if (wakePending) {
      wakePending = false;
      void collect(true);
    }
  }
}

function connect() {
  if (connection || !binding) return;
  const port = chrome.runtime.connectNative(host);
  connection = port;
  port.onMessage.addListener(job => {
    if (job?.id) void collect(true);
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

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (!['push_store', 'push_product', 'push_status'].includes(message?.method) ||
      !sender.tab || sender.frameId !== 0 ||
      sender.url?.split(/[?#]/)[0] !== 'https://ark.xiaohongshu.com/app-item/list/shelf') return;
  const sendProduct = async () => {
    const saved = await chrome.storage.local.get('binding');
    binding ??= saved.binding;
    if (!binding) return {state: 'unavailable', error: '请先在扩展设置中绑定小红书助手。'};
    const {method, id, store, product} = message;
    return native(method, {id, store, product});
  };
  sendProduct().then(reply, () => reply({
    state: 'unavailable', error: '无法连接小红书助手，请核对千帆扩展绑定。'
  }));
  return true;
});
