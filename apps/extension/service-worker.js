const API='http://127.0.0.1:8010/v1';
chrome.runtime.onInstalled.addListener(()=>chrome.sidePanel.setPanelBehavior({openPanelOnActionClick:true}));
async function api(path,options={}){const response=await fetch(API+path,{...options,headers:{'Content-Type':'application/json','X-User-ID':'demo-user',...(options.headers||{})}});const data=await response.json();if(!response.ok){const detail=Array.isArray(data.detail)?data.detail.map(item=>`${item.loc?.slice(-1)?.[0]||'field'}: ${item.msg}`).join('; '):data.detail;throw new Error(data.error?.message||(typeof detail==='string'?detail:`API ${response.status}`))}return data}
async function ensureScript(tabId){await chrome.scripting.executeScript({target:{tabId,allFrames:false},files:['content-script.js']})}
function idem(prefix){return `${prefix}-${crypto.randomUUID()}`}
async function scanAndResolve(tabId,expectedOrigin,existingSessionId=null){
  const tab=await chrome.tabs.get(tabId);if(expectedOrigin&&(!tab.url||!tab.url.startsWith(expectedOrigin)))throw new Error('Active tab origin changed');
  await ensureScript(tabId);
  const profile=await api('/profile'),approved=profile.facts.filter(fact=>fact.status==='approved'),keys=new Set(approved.map(fact=>fact.key));
  const indexes=(prefix,suffixes)=>new Set(approved.map(fact=>fact.key.match(new RegExp(`^${prefix}\\.(\\d+)\\.(?:${suffixes.join('|')})$`))?.[1]).filter(Boolean)).size;
  const preparation=await chrome.tabs.sendMessage(tabId,{type:'PREPARE_PAGE',requirements:{experience:indexes('experience',['employer','title']),education:indexes('education',['institution','degree']),website:keys.has('links.website')?1:0}}).catch(()=>null);
  const scan=await chrome.tabs.sendMessage(tabId,{type:'SCAN_PAGE',expectedOrigin,scanNonce:crypto.randomUUID()});if(!scan?.ok)throw new Error(scan?.error||'Page scanner unavailable');
  const sessionId=existingSessionId||(await api('/application-sessions',{method:'POST',headers:{'Idempotency-Key':idem('session')},body:JSON.stringify({origin:scan.data.page.origin,job_title:scan.data.page.job_title,employer:scan.data.page.employer})})).id;
  const resolved=await api(`/application-sessions/${sessionId}/pages:resolve`,{method:'POST',headers:{'Idempotency-Key':idem('resolve')},body:JSON.stringify(scan.data)});resolved.repeater_pending=Boolean(preparation?.pending);return resolved;
}
async function hydratePlan(plan){
  const executablePlan=structuredClone(plan);
  for(const action of executablePlan.actions.filter(item=>item.action_type==='attach_file')){
    const fileResponse=await fetch(`${API}/documents/${encodeURIComponent(action.value)}/content`,{headers:{'X-User-ID':'demo-user'}});
    if(!fileResponse.ok){const error=await fileResponse.json().catch(()=>null);throw new Error(error?.error?.message||'Approved resume could not be loaded')}
    const bytes=new Uint8Array(await fileResponse.arrayBuffer());let binary='';for(let offset=0;offset<bytes.length;offset+=32768)binary+=String.fromCharCode(...bytes.subarray(offset,offset+32768));
    const disposition=fileResponse.headers.get('content-disposition')||'';const filenameMatch=disposition.match(/filename\*?=(?:UTF-8''|\")?([^";]+)/i);
    action.file_payload={filename:decodeURIComponent((filenameMatch?.[1]||'resume').replace(/"/g,'')),media_type:fileResponse.headers.get('content-type')||'application/octet-stream',base64:btoa(binary)};
  }
  return executablePlan;
}
function actionSignature(action){return JSON.stringify([action.field_id,action.action_type,action.value])}
async function executeStablePlan(tabId,plan,maxAttempts=4){
  const executable=await hydratePlan(plan),pending=new Map(executable.actions.map(action=>[action.action_id,action])),outcomes=new Map(),attempts=[];
  for(let strategy=0;strategy<maxAttempts&&pending.size;strategy++){
    const attemptPlan={...executable,actions:[...pending.values()]};
    const execution=await chrome.tabs.sendMessage(tabId,{type:'EXECUTE_PLAN',plan:attemptPlan,strategy});if(!execution?.ok)throw new Error(execution?.error||'Executor failed');
    for(const result of execution.data.results){outcomes.set(result.action_id,result);if(result.status==='filled')pending.delete(result.action_id)}
    attempts.push({attempt:strategy+1,filled:execution.data.results.filter(item=>item.status==='filled').length,issues:execution.data.results.filter(item=>item.status!=='filled').length});
    if(pending.size)await new Promise(resolve=>setTimeout(resolve,250));
  }
  const results=[...outcomes.values()];
  await api(`/fill-plans/${plan.id}/results`,{method:'POST',body:JSON.stringify({plan_hash:plan.plan_hash,idempotency_key:idem('results'),results})});
  return{results,attempts};
}
async function runAgenticFill(tabId,initialPlan,maxAttempts=4){
  let plan=initialPlan,repair=null,lastResults=[];const attempts=[],completed=new Set(),exhausted=new Set(),sessionId=initialPlan.session_id;
  const tab=await chrome.tabs.get(tabId),origin=new URL(tab.url).origin;
  // Discovery waves pick up conditional/lazy fields. A completed field/value is
  // immutable for this user-initiated run and is never replayed by a later scan.
  for(let wave=0;wave<12;wave++){
    const actions=plan.actions.filter(action=>!completed.has(actionSignature(action))&&!exhausted.has(actionSignature(action)));
    if(actions.length){
      await ensureScript(tabId);const execution=await executeStablePlan(tabId,{...plan,actions},maxAttempts);lastResults=execution.results;attempts.push(...execution.attempts.map(item=>({...item,wave:wave+1})));
      for(const action of actions){const result=lastResults.find(item=>item.action_id===action.action_id);(result?.status==='filled'?completed:exhausted).add(actionSignature(action))}
    }
    await chrome.tabs.sendMessage(tabId,{type:'FINALIZE_REPEATERS'}).catch(()=>null);await new Promise(resolve=>setTimeout(resolve,350));repair=await scanAndResolve(tabId,origin,sessionId);plan=repair.fill_plan;
    const unseen=plan.actions.some(action=>!completed.has(actionSignature(action))&&!exhausted.has(actionSignature(action)));
    if(!unseen&&!repair.repeater_pending)break;
  }
  return{results:lastResults,repair,attempts,attempt_count:attempts.length,max_attempts:maxAttempts,completed_count:completed.size,failure_details:lastResults.filter(item=>item.status!=='filled').map(item=>({field_id:item.field_id,error_code:item.error_code||'EXT_UNKNOWN',validation_message:item.validation_message||null}))};
}
chrome.runtime.onMessage.addListener((message,_sender,sendResponse)=>{(async()=>{try{
  if(message.type==='SCAN_AND_RESOLVE'){
    const result=await scanAndResolve(message.tabId,message.expectedOrigin);
    sendResponse({ok:true,data:result});return;
  }
  if(message.type==='RESOLVE_INTERRUPT'){
    const result=await api(`/interrupts/${encodeURIComponent(message.interruptId)}:resume`,{method:'POST',body:JSON.stringify({decision:'answer',value:message.value,storage_scope:'global',expected_version:message.expectedVersion})});sendResponse({ok:true,data:result});return;
  }
  if(message.type==='EXECUTE_PLAN'){
    const result=await runAgenticFill(message.tabId,message.plan,4);sendResponse({ok:true,data:result});return;
  }
  sendResponse({ok:false,error:'Unknown message'});
}catch(error){sendResponse({ok:false,error:error.message})}})();return true});
