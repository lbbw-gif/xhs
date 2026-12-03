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
  const collectResults = [];
  const closed = [];
  let notify;
  let listener;
  let receive;
  let firstResult;
  let pending;
  let normalReadable = true;
  const normalPage = 'https://ark.xiaohongshu.com/app-datacenter/note-data/normal';
  const tabUrls = new Map();
  let peerJob;
  let featuredJob;
  let finishFeatured;
  const featuredMessages = [];
  const featuredPage = 'https://ark.xiaohongshu.com/app-item/material/management';
  const featuredTab = 101;
  let matchingTabs = [];
  const peerTabs = [];
  const peerLimits = [];
  const activatedTabs = [];
  const peerResults = [];
  let pushState = 'queued';
  const pushStoreReplies = [];
  let pushStoreAttempts = 0;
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
        if (message.method === 'push_store') {
          pushStoreAttempts++;
          const reply = pushStoreReplies.shift();
          if (reply instanceof Error) throw reply;
          return reply || {state: 'ready', store: '测试店铺'};
        }
        if (message.method.startsWith('push_')) {
          nativePushes.push(message);
          return {state: pushState};
        }
        if (message.method === 'next') return pending || {};
        if (message.method === 'featured_next') return featuredJob || {};
        if (message.method.startsWith('featured_')) {
          featuredMessages.push(message.method);
          if (message.method === 'featured_finish') featuredJob = undefined;
          return {accepted: true};
        }
        if (message.method === 'peer_next') return peerJob || {};
        if (message.method === 'peer_result') {
          peerResults.push(message.result);
          peerJob = undefined;
          return {accepted: true};
        }
        if (message.id !== pending?.id) return {};
        returned.push(message.id);
        collectResults.push(message.result);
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
      query: async () => matchingTabs,
      update: async (id, options) => { if (options.active) activatedTabs.push(id); },
      create: async ({url}) => {
        const id = url === featuredPage ? featuredTab : opened.length + 1;
        tabUrls.set(id, url);
        return {id, windowId: 5};
      },
      get: async id => ({id, url: featuredPage}),
      sendMessage: async (tabId, job) => {
        if (job.kind === 'featured_ping') return {ready: true};
        if (job.kind === 'featured_notes') {
          assert.equal(tabId, featuredTab);
          return new Promise(resolve => { finishFeatured = resolve; });
        }
        if (job.kind === 'peer_ping') return {ready: true};
        if (job.kind === 'peer_collect') {
          peerTabs.push(tabId);
          peerLimits.push(job.maxItems);
          return {state: 'complete', items: []};
        }
        opened.push(job.id);
        if (job.id === 'A') return new Promise(resolve => { firstResult = resolve; });
        if (job.includeNormal) {
          assert.equal(tabUrls.get(tabId) === normalPage, job.normal === true);
          if (job.normal && !normalReadable) return {reason: '未核验分页'};
          return {verified: true, actual: job.target,
            entries: [{id: job.normal ? 'blue' : 'goods'}]};
        }
        return {verified: true};
      },
      remove: async id => { closed.push(id); },
    },
  };
  const tick = () => new Promise(resolve => setImmediate(resolve));
  const delays = [];
  const setTimeout = (callback, delay) => {
    delays.push(delay);
    setImmediate(callback);
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../edge-qianfan/worker.js'), 'utf8'), {chrome, crypto, setTimeout});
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

  pending = {id: 'C', target: '2026-11-20', includeNormal: true};
  notify({id: 'C'});
  await tick();
  assert.equal(collectResults[1].includesNormal, true);
  assert.equal(collectResults[1].verified, true);
  assert.deepEqual(Array.from(collectResults[1].entries, entry => entry.id), ['goods', 'blue']);
  normalReadable = false;
  pending = {id: 'D', target: '2026-11-20', includeNormal: true};
  notify({id: 'D'});
  await tick();
  assert.equal(collectResults[2].reason, '普通笔记：未核验分页');
  assert.equal(collectResults[2].verified, undefined);
  assert.equal(collectResults[2].goodsVerified, true);
  assert.deepEqual(Array.from(collectResults[2].entries, entry => entry.id), ['goods']);
  assert.deepEqual(closed, [1, 2, 3, 4, 5, 6]);

  matchingTabs = [{id: 7, windowId: 6, active: true}, {id: 8, windowId: 5, active: true}];
  peerJob = {id: 'square-1', source: 'content_square', max_items: 100};
  notify({id: peerJob.id, kind: 'peer_collect'});
  await tick();
  assert.deepEqual(peerTabs, [8]);
  assert.deepEqual(peerLimits, [100]);
  assert.equal(peerResults[0].state, 'complete');

  matchingTabs = [{id: 7, windowId: 6, active: true}, {id: 9, windowId: 5, active: false}];
  peerJob = {id: 'square-2', source: 'content_square', max_items: 0};
  notify({id: peerJob.id, kind: 'peer_collect'});
  await tick();
  assert.deepEqual(peerTabs, [8, 7]);
  assert.deepEqual(peerLimits, [100, 0]);

  matchingTabs = [{id: 9, windowId: 5, active: false}];
  peerJob = {id: 'square-3', source: 'content_square'};
  notify({id: peerJob.id, kind: 'peer_collect'});
  await tick();
  assert.deepEqual(peerTabs, [8, 7, 9]);
  assert.deepEqual(activatedTabs, [9]);
  assert.deepEqual(peerLimits, [100, 0, 0]);

  matchingTabs = [{id: 7, windowId: 6, active: true}, {id: 10, windowId: 8, active: true}];
  peerJob = {id: 'square-4', source: 'content_square'};
  notify({id: peerJob.id, kind: 'peer_collect'});
  await tick();
  assert.deepEqual(peerTabs, [8, 7, 9]);
  assert.match(peerResults[3].reason, /多个.*内容广场.*先切到/);

  matchingTabs = [];
  peerJob = {id: 'square-5', source: 'content_square'};
  notify({id: peerJob.id, kind: 'peer_collect'});
  await tick();
  assert.match(peerResults[4].reason, /打开.*内容广场/);

  featuredJob = {id: 'featured-1', kind: 'featured_notes'};
  notify(featuredJob);
  await tick();
  const intent = {method: 'featured_intent', id: featuredJob.id, event: {wanted: []}};
  const source = {tab: {id: featuredTab}, frameId: 0, url: featuredPage};
  assert.equal(receive(intent, {...source, tab: {id: featuredTab + 1}}, () => assert.fail('wrong tab')), undefined);
  assert.equal(receive(intent, {...source, url: featuredPage + '/wrong'}, () => assert.fail('wrong route')), undefined);
  assert.equal(await new Promise(resolve => receive(intent, source, reply => resolve(reply.accepted))), true);
  finishFeatured({status: 'done'});
  await tick();
  assert.deepEqual(featuredMessages, ['featured_intent', 'featured_finish']);
  assert.deepEqual(closed, [1, 2, 3, 4, 5, 6, featuredTab]);

  const product = {id: 'a'.repeat(24)};
  const store = '测试店铺';
  const retryKey = `qianfan-push:${store}:${product.id}`;
  const sender = {tab: {id: 1}, frameId: 0, url: 'https://ark.xiaohongshu.com/app-item/list/shelf'};
  const start = {method: 'push_product', store, product};
  const send = message => new Promise(resolve => assert.equal(receive(message, sender, resolve), true));
  const unavailable = {state: 'unavailable', error: '请打开新版小红书助手并确认千帆扩展已绑定。'};
  pushStoreReplies.push(new Error('Native host not ready'), unavailable);
  const ready = await send({method: 'push_store'});
  assert.equal(ready.state, 'ready');
  assert.equal(ready.store, store);
  assert.equal(pushStoreAttempts, 3);
  assert.deepEqual(delays, [1000, 1000]);
  assert.equal(nativePushes.length, 0);

  pushStoreReplies.push(...Array(7).fill(unavailable));
  assert.equal(await send({method: 'push_store'}), unavailable);
  assert.equal(pushStoreAttempts, 10);
  assert.equal(nativePushes.length, 0);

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
