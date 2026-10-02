const $ = (selector) => document.querySelector(selector);
let current = null;
let scanRequest = 0;
let savingAnswers = false;
let planStale = false;

async function activeTab() { const [tab] = await chrome.tabs.query({ active: true, currentWindow: true }); return tab; }
function safeOrigin(url) { try { return url ? new URL(url).origin : null; } catch { return null; } }
function safe(value) { const node = document.createElement('div'); node.textContent = value ?? ''; return node.innerHTML; }
function safeAttr(value) { return safe(value).replaceAll('"', '&quot;').replaceAll("'", '&#39;'); }
function showMessage(message, type = 'error') { const box = $('#message-box'); box.textContent = message; box.className = `message-box ${type === 'success' ? 'success' : ''}`; box.hidden = false; }
function clearMessage() { $('#message-box').hidden = true; }
function setState(name) { $('#intro').hidden = name !== 'intro'; $('#results').hidden = name !== 'results'; $('#status').hidden = name !== 'status'; }

async function ensureOriginPermission(origin) {
  if (!origin || !/^https?:\/\//.test(origin)) throw new Error('Open an HTTP(S) application page before scanning.');
  const origins = [`${origin}/*`];
  if (await chrome.permissions.contains({ origins })) return;
  if (!await chrome.permissions.request({ origins })) throw new Error(`Permission to scan ${origin} was not granted.`);
}

async function refreshOrigin() {
  const tab = await activeTab();
  const origin = safeOrigin(tab?.url);
  $('#origin').textContent = origin && origin !== 'null' ? origin : 'Open an HTTP(S) application page';
  return tab;
}

async function refreshProfileContext() {
  const response = await chrome.runtime.sendMessage({ type: 'GET_PROFILE_CONTEXT' }).catch(() => null);
  const context = response?.ok ? response.data : null;
  const profile = $('#profile-id');
  const source = $('#profile-source');
  if (context?.connected && context.displayName) {
    const workspaceSuffix = context.userId ? ` · ${context.userId.slice(-8)}` : '';
    const selectedProfile = context.selectedProfile?.filename ? ` · ${context.selectedProfile.filename}` : '';
    profile.textContent = `Profile: ${context.displayName}${selectedProfile} · ${context.approvedFactCount || 0} approved facts${workspaceSuffix}`;
    profile.title = `Workspace ${context.userId}; ${context.documentCount || 0} uploaded document(s)`;
    if (source) {
      const missing = context.missingSensitivePreferences || [];
      source.textContent = missing.length
        ? `${context.displayName} is linked. ${context.approvedFactCount || 0} profile values available${context.proposedFactCount ? ` · ${context.proposedFactCount} awaiting review` : ''}. Missing saved choices: ${missing.join(', ')}. Save them in Candidate truth before scanning.`
        : `${context.displayName} is linked. ${context.approvedFactCount || 0} profile values available${context.proposedFactCount ? ` · ${context.proposedFactCount} awaiting review` : ''}. Resume and saved preferences are ready for this scan.`;
    }
  } else {
    profile.textContent = 'Profile not connected';
    profile.title = 'Open the NextRole dashboard so the extension can link to the selected local account.';
    if (source) source.textContent = 'No Candidate truth workspace is linked. Open the dashboard, choose the correct local account, then sync this panel.';
  }
  return context;
}

function isAnswerableInterrupt(interrupt) {
  if (interrupt.options?.length && !interrupt.options.some((option) => !option.disabled && option.key != null && String(option.key).trim())) return false;
  const candidateSensitive = interrupt.type === 'sensitive_answer' && !/legal acknowledgement|consent|certif|signature/i.test(interrupt.reason);
  return ['missing_fact', 'option_ambiguity'].includes(interrupt.type) || candidateSensitive || (interrupt.type === 'narrative_review' && Boolean(interrupt.suggested_value));
}

function render(result) {
  clearMessage();
  current = result;
  $('#ready-count').textContent = result.fill_plan.actions.length;
  $('#review-count').textContent = result.interrupts.length;
  const analysis = result.analysis || {};
  const reviewed = analysis.reviewed_fields?.length || 0;
  const controls = Object.entries(analysis.control_counts || {}).map(([control, count]) => `<span class="review-badge">${safe(count)} ${safe(control)}</span>`).join('');
  const model = result.model?.used ? `Model fallback used${result.model.model ? ` · ${safe(result.model.model)}` : ''}` : result.model?.enabled ? 'Model fallback available; deterministic mapping was sufficient' : 'Local deterministic mapping';
  const chain = (result.agent_chain || []).map((agent) => agent.replaceAll('_', ' ')).join(' → ');
  $('#analysis-summary').innerHTML = `<strong>Page review</strong> · ${reviewed} visible field(s) inspected · ${analysis.required_fields || 0} required · ${analysis.unsupported_fields || 0} manual boundary<br><span>${safe(model)}${analysis.source_language ? ` · language: ${safe(analysis.source_language)}` : ''}</span><div class="review-badges">${controls}</div><small>Agent chain: ${safe(chain || 'page review → answer mapping → plan critic → fill plan')}</small>`;
  const actions = result.fill_plan.actions.map((action) => `<div class="field"><span class="state">✓</span><div><strong>${safe(action.target.accessible_name)}</strong><small>Approved evidence · ${Math.round(action.confidence * 100)}% confidence</small></div></div>`);
  const interrupts = result.interrupts.map((interrupt) => {
    const narrative = interrupt.type === 'narrative_review';
    const answerable = isAnswerableInterrupt(interrupt);
    const input = narrative
      ? `<textarea class="interrupt-value" rows="5" aria-label="${safeAttr(interrupt.question)}">${safe(interrupt.suggested_value || '')}</textarea><label class="draft-confirm"><input class="confirm-draft" type="checkbox"> I reviewed this draft</label>`
      : interrupt.options?.length
        ? `<select class="interrupt-value" aria-label="${safeAttr(interrupt.question)}"><option value="">Choose an answer…</option>${interrupt.options.filter((option) => !option.disabled && option.key != null).map((option) => `<option value="${safeAttr(option.key)}">${safe(option.label)}</option>`).join('')}</select>`
        : `<input class="interrupt-value" aria-label="${safeAttr(interrupt.question)}" placeholder="Enter your answer">`;
    const source = narrative && interrupt.suggestion_source === 'ai' ? '<small class="answer-source">AI draft · grounded in your approved profile</small>' : '';
    return `<div class="field interrupt" data-interrupt-id="${safeAttr(interrupt.id)}" data-version="${interrupt.version}" data-field-id="${safeAttr(interrupt.field_id)}"><span class="state">!</span><div><strong>${safe(interrupt.question)}</strong><small>${safe(interrupt.reason)}</small>${source}${answerable ? `<div class="answer-row">${input}</div>` : '<small class="manual-note">Complete this acknowledgement manually on the application.</small>'}</div></div>`;
  });
  $('#field-list').innerHTML = [...actions, ...interrupts].join('');
  planStale = false;
  $('#fill').disabled = !result.fill_plan.actions.length;
  $('#save-answers').hidden = !result.interrupts.some(isAnswerableInterrupt);
  $('#answer-save-status').hidden = true;
  updateSelectedAnswers();
  setState('results');
}

function selectedAnswers() {
  return [...$('#field-list').querySelectorAll('.interrupt[data-interrupt-id]:not(.saved)')].flatMap((field) => {
    const input = field.querySelector('.interrupt-value');
    const value = input?.value?.trim();
    if (!value || (input.tagName === 'TEXTAREA' && !field.querySelector('.confirm-draft')?.checked)) return [];
    return [{ interruptId: field.dataset.interruptId, expectedVersion: Number(field.dataset.version), value }];
  });
}

function updateSelectedAnswers() {
  const count = selectedAnswers().length;
  const button = $('#save-answers');
  button.disabled = savingAnswers || count === 0;
  button.textContent = count ? `Save ${count} selected answer${count === 1 ? '' : 's'}` : 'Save selected answers';
  if (!savingAnswers && !planStale) {
    const status = $('#answer-save-status');
    status.hidden = count === 0;
    status.textContent = count ? `${count} answer${count === 1 ? '' : 's'} selected. Nothing is saved until you choose Save.` : '';
  }
}

function answerStatus(message) {
  const status = $('#answer-save-status');
  status.textContent = message;
  status.hidden = !message;
}

async function saveSelectedAnswers() {
  if (savingAnswers) return;
  const answers = selectedAnswers();
  if (!answers.length) { showMessage('Choose at least one answer first. Review AI drafts before saving.'); return; }
  savingAnswers = true;
  planStale = true;
  const selectedIds = new Set(answers.map((answer) => answer.interruptId));
  for (const field of $('#field-list').querySelectorAll('.interrupt[data-interrupt-id]')) {
    if (!selectedIds.has(field.dataset.interruptId)) continue;
    field.classList.add('saving');
    field.querySelectorAll('input, select, textarea').forEach((input) => { input.disabled = true; });
  }
  $('#fill').disabled = true;
  $('#rescan').disabled = true;
  updateSelectedAnswers();
  clearMessage();
  answerStatus(`Saving ${answers.length} answer${answers.length === 1 ? '' : 's'} in the background…`);
  try {
    const response = await chrome.runtime.sendMessage({ type: 'RESOLVE_INTERRUPTS_BATCH', answers });
    if (!response?.ok) throw new Error(response?.error || 'Could not save the selected answers');
    const outcomes = response.data?.results || [];
    const saved = outcomes.filter((outcome) => outcome.ok);
    const failed = outcomes.filter((outcome) => !outcome.ok);
    for (const outcome of saved) {
      const field = [...$('#field-list').querySelectorAll('.interrupt[data-interrupt-id]')].find((item) => item.dataset.interruptId === outcome.interruptId);
      if (!field) continue;
      field.classList.add('saved');
      field.querySelectorAll('input, select, textarea').forEach((input) => { input.disabled = true; });
      field.querySelector('.state').textContent = '✓';
      field.querySelector('div').insertAdjacentHTML('beforeend', '<small class="saved-note">Saved to your profile</small>');
    }
    if (failed.length || outcomes.length !== answers.length) {
      const detail = failed[0]?.error || 'Some answers were not confirmed by the API.';
      answerStatus(`${saved.length} saved; ${Math.max(failed.length, answers.length - outcomes.length)} not saved. Retry the remaining choices or rescan.`);
      showMessage(detail);
      return;
    }
    answerStatus(`${saved.length} saved. Updating the fill plan once…`);
    const refreshed = await scan({ background: true });
    if (refreshed) showMessage(`${saved.length} answer${saved.length === 1 ? '' : 's'} saved. The updated plan is ready.`, 'success');
  } catch (error) {
    answerStatus('The save could not be confirmed. Your choices are still visible; retry or rescan.');
    showMessage(error.message);
  } finally {
    savingAnswers = false;
    for (const field of $('#field-list').querySelectorAll('.interrupt[data-interrupt-id]')) {
      field.classList.remove('saving');
      if (!field.classList.contains('saved')) field.querySelectorAll('input, select, textarea').forEach((input) => { input.disabled = false; });
    }
    $('#rescan').disabled = false;
    updateSelectedAnswers();
  }
}

async function scan({ background = false } = {}) {
  const requestId = ++scanRequest;
  if (!background) {
    clearMessage();
    setState('status');
    $('#status-title').textContent = 'Scanning page…';
    $('#status-copy').textContent = 'Reading accessible labels and controls. No full page HTML leaves your browser.';
  }
  try {
    const tab = await refreshOrigin();
    if (!tab?.id) throw new Error('No active browser tab was found.');
    const profile = await refreshProfileContext();
    if (!profile?.connected) throw new Error('Profile not connected. Open the NextRole dashboard in another tab, select Candidate truth, then scan again.');
    const expectedOrigin = safeOrigin(tab.url);
    await ensureOriginPermission(expectedOrigin);
    const response = await chrome.runtime.sendMessage({ type: 'SCAN_AND_RESOLVE', tabId: tab.id, expectedOrigin, refreshOnly: background });
    if (!response?.ok) throw new Error(response?.error || 'Scan failed');
    if (requestId === scanRequest) { render(response.data); return true; }
  } catch (error) {
    if (requestId === scanRequest) {
      if (background) answerStatus('Answers saved, but the updated plan is unavailable. Rescan before filling.');
      else setState('intro');
      showMessage(error.message);
    }
  }
  return false;
}

async function fill() {
  if (savingAnswers || planStale || !current) { showMessage('Wait for the saved answers to update the plan, or rescan the page.'); return; }
  clearMessage();
  setState('status');
  $('#status-title').textContent = 'Filling approved fields…';
  $('#status-copy').textContent = 'Each target is re-checked and read back. The page remains visible.';
  try {
    const tab = await activeTab();
    const response = await chrome.runtime.sendMessage({ type: 'EXECUTE_PLAN', tabId: tab.id, plan: current.fill_plan });
    if (!response?.ok) throw new Error(response?.error || 'Fill failed');
    const failures = response.data.results.filter((result) => result.status !== 'filled').length;
    if (response.data.repair) {
      render(response.data.repair);
      const remaining = response.data.repair.fill_plan.actions.length;
      const questions = response.data.repair.interrupts.length;
      const passes = response.data.attempt_count || 1;
      const issue = response.data.failure_details?.[0]?.error_code;
      showMessage(remaining ? `${passes} bounded interaction attempt(s) completed; ${remaining} field(s) failed final read-back${issue ? ` (${issue})` : ''}.` : `Verified after ${passes} interaction attempt(s). ${questions} question(s) still need you.`, remaining ? 'error' : 'success');
    } else {
      await scan();
      showMessage(failures ? `${failures} field(s) need manual review.` : 'Approved fields filled and verified. Review the page before continuing.', failures ? 'error' : 'success');
    }
  } catch (error) { setState('results'); showMessage(error.message); }
}

$('#scan').onclick = () => scan();
$('#rescan').onclick = () => scan();
$('#fill').onclick = () => fill();
$('#save-answers').onclick = () => saveSelectedAnswers();
$('#field-list').addEventListener('input', updateSelectedAnswers);
$('#field-list').addEventListener('change', updateSelectedAnswers);
$('#sync-profile').onclick = async () => { const button = $('#sync-profile'); button.disabled = true; try { const context = await refreshProfileContext(); showMessage(context?.connected ? 'Candidate truth synced.' : 'Open the dashboard and select a local workspace first.'); } finally { button.disabled = false; } };
$('#open-app').onclick = () => chrome.tabs.create({ url: 'http://127.0.0.1:8010' });
refreshOrigin();
refreshProfileContext();
