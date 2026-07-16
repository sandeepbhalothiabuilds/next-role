import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import vm from 'node:vm';
import {fileURLToPath} from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..');
const fixtureHtml = fs.readFileSync(path.join(HERE, 'fixtures', 'lever-native-choices.html'), 'utf8');
const fixtureMatch = fixtureHtml.match(/<script id="lever-fixture-data" type="application\/json">([\s\S]*?)<\/script>/);
assert.ok(fixtureMatch, 'fixture embeds its expected Lever questions and answers');
const fixture = JSON.parse(fixtureMatch[1]);

class SyntheticEvent {
  constructor(type, init = {}) {
    this.type = type;
    Object.assign(this, init);
  }
}

function splitSelectors(selector) {
  const selectors = [];
  let start = 0;
  let square = 0;
  let round = 0;
  for (let index = 0; index < selector.length; index += 1) {
    if (selector[index] === '[') square += 1;
    else if (selector[index] === ']') square -= 1;
    else if (selector[index] === '(') round += 1;
    else if (selector[index] === ')') round -= 1;
    else if (selector[index] === ',' && square === 0 && round === 0) {
      selectors.push(selector.slice(start, index).trim());
      start = index + 1;
    }
  }
  selectors.push(selector.slice(start).trim());
  return selectors.filter(Boolean);
}

function descendants(node) {
  return (node.children || []).flatMap(child => [child, ...descendants(child)]);
}

function matchOne(node, rawSelector) {
  let selector = rawSelector.trim();
  if (!selector) return false;
  if (selector === '*') return true;

  const notHas = selector.match(/:not\(:has\(([^)]+)\)\)/);
  if (notHas) {
    selector = selector.replace(notHas[0], '');
    if (node.querySelector(notHas[1])) return false;
  }
  const not = selector.match(/:not\(([^)]+)\)/);
  if (not) {
    selector = selector.replace(not[0], '');
    if (matchesSelector(node, not[1])) return false;
  }

  const tag = selector.match(/^[a-z][a-z0-9-]*/i)?.[0];
  if (tag && node.tagName !== tag.toUpperCase()) return false;

  for (const className of selector.matchAll(/\.([a-z0-9_-]+)/gi)) {
    if (!node.classList.has(className[1])) return false;
  }

  for (const attribute of selector.matchAll(/\[([^\]=*\s]+)\s*(\*=|=)?\s*(?:"([^"]*)"|'([^']*)'|([^\]\s]+))?\s*(?:i)?\]/gi)) {
    const [, name, operator, doubleQuoted, singleQuoted, bare] = attribute;
    const actual = node.getAttribute(name);
    if (!operator && actual === null) return false;
    if (operator) {
      const expected = doubleQuoted ?? singleQuoted ?? bare ?? '';
      if (actual === null) return false;
      if (operator === '=' && actual !== expected) return false;
      if (operator === '*=' && !actual.toLowerCase().includes(expected.toLowerCase())) return false;
    }
  }
  return true;
}

function matchesSelector(node, selector) {
  return splitSelectors(selector).some(candidate => matchOne(node, candidate));
}

class SyntheticElement {
  constructor(tagName, attributes = {}, ownText = '') {
    this.tagName = tagName.toUpperCase();
    this.attributes = new Map();
    for (const [key, value] of Object.entries(attributes)) {
      if (value !== false && value !== null && value !== undefined) this.attributes.set(key, value === true ? '' : String(value));
    }
    this.ownText = ownText;
    this.children = [];
    this.parentElement = null;
    this.ownerDocument = null;
    this.shadowRoot = null;
    this.id = this.getAttribute('id') || '';
    this.name = this.getAttribute('name') || '';
    this.type = (this.getAttribute('type') || '').toLowerCase();
    this.value = this.getAttribute('value') || '';
    this.checked = false;
    this.disabled = this.hasAttribute('disabled');
    this.required = this.hasAttribute('required');
    this.readOnly = this.hasAttribute('readonly');
    this.isContentEditable = this.getAttribute('contenteditable') === 'true';
    this.isConnected = true;
    this.pattern = '';
    this.min = '';
    this.max = '';
    this.maxLength = -1;
    this.placeholder = this.getAttribute('placeholder') || '';
    this.dataset = {};
  }

  get textContent() {
    return [this.ownText, ...this.children.map(child => child.textContent)].filter(Boolean).join(' ');
  }

  set textContent(value) { this.ownText = String(value); }
  get innerText() { return this.textContent; }
  get classList() { return new Set((this.getAttribute('class') || '').split(/\s+/).filter(Boolean)); }
  get labels() { const owner = this.closest('label'); return owner ? [owner] : []; }
  get elements() { return descendants(this).filter(node => ['INPUT', 'TEXTAREA', 'SELECT'].includes(node.tagName)); }

  append(...children) {
    for (const child of children) {
      child.parentElement = this;
      child.setOwnerDocument(this.ownerDocument);
      this.children.push(child);
    }
    return this;
  }

  setOwnerDocument(document) {
    this.ownerDocument = document;
    for (const child of this.children) child.setOwnerDocument(document);
  }

  hasAttribute(name) { return this.attributes.has(name); }
  getAttribute(name) { return this.attributes.has(name) ? this.attributes.get(name) : null; }
  setAttribute(name, value) {
    this.attributes.set(name, String(value));
    if (name === 'id') this.id = String(value);
  }

  querySelectorAll(selector) {
    const output = [];
    for (const part of splitSelectors(selector)) {
      const direct = part.match(/^:scope\s*>\s*(.+)$/);
      const candidates = direct ? this.children : descendants(this);
      const wanted = direct ? direct[1] : part;
      for (const candidate of candidates) if (matchOne(candidate, wanted) && !output.includes(candidate)) output.push(candidate);
    }
    return output;
  }

  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  contains(candidate) { return candidate === this || descendants(this).includes(candidate); }
  matches(selector) { return matchesSelector(this, selector); }
  closest(selector) {
    let current = this;
    while (current) {
      if (matchesSelector(current, selector)) return current;
      current = current.parentElement;
    }
    return null;
  }

  getRootNode() { return this.ownerDocument; }
  getBoundingClientRect() { return {width: 300, height: 36, top: 20, right: 320, bottom: 56, left: 20}; }
  focus() {}
  blur() {}
  scrollIntoView() {}
  dispatchEvent() { return true; }
  checkValidity() { return true; }
  click() {
    if (this.tagName === 'LABEL') {
      this.querySelector('input')?.click();
      return;
    }
    if (this.tagName !== 'INPUT') return;
    if (this.type === 'radio') {
      for (const candidate of this.ownerDocument.querySelectorAll('input[type=radio]')) {
        if (candidate.name === this.name) candidate.checked = candidate === this;
      }
    } else if (this.type === 'checkbox') {
      this.checked = !this.checked;
    }
  }
}

class SyntheticDocument {
  constructor(root) {
    this.root = root;
    root.setOwnerDocument(this);
    this.title = 'Software Architect @ Synthetic Lever Employer';
  }

  querySelectorAll(selector) {
    const nodes = [this.root, ...descendants(this.root)];
    return nodes.filter(node => matchesSelector(node, selector));
  }

  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  get forms() { return this.querySelectorAll('form'); }
}

const el = (tag, attributes = {}, text = '') => new SyntheticElement(tag, attributes, text);

function choiceQuestion(question, name, options, required = false) {
  const label = el('div', {class: 'application-label full-width multiple-choice'}).append(el('div', {class: 'text'}, question));
  if (required) label.children[0].append(el('span', {class: 'required'}, '✱'));
  const list = el('ul', {'data-qa': 'multiple-choice'});
  for (const option of options) {
    list.append(el('li').append(el('label').append(
      el('input', {type: 'radio', name, value: option, required}),
      el('span', {class: 'application-answer-alternative'}, option),
    )));
  }
  return el('li', {class: 'application-question'}).append(
    label,
    el('div', {class: `application-field full-width${required ? ' required-field' : ''}`}).append(list),
  );
}

function buildLeverDocument() {
  const form = el('form', {id: 'lever-application'});
  const candidate = el('section', {class: 'application-form'}).append(el('h4', {}, 'Candidate information'));
  const pronounList = el('ul', {id: 'candidatePronounsCheckboxes', 'data-qa': 'candidatePronounsCheckboxes'});
  // He/him is deliberately not first. A positional fallback would select She/her.
  for (const option of ['She/her', 'He/him', 'They/them']) {
    pronounList.append(el('li').append(el('label').append(
      el('input', {type: 'checkbox', name: 'pronouns', value: option}),
      el('span', {class: 'application-answer-alternative'}, option),
    )));
  }
  candidate.append(el('ul').append(el('li', {class: 'application-question'}).append(
    el('div', {class: 'application-label multiple-select'}, 'Pronouns'),
    el('div', {class: 'application-field'}).append(pronounList),
  )));

  const eligibility = el('section', {class: 'application-form', 'data-qa': 'additional-cards'}).append(
    el('h4', {}, 'US Work Eligibility'),
    el('ul').append(
      choiceQuestion(fixture.questions[0].name, 'cards[work-eligibility][field0]', ['No', 'Yes'], true),
      choiceQuestion(fixture.questions[1].name, 'cards[work-eligibility][field1]', ['No', 'Yes'], true),
    ),
  );

  const survey = el('section', {class: 'application-form survey', 'data-qa': 'survey-card'}).append(el('h4', {}, 'Voluntary Self-Identification Survey'));
  survey.append(el('ul').append(
    choiceQuestion('Gender Identity', 'surveysResponses[survey][responses][field0]', ['Female', 'Male', 'Prefer not to disclose']),
    choiceQuestion('Do you identify as a member of the LGBTQ+ Community?', 'surveysResponses[survey][responses][field1]', ['Yes', 'No', 'Prefer not to disclose']),
    choiceQuestion('Race/Ethnicity', 'surveysResponses[survey][responses][field2]', ['Hispanic or Latine', 'White (not Hispanic or Latino)', 'Asian (not Hispanic or Latino)', 'Prefer not to disclose']),
    choiceQuestion('Veteran Status', 'surveysResponses[survey][responses][field3]', ['I am a veteran', 'I am not a veteran', 'Prefer not to disclose']),
    choiceQuestion('Disability', 'surveysResponses[survey][responses][field4]', ['Yes, I Have A Disability, Or Have A History/Record Of Having A Disability', "No, I Don't Have A Disability, Or A History/Record Of Having A Disability", "I Don't Wish To Answer"]),
  ));

  form.append(candidate, eligibility, survey);
  return new SyntheticDocument(el('html').append(el('body').append(form)));
}

function makeRuntime() {
  const document = buildLeverDocument();
  const context = {
    chrome: {runtime: {onMessage: {addListener() {}}}},
    document,
    location: {
      origin: 'https://jobs.lever.co',
      protocol: 'https:',
      pathname: '/synthetic/apply',
      href: 'https://jobs.lever.co/synthetic/apply',
      host: 'jobs.lever.co',
    },
    CSS: {escape: value => String(value)},
    getComputedStyle: () => ({display: 'block', visibility: 'visible', opacity: '1'}),
    Event: SyntheticEvent,
    InputEvent: SyntheticEvent,
    KeyboardEvent: SyntheticEvent,
    MouseEvent: SyntheticEvent,
    PointerEvent: SyntheticEvent,
    HTMLInputElement: class {},
    HTMLTextAreaElement: class {},
    requestAnimationFrame: callback => callback(),
    setTimeout: callback => globalThis.setTimeout(callback, 0),
    clearTimeout,
    innerHeight: 900,
    innerWidth: 1400,
    console,
  };
  context.globalThis = context;
  vm.createContext(context);
  const sourcePath = path.join(ROOT, 'apps', 'extension', 'content-script.js');
  let source = fs.readFileSync(sourcePath, 'utf8');
  const end = source.lastIndexOf('})();');
  assert.notEqual(end, -1, 'content script has its expected IIFE boundary');
  source = `${source.slice(0, end)}globalThis.__nextRoleLeverTestHooks={scan,execute};\n${source.slice(end)}`;
  vm.runInContext(source, context, {filename: sourcePath});
  return {document, hooks: context.__nextRoleLeverTestHooks};
}

function displayName(value) {
  return value.replace(/[✱*]\s*$/, '').trim();
}

test('Lever fixture preserves the captured sibling-label and native-choice structure', () => {
  assert.match(fixtureHtml, /application-label full-width multiple-choice/);
  assert.match(fixtureHtml, /application-field full-width required-field/);
  assert.match(fixtureHtml, /candidatePronounsCheckboxes/);
  assert.match(fixtureHtml, /surveysResponses\[survey\]\[responses\]\[field4\]/);
});

test('Lever scanner emits human questions and complete native-radio options', () => {
  const {hooks} = makeRuntime();
  const manifest = hooks.scan('lever-regression');
  assert.equal(manifest.page.adapter, 'lever');

  const byDisplayName = new Map(manifest.fields.map(field => [displayName(field.accessible_name), field]));
  for (const expected of fixture.questions) {
    const field = byDisplayName.get(expected.name);
    assert.ok(field, `scanner preserves human question: ${expected.name}`);
    assert.equal(field.control, 'radio');
    assert.ok(field.options.some(option => option.label.trim() === expected.answer), `${expected.name} includes the exact approved option`);
  }
  assert.ok(
    manifest.fields.every(field => !/^(cards|surveysResponses)\[/.test(field.accessible_name)),
    'opaque Lever input names never become applicant-facing questions',
  );

  const pronoun = manifest.fields.find(field => field.control === 'checkbox' && fixture.pronoun.nameContains.every(part => field.accessible_name.includes(part)));
  assert.ok(pronoun, 'Pronouns / He/him is emitted as a human-readable checkbox field');
});

test('Lever executor selects exact radio and pronoun answers with verified readback', async () => {
  const {document, hooks} = makeRuntime();
  const manifest = hooks.scan('lever-execute-regression');

  for (const expected of fixture.questions) {
    const field = manifest.fields.find(candidate => displayName(candidate.accessible_name) === expected.name);
    assert.ok(field, `field exists for ${expected.name}`);
    const outcome = await hooks.execute({
      action_id: `action-${field.field_id}`,
      field_id: field.field_id,
      action_type: 'select_radio',
      value: expected.answer,
      target: field.target,
    });
    assert.equal(outcome.status, 'filled', `${expected.name} is filled`);
    assert.equal(outcome.read_back.trim(), expected.answer, `${expected.name} readback proves the intended option`);

    const group = document.querySelectorAll(`input[type=radio][name="${field.target.field_name}"]`);
    const selected = group.filter(option => option.checked);
    assert.equal(selected.length, 1, `${expected.name} has exactly one selected option`);
    assert.equal(selected[0].value.trim(), expected.answer, `${expected.name} did not fall back to the first option`);
  }

  const pronoun = manifest.fields.find(field => field.control === 'checkbox' && fixture.pronoun.nameContains.every(part => field.accessible_name.includes(part)));
  assert.ok(pronoun, 'He/him pronoun target is present');
  const pronounOutcome = await hooks.execute({
    action_id: 'action-pronoun',
    field_id: pronoun.field_id,
    action_type: 'toggle_checkbox',
    value: true,
    target: pronoun.target,
  });
  assert.equal(pronounOutcome.status, 'filled');
  const selectedPronouns = document.querySelectorAll('input[type=checkbox][name="pronouns"]').filter(option => option.checked);
  assert.deepEqual(selectedPronouns.map(option => option.value), ['He/him'], 'He/him is selected even though it is not the first pronoun choice');
});
