const API = '/v1';
const userStorageKey = 'nextrole-user-id';
const authTokenStorageKey = 'nextrole-auth-token';
const state = { me: null, profile: null, profileVersions: [], jobs: [], queue: [], documents: [], answers: [] };
let userId = localStorage.getItem(userStorageKey) || 'demo-user';

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

async function api(path, options = {}) {
  const token = localStorage.getItem(authTokenStorageKey);
  const response = await fetch(API + path, {
    ...options,
    headers: { 'Content-Type': 'application/json', 'X-User-ID': userId, ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(options.headers || {}) },
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error?.message || 'Request failed');
  return data;
}

function toast(message) {
  const element = $('#toast');
  element.textContent = message;
  element.classList.add('show');
  setTimeout(() => element.classList.remove('show'), 2600);
}

function initials(name) {
  return String(name || '').split(/\s+/).map((part) => part[0]).join('').slice(0, 2).toUpperCase();
}

function esc(value) {
  return String(value ?? '').replace(/[&<>'"]/g, (character) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[character]));
}

function go(view, updateUrl = true) {
  $$('.nav').forEach((element) => element.classList.toggle('active', element.dataset.view === view));
  $$('.view').forEach((element) => element.classList.toggle('active', element.id === view));
  const titles = { overview: `Good morning, ${state.me?.display_name?.split(' ')[0] || 'there'}.`, profile: 'Your career profile', jobs: 'Find the right next role.', queue: 'Your supervised queue.', audit: 'Everything stays traceable.' };
  $('#page-title').textContent = titles[view] || 'NextRole';
  if (updateUrl) location.hash = view;
}

async function load() {
  try {
    await api('/health/ready');
    $('#health').textContent = '● Service ready';
    [state.me, state.profile, state.profileVersions, state.jobs, state.queue, state.documents, state.answers] = await Promise.all([api('/me'), api('/profile'), api('/profile/versions'), api('/jobs'), api('/application-queue'), api('/documents'), api('/answers')]);
    $('#user-name').textContent = state.me.display_name;
    $('.avatar').textContent = initials(state.me.display_name);
    render();
  } catch (error) {
    $('#health').textContent = '● Service unavailable';
    toast(error.message);
  }
}

function render() {
  const approved = state.profile.facts.filter((fact) => fact.status === 'approved');
  $('#profile-score').textContent = approved.length;
  $('#match-count').textContent = state.jobs.filter((job) => job.match.eligible_for_shortlist).length;
  $('#queue-count').textContent = state.queue.filter((item) => item.authorized).length;
  renderTopJobs(); renderProfileSelector(); renderFacts(); renderExtraction(); renderSetup(); renderAnswers(); renderDocuments(); renderJobs(state.jobs); renderQueue(); normalizeProfileActions(); loadAudit(); loadAgentRuns();
}

function normalizeProfileActions() {
  const actions = [
    ['.section-add', 'add', 'Add'],
    ['.record-edit, .edit-fact, .summary-edit, .edit-answer', 'edit', 'Edit'],
    ['.record-delete, .delete-fact', 'delete', 'Delete'],
  ];
  for (const [selector, kind, label] of actions) {
    $$(selector, $('#profile')).forEach((button) => {
      button.classList.add('profile-action', `profile-action-${kind}`);
      button.textContent = label;
      const record = button.closest('.extraction-record, .fact, .education-summary, .skills-summary, .resume-summary, .learned-answer');
      const target = record?.querySelector('.record-heading strong, .fact .key, .extraction-section-head strong, .skills-summary strong, .resume-summary strong, .answer-question strong')?.textContent?.trim();
      button.setAttribute('aria-label', target ? `${label} ${target}` : label);
    });
  }
}

function renderProfileSelector() {
  const select = $('#active-profile-select');
  if (!select) return;
  const profiles = state.profileVersions || [];
  select.innerHTML = profiles.length
    ? profiles.map((profile) => {
      const filename = profile.filename || 'Resume profile';
      const readiness = profile.approved ? 'Ready for autofill' : 'Needs review';
      const count = `${profile.experience_count || 0} experience${profile.experience_count === 1 ? '' : 's'}`;
      return `<option value="${esc(profile.version)}" ${profile.selected ? 'selected' : ''}>Version ${esc(profile.version)} · ${esc(filename)} (${esc(readiness)} · ${esc(count)})</option>`;
    }).join('')
    : '<option value="">No resume profiles yet</option>';
}

function renderTopJobs() {
  const element = $('#top-jobs');
  const jobs = [...state.jobs].sort((a, b) => b.match.score - a.match.score).slice(0, 3);
  element.className = 'job-list';
  element.innerHTML = jobs.map((job) => `<div class="job-row"><span class="company">${esc(initials(job.employer))}</span><div><strong>${esc(job.title)}</strong><small>${esc(job.employer)} · ${esc(job.location)}</small></div><span class="score">${job.match.score}</span></div>`).join('') || '<div class="empty">No matches yet.</div>';
}

const setupKeys = new Set(['identity.middle_name', 'address.line1', 'address.line2', 'location.postal_code', 'immigration.status', 'immigration.i140_approved', 'work_authorization.us', 'sponsorship.required', 'relocation.open', 'employment.history_complete', 'employment.government', 'export_control.us_person', 'export_control.embargoed_country', 'demographic.gender', 'demographic.pronouns', 'demographic.lgbtq', 'demographic.race', 'demographic.veteran_status', 'demographic.disability_status']);

function factSection(key) {
  if (key === 'identity.full_name' || key.startsWith('contact.') || key.startsWith('location.') || key.startsWith('links.')) return 'Contact details';
  if (key === 'resume.summary' || key === 'profile.summary') return 'Professional summary';
  if (key === 'skills' || key.startsWith('skill.') || key.startsWith('certification')) return 'Skills & credentials';
  const experience = key.match(/^experience\.(\d+)\./);
  if (experience) return `Experience ${experience[1]}`;
  const education = key.match(/^education\.(\d+)\./);
  if (education) return `Education ${education[1]}`;
  return 'Additional profile information';
}

function factDisplayMeta(key) {
  if (key === 'certifications' || key.startsWith('profile.additional.')) return null;
  let match = key.match(/^skill\.(\d+)\.name$/);
  if (match) return { group: 'skills.record', rank: Number(match[1]), label: `Skill ${match[1]}` };
  if (key === 'skills') return { group: 'skills.record', rank: 0, label: 'Skills' };
  match = key.match(/^certification\.(\d+)\.(.+)$/);
  if (match) {
    const index = match[1];
    const field = match[2];
    const labels = { name: 'Name', issuer: 'Issuer', issue_date: 'Issue date', expiration_date: 'Expiration date', credential_id: 'Credential ID', credential_url: 'Credential URL', status: 'Status', skills: 'Related skills' };
    return { group: `certification.${index}.record`, rank: labels[field] === 'Name' ? 0 : 1, label: labels[field] || field.replaceAll('_', ' ') };
  }
  match = key.match(/^experience\.(\d+)\.(.+)$/);
  if (match) {
    const index = match[1];
    const field = match[2];
    if (field === 'current') return null;
    if (field === 'date_range') return null;
    if (field === 'organization') return null;
    if (['employer', 'company'].includes(field)) return { group: `experience.${index}.company`, rank: { employer: 1, company: 2 }[field], label: 'Company' };
    if (['title', 'role'].includes(field)) return { group: `experience.${index}.role`, rank: { title: 1, role: 2 }[field], label: 'Role' };
    if (['start_date', 'start_month', 'start_year', 'start_date_normalized'].includes(field)) return { group: `experience.${index}.start_date`, rank: { start_date: 1, start_month: 2, start_year: 3, start_date_normalized: 4 }[field], label: 'Start date' };
    if (['end_date', 'end_month', 'end_year', 'end_date_normalized'].includes(field)) return { group: `experience.${index}.end_date`, rank: { end_date: 1, end_month: 2, end_year: 3, end_date_normalized: 4 }[field], label: 'End date' };
    if (['description', 'responsibilities', 'bullets'].includes(field)) return { group: `experience.${index}.responsibilities`, rank: { description: 1, responsibilities: 2, bullets: 3 }[field], label: 'Responsibilities' };
  }
  match = key.match(/^education\.(\d+)\.(.+)$/);
  if (match) {
    const index = match[1];
    const field = match[2];
    if (field === 'current') return null;
    if (['field', 'field_of_study', 'major'].includes(field)) return { group: `education.${index}.field`, rank: { field: 1, field_of_study: 2, major: 3 }[field], label: 'Field of study' };
    if (['start_date', 'start_month', 'start_year'].includes(field)) return { group: `education.${index}.start_date`, rank: { start_date: 1, start_month: 2, start_year: 3 }[field], label: 'Start date' };
    if (['end_date', 'end_month', 'end_year'].includes(field)) return { group: `education.${index}.end_date`, rank: { end_date: 1, end_month: 2, end_year: 3 }[field], label: 'End date' };
    if (field === 'institution') return { group: `education.${index}.institution`, rank: 1, label: 'Institution' };
  }
  return { group: key, rank: 1, label: null };
}

function latestFacts() {
  const byKey = new Map();
  for (const fact of state.profile.facts) {
    if (!['approved', 'proposed'].includes(fact.status)) {
      const structuredKey = fact.key.match(/^(?:experience|education|certification)\.\d+\./);
      const hasActiveVersion = structuredKey && state.profile.facts.some((item) => item.key === fact.key && ['approved', 'proposed'].includes(item.status));
      if (!hasActiveVersion) continue;
    }
    if (fact.key.startsWith('record.deleted.')) continue;
    if (setupKeys.has(fact.key)) continue;
    if (['identity.first_name', 'identity.last_name'].includes(fact.key) && state.profile.facts.some((item) => item.key === 'identity.full_name')) continue;
    const list = byKey.get(fact.key) || [];
    list.push(fact); byKey.set(fact.key, list);
  }
  const displayGroups = new Map();
  for (const [key, versions] of byKey) {
    const meta = factDisplayMeta(key);
    if (!meta) continue;
    versions.sort((a, b) => b.version - a.version || new Date(b.created_at) - new Date(a.created_at));
    const current = versions.find((item) => item.status === 'approved' || item.status === 'proposed') || versions[0];
    const candidates = displayGroups.get(meta.group) || [];
    candidates.push({ key, versions, current, meta });
    displayGroups.set(meta.group, candidates);
  }
  return [...displayGroups.entries()].map(([group, candidates]) => {
    if (group === 'skills.record' || /^certification\.\d+\.record$/.test(group)) {
      candidates.sort((a, b) => a.meta.rank - b.meta.rank || b.current.version - a.current.version);
      const chosen = group === 'skills.record' ? (candidates.find((item) => item.key === 'skills') || candidates[0]) : candidates[0];
      const values = group === 'skills.record' && chosen.key === 'skills' ? [{ meta: { label: 'Skills' }, current: chosen.current }] : candidates;
      return { key: chosen.key, versions: chosen.versions, latest: { ...chosen.current, label: group === 'skills.record' ? 'Skills & credentials' : `Certification ${group.match(/\.(\d+)\./)?.[1] || ''}`, value: values.map(({ meta, current }) => `${meta.label}: ${current.value}`).join('\n') } };
    }
    candidates.sort((a, b) => a.meta.rank - b.meta.rank || b.current.version - a.current.version || new Date(b.current.created_at) - new Date(a.current.created_at));
    const chosen = candidates[0];
    return { key: chosen.key, versions: chosen.versions, latest: { ...chosen.current, label: chosen.meta.label || chosen.current.label } };
  });
}

function renderFacts() {
  const element = $('#facts');
  element.className = 'profile-sections';
  const sections = new Map();
  const visibleFacts = latestFacts().filter((item) => {
    // Structured resume records are rendered once in the breakdown below.
    if (/^(?:experience|education|certification)\.\d+\./.test(item.key)) return false;
    if (item.key === 'skills' || item.key === 'certifications' || /^(?:profile|professional|resume)\.summary$/.test(item.key)) return false;
    return true;
  });
  for (const item of visibleFacts) {
    const name = factSection(item.key);
    if (!sections.has(name)) sections.set(name, []);
    sections.get(name).push(item);
  }
  element.innerHTML = [...sections].map(([section, items]) => `<section class="profile-group"><div class="profile-group-title"><h3>${esc(section)}</h3></div><div class="fact-grid">${items.map(({ latest, versions }) => `<article class="fact"><header><span class="key">${esc(latest.label)}</span><button class="text-btn edit-fact" data-id="${latest.id}">Edit</button></header><p>${esc(latest.value)}</p><footer><span>Current version ${latest.version}</span>${versions.length > 1 ? `<label class="version-picker">History <select data-current="${latest.id}"><option value="">${versions.length - 1} earlier version${versions.length === 2 ? '' : 's'}</option>${versions.slice(1).map((old) => `<option value="${old.id}">Version ${old.version} · ${esc(String(old.value).slice(0, 42))}</option>`).join('')}</select></label>` : ''}</footer></article>`).join('')}</div></section>`).join('') || '<div class="empty">Upload a resume or add your first profile item.</div>';
  const groups = $$('.profile-group', element);
  const contactGroup = groups.find((group) => $('h3', group)?.textContent === 'Contact details') || groups[0];
  if (contactGroup) $('.profile-group-title', contactGroup)?.insertAdjacentHTML('beforeend', '<button class="secondary section-add" data-add-custom type="button">Add</button>');
  $$('.edit-fact', element).forEach((button) => { button.onclick = () => openEdit(button.dataset.id); });
  $$('.version-picker select', element).forEach((select) => { select.onchange = () => { if (select.value) restoreFact(select.value); }; });
  $$('.fact', element).forEach((card) => {
    const edit = $('.edit-fact', card);
    const header = $('header', card);
    if (edit && header) header.insertAdjacentHTML('beforeend', `<button class="text-btn delete-fact" data-id="${edit.dataset.id}" type="button">Delete</button>`);
  });
  $$('.fact', element).forEach((card) => {
    const header = $('header', card);
    const edit = $('.edit-fact', card);
    const remove = $('.delete-fact', card);
    if (header && edit && remove) {
      const actions = document.createElement('div');
      actions.className = 'fact-actions';
      edit.replaceWith(actions);
      actions.append(edit, remove);
    }
  });
  $$('.delete-fact', element).forEach((button) => { button.onclick = () => deleteFact(button.dataset.id); });
  $$('[data-add-custom]', element).forEach((button) => { button.onclick = () => $('#fact-dialog').showModal(); });
}

function displayDate(item, start = true) {
  const month = item?.[start ? 'start_month' : 'end_month'];
  const year = item?.[start ? 'start_year' : 'end_year'];
  const raw = item?.[start ? 'start_date' : 'end_date'];
  if (month || year) return [month, year].filter(Boolean).join(' ');
  return raw || (!start && item?.current ? 'Present' : 'Unknown');
}

function normalizedText(value) { return String(value ?? '').replace(/\s+/g, ' ').trim().toLowerCase(); }

function listValues(...values) {
  const seen = new Set();
  return values.flatMap((value) => Array.isArray(value) ? value : typeof value === 'string' ? value.split(/\r?\n/) : [value]).map((value) => String(value ?? '').trim()).filter((value) => {
    const key = normalizedText(value);
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function skillNames(...values) {
  const result = [];
  const seen = new Set();
  const add = (value) => {
    if (Array.isArray(value)) { value.forEach(add); return; }
    if (value && typeof value === 'object') { add(value.name ?? value.skill ?? value.value); return; }
    let text = String(value ?? '').trim();
    if (!text) return;
    if ((text.startsWith('[') && text.endsWith(']')) || (text.startsWith('{') && text.endsWith('}'))) {
      try { add(JSON.parse(text)); return; } catch { /* Older profiles may contain Python-style object text. */ }
      const names = [...text.matchAll(/['"]name['"]\s*:\s*(['"])(.*?)\1/g)].map((match) => match[2]);
      if (names.length) { names.forEach(add); return; }
      if (/['"](?:category|source_text|evidence)['"]\s*:/.test(text)) return;
    }
    text.split(/\s*[,;|\n]\s*/).forEach((part) => {
      let skill = part.trim();
      if (!skill || /^(?:skill\s+)?(?:category|source\s*text|source\s*section|evidence)\s*:/i.test(skill)) return;
      skill = skill.replace(/^\s*(?:name|skill)\s*:\s*/i, '');
      const metadata = skill.search(/(?:\s*[([{,;|]\s*|\s+)(?:skill\s+)?(?:category|source\s*text|source\s*section|evidence)\s*:/i);
      if (metadata >= 0) skill = skill.slice(0, metadata);
      skill = skill.replace(/[\s,;|([{]+$/, '').trim();
      if (!skill || /^(?:category|source\s*text|source\s*section|evidence)$/i.test(skill)) return;
      const marker = skill.toLocaleLowerCase();
      if (seen.has(marker)) return;
      seen.add(marker); result.push(skill);
    });
  };
  values.forEach(add);
  return result;
}

function credentialIssuer(name) {
  const text = String(name || '');
  const issuers = [
    [/\bAWS\b/i, 'AWS'],
    [/\bMicrosoft\b|\bAzure\b/i, 'Microsoft'],
    [/\bGoogle Cloud\b|\bGoogle\b/i, 'Google'],
    [/\bOracle\b/i, 'Oracle'],
    [/\bCisco\b/i, 'Cisco'],
    [/\bKubernetes\b|\bCNCF\b/i, 'Cloud Native Computing Foundation'],
    [/\bHashiCorp\b|\bTerraform\b/i, 'HashiCorp'],
  ];
  return issuers.find(([pattern]) => pattern.test(text))?.[1] || '';
}

function credentialNames(value) {
  if (Array.isArray(value)) return value.flatMap((item) => credentialNames(item));
  const text = String(value ?? '').trim();
  if (!text) return [];
  return text.split(/\s*(?:\||;|\n)\s*|\s*,\s*(?=(?:AWS|Microsoft|Azure|Google|Oracle|Cisco|Kubernetes|HashiCorp|Terraform)\b)/i)
    .map((item) => item.replace(/^certifications?\s*:\s*/i, '').trim())
    .filter(Boolean);
}

function canonicalCertificationSource(profile, facts = []) {
  const records = Array.isArray(profile?.certification_records) ? profile.certification_records : [];
  const byName = new Map();
  for (const record of records) {
    const name = credentialNames(record?.name)[0];
    if (name) byName.set(normalizedText(name), { ...record, name, issuer: record.issuer || credentialIssuer(name) });
  }
  for (const name of credentialNames(profile?.certifications)) {
    const key = normalizedText(name);
    if (!byName.has(key)) byName.set(key, { name, issuer: credentialIssuer(name) });
  }
  for (const fact of facts) {
    if (!/^certification\.\d+\.name$/.test(fact.key)) continue;
    const name = credentialNames(fact.value)[0];
    const key = normalizedText(name);
    if (name && !byName.has(key)) byName.set(key, { name, issuer: credentialIssuer(name) });
  }
  return [...byName.values()];
}


function parseDateParts(value) {
  const text = String(value || '').trim();
  const year = text.match(/(?:19|20)\d{2}/)?.[0] || '';
  const months = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const month = months.find((name) => new RegExp(`\\b${name.slice(0, 3)}[a-z]*\\b`, 'i').test(text)) || '';
  return { month, year };
}

function humanizeAdditionalKey(value) {
  return String(value || '').replace(/^profile\.additional\./i, '').replace(/[_.-]+/g, ' ').replace(/\b\w/g, (character) => character.toUpperCase());
}

function additionalObject(value) {
  if (value && typeof value === 'object') return value;
  const text = String(value ?? '').trim();
  if (!((text.startsWith('{') && text.endsWith('}')) || (text.startsWith('[') && text.endsWith(']')))) return null;
  try { return JSON.parse(text); } catch { return null; }
}

function additionalDisplayHeading(section, value) {
  const object = additionalObject(value);
  const first = Array.isArray(object) ? object.find((item) => item && typeof item === 'object' && item.title) : object;
  if (first?.title) return String(first.title).trim();
  const heading = humanizeAdditionalKey(section);
  return /^additional resume information$/i.test(heading) ? '' : heading;
}

function additionalValueLines(value) {
  if (Array.isArray(value)) return value.flatMap((item) => item && typeof item === 'object' ? Object.entries(item).flatMap(([key, itemValue]) => additionalValueLines(itemValue).map((line) => ['title', 'content', 'text', 'description', 'value', 'items'].includes(key.toLowerCase()) ? line : `${humanizeAdditionalKey(key)}: ${line}`)) : additionalValueLines(item)).filter(Boolean);
  if (value && typeof value === 'object') return Object.entries(value).flatMap(([key, itemValue]) => additionalValueLines(itemValue).map((line) => ['title', 'content', 'text', 'description', 'value', 'items'].includes(key.toLowerCase()) ? line : `${humanizeAdditionalKey(key)}: ${line}`));
  const text = String(value ?? '').trim();
  if (!text) return [];
  if ((text.startsWith('[') && text.endsWith(']')) || (text.startsWith('{') && text.endsWith('}'))) {
    try { return additionalValueLines(JSON.parse(text)); } catch { /* Preserve unparseable source text for review. */ }
  }
  return text.split(/\n+/).map((line) => line.replace(/^[-*•]\s*/, '').trim()).filter(Boolean);
}

function activeRecordIndexes(type) {
  const storageType = type === 'credential' ? 'certification' : type;
  const indexes = new Set();
  for (const fact of state.profile.facts) {
    if (!['approved', 'proposed'].includes(fact.status)) continue;
    const match = fact.key.match(new RegExp(`^${storageType}\\.(\\d+)\\.`));
    if (match) indexes.add(Number(match[1]));
  }
  return indexes;
}

function overlayRecord(type, index, base = {}) {
  const item = { ...base, __recordIndex: index };
  const value = (field) => recordFact(type, index, field)?.value;
  if (type === 'experience') {
    item.employer = value('employer') || value('company') || item.employer || item.company;
    item.company = item.employer;
    item.title = value('title') || value('role') || item.title || item.role;
    item.location = value('location') || item.location;
    item.client = value('client') || item.client;
    item.description = value('description') || value('responsibilities') || item.description;
    item.start_date = value('start_date') || item.start_date;
    item.end_date = value('end_date') || item.end_date;
    item.start_month = value('start_month') || item.start_month;
    item.start_year = value('start_year') || item.start_year;
    item.end_month = value('end_month') || item.end_month;
    item.end_year = value('end_year') || item.end_year;
    item.current = value('current') ? String(value('current')).toLowerCase() === 'true' : item.current;
    if (item.description) item.responsibilities = listValues(item.description);
  } else if (type === 'education') {
    item.institution = value('institution') || item.institution;
    item.degree = value('degree') || item.degree;
    item.field_of_study = value('field') || value('field_of_study') || item.field_of_study;
    item.start_date = value('start_date') || item.start_date;
    item.end_date = value('end_date') || item.end_date;
    item.start_month = value('start_month') || item.start_month;
    item.start_year = value('start_year') || item.start_year;
    item.end_month = value('end_month') || item.end_month;
    item.end_year = value('end_year') || item.end_year;
    item.current = value('current') ? String(value('current')).toLowerCase() === 'true' : item.current;
  } else {
    item.name = value('name') || item.name;
    item.issuer = value('issuer') || item.issuer;
    item.issue_date = value('issue_date') || item.issue_date;
    item.expiration_date = value('expiration_date') || item.expiration_date;
    item.credential_id = value('credential_id') || item.credential_id;
    item.credential_url = value('credential_url') || item.credential_url;
    item.skills = value('skills') || item.skills;
  }
  return item;
}

function structuredRecords(type, source) {
  source = Array.isArray(source) ? source : source && typeof source === 'object' ? [source] : [];
  const active = activeRecordIndexes(type);
  if (!active.size) return source.map((item, index) => overlayRecord(type, index + 1, item));
  const records = [];
  const max = Math.max(source.length, ...active, 0);
  for (let index = 1; index <= max; index += 1) {
    if (!active.has(index)) continue;
    records.push(overlayRecord(type, index, source[index - 1] || {}));
  }
  return records;
}

async function deleteRecord(type, index) {
  const label = type === 'credential' ? 'credential' : type;
  if (!window.confirm(`Delete this ${label}? Its history will remain available for audit, but it will no longer be used for autofill.`)) return;
  try {
    await api(`/profile/records/${type === 'credential' ? 'certification' : type}/${index}`, { method: 'DELETE' });
    state.profile = await api('/profile'); render(); toast(`${label[0].toUpperCase()}${label.slice(1)} deleted`);
  } catch (error) { toast(error.message); }
}

async function deleteFact(id) {
  const fact = state.profile.facts.find((item) => item.id === id);
  if (!fact || !window.confirm(`Delete “${fact.label}”? Its history will remain available for audit, but it will no longer be used for autofill.`)) return;
  try {
    await api(`/profile/facts/${id}`, { method: 'DELETE' });
    state.profile = await api('/profile'); render(); toast('Profile field deleted');
  } catch (error) { toast(error.message); }
}

function profileRecordFields(fields) {
  return fields.filter(([, value]) => value !== null && value !== undefined && String(value).trim())
    .map(([label, value]) => `<div><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join('');
}

function profileRecordCard(type, item, position, title, fields) {
  const index = item.__recordIndex || position + 1;
  const label = type === 'credential' ? 'CERTIFICATION' : 'EDUCATION';
  return `<article class="extraction-record summary-record ${type === 'credential' ? 'credential-record' : 'education-record'}"><div class="record-heading"><div><span class="record-index">${label} ${position + 1}</span><strong>${esc(title)}</strong></div><div class="record-heading-actions"><button class="secondary record-edit" data-record-edit="${type}:${index}" type="button">Edit</button><button class="text-btn record-delete" data-record-delete="${type}:${index}" type="button">Delete</button></div></div><dl class="record-fields">${profileRecordFields(fields)}</dl></article>`;
}

function profileRecordSection(heading, type, cards, emptyText) {
  return `<section class="education-summary"><div class="extraction-section-head"><strong>${esc(heading)}</strong><button class="secondary section-add" data-record-add="${type}" type="button">Add</button></div><div class="extraction-list">${cards || `<p class="record-missing">${esc(emptyText)}</p>`}</div></section>`;
}

function renderExtraction() {
  const element = $('#profile-extraction');
  const profile = state.profile?.extracted_profile;
  if (!element || !profile) { if (element) element.innerHTML = ''; return; }
  const experiences = structuredRecords('experience', profile.experiences || []);
  const education = structuredRecords('education', profile.education || []);
  const projects = profile.projects || [];
  const certifications = structuredRecords('credential', canonicalCertificationSource(profile, state.profile.facts));
  const skillsFact = latestFactForKey('skills');
  const skills = skillNames(skillsFact?.value || profile.skills).slice(0, 30);
  const additional = Object.entries(profile.additional_sections || {}).filter(([, value]) => additionalValueLines(value).length);
  const candidateDecisions = listValues(
    (profile.attributes || []).filter((item) => item.status === 'candidate_only').map((item) => item.label || item.field_key),
    profile.follow_up_questions,
  ).slice(0, 18);
  const experienceCard = (item, index) => {
    item = { ...item };
    const employerLooksNarrative = !item.employer || /^(?:project|responsibilit(?:y|ies)|role)\s*[:\-]/i.test(String(item.employer)) || String(item.employer).length > 140;
    if (employerLooksNarrative && item.company && String(item.company).length <= 140) item.employer = item.company;
    item.company = item.employer || item.company;
    const responsibilities = listValues(item.responsibilities, item.bullets);
    const accomplishments = listValues(item.accomplishments, item.outcomes);
    const technologies = skillNames(item.technologies, item.skills);
    const descriptionKey = normalizedText(item.description);
    const responsibilityKey = normalizedText(responsibilities.join(' '));
    if (item.description && responsibilities.length && (descriptionKey === responsibilityKey || responsibilities.every((value) => descriptionKey.includes(normalizedText(value))))) item.description = null;
    if (item.project_name && item.description) item.description = `Project: ${item.project_name}\n\n${item.description}`;
    return `<article class="extraction-record"><div class="record-heading"><div><span class="record-index">EXPERIENCE ${index + 1}</span><strong>${esc(item.title || item.role || 'Role not found')}</strong></div><div class="record-heading-actions"><span class="record-dates">${esc(displayDate(item))} — ${esc(displayDate(item, false))}</span><button class="secondary record-edit" data-record-edit="experience:${index + 1}" type="button">Edit</button></div></div><dl class="record-fields"><div><dt>Company</dt><dd>${esc(item.company || item.employer || item.organization || 'Not found')}</dd></div><div><dt>Role</dt><dd>${esc(item.title || item.role || 'Not found')}</dd></div><div><dt>Start date</dt><dd>${esc(displayDate(item))}</dd></div><div><dt>End date</dt><dd>${esc(displayDate(item, false))}</dd></div>${item.location ? `<div><dt>Location</dt><dd>${esc(item.location)}</dd></div>` : ''}${item.client ? `<div><dt>Client</dt><dd>${esc(item.client)}</dd></div>` : ''}${item.project_name ? `<div><dt>Project</dt><dd>${esc(item.project_name)}</dd></div>` : ''}${item.employment_type ? `<div><dt>Employment</dt><dd>${esc(item.employment_type)}</dd></div>` : ''}${item.work_model ? `<div><dt>Work model</dt><dd>${esc(item.work_model)}</dd></div>` : ''}</dl>${item.description ? `<p class="record-description">${esc(item.description)}</p>` : ''}${responsibilities.length ? `<div class="record-section"><h4>Responsibilities</h4><ul>${responsibilities.map((value) => `<li>${esc(value)}</li>`).join('')}</ul></div>` : ''}${accomplishments.length ? `<div class="record-section"><h4>Accomplishments</h4><ul>${accomplishments.map((value) => `<li>${esc(value)}</li>`).join('')}</ul></div>` : ''}${technologies.length ? `<div class="record-tags"><span>Skills & tools</span>${technologies.map((value) => `<b>${esc(value)}</b>`).join('')}</div>` : ''}${!responsibilities.length && !accomplishments.length && !item.description ? '<p class="record-missing">No responsibilities or description were detected; review this record.</p>' : ''}</article>`;
  };
  const educationSummary = profileRecordSection('Education', 'education', education.map((item, index) => profileRecordCard('education', item, index, item.institution || 'Institution not found', [
    ['Degree', item.degree || item.degree_level], ['Field of study', item.field_of_study || item.major],
    ['Start date', displayDate(item)], ['End date', item.current ? 'Currently enrolled' : displayDate(item, false)],
  ])).join(''), 'No education records were detected.');
  const certificationSummary = profileRecordSection('Certifications', 'credential', certifications.map((item, index) => profileRecordCard('credential', item, index, item.name || 'Certification name not found', [
    ['Issuer', item.issuer], ['Issue date', item.issue_date], ['Expiration', item.expiration_date], ['Credential ID', item.credential_id],
  ])).join(''), 'No certifications were detected.');
  const projectSummary = projects.length ? `<div class="education-summary"><strong>Projects</strong>${projects.map((item) => `<article class="summary-record"><div><dt>Project</dt><b>${esc(item.name || 'Project')}</b></div><div><dt>Role / organization</dt><span>${esc(item.role || item.organization || 'Not found')}</span></div><div class="summary-wide"><dt>Summary</dt><span>${esc(item.summary || item.description || 'Not found')}</span></div></article>`).join('')}</div>` : '';
  const summaryFact = latestFactForKey('profile.summary') || latestFactForKey('resume.summary');
  const resumeSummary = summaryFact?.value || profile.professional_summary;
  const summaryMarkup = resumeSummary ? `<section class="resume-summary"><div class="summary-heading"><strong>Professional summary</strong>${summaryFact ? `<button class="secondary summary-edit" data-summary-edit="${esc(summaryFact.id)}" type="button">Edit</button>` : ''}</div><p>${esc(resumeSummary)}</p></section>` : '';
  const skillsSummary = skills.length ? `<div class="skills-summary"><div><div><strong>Skills</strong><span>Extracted from the resume</span></div>${skillsFact ? `<button class="secondary summary-edit" data-summary-edit="${esc(skillsFact.id)}" type="button">Edit</button>` : ''}</div><div class="skill-list">${skills.map((skill) => `<span>${esc(skill)}</span>`).join('')}</div></div>` : '';
  const additionalSummary = additional.length ? `<div class="additional-summary"><strong>Additional resume information</strong><div class="additional-grid">${additional.map(([section, value]) => { const heading = additionalDisplayHeading(section, value); const lines = additionalValueLines(value).filter((line) => normalizedText(line) !== normalizedText(heading)); return `<article class="additional-item">${heading ? `<h4>${esc(heading)}</h4>` : ''}<ul>${lines.map((line) => `<li>${esc(line)}</li>`).join('')}</ul></article>`; }).join('')}</div></div>` : '';
  const decisionSummary = candidateDecisions.length ? '<div class="decision-summary"><strong>Application preferences need your choices</strong><a class="decision-link" href="#application-preferences">Review preferences</a></div>' : '';
  element.innerHTML = `<article class="panel extraction-panel"><div class="panel-head"><div><p class="eyebrow">STRUCTURED RESUME BREAKDOWN</p><h3>${esc(profile.full_name || 'Candidate profile')}</h3><p>Review the information found in your resume before using it for autofill.</p></div></div>${decisionSummary}<div class="extraction-list">${experiences.map(experienceCard).join('') || '<p class="record-missing">No experience records were detected.</p>'}</div>${educationSummary}${certificationSummary}${projectSummary}${skillsSummary}${additionalSummary}${summaryMarkup}</article>`;
  const extractionPanel = $('.extraction-panel', element);
  const extractionList = $('.extraction-list', element);
  const summaryBlock = $('.resume-summary', extractionPanel);
  if (summaryBlock && extractionList) extractionList.before(summaryBlock);
  if (extractionList) extractionList.insertAdjacentHTML('beforebegin', '<div class="extraction-section-head"><div><span class="record-index">EXPERIENCE</span><strong>Work history</strong></div><button class="secondary section-add" data-record-add="experience" type="button">Add</button></div>');
  $$('.extraction-panel > .extraction-list > .extraction-record', element).forEach((card, position) => {
    const recordIndex = experiences[position]?.__recordIndex || position + 1;
    const edit = $('.record-edit', card);
    if (edit) edit.dataset.recordEdit = `experience:${recordIndex}`;
    const actions = $('.record-heading-actions', card);
    if (actions) actions.insertAdjacentHTML('beforeend', `<button class="text-btn record-delete" data-record-delete="experience:${recordIndex}" type="button">Delete</button>`);
  });
  $$('.record-edit', element).forEach((button) => { button.onclick = () => { const [type, index] = button.dataset.recordEdit.split(':'); openRecordDialog(type, Number(index)); }; });
  $$('.section-add', element).forEach((button) => { button.onclick = () => openRecordDialog(button.dataset.recordAdd); });
  $$('.record-delete', element).forEach((button) => { button.onclick = () => deleteRecord(...button.dataset.recordDelete.split(':')); });
  $$('.summary-edit', element).forEach((button) => { button.onclick = () => openEdit(button.dataset.summaryEdit); });
}

function latestFactForKey(key) {
  return state.profile.facts.filter((fact) => fact.key === key && ['approved', 'proposed'].includes(fact.status)).sort((a, b) => b.version - a.version || new Date(b.created_at) - new Date(a.created_at))[0] || null;
}

function recordFact(type, index, field) {
  const storageType = type === 'credential' ? 'certification' : type;
  const aliases = {
    experience: { employer: ['employer', 'company', 'organization'], title: ['title', 'role'], description: ['description', 'responsibilities', 'bullets'] },
    education: { field: ['field', 'field_of_study', 'major'] },
  };
  for (const candidate of aliases[storageType]?.[field] || [field]) {
    const fact = latestFactForKey(`${storageType}.${index}.${candidate}`);
    if (fact) return fact;
  }
  return null;
}

function setRecordValue(root, name, value) {
  const input = root.querySelector(`[name="${name}"]`);
  if (input) input.value = value || '';
}

function syncCurrentDateControls(root) {
  const current = root.querySelector('[name="current"]');
  const endControls = root.querySelectorAll('[name="end_month"], [name="end_year"]');
  endControls.forEach((control) => { control.disabled = Boolean(current?.checked); });
}

function openEdit(id) {
  const fact = state.profile.facts.find((item) => item.id === id);
  if (!fact) return;
  const structured = fact.key.match(/^(experience|education)\.(\d+)\./);
  const credential = fact.key.match(/^certification\.(\d+)\./);
  if (structured) { openRecordDialog(structured[1], Number(structured[2])); return; }
  if (credential) { openRecordDialog('credential', Number(credential[1])); return; }
  const form = $('#edit-form'); form.elements.id.value = fact.id; form.elements.value.value = fact.key === 'skills' ? skillNames(fact.value).join(', ') : fact.value; $('#edit-title').textContent = `Edit ${fact.label}`; $('#edit-dialog').showModal();
}

function nextRecordIndex(type) {
  const storageType = type === 'credential' ? 'certification' : type;
  const prefix = `${storageType}.`;
  return state.profile.facts.filter((fact) => fact.key.startsWith(prefix)).reduce((highest, fact) => {
    const match = fact.key.match(new RegExp(`^${storageType}\\.(\\d+)\\.`));
    return Math.max(highest, match ? Number(match[1]) : 0);
  }, 0) + 1;
}

function openRecordDialog(type, index = null) {
  const form = $('#record-form');
  form.reset();
  form.elements.record_type.value = type;
  form.elements.record_index.value = index || '';
  $('#record-dialog-title').textContent = index ? `Edit ${type === 'experience' ? 'experience' : type === 'education' ? 'education' : 'credential'} ${index}` : `Add ${type === 'experience' ? 'experience' : type === 'education' ? 'education' : 'credential'}`;
  $('#experience-record-fields').hidden = type !== 'experience';
  $('#education-record-fields').hidden = type !== 'education';
  $('#credential-record-fields').hidden = type !== 'credential';
  for (const input of $('#record-form').querySelectorAll('#experience-record-fields input, #experience-record-fields textarea, #experience-record-fields select')) input.disabled = type !== 'experience';
  for (const input of $('#record-form').querySelectorAll('#education-record-fields input, #education-record-fields textarea, #education-record-fields select')) input.disabled = type !== 'education';
  for (const input of $('#record-form').querySelectorAll('#credential-record-fields input, #credential-record-fields textarea, #credential-record-fields select')) input.disabled = type !== 'credential';
  const root = type === 'experience' ? $('#experience-record-fields') : type === 'education' ? $('#education-record-fields') : $('#credential-record-fields');
  if (index) {
    const fields = type === 'credential' ? ['name', 'issuer', 'issue_date', 'expiration_date', 'credential_id', 'credential_url', 'skills'] : type === 'experience' ? ['employer', 'title', 'location', 'client', 'description'] : ['institution', 'degree', 'field'];
    fields.forEach((field) => setRecordValue(root, field, recordFact(type, index, field)?.value));
    for (const prefix of ['start', 'end']) {
      const monthFact = recordFact(type, index, `${prefix}_month`);
      const yearFact = recordFact(type, index, `${prefix}_year`);
      const dateFact = recordFact(type, index, `${prefix}_date`);
      const parts = parseDateParts(dateFact?.value);
      setRecordValue(root, `${prefix}_month`, monthFact?.value || parts.month);
      setRecordValue(root, `${prefix}_year`, yearFact?.value || parts.year);
    }
    const current = recordFact(type, index, 'current');
    const currentControl = root.querySelector('[name="current"]');
    if (currentControl) currentControl.checked = String(current?.value).toLowerCase() === 'true';
  }
  const currentControl = root.querySelector('[name="current"]');
  if (currentControl) currentControl.onchange = () => syncCurrentDateControls(root);
  syncCurrentDateControls(root);
  $('#record-dialog').showModal();
}

async function createApprovedFact(key, label, value) {
  const created = await api('/profile/facts', { method: 'POST', body: JSON.stringify({ key, label, value, sensitivity: 'standard', evidence: [] }) });
  await api(`/profile/facts/${created.id}/approve`, { method: 'POST', body: JSON.stringify({ decision: 'approve', expected_version: created.version }) });
}

async function restoreFact(id) {
  try { await api(`/profile/facts/${id}:restore`, { method: 'POST' }); state.profile = await api('/profile'); render(); toast('Previous value restored as the current version'); } catch (error) { toast(error.message); }
}

function renderSetup() {
  const latest = {};
  for (const fact of state.profile.facts) { if (fact.status !== 'approved' && fact.status !== 'proposed') continue; if (!latest[fact.key] || fact.version > latest[fact.key].version) latest[fact.key] = fact; }
  const form = $('#setup-form'); if (!form) return;
  for (const input of form.elements) if (input.name && !input.name.endsWith('_custom')) input.value = latest[input.name]?.value || '';
  const setChoice = (selectId, customId, value) => {
    const select = $(`#${selectId}`); const custom = $(`#${customId}`); if (!select || !custom) return;
    const option = [...select.options].find((item) => item.value === value);
    if (option) { select.value = value; custom.value = ''; custom.hidden = value !== '__CUSTOM__'; }
    else if (value) { select.value = '__CUSTOM__'; custom.value = value; custom.hidden = false; }
    else { select.value = ''; custom.value = ''; custom.hidden = true; }
  };
  setChoice('middle-name-choice', 'middle-name-custom', latest['identity.middle_name']?.value || '');
  setChoice('pronouns-choice', 'pronouns-custom', latest['demographic.pronouns']?.value || '');
  setChoice('race-choice', 'race-custom', latest['demographic.race']?.value || '');
}

function renderAnswers() {
  const element = $('#learned-answers');
  const active = state.answers.filter((answer) => answer.status === 'approved').slice(0, 20);
  const panel = element.closest('.learned-panel');
  if (panel) panel.hidden = active.length === 0;
  element.innerHTML = active.map((answer) => `<article class="learned-answer" data-answer-id="${esc(answer.id)}"><div class="answer-block answer-question"><span class="answer-label">Question</span><strong>${esc(answer.question_pattern)}</strong><small>Used to recognize similarly worded application questions</small></div><div class="answer-block answer-response"><div><span class="answer-label">Saved answer</span><p>${esc(answer.value)}</p></div><button class="text-btn edit-answer" type="button" data-id="${esc(answer.id)}">Edit</button></div></article>`).join('') || '<div class="empty">New questions answered from the extension will appear here.</div>';
  $$('.edit-answer', element).forEach((button) => { button.onclick = () => editAnswer(button.dataset.id); });
}

function editAnswer(answerId) {
  const answer = state.answers.find((item) => item.id === answerId && item.status === 'approved');
  const card = $(`.learned-answer[data-answer-id="${answerId}"]`);
  if (!answer || !card) return;
  card.innerHTML = `<div class="answer-editor"><label>Question pattern<input class="answer-question-input" value="${esc(answer.question_pattern)}"></label><label>Saved answer<textarea class="answer-value-input" rows="5">${esc(answer.value)}</textarea></label><div class="answer-editor-actions"><button class="secondary cancel-answer" type="button">Cancel</button><button class="primary save-answer" type="button">Save changes</button></div></div>`;
  card.querySelector('.cancel-answer').onclick = () => renderAnswers();
  card.querySelector('.save-answer').onclick = async () => {
    const question = card.querySelector('.answer-question-input').value.trim();
    const value = card.querySelector('.answer-value-input').value.trim();
    if (!question || !value) { toast('Question and answer are required'); return; }
    const button = card.querySelector('.save-answer'); button.disabled = true;
    try {
      await api(`/answers/${encodeURIComponent(answerId)}`, { method: 'PUT', body: JSON.stringify({ question_pattern: question, value }) });
      state.answers = await api('/answers'); renderAnswers(); toast('Reusable answer updated');
    } catch (error) { toast(error.message); button.disabled = false; }
  };
  card.querySelector('.answer-question-input').focus();
}

function renderDocuments() {
  const pills = state.documents.map((document) => `<span class="document-pill"><b>✓</b> ${esc(document.filename)} · ${document.character_count} chars</span>`).join('');
  if ($('#document-list')) $('#document-list').innerHTML = pills;
}

function renderJobs(jobs) {
  const element = $('#jobs-list'); element.className = 'cards';
  element.innerHTML = jobs.map((job) => `<article class="job-card"><div><h3>${esc(job.title)}</h3><div class="meta">${esc(job.employer)} · ${esc(job.location)} · ${esc(job.work_model)}</div><div class="chips">${job.skills.map((skill) => `<span class="chip">${esc(skill)}</span>`).join('')}</div><div class="match-details"><b>${job.match.matched_skills.length} evidence matches</b> · ${job.match.missing_skills.length ? `Gaps: ${esc(job.match.missing_skills.join(', '))}` : 'No listed skill gaps'}<br>${esc(job.match.explanation)}</div></div><div class="job-actions"><div class="big-score"><strong>${job.match.score}</strong><small>FIT SCORE</small></div><button class="primary queue-job" data-id="${job.id}">Authorize & queue</button></div></article>`).join('') || '<div class="empty">No approved-source jobs match that search.</div>';
  $$('.queue-job', element).forEach((button) => { button.onclick = () => queueJob(button.dataset.id); });
}

function renderQueue() {
  const element = $('#queue-list'); element.className = 'cards';
  const byId = Object.fromEntries(state.jobs.map((job) => [job.id, job]));
  element.innerHTML = state.queue.map((item) => { const job = byId[item.job_id] || { title: 'Job', employer: 'Unknown' }; return `<article class="queue-card"><div><h3>${esc(job.title)}</h3><div class="meta">${esc(job.employer)} · ${esc(item.status.replaceAll('_', ' '))}</div></div><div><span class="badge">${item.authorized ? 'assist authorized' : 'saved only'}</span> <button class="secondary preflight" data-id="${item.id}">Run preflight</button></div></article>`; }).join('') || '<div class="empty">Your queue is empty. Authorize a matched role to add it.</div>';
  $$('.preflight', element).forEach((button) => { button.onclick = () => preflight(button.dataset.id); });
}

async function loadAgentRuns() {
  try {
    const traces = await api('/traces?limit=8');
    const element = $('#agent-runs');
    element.className = 'agent-run-list';
    element.innerHTML = traces.map((trace) => `<article class="agent-run"><div><strong>${esc(trace.agents.join(' -> '))}</strong><small>${esc(trace.trace_id)} Â· ${new Date(trace.created_at).toLocaleString()}</small></div><span class="agent-run-status ${trace.status === 'completed' ? 'complete' : ''}">${esc(trace.status)} Â· ${trace.model_used ? 'model fallback used' : trace.model_available ? 'model available; deterministic mapping' : 'deterministic path'}</span></article>`).join('') || '<div class="empty">Agent runs will appear after the extension resolves a page.</div>';
  } catch { /* Agent observability is secondary to the profile UI. */ }
}

async function loadAudit() {
  try { const rows = await api('/audit?limit=50'); const element = $('#audit-list'); element.className = 'timeline'; element.innerHTML = rows.map((row) => `<div class="timeline-item"><strong>${esc(row.event_type.replaceAll('.', ' · '))}</strong><p>${esc(row.resource_type)} · ${new Date(row.created_at).toLocaleString()}</p></div>`).join('') || '<div class="empty">Activity will appear here.</div>'; } catch { /* Audit is secondary to the profile UI. */ }
}

async function activateResumeProfile() {
  return api('/profile/facts:approve-all', { method: 'POST' });
}

async function queueJob(id) {
  try { await api('/application-queue', { method: 'POST', body: JSON.stringify({ job_id: id, authorized: true }) }); state.queue = await api('/application-queue'); renderQueue(); $('#queue-count').textContent = state.queue.filter((item) => item.authorized).length; toast('Authorized for assisted fill — submission remains locked'); } catch (error) { toast(error.message); }
}

async function preflight(id) {
  try { const result = await api(`/application-queue/${id}:preflight`, { method: 'POST' }); toast(result.allowed_to_open_and_fill ? 'Ready for supervised browser assist' : 'Review required before browser assist'); } catch (error) { toast(error.message); }
}

$$('.nav').forEach((button) => { button.onclick = () => go(button.dataset.view); });
$$('[data-go]').forEach((button) => { button.onclick = () => go(button.dataset.go); });
$('.brand').onclick = (event) => { event.preventDefault(); go('overview'); };
$('#job-search').oninput = (event) => { const query = event.target.value.toLowerCase(); renderJobs(state.jobs.filter((job) => `${job.title} ${job.employer} ${job.description} ${job.skills.join(' ')}`.toLowerCase().includes(query))); };
$('#active-profile-select').onchange = async (event) => {
  const version = Number(event.target.value);
  if (!version) return;
  event.target.disabled = true;
  try {
    await api(`/profile/versions/${version}/select`, { method: 'POST' });
    [state.profile, state.profileVersions, state.jobs] = await Promise.all([api('/profile'), api('/profile/versions'), api('/jobs')]);
    render();
    toast(`Profile version ${version} is now active for the extension`);
  } catch (error) {
    toast(error.message);
    renderProfileSelector();
  } finally {
    event.target.disabled = false;
  }
};
$('#fact-form').onsubmit = async (event) => { event.preventDefault(); if (event.submitter?.value === 'cancel') { event.target.reset(); $('#fact-dialog').close(); return; } const formData = new FormData(event.target); try { const created = await api('/profile/facts', { method: 'POST', body: JSON.stringify({ key: formData.get('key'), label: formData.get('label'), value: formData.get('value'), sensitivity: formData.get('sensitivity'), evidence: [] }) }); await api(`/profile/facts/${created.id}/approve`, { method: 'POST', body: JSON.stringify({ decision: 'approve', expected_version: created.version }) }); $('#fact-dialog').close(); event.target.reset(); state.profile = await api('/profile'); render(); toast('Profile item added'); } catch (error) { toast(error.message); } };
$('#edit-form').onsubmit = async (event) => { event.preventDefault(); if (event.submitter?.value === 'cancel') { event.target.reset(); $('#edit-dialog').close(); return; } const formData = new FormData(event.target); try { await api(`/profile/facts/${formData.get('id')}`, { method: 'PUT', body: JSON.stringify({ value: formData.get('value') }) }); $('#edit-dialog').close(); state.profile = await api('/profile'); render(); toast('Profile updated — the previous version remains in history'); } catch (error) { toast(error.message); } };

async function saveRecordField(type, index, field, label, value) {
  const cleaned = String(value || '').trim();
  if (!cleaned) return;
  const existing = recordFact(type, index, field);
  if (existing) {
    await api(`/profile/facts/${existing.id}`, { method: 'PUT', body: JSON.stringify({ value: cleaned }) });
  } else {
    await createApprovedFact(`${type}.${index}.${field}`, `${type === 'experience' ? 'Experience' : type === 'education' ? 'Education' : 'Certification'} ${index} - ${label}`, cleaned);
  }
}

$('#record-form').onsubmit = async (event) => {
  event.preventDefault();
  if (event.submitter?.value === 'cancel') { event.target.reset(); $('#record-dialog').close(); return; }
  const form = event.target;
  const formData = new FormData(form);
  const type = String(formData.get('record_type'));
  const index = Number(formData.get('record_index')) || nextRecordIndex(type);
  const root = type === 'experience' ? $('#experience-record-fields') : type === 'education' ? $('#education-record-fields') : $('#credential-record-fields');
  const value = (name) => String(root.querySelector(`[name="${name}"]`)?.value || '').trim();
  const current = Boolean(root.querySelector('[name="current"]')?.checked);
  const definitions = type === 'experience'
    ? [['employer', 'Company'], ['title', 'Role'], ['location', 'Location'], ['client', 'Client'], ['description', 'Responsibilities']]
    : type === 'education'
      ? [['institution', 'Institution'], ['degree', 'Degree'], ['field', 'Field of study']]
      : [['name', 'Certification name'], ['issuer', 'Issuer'], ['issue_date', 'Issue date'], ['expiration_date', 'Expiration date'], ['credential_id', 'Credential ID'], ['credential_url', 'Credential URL'], ['skills', 'Related skills']];
  try {
    for (const [field, label] of definitions) await saveRecordField(type === 'credential' ? 'certification' : type, index, field, label, value(field));
    if (type !== 'credential') {
      const startMonth = value('start_month'); const startYear = value('start_year');
      const endMonth = value('end_month'); const endYear = value('end_year');
      const startDate = [startMonth, startYear].filter(Boolean).join(' ');
      const endDate = current ? 'Present' : [endMonth, endYear].filter(Boolean).join(' ');
      await saveRecordField(type, index, 'start_date', 'Start date', startDate);
      await saveRecordField(type, index, 'end_date', 'End date', endDate);
      if (startMonth) await saveRecordField(type, index, 'start_month', 'Start month', startMonth);
      if (startYear) await saveRecordField(type, index, 'start_year', 'Start year', startYear);
      if (!current && endMonth) await saveRecordField(type, index, 'end_month', 'End month', endMonth);
      if (!current && endYear) await saveRecordField(type, index, 'end_year', 'End year', endYear);
      await saveRecordField(type, index, 'current', type === 'experience' ? 'Current role' : 'Currently enrolled', current ? 'true' : 'false');
    }
    $('#record-dialog').close(); state.profile = await api('/profile'); render(); toast(`${type === 'experience' ? 'Experience' : type === 'education' ? 'Education' : 'Certification'} saved`);
  } catch (error) { toast(error.message); }
};
const setupLabels = {'identity.middle_name': 'Middle name', 'address.line1': 'Address line 1', 'address.line2': 'Address line 2', 'location.postal_code': 'Postal / ZIP code', 'immigration.status': 'Immigration status', 'immigration.i140_approved': 'I-140 approved', 'work_authorization.us': 'Authorized to work in the U.S.', 'sponsorship.required': 'Sponsorship required now or later', 'relocation.open': 'Open to relocation', 'employment.history_complete': 'Work history complete for employer checks', 'employment.government': 'Government, military, or state-owned employment', 'export_control.us_person': 'U.S. person status', 'export_control.embargoed_country': 'Citizen of an export-controlled country', 'demographic.gender': 'Gender', 'demographic.pronouns': 'Pronouns', 'demographic.lgbtq': 'LGBTQ+ community', 'demographic.race': 'Race / ethnicity', 'demographic.veteran_status': 'Veteran status', 'demographic.disability_status': 'Disability status'};
const choiceBindings = [['middle-name-choice', 'middle-name-custom'], ['pronouns-choice', 'pronouns-custom'], ['race-choice', 'race-custom']];
choiceBindings.forEach(([selectId, inputId]) => { const select = $(`#${selectId}`); const input = $(`#${inputId}`); if (select && input) select.onchange = () => { input.hidden = select.value !== '__CUSTOM__'; if (input.hidden) input.value = ''; else input.focus(); }; });
$('#setup-form').onsubmit = async (event) => {
  event.preventDefault();
  const formData = new FormData(event.target);
  const customFor = { 'identity.middle_name': 'identity.middle_name_custom', 'demographic.pronouns': 'demographic.pronouns_custom', 'demographic.race': 'demographic.race_custom' };
  const items = [];
  for (const [key, rawValue] of formData.entries()) {
    if (key.endsWith('_custom') || !setupKeys.has(key)) continue;
    let value = String(rawValue).trim();
    if (value === '__CUSTOM__') value = String(formData.get(customFor[key]) || '').trim();
    if (!value || value === '__EMPTY__') continue;
    items.push({ key, label: setupLabels[key], value, sensitivity: 'sensitive', evidence: [] });
  }
  try { await api('/profile/setup', { method: 'POST', body: JSON.stringify(items) }); state.profile = await api('/profile'); render(); toast(`${items.length} application preferences saved`); } catch (error) { toast(error.message); }
};
$('#export-data').onclick = async () => { try { const data = await api('/exports', { method: 'POST' }); const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }); const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = 'nextrole-export.json'; link.click(); URL.revokeObjectURL(link.href); toast('Private export created'); } catch (error) { toast(error.message); } };

function setUploadProgress(title, detail, error = false) {
  const progress = $('#upload-progress');
  if (!progress) return;
  progress.hidden = false;
  progress.classList.toggle('error', error);
  $('#upload-progress-title').textContent = title;
  $('#upload-progress-detail').textContent = detail;
}

$('#resume-file').onchange = async (event) => {
  const file = event.target.files?.[0]; if (!file) return;
  const form = new FormData(); form.append('file', file);
  const label = $('.upload-button');
  const input = event.target;
  label.classList.add('loading-upload');
  label.setAttribute('aria-disabled', 'true');
  input.disabled = true;
  setUploadProgress('Uploading resume', `${file.name} is being sent securely for extraction.`);
  try {
    setUploadProgress('Reading resume', 'Extracting text and checking the document format.');
    const token = localStorage.getItem(authTokenStorageKey);
    const response = await fetch('/v1/documents/upload-file', { method: 'POST', headers: { 'X-User-ID': userId, ...(token ? { Authorization: `Bearer ${token}` } : {}) }, body: form });
    let data;
    try { data = await response.json(); } catch { throw new Error(`Resume parsing failed (HTTP ${response.status}).`); }
    if (!response.ok) throw new Error(data.error?.message || data.detail || 'Resume parsing failed');
    setUploadProgress('Validating profile', 'Checking company, client, role, dates, education, and responsibilities.');
    const activated = await activateResumeProfile();
    [state.profile, state.profileVersions, state.documents, state.answers] = await Promise.all([api('/profile'), api('/profile/versions'), api('/documents'), api('/answers')]);
    render();
    $('#upload-progress').hidden = true;
    toast(data.no_change ? 'Resume unchanged — existing profile reused' : `${activated.approved} resume facts activated automatically; review them below`);
  } catch (error) {
    const message = error instanceof Error ? error.message : 'Resume parsing failed';
    setUploadProgress('Resume parsing failed', message, true);
    toast(message);
  } finally {
    label.classList.remove('loading-upload');
    label.removeAttribute('aria-disabled');
    input.disabled = false;
    input.value = '';
  }
};

async function loadLocalUsers() {
  const select = $('#existing-user');
  if (!select) return;
  try {
    const users = await fetch('/v1/auth/local-users').then(async (response) => { const data = await response.json(); if (!response.ok) throw new Error(data.error?.message || data.detail || 'Could not load workspaces'); return data; });
    select.innerHTML = users.map((user) => `<option value="${esc(user.id)}">${esc(user.display_name)} · workspace ${esc(user.id.slice(-8))}${user.id === userId ? ' (current)' : ''}</option>`).join('') || '<option value="">No local workspaces yet</option>';
    select.value = userId;
  } catch (error) { select.innerHTML = `<option value="">${esc(error.message === 'Not Found' ? 'Workspace API unavailable — restart the NextRole API' : error.message)}</option>`; }
}

async function switchLocalUser(nextUserId) {
  if (!nextUserId) return;
  userId = nextUserId;
  localStorage.removeItem(authTokenStorageKey);
  localStorage.setItem(userStorageKey, userId);
  window.dispatchEvent(new CustomEvent('nextrole-user-changed', { detail: { userId } }));
  $('#user-dialog').close();
  await load();
  go('profile');
  toast('Workspace switched. The extension will use this profile.');
}

async function deleteWorkspace() {
  const selected = $('#existing-user')?.value;
  if (!selected) { toast('Choose a workspace to delete.'); return; }
  const option = $('#existing-user').selectedOptions[0];
  const displayName = option?.textContent?.replace(/\s+·\s+workspace.*$/, '').replace(/\s+\(current\)$/, '').trim() || selected;
  if (!window.confirm(`Delete workspace "${displayName}"? This permanently removes its resumes, profile facts, answers, application data, and traces.`)) return;
  const button = $('#delete-workspace');
  button.disabled = true;
  try {
    const token = selected === userId ? localStorage.getItem(authTokenStorageKey) : null;
    const response = await fetch('/v1/deletion-requests', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-User-ID': selected, ...(token ? { Authorization: `Bearer ${token}` } : {}) } });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error?.message || data.detail || 'Workspace deletion failed');
    const usersResponse = await fetch('/v1/auth/local-users');
    const users = await usersResponse.json();
    if (!usersResponse.ok) throw new Error(users.error?.message || users.detail || 'Could not reload workspaces');
    if (selected === userId) {
      if (users.length) {
        await switchLocalUser(users[0].id);
      } else {
        const createdResponse = await fetch('/v1/auth/register', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ display_name: 'New workspace' }) });
        const created = await createdResponse.json();
        if (!createdResponse.ok) throw new Error(created.error?.message || created.detail || 'Could not create a replacement workspace');
        userId = created.id;
        localStorage.removeItem(authTokenStorageKey);
        localStorage.setItem(userStorageKey, userId);
        window.dispatchEvent(new CustomEvent('nextrole-user-changed', { detail: { userId } }));
        $('#user-dialog').close();
        await load();
        go('profile');
      }
      toast('Workspace deleted. A clean workspace is ready.');
    } else {
      await loadLocalUsers();
      toast('Workspace deleted. Its data and uploaded resumes were removed.');
    }
  } catch (error) {
    toast(error.message);
  } finally {
    button.disabled = false;
  }
}

$('#register-user').onclick = () => { loadLocalUsers(); $('#sign-out').hidden = !localStorage.getItem(authTokenStorageKey); $('#user-dialog').showModal(); };
$('#open-login').onclick = () => { $('#user-dialog').close(); $('#login-dialog').showModal(); };
$('#sign-out').onclick = () => { localStorage.removeItem(authTokenStorageKey); window.dispatchEvent(new CustomEvent('nextrole-user-changed', { detail: { userId } })); $('#user-dialog').close(); toast('Signed out. The local workspace remains available for development.'); };
$('#use-existing-user').onclick = () => switchLocalUser($('#existing-user').value);
$('#delete-workspace').onclick = deleteWorkspace;
$('#user-form').onsubmit = async (event) => { event.preventDefault(); if (event.submitter?.value === 'cancel') { event.target.reset(); $('#user-dialog').close(); return; } const form = new FormData(event.target); const displayName = form.get('display_name'); const username = String(form.get('username') || '').trim(); const password = String(form.get('password') || ''); if (!String(displayName || '').trim()) { toast('Enter a display name to create a workspace, or choose an existing workspace.'); return; } try { const response = await fetch('/v1/auth/register', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ display_name: displayName, ...(username ? { username } : {}), ...(password ? { password } : {}) }) }); const data = await response.json(); if (!response.ok) throw new Error(data.error?.message || data.detail || 'Registration failed'); userId = data.id; localStorage.setItem(userStorageKey, userId); if (data.access_token) localStorage.setItem(authTokenStorageKey, data.access_token); else localStorage.removeItem(authTokenStorageKey); window.dispatchEvent(new CustomEvent('nextrole-user-changed', { detail: { userId } })); $('#user-dialog').close(); event.target.reset(); await load(); go('profile'); toast(data.access_token ? 'Account created and securely signed in.' : 'Workspace created. Resume facts activate automatically after upload.'); } catch (error) { toast(error.message); } };
$('#login-form').onsubmit = async (event) => { event.preventDefault(); if (event.submitter?.value === 'cancel') { event.target.reset(); $('#login-dialog').close(); return; } const form = new FormData(event.target); try { const response = await fetch('/v1/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username: form.get('username'), password: form.get('password') }) }); const data = await response.json(); if (!response.ok) throw new Error(data.error?.message || data.detail || 'Sign-in failed'); userId = data.id; localStorage.setItem(userStorageKey, userId); localStorage.setItem(authTokenStorageKey, data.access_token); window.dispatchEvent(new CustomEvent('nextrole-user-changed', { detail: { userId } })); $('#login-dialog').close(); event.target.reset(); await load(); go('profile'); toast('Signed in. The extension is linked to this profile.'); } catch (error) { toast(error.message); } };

go((location.hash || '#overview').slice(1));
load();
