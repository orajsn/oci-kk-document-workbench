"use strict";
const $=id=>document.getElementById(id);
const names={nik_raw:"NIK",full_name:"Full name",birth_date_raw:"Date of birth",kk_number_raw:"KK number",relationship_to_head:"Relationship"};
const states={review:"Needs review",ready:"Auto-matched",corrected:"Corrected",followup:"Follow-up"};
const checks={photo:"KK evidence",ktp:"KTP vs KK",application:"Application vs KK",consistency:"NIK vs birth date"};
const labels={supported:"Supported",match:"Match",consistent:"Consistent",unclear:"Unclear",different:"Mismatch",legacy:"Legacy format",incomplete:"Incomplete",unbound:"Check member",unknown:"Unchecked",invalid:"Invalid NIK"};
let batch,config,current,busy=false,unavailable=true;
function el(tag,txt,cls){
  const node=document.createElement(tag);
  if(txt!=null)node.textContent=txt;
  if(cls)node.className=cls;
  return node;
}
function message(text,error=false){
  $("notice").hidden=!text;
  $("notice").classList.toggle("error",error);
  $("notice").textContent=text||"";
}

const BATCH = "process";
const prefix = "kk.workbench.cross.receipt.v2:";
const feedback = new Map();
const staleTabs = new Set();
let storageError = false;

function note(key, type, text, recheck=false) {
  feedback.set(key,{type,text,recheck});
}
function remembered(key) {
  try {
    const raw=localStorage.getItem(prefix+key);
    if(raw===null)return null;
    const marker=JSON.parse(raw);
    if(!marker || marker.ref!==key || !marker.request_id || !marker.fingerprint)throw Error();
    return marker;
  } catch {
    storageError=true;
    return null;
  }
}
function remember(marker){
  try{
    localStorage.setItem(prefix+marker.ref,JSON.stringify(marker));
    return remembered(marker.ref)?.request_id===marker.request_id;
  } catch {storageError=true; return false;}
}
function clearMarker(marker) {
  if(remembered(marker.ref)?.request_id!==marker.request_id)return false;
  try {localStorage.removeItem(prefix+marker.ref);return true;}
  catch {storageError=true;return false;}
}
function showFeedback(key) {
  const marker=remembered(key);
  const event=feedback.get(key);
  let state=event;
  if(storageError)state={type:'blocked',text:"Allow site storage so this browser can track the request before saving.",recheck:true};
  else if(marker&&!event?.recheck)state={type:'pending',text:"Check whether the request was saved before continuing.",recheck:true};
  const panel=$("save-state");
  panel.hidden=!state;
  panel.dataset.state=state?.type||"";
  $("result-message").textContent=state?.text||"";
  $("check-save").hidden=!state?.recheck;
  $("check-save").textContent=key===BATCH?"Check batch status":"Check save status";
  const anchor=key===BATCH?$("start"):($("record").hidden?$("heading"):$("links"));
  if(anchor.nextElementSibling!==panel)anchor.after(panel);
}
function locked(key) {
  return Boolean(unavailable||staleTabs.has(key)||remembered(key)||storageError);
}
function syncControls() {
  const ref=current?.ref;
  const block=!!ref&&locked(ref);
  $("save").disabled=busy||!ref||block||$("review").hidden||!$("choices").querySelector(":checked");
  $("process").disabled=busy||locked(BATCH)||!!batch?.items.length;
  $("choices").querySelectorAll("input").forEach(x=>x.disabled=busy||block);
  $("process").hidden=locked(BATCH);
  if(block)$("review").hidden=true;
  $("jump").disabled=busy||$("jump").options.length===0||(!$("no-cases").hidden&&$("jump").options.length===1&&!$("jump").options[0].value);
}
function setBusy(value){
  busy=value;
  $("workspace").setAttribute("aria-busy",String(value));
  document.querySelectorAll("button:not(#close),select,input").forEach(node=>node.disabled=value);
  syncControls();
}
async function api(path,body){
  const options={cache:"no-store",signal:AbortSignal.timeout(30000)};
  if(body)Object.assign(options,{method:"POST",redirect:"error",headers:{"Content-Type":"application/json","X-KK-Pilot-Token":config.csrf_token},body:JSON.stringify(body)});
  const response=await fetch(path,options);
  let payload;
  try{payload=await response.json();}catch{payload=null;}
  if(response.redirected||!response.ok||!payload||typeof payload!=="object"||Array.isArray(payload)){
    const failure=new Error("Request failed");
    failure.status=response.status;
    failure.code=payload?.error?.code;
    failure.denied=response.redirected||[401,403].includes(response.status);
    throw failure;
  }
  return payload;
}
// Only an exact persisted receipt can identify this browser's request.
// Another reviewer can submit the same action, value and resulting revision.
function receiptMatches(row,m) {
  const e=row.event;
  return !!e && row.ref===m.ref && row.source===m.source && row.row===m.row &&
    row.version===m.expected_version+1 && e.request_id===m.request_id &&
    e.ref===m.ref && e.source===m.source && e.action===m.action && e.row===m.row &&
    e.expected_version===m.expected_version && e.batch===m.batch && e.scope==="applicant" &&
    e.policy===m.policy && e.final_state===row.state && !!row.recorded_at;
}
function reconcile(key,snapshot) {
  const m=remembered(key);
  if(!m)return;
  if(m.fingerprint!==snapshot.fingerprint||m.batch!==snapshot.batch||m.policy!==snapshot.policy){
    note(key,'conflict',"The batch has changed. Open the correct application before continuing.",true);
    return;
  }
  if(key===BATCH && snapshot.items.length===m.count && snapshot.count===m.count){
    clearMarker(m);
    note(key,'record',"The batch is ready. Select an application to inspect the results.");
    return;
  }
  if(key!==BATCH) {
    const row=snapshot.items.find(r=>r.ref===key);
    if(!row||row.source!==m.source||row.row!==m.row){
      note(key,'conflict',"The source or member has changed. Check application "+key+'.',true);
      return;
    }
    if(receiptMatches(row,m)){
      clearMarker(m);
      note(key,'confirmed',"The saved decision matches this request.");
      return;
    }
    if(row.event||row.version!==m.expected_version){
      // Leave the marker in place if there is no verifiable request ID.
      const other=row.event && row.event.request_id && row.event.request_id!==m.request_id &&
        row.event.source===row.source && row.event.ref===row.ref && row.event.batch===m.batch &&
        row.event.policy===m.policy && row.event.expected_version+1===row.version && !row.actions.length;
      if(other)clearMarker(m);
      note(key,'conflict',other?"Another request recorded a decision. Review the latest result.":
        "The record has changed. We could not confirm whether this request was saved.",!other);
      return;
    }
  }
  if(m.phase==='access-denied'){
    clearMarker(m);
    note(key,'rejected',"Access restored. The previous request was rejected. Check your selection before submitting again.");
    return;
  }
  if(m.phase==='conflict'){
    note(key,'conflict',"The application has changed. Check the latest record before continuing.",true);
    return;
  }
  note(key,m.phase==='ack'?'ack':'pending',m.phase==='ack'?
    "The server received the request. Check the latest record to confirm the result.":
    "Save status unknown. Check the result here. The app will not resend the request.",true);
}
function validSnapshot(s) {
  return s?.simulated===true && typeof s.batch==='string' && !!s.batch && typeof s.policy==='string' &&
    /^[a-f0-9]{64}$/.test(s.fingerprint)&&Number.isSafeInteger(s.count)&&s.count>0&&Array.isArray(s.items)&&
    new Set(s.items.map(x=>x.ref)).size===s.items.length &&
    s.items.every(x=>/^KK-\d{2,}$/.test(x.ref)&& x.source && Number.isSafeInteger(x.version) &&
      x.checks && Array.isArray(x.actions)&&Array.isArray(x.fields));
}
function link(ref){return "/cross?case="+encodeURIComponent(ref)}
function preferred(){
  return batch.items.find(r=>r.actions.includes("correct_application"))?.ref||
         batch.items.find(r=>r.state==="review")?.ref||batch.items[0]?.ref;
}
function draw(ref,original=false){
  $("start").hidden=batch.items.length>0;
  $("workspace").hidden=!batch.items.length;
  if(!batch.items.length){
    current=null;
    showFeedback(BATCH);
    syncControls();
    return;
  }
  const items=batch.items.filter(r=>!$("filter").value||r.state===$("filter").value);
  current=ref?items.find(r=>r.ref===ref):items[0];
  $("no-cases").hidden=!!current;
  $("totals").replaceChildren();
  for(const key of ["ready","review","corrected","followup"]){
    const box=el("div",states[key]);
    box.dataset.state=key;
    box.append(el("b",batch.items.filter(x=>x.state===key).length));
    $("totals").append(box);
  }
  $("items").replaceChildren();
  $("jump").replaceChildren();
  for(const item of items){
    const b=el("button",item.title,item===current?"chosen":"");
    b.dataset.ref=item.ref;
    if(item===current)b.setAttribute("aria-current","true");
    b.append(el("small",item.ref+" · "+states[item.state]));
    b.onclick=()=>{
      draw(item.ref);
      const selected=$("items").querySelector('[aria-current=true]');
      selected?.focus({preventScroll:true});
    };
    $("items").append(b);
    $("jump").add(new Option(item.ref+" · "+item.title+" · "+states[item.state],item.ref,false,item===current));
  }
  $("record").hidden=!current;
  if(!current){
    if(!items.length)$("jump").add(new Option("No applications",""));
    $("no-cases").textContent=ref?"Application unavailable. Check its reference or choose another entry.":"No applications have this status.";
    $("jump").selectedIndex=items.length?-1:0;
    showFeedback(ref||BATCH);
    syncControls();
    return;
  }
  history.replaceState(null,"",link(current.ref));
  const canCompare=!!current.before_review;
  const comparing=canCompare && original===true;
  $("history").hidden=!canCompare;
  $("original").setAttribute("aria-pressed",String(comparing));
  $("latest").setAttribute("aria-pressed",String(!comparing));
  $("version-label").textContent=comparing?"Version 1 · Read only":"Version "+current.version+" · "+(batch.storage || "Practice");
  const item=comparing?{...current,...current.before_review,actions:[],prefill:null,event:null}:current;
  $("ref").textContent=item.ref+"  ·  "+batch.batch;
  $("person").textContent=item.title;
  $("member").textContent=item.row?"Row "+item.row+" of "+item.members+" members":"Applicant not identified";
  $("status").className="tag "+item.state;
  $("status").textContent=comparing?"Before review":states[item.state];
  $("checks").replaceChildren();
  for(const [key,title] of Object.entries(checks)){
    const node=el("div"),code=item.checks[key];
    const value=code==="conflict"?(key==="photo"?"Readings differ":"Inconsistent"):labels[code];
    node.dataset.key=key;
    node.append(el("span",title),el("b",value,"tag "+code));
    $("checks").append(node);
  }
  $("reason").textContent=item.reason;
  $("values").replaceChildren();
  for(const f of item.fields){
    const tr=el("tr");
    tr.dataset.key=f.key;
    const th=el("th",names[f.key]);th.scope="row";tr.append(th);
    for(const [key,title] of [["ktp","KTP"],["kk","KK"],["application","Application"]]){
      const td=el("td");
      td.dataset.label=title;
      const value=f[key]||(key==="ktp"&&f.card_state==="absent"?"Not on KTP":"Missing");
      td.append(el("span",value));
      if(key==="ktp"&& !["absent","same"].includes(f.card_state))td.className="alert";
      if(key==="application"&&f.application_state!=="same")td.className="alert";
      if(td.className==="alert"){
        const code=key==="ktp"?f.card_state:f.application_state;
        td.append(el("small",code==="legacy"?"Legacy format":code==="missing"?"Unreadable":"Mismatch"));
      }
      if(key==="kk"&&f.key==="nik_raw"&&item.focus_digits.length){
        td.className="alert";
        td.append(el("small","Check digit positions "+item.focus_digits.join(", ")));
      }
      if(key==="application"&&f.original!==f.application){
        td.className="fixed";td.append(el("small","Previously "+f.original));
      }
      tr.append(td);
    }
    $("values").append(tr);
  }
  $("blocked").textContent="Household NIKs on hold · "+item.household_holds;
  $("choices").replaceChildren();$("preview").textContent="";
  $("review").hidden=!item.actions.length||locked(item.ref);
  $("save").textContent="Choose an action";
  $("save").disabled=true;
  for(const action of item.actions){
    const label=el("label");
    const radio=el("input");radio.type="radio";radio.name="action";radio.value=action;
    radio.onchange=()=>{
      if(current!==item||busy||locked(item.ref))return;
      const date=item.fields.find(f=>f.key==="birth_date_raw");
      $("preview").textContent=action==="correct_application"?
        "Change the date of birth on the application from "+date.application+" to "+date.kk+". The original KTP and KK values stay unchanged.":
        "The application stays on hold. This records the next step without sending a message.";
      $("save").textContent=action==="correct_application"?"Save correction":"Record follow-up";
      syncControls();
    };
    label.append(radio,document.createTextNode(actionLabel(action)));
    $("choices").append(label);
  }
  $("receipt").hidden=!item.event;
  if(item.event){
    const ev=item.event;
    $("event").textContent=actionLabel(ev.action)+(ev.new_value?" · "+ev.old_value+" → "+ev.new_value:"");
    $("stamp").textContent="Version "+item.version+" · "+ev.actor+" · "+new Date(item.recorded_at).toLocaleString("en-GB",{timeZone:"Asia/Jakarta"})+" WIB";
  }
  $("handoff").hidden=!item.prefill||locked(item.ref);
  $("handoff").open=false;
  $("prefill").replaceChildren();
  if(item.prefill)for(const [key,label] of Object.entries(names)){
    $("prefill").append(el("dt",label),el("dd",item.prefill[key]));
  }
  showFeedback(item.ref);
  $("announce").textContent=item.ref+" · "+states[item.state];
  syncControls();
}
function actionLabel(action){
  const labels={correct_application:"Correct the application date of birth",request_photo:"Request a clearer photo",verify_identity:"Check supporting documents",return_application:"Return the application"};
  return labels[action]||batch.action_labels[action]||"Check decision";
}
function selectedRef(){
  return new URLSearchParams(location.search).get("case")||undefined;
}
function hideStale(messageText){
  unavailable=true;
  if($("card").open)$("card").close();
  $("slip").removeAttribute("src");
  $("workspace").hidden=$("record").hidden=$("start").hidden=true;
  $("save-state").hidden=true;
  $("reload").textContent="Check access";
  message(messageText,true);
}
function applySnapshot(data,key){
  if(!validSnapshot(data)||(data.items.length&&data.items.length!==data.count)||
      (key&&key!==BATCH&&!data.items.length)){
    hideStale("The application data is incomplete. Reload to check the status.");
    $("reload").textContent="Check status";
    return;
  }
  batch=data;
  const label = batch.count === 1 ? "family card" : "family cards";
  $("batch-line").textContent = batch.batch + " · " + batch.count + " " + label + " · " + (batch.storage || "Practice");
  $("sample-count").textContent = batch.count + " " + label;
  for(const key of staleTabs){
    if(!remembered(key))feedback.delete(key);
  }
  staleTabs.clear();
  unavailable=false;
  $("reload").textContent="Reload";
  reconcile(BATCH,batch);
  for(const item of batch.items)reconcile(item.ref,batch);
  if(key&&key!==BATCH&&!batch.items.some(i=>i.ref===key))reconcile(key,batch);
  const requested=key===BATCH?undefined:key;
  let selected=requested||preferred();
  const shown=batch.items.find(x=>x.ref===selected);
  if(shown&&$("filter").value&&$("filter").value!==shown.state)$("filter").value="";
  message("");
  draw(selected);
  if(key===BATCH&&batch.items.length)message(feedback.get(BATCH)?.text||"Batch ready.");
}
async function readLatest(key,renew=false){
  try{
    if(renew||!config){
      config=await api("/api/config");
      if(!config.csrf_token)throw Error("Invalid config");
    }
    const data=await api("/api/cross");
    applySnapshot(data,key);
  }catch(error){
    if(error.denied){
      config=null;
      hideStale("Access interrupted. Restore your session, then check access to see the latest result.");
      return;
    }
    const marker=key&&remembered(key);
    if(marker && batch && !unavailable){
      const ack=marker.phase==="ack";
      const conflict=marker.phase==="conflict";
      note(key,ack?"ack":conflict?"conflict":"pending",ack?
         "The server received the request. The latest review history is unavailable.":conflict?
         "The application has changed. Check again after reconnecting.":
         "Save status unknown. Check again after reconnecting. The app will not resend the request.",true);
      message("");
      if(key!==BATCH)$("review").hidden=true;
      showFeedback(key);
    }else{
      unavailable=true;
      $("start").hidden=true;
      $("workspace").hidden=true;
      $("save-state").hidden=true;
      const ref=key||BATCH;
      $("reload").textContent=remembered(ref)?"Check status":"Reload";
      message(remembered(ref)?"Save status unknown. Check again after reconnecting.":
        "Unable to load records. Check your connection and reload.",true);
    }
  }
}
async function refresh(key=selectedRef()){
  if(busy)return;
  setBusy(true);
  message("Checking the latest records…");
  try{await readLatest(key,true);}
  finally{setBusy(false);}
}
function claim(key,action){
  if(locked(key))return null;
  const m={batch:batch.batch,fingerprint:batch.fingerprint,policy:batch.policy,
           count:batch.count,ref:key,request_id:crypto.randomUUID(),phase:"pending"};
  if(key!==BATCH)Object.assign(m,{source:current.source,row:current.row,action,expected_version:current.version});
  return remember(m)?m:null;
}
async function submitOnce(key,action){
  const m=claim(key,action);
  if(!m){
    if(storageError){showFeedback(key);return}
    await readLatest(key);return;
  }
  const processing=key===BATCH;
  const body=processing?{batch:m.batch,fingerprint:m.fingerprint}:
      {action:m.action,expected_version:m.expected_version,source:m.source,request_id:m.request_id};
  const endpoint=processing?"/api/cross/process":"/api/cross/"+key+"/review";
  note(key,"pending",processing?"Matching applications…":"Saving decision…",true);
  showFeedback(key);
  $("check-save").disabled=true;
  if(!processing)$("review").hidden=true;
  try{
    const response=await api(endpoint,body);
    if(typeof response.created==="boolean" &&
        (processing?response.count===m.count:response.version===m.expected_version+1))m.phase="ack";
  }catch(e){
    if(e.denied){
      if([401,403].includes(e.status))m.phase="access-denied";
      if(remembered(key)?.request_id===m.request_id)remember(m);
      config=null;
      hideStale("Access interrupted. Restore your session, then check the status. The app will not resend the request.");
      return;
    }
    if([400,422].includes(e.status)&&e.code&&clearMarker(m)){
      note(key,"rejected","The request was rejected. Check your selection before trying again.");
      if(!processing)draw(key);else showFeedback(key);
      return;
    }
    if(e.status===409)m.phase="conflict";
  }
  // The only path following a possibly committed write is a read.
  if(remembered(key)?.request_id===m.request_id)remember(m);
  await readLatest(key);
}
async function send(key,action){
  if(busy||unavailable||!batch||!config)return;
  if(key===BATCH && batch.items.length)return;
  if(key!==BATCH && (current?.ref!==key||$("review").hidden||!current.actions.includes(action)))return;
  if(locked(key)){showFeedback(key);syncControls();return;}
  setBusy(true);
  feedback.delete(key);
  message("");
  try{
    // Serialize only the claim, request and receipt read for this case in this origin.
    if(navigator.locks?.request){
      await navigator.locks.request(prefix+key,{ifAvailable:true},async lock=>{
        if(!lock){await readLatest(key);return;}
        await submitOnce(key,action);
      });
    }else{
      // Without a cross-tab lock we cannot guarantee a single submission.
      note(key,"blocked","To save decisions, open the workbench in a browser that supports Web Locks.",true);
      showFeedback(key);
    }
  }catch{
    note(key,"pending","Check the save status before continuing.",true);
    showFeedback(key);
  }finally{
    setBusy(false);
    const dest=!$("notice").hidden?$("notice"):!$("save-state").hidden?$("save-state"):$("receipt");
    if(!dest.hidden)dest.focus();
  }
}
$("review").onsubmit=event=>{
  event.preventDefault();
  const choice=$("choices").querySelector(":checked");
  if(choice&&current)send(current.ref,choice.value);
};
$("original").onclick=()=>draw(current.ref,true);
$("latest").onclick=()=>draw(current.ref);
$("filter").onchange=()=>{
  const filter=$("filter").value;
  draw(current&&(!filter||current.state===filter)?current.ref:undefined);
};
$("jump").onchange=e=>draw(e.target.value);
$("process").onclick=()=>send(BATCH);
$("reload").onclick=()=>refresh();
$("check-save").onclick=()=>refresh(batch?.items.length?selectedRef():BATCH);
$("show-card").onclick=()=>{const card=new URL(current.card_url,location.origin);if(card.origin!==location.origin)return;$("slip").src=card.href;$("card").showModal()};
$("close").onclick=()=>$("card").close();
$("open-case").onclick=()=>window.open(link(current.ref),"_blank","noopener");
window.addEventListener("storage",evt=>{
  if(!evt.key?.startsWith(prefix))return;
  const key=evt.key.slice(prefix.length);
  staleTabs.add(key);
  note(key,"pending","An update was made in another tab. Check the latest record.",true);
  if(key===(current?.ref||BATCH)&&!busy){
    // A neighbouring tab's completion must never reactivate this stale form.
    if(key!==BATCH)$("review").hidden=true;
    else $("process").hidden=true;
    showFeedback(key);
  }
});
refresh();
