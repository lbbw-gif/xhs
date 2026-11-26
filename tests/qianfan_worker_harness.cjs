const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

async function test() {
  const binding = '1'.repeat(32);
  const event = () => ({addListener: () => {}});
  const opened = [];
  const returned = [];
  const closed = [];
  let notify;
  let listener;
  let receive;
  let firstResult;
  let pending;
  let pushState = 'queued';
  const storage = {binding};
  const nativePushes = [];
  const port = {
    onMessage: {addListener: callback => { notify = callback; }},
    onDisconnect: event(),
    postMessage: message => { listener = message; },
  };
  const chrome = {
    runtime: {
      id: 'a'.repeat(32),
      connectNative: () => port,
      onInstalled: event(),
      onStartup: event(),
      onMessage: {addListener: callback => { receive = callback; }},
      sendNativeMessage: async (_, message) => {
        assert.equal(message.binding, binding);
        if (message.method === 'push_store') return {state: 'ready', store: '测试店铺'};
        if (message.method.startsWith('push_')) {
          nativePushes.push(message);
          return {state: pushState};
        }
        if (message.method === 'next') return pending || {};
        if (message.id !== pending?.id) return {};
        returned.push(message.id);
        pending = undefined;
        return {accepted: true};
      },
    },
    storage: {local: {
      get: async key => ({[key]: storage[key]}),
      set: async values => { Object.assign(storage, values); },
      remove: async key => { delete storage[key]; },
    }, onChanged: event()},
    alarms: {onAlarm: event()},
    windows: {getLastFocused: async () => ({id: 5})},
    tabs: {
      create: async () => ({id: opened.length + 1, windowId: 5}),
      sendMessage: async (_, job) => {
        opened.push(job.id);
        if (job.id === 'A') return new Promise(resolve => { firstResult = resolve; });
        return {verified: true};
      },
      remove: async id => { closed.push(id); },
    },
  };
  const tick = () => new Promise(resolve => setImmediate(resolve));
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../edge-qianfan/worker.js'), 'utf8'), {chrome, crypto});
  await tick();
  assert.equal(listener.binding, binding);
  pending = {id: 'A'};
  notify({id: 'A'});
  await tick();
  assert.deepEqual(opened, ['A']);
  pending = {id: 'B'};
  notify({id: 'B'});
  await tick();
  assert.deepEqual(opened, ['A']);
  firstResult({verified: true});
  await tick();
  assert.deepEqual(opened, ['A', 'B']);
  assert.deepEqual(returned, ['B']);
  assert.deepEqual(closed, [1, 2]);

  const product = {id: 'a'.repeat(24)};
  const store = '测试店铺';
  const retryKey = `qianfan-push:${store}:${product.id}`;
  const sender = {tab: {id: 1}, frameId: 0, url: 'https://ark.xiaohongshu.com/app-item/list/shelf'};
  const start = {method: 'push_product', store, product};
  const send = message => new Promise(resolve => assert.equal(receive(message, sender, resolve), true));
  assert.equal(receive(start, {...sender, frameId: 1}, () => assert.fail('unexpected reply')), undefined);
  const [first, second] = await Promise.all([send(start), send(start)]);
  assert.equal(first.state, 'queued');
  assert.equal(first.id, storage[retryKey]);
  assert.equal(second.id, first.id);
  assert.equal(nativePushes[0].id, first.id);
  assert.equal(nativePushes[1].id, first.id);

  const status = {method: 'push_status', id: first.id, store, productId: product.id};
  pushState = 'unknown';
  assert.equal((await send(status)).state, 'unknown');
  assert.equal((await send(start)).id, first.id);
  pushState = 'done';
  assert.equal((await send(status)).state, 'done');
  assert.equal(storage[retryKey], undefined);
  pushState = 'failed';
  const failed = await send(start);
  assert.notEqual(failed.id, first.id);
  assert.equal(storage[retryKey], undefined);
}

test().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
