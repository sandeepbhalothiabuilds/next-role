const $=selector=>document.querySelector(selector);
let current=null;

async function activeTab(){const [tab]=await chrome.tabs.query({active:true,currentWindow:true});return tab}
function safeOrigin(url){try{return url?new URL(url).origin:null}catch{return null}}
function safe(value){const node=document.createElement('div');node.textContent=value;return node.innerHTML}
function showMessage(message,type='error'){const box=$('#message-box');box.textContent=message;box.className=`message-box ${type==='success'?'success':''}`;box.hidden=false}
function clearMessage(){$('#message-box').hidden=true}
function setState(name){$('#intro').hidden=name!=='intro';$('#results').hidden=name!=='results';$('#status').hidden=name!=='status'}

async function ensureOriginPermission(origin){
  if(!origin||!/^https?:\/\//.test(origin))throw new Error('Open an HTTP(S) application page before scanning.');
  const origins=[`${origin}/*`];
  if(await chrome.permissions.contains({origins}))return;
  const granted=await chrome.permissions.request({origins});
  if(!granted)throw new Error(`Permission to scan ${origin} was not granted.`);
}

async function refreshOrigin(){
  const tab=await activeTab();
  const origin=safeOrigin(tab?.url);
  $('#origin').textContent=origin&&origin!=='null'?origin:'Open an HTTP(S) application page';
  return tab;
}

function render(result){
  clearMessage();current=result;
  $('#ready-count').textContent=result.fill_plan.actions.length;
  $('#review-count').textContent=result.interrupts.length;
  $('#field-list').innerHTML=[
    ...result.fill_plan.actions.map(action=>`<div class="field"><span class="state">✓</span><div><strong>${safe(action.target.accessible_name)}</strong><small>Approved evidence · ${Math.round(action.confidence*100)}% confidence</small></div></div>`),
    ...result.interrupts.map(interrupt=>{const candidateSensitive=interrupt.type==='sensitive_answer'&&!/legal acknowledgement|consent|certif|signature/i.test(interrupt.reason);const answerable=['missing_fact','option_ambiguity'].includes(interrupt.type)||candidateSensitive;const input=interrupt.options?.length?`<select class="interrupt-value">${interrupt.options.filter(option=>!option.disabled).map(option=>`<option value="${safe(option.key)}">${safe(option.label)}</option>`).join('')}</select>`:`<input class="interrupt-value" placeholder="Enter your answer">`;return`<div class="field interrupt" data-interrupt-id="${safe(interrupt.id)}" data-version="${interrupt.version}"><span class="state">!</span><div><strong>${safe(interrupt.question)}</strong><small>${safe(interrupt.reason)}</small>${answerable?`<div class="answer-row">${input}<button class="remember-answer">Save & remember</button></div>`:'<small class="manual-note">Complete this acknowledgement manually on the application.</small>'}</div></div>`}),
  ].join('');
  $('#fill').disabled=!result.fill_plan.actions.length;
  setState('results');
}

async function rememberAnswer(button){const field=button.closest('[data-interrupt-id]'),input=field.querySelector('.interrupt-value'),value=input?.value?.trim();if(!value){showMessage('Enter or select an answer first.');return}button.disabled=true;try{const response=await chrome.runtime.sendMessage({type:'RESOLVE_INTERRUPT',interruptId:field.dataset.interruptId,expectedVersion:Number(field.dataset.version),value});if(!response?.ok)throw new Error(response?.error||'Could not save answer');showMessage('Answer saved to your reusable profile. Rescanning…','success');await scan()}catch(error){showMessage(error.message)}finally{button.disabled=false}}

async function scan(){
  clearMessage();setState('status');$('#status-title').textContent='Scanning page…';
  try{
    const tab=await refreshOrigin();
    if(!tab?.id)throw new Error('No active browser tab was found.');
    const expectedOrigin=safeOrigin(tab.url);
    await ensureOriginPermission(expectedOrigin);
    const response=await chrome.runtime.sendMessage({type:'SCAN_AND_RESOLVE',tabId:tab.id,expectedOrigin});
    if(!response?.ok)throw new Error(response?.error||'Scan failed');
    render(response.data);
  }catch(error){setState('intro');showMessage(error.message)}
}

async function fill(){
  clearMessage();setState('status');$('#status-title').textContent='Filling approved fields…';
  $('#status-copy').textContent='Each target is re-checked and read back. The page remains visible.';
  try{
    const tab=await activeTab();
    const response=await chrome.runtime.sendMessage({type:'EXECUTE_PLAN',tabId:tab.id,plan:current.fill_plan});
    if(!response?.ok)throw new Error(response?.error||'Fill failed');
    const failures=response.data.results.filter(result=>result.status!=='filled').length;
    if(response.data.repair){render(response.data.repair);const remaining=response.data.repair.fill_plan.actions.length,questions=response.data.repair.interrupts.length,passes=response.data.attempt_count||1,issue=response.data.failure_details?.[0]?.error_code;showMessage(remaining?`${passes} bounded interaction attempt(s) completed; ${remaining} field(s) failed final read-back${issue?` (${issue})`:''}.`:`Verified after ${passes} interaction attempt(s). ${questions} question(s) still need you.`,remaining?'error':'success')}
    else{setState('results');showMessage(failures?`${failures} field(s) need manual review.`:'Approved fields filled and verified. Review the page before continuing.','success')}
  }catch(error){setState('results');showMessage(error.message)}
}

$('#scan').onclick=scan;
$('#rescan').onclick=scan;
$('#fill').onclick=fill;
$('#field-list').onclick=event=>{const button=event.target.closest('.remember-answer');if(button)rememberAnswer(button)};
$('#open-app').onclick=()=>chrome.tabs.create({url:'http://127.0.0.1:8010'});
refreshOrigin();
