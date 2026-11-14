const url = 'https://ark.xiaohongshu.com/app-datacenter/note-data/goods';
const host = 'com.xhs_assistant.qianfan';
let running = false;

async function collect() {
  if (running) return;
  running = true;
  let tab;
  let job;
  try {
    job = await chrome.runtime.sendNativeMessage(host, {method: 'next', extension: chrome.runtime.id});
    if (!job?.id) return;
    tab = await chrome.tabs.create({url, active: false});
    let result;
    for (let attempt = 0; attempt < 30; attempt++) {
      try {
        result = await chrome.tabs.sendMessage(tab.id, job);
        break;
      } catch {
        await new Promise(resolve => setTimeout(resolve, 500));
      }
    }
    await chrome.runtime.sendNativeMessage(host, {method: 'result', id: job.id,
      result: result || {reason: '千帆页面无法读取，请检查 Edge 登录。'}});
  } catch (error) {
    if (job?.id) {
      await chrome.runtime.sendNativeMessage(host, {method: 'result', id: job.id, result: {reason: String(error)}})
        .catch(() => {});
    }
  } finally {
    if (tab) await chrome.tabs.remove(tab.id).catch(() => {});
    running = false;
  }
}

function schedule() {
  chrome.alarms.create('qianfan', {periodInMinutes: 0.5});
  collect();
}
chrome.alarms.onAlarm.addListener(collect);
chrome.runtime.onInstalled.addListener(schedule);
chrome.runtime.onStartup.addListener(schedule);
