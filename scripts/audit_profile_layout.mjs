// Inspect the real Candidate Truth page at desktop and mobile sizes.
// Usage: NEXTROLE_AUDIT_USER_ID=<local-user-id> node scripts/audit_profile_layout.mjs
// Set NEXTROLE_AUDIT_KEEP_SCREENSHOTS=1 only when images are needed for review.
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, join } from 'node:path';

const userId = process.env.NEXTROLE_AUDIT_USER_ID;
if (!userId) throw new Error('Set NEXTROLE_AUDIT_USER_ID to the local workspace ID.');
const chrome = process.env.NEXTROLE_AUDIT_CHROME || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const profileDir = mkdtempSync(join(tmpdir(), 'nextrole-layout-'));
const keepScreenshots = process.env.NEXTROLE_AUDIT_KEEP_SCREENSHOTS === '1';
const screenshotDir = keepScreenshots ? tmpdir() : profileDir;
const browser = spawn(chrome, [
  '--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profileDir}`,
  '--no-first-run', '--no-default-browser-check', '--disable-background-networking', 'about:blank',
], { windowsHide: true, stdio: 'ignore' });
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
let socket;
let nextId = 0;
const pending = new Map();

function send(method, params = {}) {
  const id = ++nextId;
  socket.send(JSON.stringify({ id, method, params }));
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
}

async function evaluate(expression) {
  const result = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.text);
  return result.result.value;
}

async function inspect(width, height) {
  await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: width < 600 });
  await send('Page.navigate', { url: 'http://127.0.0.1:8010/#profile' });
  for (let attempt = 0; attempt < 60; attempt += 1) {
    if (await evaluate("document.querySelectorAll('.extraction-record').length >= 4")) break;
    await delay(250);
  }
  const metrics = await evaluate(`(() => {
    const root = document.documentElement;
    const items = [...document.querySelectorAll('#profile .extraction-record, #profile .education-summary, #profile .summary-record, #profile .profile-action, #profile .section-add')];
    const bounds = (element) => { const r = element.getBoundingClientRect(); return { type: element.className, x: Math.round(r.x), y: Math.round(r.y), width: Math.round(r.width), height: Math.round(r.height), overflow: element.scrollWidth > element.clientWidth + 1 }; };
    return {
      viewport: innerWidth, documentWidth: root.scrollWidth,
      cards: items.filter((item) => item.matches('.extraction-record, .summary-record')).map(bounds),
      buttons: items.filter((item) => item.matches('button')).map((item) => ({...bounds(item), label: item.textContent.trim()})),
      badSkills: [...document.querySelectorAll('.skill-list span')].filter((item) => /category|[{}]|source.?text/i.test(item.textContent)).map((item) => item.textContent),
      missingActions: [...document.querySelectorAll('#profile .extraction-record, #profile .summary-record')].filter((item) => !item.querySelector('.record-edit') || !item.querySelector('.record-delete')).length,
      sidebarOverflow: innerWidth > 600 && innerWidth <= 900 ? [...document.querySelectorAll('.sidebar .brand, .sidebar .nav')].some((item) => item.getBoundingClientRect().right > document.querySelector('.sidebar').getBoundingClientRect().right + 1) : false,
    };
  })()`);
  const screenshot = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
  const file = join(screenshotDir, `nextrole-profile-${width}.png`);
  writeFileSync(file, Buffer.from(screenshot.data, 'base64'));
  const sectionShots = {};
  for (const [name, selector, index] of [['education', '.education-summary', 0], ['certifications', '.education-summary', 1], ['skills', '.skills-summary', 0]]) {
    const found = await evaluate(`(() => { const item = document.querySelectorAll(${JSON.stringify(selector)})[${index}]; if (!item) return false; item.scrollIntoView(); return true; })()`);
    if (!found) continue;
    await delay(80);
    const image = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
    const path = join(screenshotDir, `nextrole-${name}-${width}.png`);
    writeFileSync(path, Buffer.from(image.data, 'base64'));
    sectionShots[name] = path;
  }
  const actionChecks = width < 600 ? undefined : await evaluate(`(() => {
    const checks = {};
    for (const [name, selector, dialogId] of [
      ['addExperience', '[data-record-add="experience"]', 'record-dialog'],
      ['addEducation', '[data-record-add="education"]', 'record-dialog'],
      ['addCertification', '[data-record-add="credential"]', 'record-dialog'],
      ['editExperience', '[data-record-edit^="experience:"]', 'record-dialog'],
      ['editEducation', '[data-record-edit^="education:"]', 'record-dialog'],
      ['editCertification', '[data-record-edit^="credential:"]', 'record-dialog'],
      ['editSummary', '[data-summary-edit]', 'edit-dialog'],
      ['addProfileField', '[data-add-custom]', 'fact-dialog'],
      ['editProfileField', '.fact .edit-fact', 'edit-dialog'],
    ]) {
      const button = document.querySelector(selector);
      const dialog = document.getElementById(dialogId);
      if (!button || !dialog) { checks[name] = 'missing'; continue; }
      button.click();
      checks[name] = dialog.open ? 'opens' : 'failed';
      if (dialog.open) dialog.close();
    }
    const originalConfirm = window.confirm;
    let confirmations = 0;
    window.confirm = () => { confirmations += 1; return false; };
    try {
      document.querySelector('[data-record-delete^="experience:"]')?.click();
      document.querySelector('.fact .delete-fact')?.click();
    } finally { window.confirm = originalConfirm; }
    checks.deleteConfirmation = confirmations === 2 ? 'opens' : 'failed';
    return checks;
  })()`);
  const problems = [];
  if (metrics.documentWidth > metrics.viewport) problems.push('horizontal page overflow');
  if (metrics.cards.some((card) => card.overflow)) problems.push('record card overflow');
  if (metrics.buttons.some((button) => button.overflow || button.x < 0 || button.x + button.width > metrics.viewport)) problems.push('action button overflow');
  if (metrics.badSkills.length) problems.push('skill metadata leaked into the UI');
  if (metrics.missingActions) problems.push('record cards without edit/delete');
  if (metrics.sidebarOverflow) problems.push('sidebar navigation overlaps content');
  if (actionChecks && Object.values(actionChecks).some((result) => result !== 'opens')) problems.push('add/edit action did not open its dialog');
  if (problems.length) throw new Error(`${width}px profile audit failed: ${problems.join(', ')}`);
  return { ...metrics, ...(keepScreenshots ? { screenshot: file, sections: sectionShots } : {}), actionChecks };
}

try {
  const portFile = join(profileDir, 'DevToolsActivePort');
  for (let attempt = 0; !existsSync(portFile) && attempt < 60; attempt += 1) await delay(250);
  if (!existsSync(portFile)) throw new Error('Headless Chrome did not start.');
  const port = readFileSync(portFile, 'utf8').split(/\r?\n/)[0];
  const tabs = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  socket = new WebSocket(tabs.find((tab) => tab.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });
  socket.onmessage = ({ data }) => {
    const message = JSON.parse(data);
    const handler = pending.get(message.id);
    if (!handler) return;
    pending.delete(message.id);
    if (message.error) handler.reject(new Error(message.error.message)); else handler.resolve(message.result);
  };
  await send('Page.enable');
  await send('Runtime.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source: `localStorage.setItem('nextrole-user-id', ${JSON.stringify(userId)});` });
  console.log(JSON.stringify({ desktop: await inspect(1440, 900), tablet: await inspect(768, 900), mobile: await inspect(390, 844) }, null, 2));
} finally {
  socket?.close();
  browser.kill();
  await delay(300);
  const resolvedProfileDir = realpathSync(profileDir);
  const resolvedTempDir = realpathSync(tmpdir());
  if (dirname(resolvedProfileDir).toLowerCase() !== resolvedTempDir.toLowerCase() || !basename(resolvedProfileDir).startsWith('nextrole-layout-')) {
    throw new Error(`Refusing to remove unexpected browser profile directory: ${resolvedProfileDir}`);
  }
  rmSync(resolvedProfileDir, { recursive: true, force: true });
}
