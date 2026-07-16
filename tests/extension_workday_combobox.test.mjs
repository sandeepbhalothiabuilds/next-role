import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import vm from 'node:vm';
import {fileURLToPath} from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..');
const fixtureHtml = fs.readFileSync(path.join(HERE, 'fixtures', 'workday-custom-select.html'), 'utf8');
const fixtureMatch = fixtureHtml.match(/<script id="workday-fixture-data" type="application\/json">([\s\S]*?)<\/script>/);
assert.ok(fixtureMatch, 'fixture data is embedded in the Workday HTML fixture');
const fixture = JSON.parse(fixtureMatch[1]);

class SyntheticEvent {
  constructor(type, init = {}) {
    this.type = type;
    Object.assign(this, init);
  }
}

function descendants(node) {
  return (node.children || []).flatMap(child => [child, ...descendants(child)]);
}

function selectorMatches(node, selector) {
  if (selector === '*') return true;
  if (selector === '[id]') return Boolean(node.id);
  if (selector.includes('[role=listbox]') && node.getAttribute('role') === 'listbox') return true;
  if (selector.includes('[role=menu]') && node.getAttribute('role') === 'menu') return true;
  if (selector.includes('[role=option]') && node.getAttribute('role') === 'option') return true;
  if (selector.includes('[aria-selected=true]') && node.getAttribute('aria-selected') === 'true') return true;
  if (selector.includes('[data-selected=true]') && node.getAttribute('data-selected') === 'true') return true;
  return false;
}

class SyntheticElement {
  constructor(tagName, attributes = {}, textContent = '') {
    this.tagName = tagName.toUpperCase();
    this.attributes = new Map(Object.entries(attributes).map(([key, value]) => [key, String(value)]));
    this.id = attributes.id || '';
    this.name = attributes.name || '';
    this.textContent = textContent;
    this.children = [];
    this.parentElement = null;
    this.shadowRoot = null;
    this.disabled = false;
    this.readOnly = this.tagName !== 'INPUT' && this.tagName !== 'TEXTAREA';
    this.isConnected = true;
    this.open = attributes.open !== false;
  }

  append(...children) {
    for (const child of children) {
      child.parentElement = this;
      this.children.push(child);
    }
    return this;
  }

  getAttribute(name) {
    return this.attributes.has(name) ? this.attributes.get(name) : null;
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
    if (name === 'id') this.id = String(value);
  }

  querySelectorAll(selector) {
    return descendants(this).filter(node => selectorMatches(node, selector));
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  contains(candidate) {
    return candidate === this || descendants(this).includes(candidate);
  }

  closest(selector) {
    if (selector.includes('[hidden]') || selector.includes('[inert]') || selector.includes('[aria-hidden=true]')) return null;
    const wantedTag = selector.toUpperCase();
    let node = this.parentElement;
    while (node) {
      if (node.tagName === wantedTag) return node;
      node = node.parentElement;
    }
    return null;
  }

  matches(selector) {
    return selectorMatches(this, selector);
  }

  getBoundingClientRect() {
    return this.open && this.isConnected
      ? {width: 320, height: 42, top: 0, right: 320, bottom: 42, left: 0}
      : {width: 0, height: 0, top: 0, right: 0, bottom: 0, left: 0};
  }

  focus() {}
  blur() {}
  scrollIntoView() {}
  dispatchEvent() { return true; }
  click() { this.onClick?.(); }
}

class SyntheticDocument {
  constructor() {
    this.roots = [];
    this.forms = [];
    this.title = 'Synthetic Workday disclosure page';
  }

  replace(oldNode, newNode) {
    oldNode.isConnected = false;
    const index = this.roots.indexOf(oldNode);
    assert.notEqual(index, -1, `old trigger ${oldNode.id} belongs to the document`);
    this.roots[index] = newNode;
  }

  querySelectorAll(selector) {
    return this.roots.flatMap(root => [root, ...descendants(root)]).filter(node => selectorMatches(node, selector));
  }

  querySelector() { return null; }
}

function makeRuntime() {
  const document = new SyntheticDocument();
  const context = {
    chrome: {runtime: {onMessage: {addListener() {}}}},
    document,
    location: {origin: 'https://xylem.wd5.myworkdayjobs.com', protocol: 'https:', pathname: '/job/apply', href: 'https://xylem.wd5.myworkdayjobs.com/job/apply', host: 'xylem.wd5.myworkdayjobs.com'},
    CSS: {escape: value => String(value)},
    getComputedStyle: element => ({display: element.open ? 'block' : 'none', visibility: 'visible', opacity: '1'}),
    Event: SyntheticEvent,
    InputEvent: SyntheticEvent,
    KeyboardEvent: SyntheticEvent,
    MouseEvent: SyntheticEvent,
    PointerEvent: SyntheticEvent,
    HTMLInputElement: class {},
    HTMLTextAreaElement: class {},
    requestAnimationFrame: callback => callback(),
    setTimeout,
    clearTimeout,
    console,
  };
  context.globalThis = context;
  vm.createContext(context);
  const sourcePath = path.join(ROOT, 'apps', 'extension', 'content-script.js');
  let source = fs.readFileSync(sourcePath, 'utf8');
  const end = source.lastIndexOf('})();');
  assert.notEqual(end, -1, 'content script has its expected IIFE boundary');
  source = `${source.slice(0, end)}globalThis.__nextRoleTestHooks={label,optionText,optionScore,comboboxRoots,chooseCombobox};\n${source.slice(end)}`;
  vm.runInContext(source, context, {filename: sourcePath});
  return {context, document, hooks: context.__nextRoleTestHooks};
}

function makeField(document, config, stalePortal) {
  const questionId = `${config.id}--label`;
  const valueId = `${config.id}--selected`;
  const portalId = `${config.id}--menu`;
  const question = new SyntheticElement('span', {id: questionId}, config.question);
  const selected = new SyntheticElement('span', {id: valueId}, 'Select One');
  const portal = new SyntheticElement('ul', {id: portalId, role: 'listbox', open: false});
  let trigger;

  const renderTrigger = selectedValue => {
    const attributes = {
      id: config.id,
      role: 'combobox',
      'aria-haspopup': 'listbox',
      'aria-controls': portalId,
      'aria-labelledby': `${questionId} ${valueId}`,
    };
    if (selectedValue) attributes['aria-valuetext'] = selectedValue;
    const next = new SyntheticElement('button', attributes, selectedValue || 'Select One');
    next.onClick = () => { portal.open = true; };
    return next;
  };

  trigger = renderTrigger(null);
  for (const [index, label] of config.options.entries()) {
    const option = new SyntheticElement('li', {
      role: 'option',
      'data-option-index': index,
      // Workday may use an opaque internal value. Visible text must win.
      'data-value': `opaque-${index}`,
    }, label);
    option.onClick = () => {
      portal.open = false;
      selected.textContent = label;
      const replacement = renderTrigger(label);
      document.replace(trigger, replacement);
      trigger = replacement;
    };
    portal.append(option);
  }

  document.roots.push(question, selected, stalePortal, trigger, portal);
  return {get trigger() { return trigger; }, question, selected, portal};
}

test('Workday fixture keeps identity stable and ranks visible labels safely', () => {
  const {document, hooks} = makeRuntime();
  const stale = new SyntheticElement('ul', {id: 'stale-menu', role: 'listbox'}).append(
    ...fixture.stalePortalOptions.map((text, index) => new SyntheticElement('li', {role: 'option', 'data-value': `stale-${index}`}, text)),
  );
  const field = makeField(document, fixture.fields[0], stale);

  assert.equal(hooks.label(field.trigger), fixture.fields[0].question);
  field.selected.textContent = 'Female';
  assert.equal(hooks.label(field.trigger), fixture.fields[0].question, 'changing selected text does not change the target name');
  assert.equal(hooks.optionScore(stale.children[0], 'Male'), -1, 'Male never matches Female by substring');
  assert.equal(hooks.optionScore(field.portal.children[3], 'Male'), 100);
  assert.equal(hooks.optionText(field.portal.children[3]), 'Male', 'visible option text wins over opaque data-value');
  field.trigger.click();
  assert.deepEqual(Array.from(hooks.comboboxRoots(field.trigger), node => node.id), [field.portal.id], 'aria-controls isolates the active portal');
});

test('Workday custom dropdowns select the intended values and survive trigger rerenders', async () => {
  const {document, hooks} = makeRuntime();
  const stale = new SyntheticElement('ul', {id: 'stale-menu', role: 'listbox'}).append(
    ...fixture.stalePortalOptions.map((text, index) => new SyntheticElement('li', {role: 'option', 'data-value': `stale-${index}`}, text)),
  );

  for (const config of fixture.fields) {
    const field = makeField(document, config, stale);
    const originalTrigger = field.trigger;
    const result = await hooks.chooseCombobox(originalTrigger, config.answer, 0, {
      stable_id: config.id,
      field_name: null,
      role: 'combobox',
      accessible_name: config.question,
    });
    assert.equal(result, config.expectedReadback || config.answer, `${config.question} gets the intended choice`);
    assert.equal(originalTrigger.isConnected, false, 'the fixture actually replaced the old framework node');
    assert.equal(field.trigger.getAttribute('aria-valuetext'), config.expectedReadback || config.answer);
    assert.equal(hooks.label(field.trigger), config.question, 'the reacquired trigger retains its stable question identity');
  }
});
