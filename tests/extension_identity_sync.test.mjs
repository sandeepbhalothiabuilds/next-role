import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

const workerSource = fs.readFileSync(new URL('../apps/extension/service-worker.js', import.meta.url), 'utf8');

function invoke(handler, message) {
  return new Promise((resolve) => handler(message, {}, resolve));
}

test('extension syncs the dashboard local account before API requests', async () => {
  let messageHandler;
  const storage = {};
  const requests = [];
  const chrome = {
    runtime: {
      onInstalled: {addListener() {}},
      onMessage: {addListener(handler) {messageHandler = handler;}},
    },
    sidePanel: {setPanelBehavior: async () => {}},
    storage: {local: {
      async get(key) {return {[key]: storage[key]};},
      async set(values) {Object.assign(storage, values);},
    }},
    tabs: {
      async query() {return [{id: 42, url: 'http://127.0.0.1:8010/#profile'}];},
      async sendMessage(_tabId, message) {if (message.type === 'GET_DASHBOARD_USER') return {userId: 'user_local_profile'};},
      async get(id) {return {id, url: 'http://127.0.0.1:8080/application-form.html'};},
    },
    scripting: {async executeScript() {}},
  };
  const context = {
    chrome,
    console,
    crypto: {randomUUID: () => 'test-id'},
    fetch: async (url, options) => {
      requests.push({url, options});
      return {ok: true, async json() {return {saved: true};}};
    },
    setTimeout,
    structuredClone,
    URL,
  };
  vm.runInNewContext(workerSource, context);

  const profile = await invoke(messageHandler, {type: 'GET_PROFILE_ID'});
  assert.equal(profile.ok, true);
  assert.equal(profile.userId, 'user_local_profile');
  await invoke(messageHandler, {type: 'RESOLVE_INTERRUPT', interruptId: 'int-1', expectedVersion: 1, value: 'Yes'});
  assert.equal(requests.at(-1).options.headers['X-User-ID'], 'user_local_profile');
});

test('extension does not let an unrelated open dashboard tab replace a linked workspace', async () => {
  let messageHandler;
  const storage = {'nextrole-user-id': 'user_selected', 'nextrole-identity-linked': true};
  const requests = [];
  const chrome = {
    runtime: {
      onInstalled: {addListener() {}},
      onMessage: {addListener(handler) {messageHandler = handler;}},
    },
    sidePanel: {setPanelBehavior: async () => {}},
    storage: {local: {
      async get(key) {return {[key]: storage[key]};},
      async set(values) {Object.assign(storage, values);},
    }},
    tabs: {
      async query() {return [{id: 42, url: 'http://127.0.0.1:8010/#profile'}];},
      async sendMessage() {return {userId: 'user_from_old_tab'};},
      async get(id) {return {id, url: 'http://127.0.0.1:8080/application-form.html'};},
    },
    scripting: {async executeScript() {}},
  };
  const context = {
    chrome,
    console,
    crypto: {randomUUID: () => 'test-id'},
    fetch: async (url, options) => {
      requests.push({url, options});
      return {ok: true, async json() {return {saved: true};}};
    },
    setTimeout,
    structuredClone,
    URL,
  };
  vm.runInNewContext(workerSource, context);

  const profile = await invoke(messageHandler, {type: 'GET_PROFILE_ID'});
  assert.equal(profile.userId, 'user_selected');
  await invoke(messageHandler, {type: 'RESOLVE_INTERRUPT', interruptId: 'int-2', expectedVersion: 1, value: 'Male'});
  assert.equal(requests.at(-1).options.headers['X-User-ID'], 'user_selected');
});

test('selected answers save in one background batch without rescanning after each field', async () => {
  let messageHandler;
  const storage = {'nextrole-user-id': 'user_selected', 'nextrole-identity-linked': true};
  const requests = [];
  let pageMessages = 0;
  const chrome = {
    runtime: {onInstalled: {addListener() {}}, onMessage: {addListener(handler) {messageHandler = handler;}}},
    sidePanel: {setPanelBehavior: async () => {}},
    storage: {local: {
      async get(key) {return {[key]: storage[key]};},
      async set(values) {Object.assign(storage, values);},
    }},
    tabs: {async sendMessage() {pageMessages += 1; throw new Error('Saving must not scan the page');}},
  };
  vm.runInNewContext(workerSource, {
    chrome, console, crypto: {randomUUID: () => 'test-id'}, setTimeout, structuredClone, URL,
    fetch: async (url, options) => {
      requests.push({url, options});
      if (url.includes('int-stale')) return {ok: false, status: 409, async json() {return {detail: 'Interrupt already changed'};}};
      return {ok: true, async json() {return {interrupt: {version: 2}};}};
    },
  });
  const response = await invoke(messageHandler, {type: 'RESOLVE_INTERRUPTS_BATCH', answers: [
    {interruptId: 'int-yes', expectedVersion: 1, value: 'Yes'},
    {interruptId: 'int-stale', expectedVersion: 1, value: 'No'},
    {interruptId: 'int-no', expectedVersion: 1, value: 'No'},
  ]});
  assert.equal(response.ok, true);
  assert.deepEqual(Array.from(response.data.results, (item) => item.ok), [true, false, true]);
  assert.match(response.data.results[1].error, /already changed/);
  assert.equal(requests.length, 3);
  assert.equal(pageMessages, 0);
  assert.ok(requests.every((request) => request.options.headers['X-User-ID'] === 'user_selected'));
  assert.equal(JSON.parse(requests[0].options.body).storage_scope, 'global');
});

test('background plan refresh scans once without preparing or changing repeaters', async () => {
  let messageHandler;
  const storage = {'nextrole-user-id': 'user_selected', 'nextrole-identity-linked': true};
  const pageMessages = [];
  const requests = [];
  const origin = 'http://127.0.0.1:8080';
  const chrome = {
    runtime: {onInstalled: {addListener() {}}, onMessage: {addListener(handler) {messageHandler = handler;}}},
    sidePanel: {setPanelBehavior: async () => {}},
    storage: {local: {
      async get(key) {return {[key]: storage[key]};},
      async set(values) {Object.assign(storage, values);},
    }},
    tabs: {
      async get(id) {return {id, url: `${origin}/application-form.html`};},
      async sendMessage(_id, message) {
        pageMessages.push(message.type);
        if (message.type === 'SCAN_PAGE') return {ok: true, data: {page: {origin, url: `${origin}/application-form.html`}, fields: []}};
        throw new Error('Background refresh must not prepare or change the page');
      },
    },
    scripting: {async executeScript() {}},
  };
  vm.runInNewContext(workerSource, {
    chrome, console, crypto: {randomUUID: () => 'test-id'}, setTimeout, structuredClone, URL,
    fetch: async (url) => {
      requests.push(url);
      const data = url.endsWith('/application-sessions') ? {id: 'sess-1'} : {fill_plan: {actions: []}, interrupts: []};
      return {ok: true, async json() {return data;}};
    },
  });
  const response = await invoke(messageHandler, {type: 'SCAN_AND_RESOLVE', tabId: 42, expectedOrigin: origin, refreshOnly: true});
  assert.equal(response.ok, true);
  assert.deepEqual(pageMessages, ['SCAN_PAGE']);
  assert.equal(requests.some((url) => url.endsWith('/profile')), false);
});
