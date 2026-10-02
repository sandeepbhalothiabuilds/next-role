(()=>{
const SCRIPT_VERSION='0.15.0';
if(globalThis.__nextRolePilotVersion===SCRIPT_VERSION)return;
globalThis.__nextRolePilotVersion=SCRIPT_VERSION;

const blockedTypes=new Set(['hidden']);
const supportedTypes=new Set(['text','email','tel','url','number','date','file','checkbox','radio','password']);
const committedComboboxValues=new Map();
const comboboxFailures=new Map();
const discoveredComboboxOptions=new Map();
const attachedFileNames=new Map();
const scrolledTargets=new Set();
const repeaterState=new Map(),activeRepeaters=new Map();let repeaterRequirements={};
const clean=value=>(value||'').replace(/\s+/g,' ').trim();
const hash=value=>{let result=2166136261;for(let index=0;index<value.length;index++){result^=value.charCodeAt(index);result=Math.imul(result,16777619)}return(result>>>0).toString(16).padStart(8,'0')};
function all(selector,root=document){const found=[...root.querySelectorAll(selector)];for(const host of root.querySelectorAll('*'))if(host.shadowRoot)found.push(...all(selector,host.shadowRoot));return found}
function byId(id){return all('[id]').find(item=>item.id===id)||null}
const REPEATER_LABELS={experience:'Work Experience',education:'Education',website:'Website'};
const REPEATER_PATTERNS={experience:/work experience|employment history|professional experience/i,education:/education|academic/i,website:/website|web site|online profile/i};
const FIELD_CHOICE_SEPARATOR=' — ';

function visible(element){if(element.closest?.('[hidden],[inert],[aria-hidden=true]'))return false;const style=getComputedStyle(element),rect=element.getBoundingClientRect();return style.display!=='none'&&style.visibility!=='hidden'&&Number(style.opacity)!==0&&rect.width>0&&rect.height>0&&!element.disabled}
function choiceActivator(element){return[...(element.labels||[]),element.closest('label'),element.parentElement].find(item=>item&&visible(item))||null}
function interactableChoice(element){return!element.disabled&&(visible(element)||Boolean(choiceActivator(element)))}
function textByIds(ids){return clean((ids||'').split(/\s+/).map(id=>byId(id)?.textContent).filter(Boolean).join(' '))}
function labelTextWithoutControl(node){if(!node)return'';if(typeof node.cloneNode!=='function'||typeof node.querySelectorAll!=='function')return clean(node.textContent);const clone=node.cloneNode(true);clone.querySelectorAll('input,select,textarea,button,option,[role=combobox],[role=radio],[role=checkbox]').forEach(item=>item.remove());return clean(clone.textContent)}
function contextualLabel(element){
  let node=element.parentElement;
  for(let depth=0;node&&depth<6&&node.tagName!=='FORM';depth++,node=node.parentElement){
    const candidates=[...node.querySelectorAll(':scope > label,:scope > legend,:scope > [class*=label],:scope > [class*=question],:scope > h1,:scope > h2,:scope > h3,:scope > h4')];
    for(const candidate of candidates){const value=clean(candidate.textContent).replace(/\s*\*\s*$/,'');if(value&&value.length<600&&!candidate.contains(element))return value}
  }
  return'';
}
function label(element){
  if(element.getAttribute('aria-label'))return clean(element.getAttribute('aria-label'));
  if(element.getAttribute('aria-labelledby')){
    const references=clean(element.getAttribute('aria-labelledby')).split(/\s+/).map(id=>byId(id)).filter(Boolean);
    const external=references.map(node=>({node,text:clean(node.textContent)})).filter(item=>item.text&&!element.contains(item.node)&&!/^(select one|please select|choose|--)(?: required)?$/i.test(item.text));
    if(external[0])return external[0].text;
    const stable=references.map(node=>clean(node.textContent)).find(text=>text&&!/^(select one|please select|choose|--)(?: required)?$/i.test(text));if(stable)return stable;
  }
  if(element.labels?.length)return clean([...element.labels].map(item=>labelTextWithoutControl(item)).filter(Boolean).join(' '));
  const parent=element.closest('label');if(parent)return labelTextWithoutControl(parent);
  const context=contextualLabel(element);if(context)return context;
  return clean(element.placeholder||element.name||element.id||'Unlabeled field');
}
function repeaterMeta(element){const owner=element.closest?.('[data-nextrole-repeater-type]')||(element.dataset?.nextroleRepeaterType?element:null);return owner?{type:owner.dataset.nextroleRepeaterType,index:Number(owner.dataset.nextroleRepeaterIndex)}:null}
function qualifiedLabel(element,value){const meta=repeaterMeta(element);return meta?`${REPEATER_LABELS[meta.type]} #${meta.index}${FIELD_CHOICE_SEPARATOR}${value}`:value}
function groupQuestion(element){
  const fieldset=element.closest('fieldset');const legend=clean(fieldset?.querySelector(':scope > legend')?.textContent);if(legend)return legend;
  const ariaGroup=element.closest('[role=radiogroup],[role=group]');
  if(ariaGroup){const aria=clean(ariaGroup.getAttribute('aria-label'))||textByIds(ariaGroup.getAttribute('aria-labelledby'));if(aria)return aria}
  const context=contextualLabel(element);if(context)return context;
  const container=element.closest('[data-field-name],[class*=field],[class*=question]');
  const heading=clean(container?.querySelector('label:not(:has(input)),legend,[class*=label],[class*=question]')?.textContent);if(heading)return heading;
  return clean(element.getAttribute('name')||'Unlabeled choice');
}
function checkboxName(element){
  const own=label(element),container=element.closest('fieldset,[role=group],[data-field-path],[class*=field],[class*=question]');
  if(!container)return own;
  const choices=[...container.querySelectorAll('input[type=checkbox]')].filter(interactableChoice);
  if(choices.length<2)return own;
  const question=contextualLabel(element)||groupQuestion(element);
  return question&&normalizeChoiceText(question)!==normalizeChoiceText(own)?`${question}${FIELD_CHOICE_SEPARATOR}${own}`:own;
}
function normalizeChoiceText(value){return clean(value).replace(/\*+$/,'').toLowerCase()}
function radioValue(element){const explicit=element.getAttribute('value');return explicit!==null&&clean(explicit)?explicit:label(element)}
function nativeRadioGroup(element){if(element.name)return all(`input[type=radio][name="${CSS.escape(element.name)}"]`,element.getRootNode());const container=element.closest('fieldset,[role=radiogroup],[role=group],[data-field-path],[class*=field],[class*=question]')||element.parentElement;return all('input[type=radio]',container)}
function section(element){const parts=[];for(const node of [element.closest('fieldset'),element.closest('section,[class~="section"],[data-qa="additional-cards"],[data-qa*="survey" i]'),element.closest('form')]){if(!node)continue;const name=clean(node.querySelector('legend,h1,h2,h3,h4,[role=heading]')?.textContent);if(name&&!parts.includes(name))parts.push(name)}return parts.slice(0,4)}
function control(element){if(element.tagName==='TEXTAREA')return'textarea';if(element.tagName==='SELECT')return element.multiple?'multiselect':'select';if(element.isContentEditable)return'contenteditable';const type=(element.type||'text').toLowerCase();if(['radio','checkbox','date','file'].includes(type))return type;if(element.getAttribute('role')==='combobox'||element.getAttribute('aria-haspopup')==='listbox'||element.getAttribute('aria-autocomplete')||/start typing|type location|search location|search city/i.test(element.placeholder||''))return'combobox';return'text'}
function comboboxKey(element){return clean(`${element.name||''}|${element.id||''}|${label(element)}|${section(element).join('/')}`)}
function bringIntoViewOnce(element,key){const rect=element.getBoundingClientRect(),outside=rect.bottom<0||rect.top>innerHeight||rect.right<0||rect.left>innerWidth;if(outside&&!scrolledTargets.has(key)){scrolledTargets.add(key);element.scrollIntoView({block:'center',inline:'nearest'})}}
function pageFingerprint(){const forms=[...document.forms].map(form=>`${form.id}|${form.getAttribute('name')||''}|${form.elements.length}`).join(';');return hash(`${location.origin}|${location.pathname}|${document.title}|${forms}`)}
function adapterName(){return/myworkdayjobs|workdayjobs/i.test(location.host)?'workday':/phenom|pmicareers/i.test(location.host)?'phenom':/greenhouse/i.test(location.host)?'greenhouse':/lever/i.test(location.host)?'lever':/ashbyhq/i.test(location.host)?'ashby':'generic'}
function pageEmployer(){const titleMatch=document.title.match(/@\s*([^|–—-]+)/);if(titleMatch)return clean(titleMatch[1]);for(const script of document.querySelectorAll('script[type="application/ld+json"]')){try{const data=JSON.parse(script.textContent);const name=data?.hiringOrganization?.name;if(name)return clean(name)}catch{}}return clean(document.querySelector('meta[property="og:site_name"]')?.content)||null}
function target(element,name,role,options){return{role,accessible_name:name,stable_id:element.id||null,field_name:element.getAttribute('name')||null,section_path:section(element),option_fingerprint:options.length?hash(options.map(option=>option.label).join('|')):null}}
let discoveryPromise=null;
async function discoverRenderedControls(){if(!discoveryPromise)discoveryPromise=new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));await discoveryPromise}
function repeaterSection(button,type){let node=button.parentElement;for(let depth=0;node&&depth<10;depth++,node=node.parentElement){const headings=all('h1,h2,h3,h4,legend,[role=heading]',node).map(item=>clean(item.textContent));if(headings.some(heading=>REPEATER_PATTERNS[type].test(heading)))return node}return null}
function repeaterEditButtons(section){return all('button,[role=button]',section).filter(item=>visible(item)&&/^edit\b/i.test(clean(item.textContent||item.getAttribute('aria-label')||item.getAttribute('title'))))}
const REPEATER_ANCHORS={experience:/^(company|employer|organization)\b/i,education:/^(school|school \/ university|university|institution|college)\b/i,website:/^(website|url)\b/i};
function tagExpandedRepeaters(section,type){let index=0;const records=new Map();for(const item of all('input,textarea,select,[contenteditable=true],[role=combobox],[aria-haspopup=listbox]',section).filter(visible)){const name=clean(label(item)).replace(/\*+$/,'');if(REPEATER_ANCHORS[type].test(name))index++;if(!index)continue;item.dataset.nextroleRepeaterType=type;item.dataset.nextroleRepeaterIndex=String(index);if(!records.has(index))records.set(index,[]);records.get(index).push(item)}return records}
function existingRepeaterCount(section,type){const edits=repeaterEditButtons(section).length;if(edits)return edits;return tagExpandedRepeaters(section,type).size}
async function removeBlankTrailingRepeaters(section,type,desired){let records=tagExpandedRepeaters(section,type);for(const [index,controls] of [...records].sort((a,b)=>b[0]-a[0])){if(index<=desired||controls.some(controlHasValue))continue;let node=controls[0].parentElement,remove=null;for(let depth=0;node&&depth<8;depth++,node=node.parentElement){const ownControls=all('[data-nextrole-repeater-type]',node).filter(item=>item.dataset.nextroleRepeaterType===type),indexes=new Set(ownControls.map(item=>item.dataset.nextroleRepeaterIndex));if(indexes.size>1)break;remove=all('button,[role=button]',node).find(button=>visible(button)&&/^(x|remove|delete)(?:\s|$)/i.test(clean(button.textContent||button.getAttribute('aria-label')||button.getAttribute('title'))));if(remove)break}if(remove){activateChoice(remove,0);await pause(350);records=tagExpandedRepeaters(section,type)}}return records}
function doneButtonFor(controls){for(const control of controls){let node=control.parentElement;for(let depth=0;node&&depth<8;depth++,node=node.parentElement){const button=[...node.querySelectorAll('button,[role=button]')].find(item=>visible(item)&&/^(done|save)$/i.test(clean(item.textContent||item.getAttribute('aria-label'))));if(button)return button}}return null}
function markActiveRepeater(type,index,mode,controls){for(const control of controls){control.dataset.nextroleRepeaterType=type;control.dataset.nextroleRepeaterIndex=String(index)}const done=doneButtonFor(controls);if(done){done.dataset.nextroleRepeaterType=type;done.dataset.nextroleRepeaterIndex=String(index)}activeRepeaters.set(type,{type,index,mode,controls});return true}
function adoptOpenRepeater(type,state){if(activeRepeaters.has(type))return true;for(const heading of all('h1,h2,h3,h4,legend,[role=heading]').filter(item=>REPEATER_PATTERNS[type].test(clean(item.textContent)))){let node=heading.parentElement;for(let depth=0;node&&depth<7;depth++,node=node.parentElement){const done=[...node.querySelectorAll('button,[role=button]')].find(item=>visible(item)&&/^(done|save)$/i.test(clean(item.textContent||item.getAttribute('aria-label'))));if(!done)continue;const controls=[...node.querySelectorAll('input,textarea,select,[contenteditable=true],[role=combobox],[aria-haspopup=listbox]')].filter(visible);if(!controls.length)continue;const explicit=clean(node.textContent).match(new RegExp(`${REPEATER_LABELS[type]}\\s*(\\d+)`,'i'))?.[1],index=Number(explicit||Math.min(state.verified+1,Math.max(state.existing,1))),mode=index<=state.existing?'edit':'add';return markActiveRepeater(type,index,mode,controls)}}return false}
async function openRepeater(button,type,index,mode){const before=new Set(all('input,textarea,select,[contenteditable=true],[role=combobox],[aria-haspopup=listbox]').filter(visible));activateChoice(button,0);await pause(500);const controls=all('input,textarea,select,[contenteditable=true],[role=combobox],[aria-haspopup=listbox]').filter(item=>visible(item)&&!before.has(item));return controls.length?markActiveRepeater(type,index,mode,controls):false}
async function prepareRepeaters(requirements={}){
  repeaterRequirements={...repeaterRequirements,...requirements};
  for(const type of Object.keys(REPEATER_LABELS)){
    const desired=Number(requirements[type]||0),active=activeRepeaters.get(type);if(active&&!active.controls.some(item=>item.isConnected))activeRepeaters.delete(type);if(!desired||activeRepeaters.has(type))continue;
    const structural=all('button,[role=button]').find(button=>visible(button)&&(/^add(?:\s|$)/i.test(clean(button.textContent||button.getAttribute('aria-label')))||/^edit\b/i.test(clean(button.textContent||button.getAttribute('aria-label'))))&&repeaterSection(button,type));
    if(!structural){repeaterState.delete(type);continue}
    const sectionNode=structural?repeaterSection(structural,type):null,state=repeaterState.get(type)||{existing:sectionNode?existingRepeaterCount(sectionNode,type):0,verified:0};
    const editCount=sectionNode?repeaterEditButtons(sectionNode).length:0;
    if(sectionNode&&!editCount){let records=await removeBlankTrailingRepeaters(sectionNode,type,desired);state.existing=records.size;state.verified=Math.min(state.existing,desired);repeaterState.set(type,state);if(state.existing<desired){const add=all('button,[role=button]',sectionNode).find(button=>visible(button)&&/^add(?:\s|$)/i.test(clean(button.textContent||button.getAttribute('aria-label'))));if(add){activateChoice(add,0);await pause(500);records=tagExpandedRepeaters(sectionNode,type);state.existing=records.size;state.verified=Math.min(state.existing,desired);repeaterState.set(type,state)}}continue}
    if(sectionNode)state.existing=Math.max(state.existing,existingRepeaterCount(sectionNode,type));repeaterState.set(type,state);
    if(adoptOpenRepeater(type,state))continue;
    if(sectionNode&&state.verified<Math.min(state.existing,desired)){const edit=repeaterEditButtons(sectionNode)[state.verified];if(edit)await openRepeater(edit,type,state.verified+1,'edit');continue}
    if(state.existing>=desired||!sectionNode)continue;
    const add=all('button,[role=button]',sectionNode).find(button=>visible(button)&&/^add(?:\s|$)/i.test(clean(button.textContent||button.getAttribute('aria-label'))));if(add)await openRepeater(add,type,state.existing+1,'add');
  }
}
function repeatersPending(){return[...repeaterState].some(([type,state])=>activeRepeaters.has(type)||state.verified<Number(repeaterRequirements[type]||0))}
function controlHasValue(element){if(element.type==='checkbox')return element.checked;if(element.type==='radio')return nativeRadioGroup(element).some(item=>item.checked);if(element.type==='file')return Boolean(element.files?.length||attachedFileNames.get(comboboxKey(element)));if(element.tagName==='SELECT')return Boolean(element.value);if(element.getAttribute('aria-haspopup')==='listbox'&&!['INPUT','TEXTAREA'].includes(element.tagName))return!/^\s*(select|choose|--)/i.test(clean(element.getAttribute('aria-valuetext')||element.textContent));return Boolean(clean(element.value||element.textContent))}
async function finalizeRepeaters(){for(const [type,active] of [...activeRepeaters]){const controls=active.controls.filter(item=>item.isConnected),required=controls.filter(item=>item.required||item.getAttribute('aria-required')==='true');if(required.some(item=>!controlHasValue(item)||item.getAttribute('aria-invalid')==='true'||(item.checkValidity&&!item.checkValidity())))continue;const done=doneButtonFor(controls);if(!done)continue;activateChoice(done,0);await pause(450);const state=repeaterState.get(type)||{existing:0,verified:0};if(active.mode==='add')state.existing=Math.max(state.existing,active.index);state.verified=Math.max(state.verified,active.index);repeaterState.set(type,state);activeRepeaters.delete(type)}}

function scan(nonce){
  if(!['http:','https:'].includes(location.protocol))throw new Error('Only HTTP(S) application pages are supported');
  const fields=[],processedRadioGroups=new Set();
  const elements=all('input,textarea,select,[contenteditable=true],[role=combobox],[aria-haspopup=listbox]');
  for(const element of elements){
    const type=(element.type||'').toLowerCase();
    if(blockedTypes.has(type)||element.matches('[aria-hidden=true]'))continue;
    if(type==='checkbox'){const buttons=[...element.parentElement?.querySelectorAll(':scope > button')||[]].filter(visible);if(buttons.length===2&&buttons.every(item=>/^(yes|no)$/i.test(clean(item.textContent))))continue}
    if(element.tagName==='INPUT'&&!supportedTypes.has(type)&&element.getAttribute('role')!=='combobox')continue;
    if(type!=='file'&&!(['radio','checkbox'].includes(type)?interactableChoice(element):visible(element)))continue;
    const meta=repeaterMeta(element),desiredRepeaterCount=meta?Number(repeaterRequirements[meta.type]||0):0;if(meta&&desiredRepeaterCount&&meta.index>desiredRepeaterCount)continue;
    let name,options=[],scanElement=element,controlType=control(element),groupKey='';
    let currentValue=null;
    if(type==='radio'){
      groupKey=element.name||`unnamed-${groupQuestion(element)}`;
      if(processedRadioGroups.has(groupKey))continue;
      processedRadioGroups.add(groupKey);
      const group=nativeRadioGroup(element).filter(interactableChoice);
      scanElement=group[0]||element;name=qualifiedLabel(scanElement,groupQuestion(scanElement));
      options=group.map(item=>({key:radioValue(item),label:label(item),disabled:item.disabled}));
      const selectedRadio=group.find(item=>item.checked);currentValue=selectedRadio?radioValue(selectedRadio):null;
    }else{
      let baseName=type==='checkbox'?checkboxName(element):label(element);const fileContext=type==='file'?contextualLabel(element):'';if(fileContext&&/resume|curriculum vitae|\bcv\b|cover letter|additional attachment/i.test(fileContext))baseName=fileContext;name=qualifiedLabel(element,baseName);
      if(element.tagName==='SELECT')options=[...element.options].map(option=>({key:option.value,label:clean(option.textContent),disabled:option.disabled}));
      else if(controlType==='combobox')options=discoveredComboboxOptions.get(comboboxKey(element))||[];
      if(type==='password')currentValue=element.value?'provided':null;
      else if(type==='checkbox')currentValue=String(element.checked);
      else if(element.tagName==='SELECT'&&element.multiple)currentValue=[...element.selectedOptions].map(option=>option.value).join(',');
      else if(type==='file'){const displayed=clean(element.closest('[data-field-path],[class*=field],[class*=file],[class*=upload]')?.textContent||'');const remembered=attachedFileNames.get(comboboxKey(element));currentValue=element.files?.[0]?.name||remembered||displayed.match(/[\w .()-]+\.(?:pdf|docx?|rtf|odt)/i)?.[0]?.trim()||null}
      else if(controlType==='combobox'){const inputLike=['INPUT','TEXTAREA'].includes(element.tagName),value=clean(inputLike?element.value:(element.getAttribute('aria-valuetext')||element.textContent)).slice(0,200)||null,committed=committedComboboxValues.get(comboboxKey(element));currentValue=inputLike?(value&&committed&&clean(value).toLowerCase()===clean(committed).toLowerCase()?value:null):(value&&!/^(select one|select|choose|--)/i.test(value)?value:null)}
      else currentValue=element.value?String(element.value).slice(0,200):null;
    }
    const originalName=clean(name),contextPath=section(scanElement),sectionQuestion=contextPath.find(value=>value&&!/^(application|application questions|my information|my experience|voluntary disclosures|self identify)$/i.test(clean(value)));
    if(/^(select one|please select)(?: required)?$/i.test(originalName)&&sectionQuestion)name=sectionQuestion;
    name=clean(name).replace(/\s*\*\s*$/,'').slice(0,500)||'Unlabeled field';
    if(/captcha|one.?time code|otp|credit card|password/i.test(name))continue;
    const fieldId=`fld_${hash(`${controlType}|${name}|${groupKey||scanElement.name}|${section(scanElement).join('/')}`)}`;
    fields.push({
      field_id:fieldId,control:controlType,accessible_name:name,
      instructions:clean(scanElement.getAttribute('aria-description')||scanElement.getAttribute('title')||(scanElement.tagName==='SELECT'?[...scanElement.options].find(option=>!option.value||option.disabled)?.textContent:null)||scanElement.placeholder)||null,
      section_path:contextPath,required:scanElement.required||scanElement.getAttribute('aria-required')==='true'||/\brequired\b/i.test(originalName)||/\*\s*$/.test(sectionQuestion||''),
      current_value_summary:currentValue,options,
      validation:{pattern:scanElement.pattern||null,min:scanElement.min?Number(scanElement.min):null,max:scanElement.max?Number(scanElement.max):null,max_length:scanElement.maxLength>0?scanElement.maxLength:null},
      target:target(scanElement,name,controlType,options),frame_origin:location.origin,frame_supported:true,sensitivity_hint:type==='password'?'password':null,
    });
  }
  const processedCustomGroups=new Set();
  for(const button of all('button:not([type=submit]),[role=radio]')){
    if(!visible(button))continue;const parent=button.parentElement;if(!parent||processedCustomGroups.has(parent))continue;
    const choices=[...parent.querySelectorAll(':scope > button:not([type=submit]),:scope > [role=radio]')].filter(visible);
    if(choices.length<2||choices.length>12)continue;
    const choiceLabels=choices.map(item=>clean(item.textContent||item.getAttribute('aria-label'))).filter(Boolean);
    if(choiceLabels.length!==choices.length)continue;
    const yesNo=choices.length===2&&choiceLabels.every(value=>/^(yes|no)$/i.test(value));
    const explicitRadio=parent.getAttribute('role')==='radiogroup'||choices.every(item=>item.getAttribute('role')==='radio');
    if(!yesNo&&!explicitRadio)continue;
    let name=qualifiedLabel(parent,contextualLabel(parent)||clean(parent.getAttribute('aria-label'))||textByIds(parent.getAttribute('aria-labelledby')));
    if(!name)continue;processedCustomGroups.add(parent);
    const options=choices.map((item,index)=>({key:item.getAttribute('data-value')||item.value||clean(item.textContent)||String(index),label:clean(item.textContent||item.getAttribute('aria-label')),disabled:item.disabled||item.getAttribute('aria-disabled')==='true'}));
    const fieldId=`fld_${hash(`custom-radio|${name}|${section(parent).join('/')}`)}`;
    if(!parent.id)parent.id=`nextrole-${fieldId}`;parent.setAttribute('data-nextrole-choice-group','true');
    const selected=choices.find(item=>item.getAttribute('aria-checked')==='true'||item.getAttribute('aria-pressed')==='true'||item.matches('[data-selected=true],[class*=selected]'));
    const groupTarget=target(parent,name,'radio',options);groupTarget.field_name=parent.querySelector('input[name]')?.name||groupTarget.field_name;
    fields.push({field_id:fieldId,control:'radio',accessible_name:name,instructions:null,section_path:section(parent),required:true,current_value_summary:selected?(selected.getAttribute('data-value')||selected.value||clean(selected.textContent)):null,options,validation:{pattern:null,min:null,max:null,max_length:null},target:groupTarget,frame_origin:location.origin,frame_supported:true,sensitivity_hint:null});
  }
  const heading=clean(document.querySelector('h1')?.textContent);
  const adapter=adapterName();
  return{page:{origin:location.origin,url:location.href,title:document.title,page_fingerprint:pageFingerprint(),scan_nonce:nonce,adapter,adapter_version:'2.0.0',extension_version:SCRIPT_VERSION,job_title:heading||null,employer:pageEmployer()},fields};
}

function choiceContainer(element){if(!element)return null;for(const candidate of [element,element.parentElement,element.closest('[data-field-path],[class*=fieldEntry]')]){if(!candidate)continue;const buttons=[...candidate.querySelectorAll('button')].filter(item=>visible(item)&&/^(yes|no)$/i.test(clean(item.textContent)));if(buttons.length===2)return buttons[0].parentElement}return null}
function findTarget(target){let element=null;if(target.stable_id)element=byId(target.stable_id);if(!element&&target.field_name){const named=all(`[name="${CSS.escape(target.field_name)}"]`);element=named.find(item=>target.role==='checkbox'?checkboxName(item)===target.accessible_name:target.role==='radio'?qualifiedLabel(item,groupQuestion(item))===target.accessible_name:qualifiedLabel(item,label(item))===target.accessible_name)||named[0]}if(target.role==='radio'){const container=choiceContainer(element);if(container)return container}if(!element)element=all('input,textarea,select,[contenteditable=true],[role=combobox],[aria-haspopup=listbox],[data-nextrole-choice-group]').find(item=>qualifiedLabel(item,label(item))===target.accessible_name||qualifiedLabel(item,groupQuestion(item))===target.accessible_name||qualifiedLabel(item,contextualLabel(item))===target.accessible_name||qualifiedLabel(item,section(item)[0]||'')===target.accessible_name);if(target.role==='radio'){const container=choiceContainer(element);if(container)return container}return element}
function emit(element,blur=true){element.dispatchEvent(new InputEvent('input',{bubbles:true,composed:true,inputType:'insertText',data:null}));element.dispatchEvent(new Event('change',{bubbles:true,composed:true}));if(blur)element.dispatchEvent(new Event('blur',{bubbles:true,composed:true}))}
function setNative(element,value,blur=true){const prototype=element.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;const setter=Object.getOwnPropertyDescriptor(prototype,'value')?.set;if(setter)setter.call(element,String(value));else element.value=String(value);emit(element,blur)}
const pause=milliseconds=>new Promise(resolve=>setTimeout(resolve,milliseconds));
async function setCheckedSmart(element,value,target,strategy=0){
  const expected=Boolean(value);element.focus({preventScroll:true});
  if(element.checked!==expected){const activator=choiceActivator(element);if(strategy===1&&activator)activator.click();else if(strategy===2&&activator)activateChoice(activator,3);else element.click()}
  await pause(180);
  let refreshed=findTarget(target)||element;
  if(refreshed.checked!==expected){
    const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'checked')?.set;
    if(setter)setter.call(refreshed,expected);else refreshed.checked=expected;
    refreshed.dispatchEvent(new Event('input',{bubbles:true,composed:true}));refreshed.dispatchEvent(new Event('change',{bubbles:true,composed:true}));await pause(180);
    refreshed=findTarget(target)||refreshed;
  }
  return refreshed.checked;
}
function activateChoice(element,strategy){
  element.focus({preventScroll:true});
  if(strategy===1){element.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}));element.dispatchEvent(new MouseEvent('mousedown',{bubbles:true}));element.dispatchEvent(new MouseEvent('mouseup',{bubbles:true}));element.click()}
  else if(strategy===2){element.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',code:'Enter',bubbles:true}));element.dispatchEvent(new KeyboardEvent('keyup',{key:'Enter',code:'Enter',bubbles:true}))}
  else if(strategy>=3){element.dispatchEvent(new KeyboardEvent('keydown',{key:' ',code:'Space',bubbles:true}));element.dispatchEvent(new KeyboardEvent('keyup',{key:' ',code:'Space',bubbles:true}));element.click()}
  else element.click();
}
function selectedCustomValue(container){
  const choices=[...container.querySelectorAll('button,[role=radio]')].filter(visible),selected=choices.find(item=>item.getAttribute('aria-checked')==='true'||item.getAttribute('aria-pressed')==='true'||item.matches('[data-selected=true],[class*=selected],[class*=checked]'));
  if(selected)return selected.getAttribute('data-value')||selected.value||clean(selected.textContent);
  const carrier=container.querySelector('input[type=checkbox]');if(carrier?.checked){const yes=choices.find(item=>/^yes$/i.test(clean(item.textContent)));return yes?(yes.getAttribute('data-value')||yes.value||clean(yes.textContent)):null}
  return null;
}
async function selectNativeRadio(option,target,strategy){
  const activate=choiceActivator(option);
  if(strategy===1&&activate)activate.click();else if(strategy===2&&activate)activateChoice(activate,1);else if(strategy>=3){const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'checked')?.set;for(const item of nativeRadioGroup(option)){if(setter)setter.call(item,item===option);else item.checked=item===option}option.dispatchEvent(new Event('input',{bubbles:true,composed:true}));option.dispatchEvent(new Event('change',{bubbles:true,composed:true}))}else option.click();
  await pause(400);
  const refreshed=findTarget(target)||option,selected=nativeRadioGroup(refreshed).filter(item=>item.checked);
  if(selected.length!==1)return null;return radioValue(selected[0]);
}
const COMBOBOX_OPTION_SELECTOR='[role=option],li[data-value],[data-option-index],[data-automation-id*=option i],[data-automation-id=menuItem],.p-autocomplete-item,.ui-autocomplete-list-item,.mat-option,mat-option,.select2-results__option,.dropdown-item,.pac-item';
function optionText(item){return clean(item.getAttribute('aria-label')||item.textContent||item.getAttribute('data-value'))}
function optionKey(item){return clean(item.getAttribute('data-value')||item.getAttribute('value')||item.value||optionText(item))}
function boundedPhrase(candidate,wanted){const escaped=wanted.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');return new RegExp(`(^|[^a-z0-9])${escaped}([^a-z0-9]|$)`,'i').test(candidate)}
function optionScore(item,desired){const candidate=optionText(item).toLowerCase(),key=optionKey(item).toLowerCase(),wanted=clean(String(desired)).toLowerCase();if(!candidate||/^(select one|please select|choose)$/i.test(candidate))return-1;if(candidate===wanted||key===wanted)return 100;if(candidate.startsWith(`${wanted} (`)||candidate.startsWith(`${wanted},`)||candidate.startsWith(`${wanted} `))return 95;if(wanted.length>2&&boundedPhrase(candidate,wanted))return 80;const stop=new Set(['i','am','a','an','the','of','to','and','or','status']),wantTokens=new Set(wanted.match(/[a-z0-9]+/g)?.filter(token=>!stop.has(token))||[]),candidateTokens=new Set(candidate.match(/[a-z0-9]+/g)?.filter(token=>!stop.has(token))||[]),overlap=[...wantTokens].filter(token=>candidateTokens.has(token)).length;return wantTokens.size&&overlap/wantTokens.size>=.8?70:-1}
function popupCandidates(){const portals=all('[role=listbox],[role=menu],[data-radix-popper-content-wrapper],[data-automation-id=menu],[class*=dropdown][class*=menu],[class*=select][class*=menu],[class*=autocomplete],[class*=suggestion],.pac-container').filter(visible);return portals.filter(item=>!portals.some(other=>other!==item&&other.contains(item)))}
function comboboxRoots(trigger,previouslyVisible=null){const controlled=[];for(const id of clean(`${trigger?.getAttribute('aria-controls')||''} ${trigger?.getAttribute('aria-owns')||''}`).split(/\s+/)){const root=byId(id);if(root&&visible(root))controlled.push(root)}if(controlled.length)return[...new Set(controlled)];const portals=popupCandidates(),fresh=previouslyVisible?portals.filter(item=>!previouslyVisible.has(item)):[];if(fresh.length===1)return fresh;if(!previouslyVisible&&trigger?.getAttribute('aria-expanded')==='true'&&portals.length===1)return portals;return[]}
function comboboxOptions(trigger,previouslyVisible=null){const roots=comboboxRoots(trigger,previouslyVisible),scoped=roots.flatMap(root=>[...root.querySelectorAll(COMBOBOX_OPTION_SELECTOR)]);return[...new Set(scoped)].filter(item=>visible(item)&&optionText(item))}
function comboboxReadback(trigger){if(!trigger)return'';const inputLike=['INPUT','TEXTAREA'].includes(trigger.tagName),values=[trigger.getAttribute('aria-valuetext'),trigger.getAttribute('data-selected-value'),inputLike?trigger.value:null,trigger.textContent];for(const value of values){const cleaned=clean(value);if(cleaned&&!/^(select one|please select|choose)(?: required)?$/i.test(cleaned))return cleaned}for(const root of comboboxRoots(trigger)){const selected=root.querySelector('[role=option][aria-selected=true],[data-selected=true],[data-state=checked],[class*=selected]');if(selected&&optionText(selected))return optionText(selected)}return''}
function closeCombobox(trigger){trigger?.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',code:'Escape',bubbles:true}));trigger?.dispatchEvent(new KeyboardEvent('keyup',{key:'Escape',code:'Escape',bubbles:true}));trigger?.dispatchEvent(new Event('blur',{bubbles:true,composed:true}))}
async function hydrateComboboxOptions(){
  const triggers=all('[role=combobox],[aria-haspopup=listbox]').filter(item=>visible(item)&&!['INPUT','TEXTAREA','SELECT'].includes(item.tagName)).slice(0,30);
  for(let trigger of triggers){const key=comboboxKey(trigger);if(discoveredComboboxOptions.has(key))continue;const previouslyVisible=new Set(popupCandidates());trigger.focus({preventScroll:true});activateChoice(trigger,adapterName()==='workday'?1:0);let choices=[];for(let attempt=0;attempt<12&&!choices.length;attempt++){await pause(75);trigger=byId(trigger.id)||trigger;choices=comboboxOptions(trigger,previouslyVisible)}if(choices.length){const options=choices.slice(0,500).map(item=>({key:optionKey(item),label:optionText(item),disabled:item.getAttribute('aria-disabled')==='true'||item.disabled}));discoveredComboboxOptions.set(key,options)}closeCombobox(trigger);await pause(40)}
}
async function chooseCombobox(element,value,strategy,target){
  let trigger=findTarget(target)||element;const key=comboboxKey(trigger),inputLike=['INPUT','TEXTAREA'].includes(trigger.tagName),editable=inputLike&&!trigger.readOnly&&!trigger.disabled,previous=inputLike?(trigger.value||''):comboboxReadback(trigger),previouslyVisible=new Set(popupCandidates());
  comboboxFailures.delete(key);
  trigger.focus({preventScroll:true});activateChoice(trigger,adapterName()==='workday'&&strategy>0?1:strategy);
  if(editable){setNative(trigger,value,false);trigger.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowDown',code:'ArrowDown',bubbles:true}))}
  let option=null;
  for(let attempt=0;attempt<30&&!option;attempt++){
    await pause(150);trigger=findTarget(target)||trigger;const ranked=comboboxOptions(trigger,previouslyVisible).map(item=>({item,score:optionScore(item,value)})).filter(item=>item.score>=80).sort((a,b)=>b.score-a.score);if(ranked[0]&&ranked[0].score>(ranked[1]?.score??-1))option=ranked[0].item;
    if(!option&&attempt===8&&editable)trigger.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowDown',code:'ArrowDown',bubbles:true}));
  }
  if(!option){if(editable)setNative(trigger,previous,false);const roots=comboboxRoots(trigger,previouslyVisible),count=comboboxOptions(trigger,previouslyVisible).length;comboboxFailures.set(key,{code:roots.length?'EXT_COMBOBOX_OPTION_NOT_FOUND':'EXT_COMBOBOX_POPUP_NOT_FOUND',message:`adapter=${adapterName()}; popup=${roots.length?'bound':'missing'}; options=${count}`});closeCombobox(trigger);return null}
  const selectedLabel=optionText(option);activateChoice(option,adapterName()==='workday'?1:(strategy===2?2:strategy));
  for(let attempt=0;attempt<20;attempt++){
    await pause(150);trigger=findTarget(target)||trigger;const actual=comboboxReadback(trigger),actualItem={getAttribute:name=>name==='aria-label'?actual:null,textContent:actual},actualScore=Math.max(optionScore(actualItem,value),optionScore(actualItem,selectedLabel));if(actual&&actualScore>=80){committedComboboxValues.set(key,actual);comboboxFailures.delete(key);trigger.setAttribute('data-nextrole-committed-value',actual);closeCombobox(trigger);return actual}
    const selected=comboboxOptions(trigger).find(item=>item.getAttribute('aria-selected')==='true'||item.matches('[data-selected=true],[data-state=checked],[class*=selected]'));if(selected&&optionScore(selected,value)>=80){const committed=optionText(selected)||selectedLabel;committedComboboxValues.set(key,committed);comboboxFailures.delete(key);trigger.setAttribute('data-nextrole-committed-value',committed);closeCombobox(trigger);return committed}
  }
  if(editable)setNative(trigger,previous,false);comboboxFailures.set(key,{code:'EXT_COMBOBOX_READBACK_MISMATCH',message:`adapter=${adapterName()}; selected=${selectedLabel}; readback=${comboboxReadback(findTarget(target)||trigger)||'empty'}`});closeCombobox(trigger);return null
}
async function setTextSmart(element,value){
  const digits=String(value).replace(/\D/g,'');const ten=digits.length>=10?digits.slice(-10):digits;const e164=ten.length===10?`+1${ten}`:String(value);
  const formatted=ten.length===10?`(${ten.slice(0,3)}) ${ten.slice(3,6)}-${ten.slice(6)}`:String(value),hyphenated=ten.length===10?`${ten.slice(0,3)}-${ten.slice(3,6)}-${ten.slice(6)}`:String(value);
  const variants=element.type==='tel'||/phone|mobile|telephone/i.test(label(element))?[ten,formatted,hyphenated,e164,String(value)]:[String(value)];
  const hasVisibleError=()=>{const root=element.closest('[data-field-path],[class*=field],[class*=form-group],[class*=control-group]')||element.parentElement;return[...root.querySelectorAll('[role=alert],[class*=error],[class*=invalid],[class*=validation],.help-block')].some(item=>visible(item)&&/invalid|required|incorrect|must be|not valid/i.test(clean(item.textContent)))};
  for(const candidate of [...new Set(variants)]){setNative(element,candidate);await pause(500);if(element.checkValidity()&&element.getAttribute('aria-invalid')!=='true'&&!hasVisibleError())return element.value}
  return null;
}
function equivalent(action,readBack,element){
  if(action.action_type==='attach_file')return readBack===action.file_payload?.filename;
  if(Array.isArray(action.value))return Array.isArray(readBack)&&readBack.length>0;
  if(typeof action.value==='boolean')return readBack===action.value;
  const expected=clean(String(action.value)).toLowerCase(),actual=clean(String(readBack??'')).toLowerCase();
  if(element?.type==='tel')return String(action.value).replace(/\D/g,'').slice(-10)===String(readBack).replace(/\D/g,'').slice(-10);
  if(action.action_type==='choose_combobox_option'){const committed=clean(committedComboboxValues.get(comboboxKey(element))||'').toLowerCase();return Boolean(actual&&committed&&actual===committed)}
  return actual===expected;
}
async function execute(action,strategy=0){
  const element=findTarget(action.target);if(!element)return{status:'failed',error_code:'EXT_TARGET_NOT_FOUND'};
  try{
    bringIntoViewOnce(element,`${pageFingerprint()}|${action.field_id}`);
    let readBack;
    if(action.action_type==='set_text'){readBack=await setTextSmart(element,action.value)}
    else if(action.action_type==='set_date'){setNative(element,action.value);readBack=element.value}
    else if(action.action_type==='select_option'){const option=[...element.options].find(item=>item.value===String(action.value)||clean(item.textContent)===clean(String(action.value)));if(!option)return{status:'failed',error_code:'EXT_OPTION_NOT_FOUND'};element.value=option.value;emit(element);readBack=element.value}
    else if(action.action_type==='toggle_checkbox'){readBack=await setCheckedSmart(element,action.value,action.target,strategy)}
    else if(action.action_type==='select_radio'){
      if(element.matches('[data-nextrole-choice-group]')||choiceContainer(element)===element){const choices=[...element.querySelectorAll('button,[role=radio]')].filter(visible),expected=clean(String(action.value)).toLowerCase();const option=choices.find(item=>clean(item.getAttribute('data-value')||item.value||item.textContent).toLowerCase()===expected);if(!option)return{status:'failed',error_code:'EXT_OPTION_NOT_FOUND'};activateChoice(option,strategy);await pause(300);const refreshed=findTarget(action.target);readBack=refreshed?selectedCustomValue(refreshed):null}
      else{const group=nativeRadioGroup(element),expected=clean(String(action.value)).toLowerCase();const option=group.find(item=>clean(radioValue(item)).toLowerCase()===expected||clean(label(item)).toLowerCase()===expected);if(!option)return{status:'failed',error_code:'EXT_OPTION_NOT_FOUND'};readBack=await selectNativeRadio(option,action.target,strategy)}
    }
    else if(action.action_type==='choose_combobox_option'){readBack=await chooseCombobox(element,action.value,strategy,action.target);if(readBack===null){const failure=comboboxFailures.get(comboboxKey(findTarget(action.target)||element));return{status:'failed',error_code:failure?.code||'EXT_COMBOBOX_READBACK_MISMATCH',validation_message:failure?.message}}}
    else if(action.action_type==='add_multiselect_items'&&element.tagName==='SELECT'){const values=new Set(action.value.map(String));for(const option of element.options)option.selected=values.has(option.value)||values.has(clean(option.textContent));emit(element);readBack=[...element.selectedOptions].map(option=>option.value)}
    else if(action.action_type==='attach_file'&&action.file_payload){const filename=action.file_payload.filename,context=clean(element.closest('[data-field-path],[class*=field],[class*=file],[class*=upload]')?.textContent||'');if(context.toLowerCase().includes(filename.toLowerCase())||attachedFileNames.get(comboboxKey(element))===filename)readBack=filename;else{const bytes=Uint8Array.from(atob(action.file_payload.base64),character=>character.charCodeAt(0));const file=new File([bytes],filename,{type:action.file_payload.media_type});const transfer=new DataTransfer();transfer.items.add(file);element.files=transfer.files;emit(element);attachedFileNames.set(comboboxKey(element),filename);readBack=file.name}}
    else return{status:'manual',error_code:'EXT_UNSUPPORTED_CONTROL'};
    const valid=equivalent(action,readBack,element);
    return valid?{status:'filled',read_back:readBack}:{status:'failed',read_back:readBack,error_code:'EXT_READBACK_MISMATCH'};
  }catch(error){return{status:'failed',error_code:'EXT_VALIDATION_ERROR',validation_message:error.message}}
}

function hasActiveChallenge(){const candidates=all('iframe[src*=captcha],iframe[src*=recaptcha],iframe[src*=hcaptcha],.g-recaptcha,.h-captcha,[data-sitekey]');return candidates.some(element=>{const style=getComputedStyle(element),rect=element.getBoundingClientRect();if(style.display==='none'||style.visibility==='hidden'||Number(style.opacity)===0||rect.width<120||rect.height<35)return false;const context=clean(`${element.getAttribute('title')||''} ${element.getAttribute('aria-label')||''} ${element.closest('[role=dialog],form,section,div')?.innerText||''}`).slice(0,1500);return/captcha|verify.{0,30}(human|identity)|not a robot|security check|complete the challenge/i.test(context)})}

chrome.runtime.onMessage.addListener((message,_sender,reply)=>{(async()=>{try{
  if(message.type==='SCAN_PAGE'){if(message.expectedOrigin&&location.origin!==message.expectedOrigin)throw new Error('Origin binding failed');await discoverRenderedControls();await hydrateComboboxOptions();reply({ok:true,data:scan(message.scanNonce)});return}
  if(message.type==='PREPARE_PAGE'){await discoverRenderedControls();await prepareRepeaters(message.requirements);reply({ok:true,pending:repeatersPending()});return}
  if(message.type==='FINALIZE_REPEATERS'){await finalizeRepeaters();reply({ok:true,pending:repeatersPending()});return}
  if(message.type==='EXECUTE_PLAN'){
    const plan=message.plan;if(location.origin!==plan.origin)throw new Error('The application origin changed. Rescan the page.');if(new Date(plan.expires_at)<new Date()||pageFingerprint()!==plan.page_fingerprint)throw new Error('The page changed or the plan expired. Rescan the page.');const challenge_detected=hasActiveChallenge();
    const ordered=[...plan.actions].sort((a,b)=>(a.action_type==='attach_file'?-1:0)-(b.action_type==='attach_file'?-1:0));const results=[];
    for(const action of ordered){const outcome=await execute(action,message.strategy||0);results.push({action_id:action.action_id,field_id:action.field_id,page_fingerprint:plan.page_fingerprint,...outcome});if(action.action_type==='attach_file'&&outcome.status==='filled')await pause(1800)}await finalizeRepeaters();
    reply({ok:true,data:{results,page_fingerprint:plan.page_fingerprint,challenge_detected,challenge_action:'manual'}});return;
  }
}catch(error){reply({ok:false,error:error.message})}})();return true});
})();
