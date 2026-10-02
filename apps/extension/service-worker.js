const API='http://127.0.0.1:8010/v1',DEFAULT_USER_ID='demo-user',USER_STORAGE_KEY='nextrole-user-id',AUTH_TOKEN_KEY='nextrole-auth-token',IDENTITY_LINKED_KEY='nextrole-identity-linked';
chrome.runtime.onInstalled.addListener(()=>chrome.sidePanel.setPanelBehavior({openPanelOnActionClick:true}));
async function getUserId(){const stored=await chrome.storage.local.get(USER_STORAGE_KEY);return stored[USER_STORAGE_KEY]||DEFAULT_USER_ID}
async function getAuthToken(){const stored=await chrome.storage.local.get(AUTH_TOKEN_KEY);return stored[AUTH_TOKEN_KEY]||null}
async function setIdentity(userId,token=null){if(typeof userId==='string'&&/^[A-Za-z0-9_-]{3,120}$/.test(userId)){const values={[USER_STORAGE_KEY]:userId,[IDENTITY_LINKED_KEY]:true};if(typeof token==='string'&&token)values[AUTH_TOKEN_KEY]=token;else values[AUTH_TOKEN_KEY]=null;await chrome.storage.local.set(values)}}
async function identityLinked(){const stored=await chrome.storage.local.get(IDENTITY_LINKED_KEY);return stored[IDENTITY_LINKED_KEY]===true}
async function syncDashboardIdentity({force=false}={}){
  // The dashboard bridge sends changes immediately. Do not scan every open
  // dashboard tab on each request: an older tab can belong to another local
  // workspace and silently undo the user's deliberate selection.
  if(!force&&await identityLinked())return getUserId();
  const tabs=await chrome.tabs.query({url:['http://127.0.0.1:8010/*','http://localhost:8010/*']}).catch(()=>[]);
  for(const tab of tabs){
    if(!tab.id)continue;
    try{
      const response=await chrome.tabs.sendMessage(tab.id,{type:'GET_DASHBOARD_USER'});
      if(response?.userId){await setIdentity(response.userId,response.token);return response.userId}
    }catch{
      try{await chrome.scripting.executeScript({target:{tabId:tab.id,allFrames:false},files:['dashboard-bridge.js']});const response=await chrome.tabs.sendMessage(tab.id,{type:'GET_DASHBOARD_USER'});if(response?.userId){await setIdentity(response.userId,response.token);return response.userId}}catch{}
    }
  }
  return getUserId();
}
async function api(path,options={}){const userId=await getUserId(),token=await getAuthToken();const response=await fetch(API+path,{...options,headers:{'Content-Type':'application/json','X-User-ID':userId,...(token?{'Authorization':`Bearer ${token}`}:{ }),...(options.headers||{})}});const data=await response.json();if(!response.ok){const detail=Array.isArray(data.detail)?data.detail.map(item=>`${item.loc?.slice(-1)?.[0]||'field'}: ${item.msg}`).join('; '):data.detail;throw new Error(data.error?.message||(typeof detail==='string'?detail:`API ${response.status}`))}return data}
async function ensureScript(tabId){await chrome.scripting.executeScript({target:{tabId,allFrames:false},files:['content-script.js']})}
function idem(prefix){return `${prefix}-${crypto.randomUUID()}`}
async function scanAndResolve(tabId,expectedOrigin,existingSessionId=null,{prepare=true}={}){
  const tab=await chrome.tabs.get(tabId);if(expectedOrigin&&(!tab.url||!tab.url.startsWith(expectedOrigin)))throw new Error('Active tab origin changed');
  await syncDashboardIdentity();
  if(!await identityLinked())throw new Error('NextRole profile is not linked. Open the dashboard and select a local workspace first.');
  await ensureScript(tabId);
  let preparation=null;
  if(prepare){
    const profile=await api('/profile'),approved=profile.facts.filter(fact=>fact.status==='approved'),keys=new Set(approved.map(fact=>fact.key));
    const indexes=(prefix,suffixes)=>new Set(approved.map(fact=>fact.key.match(new RegExp(`^${prefix}\\.(\\d+)\\.(?:${suffixes.join('|')})$`))?.[1]).filter(Boolean)).size;
    preparation=await chrome.tabs.sendMessage(tabId,{type:'PREPARE_PAGE',requirements:{experience:indexes('experience',['employer','title']),education:indexes('education',['institution','degree']),website:keys.has('links.website')?1:0}}).catch(()=>null);
  }
  const scan=await chrome.tabs.sendMessage(tabId,{type:'SCAN_PAGE',expectedOrigin,scanNonce:crypto.randomUUID()});if(!scan?.ok)throw new Error(scan?.error||'Page scanner unavailable');
  const sessionId=existingSessionId||(await api('/application-sessions',{method:'POST',headers:{'Idempotency-Key':idem('session')},body:JSON.stringify({origin:scan.data.page.origin,job_title:scan.data.page.job_title,employer:scan.data.page.employer})})).id;
  const resolved=await api(`/application-sessions/${sessionId}/pages:resolve`,{method:'POST',headers:{'Idempotency-Key':idem('resolve')},body:JSON.stringify(scan.data)});resolved.repeater_pending=Boolean(preparation?.pending);return resolved;
}
async function hydratePlan(plan){
  const executablePlan=structuredClone(plan);
  for(const action of executablePlan.actions.filter(item=>item.action_type==='attach_file')){
    const token=await getAuthToken();const fileResponse=await fetch(`${API}/documents/${encodeURIComponent(action.value)}/content`,{headers:{'X-User-ID':await getUserId(),...(token?{'Authorization':`Bearer ${token}`}:{})}});
    if(!fileResponse.ok){const error=await fileResponse.json().catch(()=>null);throw new Error(error?.error?.message||'Approved resume could not be loaded')}
    const bytes=new Uint8Array(await fileResponse.arrayBuffer());let binary='';for(let offset=0;offset<bytes.length;offset+=32768)binary+=String.fromCharCode(...bytes.subarray(offset,offset+32768));
    const disposition=fileResponse.headers.get('content-disposition')||'';const filenameMatch=disposition.match(/filename\*?=(?:UTF-8''|\")?([^";]+)/i);
    action.file_payload={filename:decodeURIComponent((filenameMatch?.[1]||'resume').replace(/"/g,'')),media_type:fileResponse.headers.get('content-type')||'application/octet-stream',base64:btoa(binary)};
  }
  return executablePlan;
}
async function profileContext(){
  await syncDashboardIdentity();
  const userId=await getUserId();
  try{
    const [profile,truth,documents]=await Promise.all([api('/me'),api('/profile'),api('/documents')]);
    const approvedFactCount=truth.facts.filter((fact)=>fact.status==='approved').length;
    const proposedFactCount=truth.facts.filter((fact)=>fact.status==='proposed').length;
    const approvedKeys=new Set(truth.facts.filter((fact)=>fact.status==='approved').map((fact)=>fact.key));
    const sensitivePreferences=[['work_authorization.us','U.S. work authorization'],['demographic.gender','gender']];
    const missingSensitivePreferences=sensitivePreferences.filter(([key])=>!approvedKeys.has(key)).map(([,label])=>label);
    return {userId,displayName:profile.display_name,profileVersion:profile.profile_version,selectedProfile:truth.selected_profile||null,approvedFactCount,proposedFactCount,documentCount:documents.length,profileStatus:truth.extracted_profile_status||'not uploaded',missingSensitivePreferences,connected:await identityLinked()};
  }catch(error){return {userId,connected:false,error:error.message}}
}
async function resolveInterruptAnswer(answer){
  if(typeof answer?.interruptId!=='string'||!answer.interruptId||!Number.isInteger(answer.expectedVersion)||answer.expectedVersion<1||typeof answer.value!=='string'||!answer.value.trim())throw new Error('Invalid answer; choose a value and rescan if the question changed.');
  return api(`/interrupts/${encodeURIComponent(answer.interruptId)}:resume`,{method:'POST',body:JSON.stringify({decision:'answer',value:answer.value.trim(),storage_scope:'global',expected_version:answer.expectedVersion})});
}
async function resolveInterruptsBatch(answers){
  if(!Array.isArray(answers)||answers.length<1||answers.length>100)throw new Error('Select between 1 and 100 answers to save.');
  if(!await identityLinked())throw new Error('Link a Candidate truth workspace before saving answers.');
  const userId=await getUserId(),seen=new Set(),results=[];
  for(const answer of answers){
    const interruptId=answer?.interruptId;
    try{
      if(seen.has(interruptId))throw new Error('This question was selected twice.');
      seen.add(interruptId);
      if(await getUserId()!==userId)throw new Error('Workspace changed while saving; rescan with the selected profile.');
      const saved=await resolveInterruptAnswer(answer);
      results.push({interruptId,ok:true,version:saved.interrupt?.version});
    }catch(error){results.push({interruptId,ok:false,error:error.message})}
  }
  return{results};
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
  if(message.type==='SYNC_DASHBOARD_USER'){await setIdentity(message.userId,message.token);sendResponse({ok:true,userId:await getUserId()});return}
  if(message.type==='GET_PROFILE_ID'){await syncDashboardIdentity();sendResponse({ok:true,userId:await getUserId()});return}
  if(message.type==='GET_PROFILE_CONTEXT'){sendResponse({ok:true,data:await profileContext()});return}
  if(message.type==='SCAN_AND_RESOLVE'){
    const result=await scanAndResolve(message.tabId,message.expectedOrigin,null,{prepare:!message.refreshOnly});
    sendResponse({ok:true,data:result});return;
  }
  if(message.type==='RESOLVE_INTERRUPT'){
    const result=await resolveInterruptAnswer(message);sendResponse({ok:true,data:result});return;
  }
  if(message.type==='RESOLVE_INTERRUPTS_BATCH'){
    const result=await resolveInterruptsBatch(message.answers);sendResponse({ok:true,data:result});return;
  }
  if(message.type==='EXECUTE_PLAN'){
    const result=await runAgenticFill(message.tabId,message.plan,4);sendResponse({ok:true,data:result});return;
  }
  sendResponse({ok:false,error:'Unknown message'});
}catch(error){sendResponse({ok:false,error:error.message})}})();return true});
