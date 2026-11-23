const assert = require('node:assert/strict');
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
  let firstResult;
  let pending;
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
      onMessage: event(),
      sendNativeMessage: async (_, message) => {
        assert.equal(message.binding, binding);
        if (message.method === 'next') return pending || {};
        if (message.id !== pending?.id) return {};
        returned.push(message.id);
        pending = undefined;
        return {accepted: true};
      },
    },
    storage: {local: {get: async () => ({binding})}, onChanged: event()},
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
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../edge-qianfan/worker.js'), 'utf8'), {chrome});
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
}

test().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
