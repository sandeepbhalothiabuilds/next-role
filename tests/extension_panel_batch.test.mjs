import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const source = fs.readFileSync(new URL('../apps/extension/side-panel.js', import.meta.url), 'utf8');

function element() {
  return {hidden: false, disabled: false, textContent: '', className: '', addEventListener() {}};
}

function answerRow(interruptId, value, tagName = 'SELECT', reviewed = true) {
  const classes = new Set();
  const input = {value, tagName, disabled: false};
  const confirmed = {checked: reviewed, disabled: false};
  const state = {textContent: '!'};
  return {
    dataset: {interruptId, version: '1'},
    classList: {add(name) {classes.add(name);}, remove(name) {classes.delete(name);}, contains(name) {return classes.has(name);}},
    querySelector(selector) {
      if (selector === '.interrupt-value') return input;
      if (selector === '.confirm-draft') return tagName === 'TEXTAREA' ? confirmed : null;
      if (selector === '.state') return state;
      if (selector === 'div') return {insertAdjacentHTML() {}};
      return null;
    },
    querySelectorAll() {return [input, confirmed];},
  };
}

function panelFixture({failFirstSave = false} = {}) {
  const nodes = Object.fromEntries([
    '#ready-count', '#review-count', '#analysis-summary', '#fill', '#intro', '#results', '#status',
    '#save-answers', '#answer-save-status', '#rescan', '#message-box', '#status-title', '#status-copy',
    '#origin', '#profile-id', '#profile-source', '#sync-profile', '#open-app', '#scan',
  ].map((key) => [key, element()]));
  const fieldList = element();
  fieldList.rows = [];
  let html = '';
  Object.defineProperty(fieldList, 'innerHTML', {
    get() {return html;},
    set(value) {html = value; fieldList.rows = [];},
  });
  fieldList.querySelectorAll = (selector) => fieldList.rows.filter((row) => !selector.includes(':not(.saved)') || !row.classList.contains('saved'));
  nodes['#field-list'] = fieldList;
  nodes['#status'].hidden = true;
  const messages = [];
  let saveCalls = 0;
  const result = {
    session_id: 'sess-1', fill_plan: {actions: [{action_id: 'act-1', target: {accessible_name: 'Full name'}, confidence: 1}]}, interrupts: [
      {id: 'int-1', field_id: 'field-1', version: 1, type: 'option_ambiguity', question: 'Authorized to work?', reason: 'Choose one', options: [{key: 'yes', label: 'Yes'}, {key: 'no', label: 'No'}]},
      {id: 'int-2', field_id: 'field-2', version: 1, type: 'narrative_review', question: 'Why this role?', reason: 'Review draft', suggested_value: 'I enjoy this work.', suggestion_source: 'ai'},
    ],
  };
  const updated = {...result, fill_plan: {actions: [
    {action_id: 'act-1', target: {accessible_name: 'Full name'}, confidence: 1},
    {action_id: 'act-2', target: {accessible_name: 'Work authorization'}, confidence: 1},
  ]}, interrupts: []};
  const chrome = {
    tabs: {async query() {return [{id: 42, url: 'http://127.0.0.1:8080/application-form.html'}];}},
    permissions: {async contains() {return true;}},
    runtime: {async sendMessage(message) {
      messages.push(message);
      if (message.type === 'GET_PROFILE_CONTEXT') return {ok: true, data: {connected: true, displayName: 'Test Candidate', approvedFactCount: 2}};
      if (message.type === 'RESOLVE_INTERRUPTS_BATCH') {
        saveCalls += 1;
        assert.equal(nodes['#status'].hidden, true, 'the panel must stay on results while saving');
        assert.equal(nodes['#results'].hidden, false);
        return {ok: true, data: {results: message.answers.map((answer) => ({
          interruptId: answer.interruptId,
          ok: !(failFirstSave && saveCalls === 1 && answer.interruptId === 'int-2'),
          ...(failFirstSave && saveCalls === 1 && answer.interruptId === 'int-2' ? {error: 'Temporary save failure'} : {}),
        }))}};
      }
      if (message.type === 'SCAN_AND_RESOLVE') return {ok: true, data: updated};
      throw new Error(`Unexpected message: ${message.type}`);
    }},
  };
  const document = {
    querySelector(selector) {assert.ok(nodes[selector], `Missing fake node ${selector}`); return nodes[selector];},
    createElement() {
      let value = '';
      return {
        set textContent(text) {value = String(text);},
        get innerHTML() {return value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');},
      };
    },
  };
  const context = vm.createContext({chrome, document, console, URL});
  vm.runInContext(source, context);
  context.fixtureResult = result;
  vm.runInContext('render(fixtureResult)', context);
  return {context, nodes, fieldList, messages};
}

test('one save action collects explicit choices and refreshes the plan without replacing the results view', async () => {
  const {context, nodes, fieldList, messages} = panelFixture();
  assert.match(fieldList.innerHTML, /Choose an answer…/);
  assert.match(fieldList.innerHTML, /I reviewed this draft/);
  assert.doesNotMatch(fieldList.innerHTML, /remember-answer|Save & remember/);

  const choice = answerRow('int-1', 'yes');
  const draft = answerRow('int-2', 'I enjoy this work.', 'TEXTAREA', false);
  fieldList.rows = [choice, draft];
  assert.equal(vm.runInContext('selectedAnswers().length', context), 1, 'an unreviewed AI draft must not be saved');
  draft.querySelector('.confirm-draft').checked = true;
  assert.equal(vm.runInContext('selectedAnswers().length', context), 2);

  await vm.runInContext('saveSelectedAnswers()', context);
  assert.equal(messages.filter((message) => message.type === 'RESOLVE_INTERRUPTS_BATCH').length, 1);
  assert.equal(messages.filter((message) => message.type === 'SCAN_AND_RESOLVE').length, 1);
  assert.equal(messages.find((message) => message.type === 'SCAN_AND_RESOLVE').refreshOnly, true);
  assert.equal(messages.find((message) => message.type === 'RESOLVE_INTERRUPTS_BATCH').answers.length, 2);
  assert.equal(nodes['#results'].hidden, false);
  assert.equal(nodes['#status'].hidden, true);
  assert.equal(nodes['#fill'].disabled, false);
  assert.match(nodes['#message-box'].textContent, /2 answers saved/);
});

test('legal acknowledgements and unsupported controls never become reusable answer inputs', () => {
  const {context} = panelFixture();
  context.items = [
    {type: 'sensitive_answer', reason: 'A legal acknowledgement must be completed by the candidate.'},
    {type: 'unsupported_control', reason: 'Credential field'},
    {type: 'sensitive_answer', reason: 'Candidate choice required'},
    {type: 'option_ambiguity', reason: 'Only disabled choices', options: [{key: 'none', disabled: true}]},
  ];
  assert.deepEqual(Array.from(vm.runInContext('items.map(isAnswerableInterrupt)', context)), [false, false, true, false]);
});

test('page-supplied option keys cannot break out of HTML attributes', () => {
  const {context} = panelFixture();
  context.untrustedKey = 'yes" autofocus onfocus="alert(1)';
  assert.equal(vm.runInContext('safeAttr(untrustedKey)', context), 'yes&quot; autofocus onfocus=&quot;alert(1)');
});

test('partial failures keep the remaining choice and refresh only after the retry succeeds', async () => {
  const {context, nodes, fieldList, messages} = panelFixture({failFirstSave: true});
  fieldList.rows = [answerRow('int-1', 'yes'), answerRow('int-2', 'Reviewed answer', 'TEXTAREA', true)];
  await vm.runInContext('saveSelectedAnswers()', context);
  assert.equal(messages.filter((message) => message.type === 'SCAN_AND_RESOLVE').length, 0);
  assert.equal(vm.runInContext('selectedAnswers().length', context), 1);
  assert.equal(nodes['#fill'].disabled, true);
  assert.match(nodes['#answer-save-status'].textContent, /1 saved; 1 not saved/);

  await vm.runInContext('saveSelectedAnswers()', context);
  assert.equal(messages.filter((message) => message.type === 'RESOLVE_INTERRUPTS_BATCH').length, 2);
  assert.equal(messages.filter((message) => message.type === 'SCAN_AND_RESOLVE').length, 1);
  assert.equal(nodes['#fill'].disabled, false);
});
