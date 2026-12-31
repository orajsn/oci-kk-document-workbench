"use strict";

const $ = id => document.getElementById(id);
const statusLabels = {
  review: "Needs review", resubmit: "New photo needed",
  ready: "Matched", checking: "Checking"
};
const fieldLabels = {
  different: "Mismatch", match: "Match", unverified: "Unverified", pending: "Needs review"
};
const actionLabels = {
  confirm: "Matches image", correct: "NIK corrected", unreadable: "Unreadable"
};
const narrow = matchMedia("(max-width: 950px)");
let config;
let applications = [];
let jobs = [];
let current = null;
let selectedCase = null;
let detailSequence = 0;
let saving = false;
let submitting = false;
let proofReady = false;
let zoom = 1;

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

function notify(id, message = "", error = false) {
  const box = $(id);
  box.textContent = message;
  box.classList.toggle("error", error);
  box.hidden = !message;
}

async function api(url, body) {
  const options = {cache: "no-store", signal: AbortSignal.timeout(30000)};
  if (body) {
    options.method = "POST";
    options.redirect="error";
    options.headers = {
      "Content-Type": "application/json",
      "X-KK-Pilot-Token": config.csrf_token
    };
    options.body = JSON.stringify(body);
  }
  const response = await fetch(url, options);
  let payload;
  try {payload=await response.json();} catch {payload=null;}
  if (response.redirected || !response.ok || !payload || typeof payload!=="object") {
    const problem = new Error(payload?.error?.code || "REQUEST_FAILED");
    problem.access = response.redirected || [401,403].includes(response.status);
    problem.status = response.status;
    throw problem;
  }
  return payload;
}

function dateLabel(value) {
  if (!value) return "";
  const t = new Date(value);
  if (Number.isNaN(t.getTime())) return "";
  return t.toLocaleString("en-GB", {
    day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
    second: "2-digit", timeZone: "Asia/Jakarta"
  }) + " WIB";
}

function asset(path, job) {
  const url = new URL(path, location.origin);
  if (!path || url.origin !== location.origin) throw Error("Unexpected asset");
  if (job) url.searchParams.set("job", job);
  return url.pathname + url.search + url.hash;
}

function badge(status) {
  const tag = el("span", statusLabels[status] || "Unknown", "tag");
  tag.dataset.status = status;
  return tag;
}

function showJobs() {
  const selected = $("status-filter").value;
  const count = jobs.length;
  $("loading").hidden = true;
  $("empty").hidden = count > 0;
  $("saved").hidden = !count;
  $("queue-heading").textContent = "Applications (" + count + ")";
  const counters = $("counters");
  counters.replaceChildren();
  for (const [key, label] of Object.entries(statusLabels)) {
    const n = jobs.filter(item => item.status === key).length;
    const metric = el("span");
    metric.append(el("b", n), label);
    counters.append(metric);
  }
  const list = $("application-list");
  const offset = list.scrollTop;
  const items = jobs.filter(item => !selected || item.status === selected);
  list.replaceChildren();
  for (const item of items) {
    const button = el("button", null, "job");
    button.dataset.job = item.job;
    button.dataset.ref = item.ref;
    const subtitle = el("small");
    subtitle.append(el("span", item.ref), el("span", dateLabel(item.created)));
    button.append(subtitle, el("b", item.name), badge(item.status));
    if (item.job === current?.job) button.setAttribute("aria-current", "true");
    button.disabled = saving;
    button.onclick = () => {
      if (saving || !mayLeave()) return;
      openJob(item.job, true);
    };
    list.append(button);
  }
  if (!items.length) list.append(el("p", "No applications have this status."));
  list.scrollTop = offset;
}

function renderFields(fields) {
  const rows = $("field-rows");
  rows.replaceChildren();
  for (const field of fields) {
    const row = el("tr");
    row.dataset.field = field.key;
    row.dataset.state = field.state;
    const header = el("th", field.label);
    header.scope = "row";
    const displayDate = value => field.key === "birth_date_raw" && typeof value === "string"
      ? value.replace(/^(\d{4})-(\d{2})-(\d{2})$/, "$3-$2-$1") : value;
    const application = el("td", displayDate(field.application) || "—");
    application.dataset.label = "Application";
    const value = el("td", displayDate(field.effective) || "—");
    value.dataset.label = "Reviewed KK";
    if (field.original && field.original !== field.effective) {
      value.append(el("small", "Original reading · " + field.original));
    }
    if (field.key === "nik_raw" && field.input_state === "match" && field.state === "pending") {
      value.append(el("small", "The number matches the application. Check the digits on the card."));
    }
    if (field.key === "kk_number_raw" && field.input_state === "match" &&
        current.kk_header_evidence === "unverified") {
      value.append(el("small", "Check the KK number at the top of the image."));
    }
    const state = el("td");
    if (field.key === "birth_date_raw" && current.applicant_birth_evidence === "conflict") {
      row.dataset.state = "different";
      value.append(el("small", "The date on the card differs."));
    }
    state.append(el("span", row.dataset.state !== field.state ? "Check image" : (fieldLabels[field.state] || "Unverified"), "tag"));
    row.append(header, application, value, state);
    rows.append(row);
  }
}

function mayLeave() {
  return $("correction-form").hidden || !$("corrected-nik").value ||
    window.confirm("Discard the unsaved NIK correction?");
}

function setZoom(value) {
  zoom = Math.max(1, Math.min(4, value));
  for (const id of ["row-proof", "digit-image"]) {
    const frame = $(id);
    const pos = (frame.scrollLeft + frame.clientWidth / 2) / Math.max(frame.scrollWidth, 1);
    frame.dataset.zoom = zoom;
    frame.scrollLeft = zoom === 1 ? 0 : pos * frame.scrollWidth - frame.clientWidth / 2;
  }
  $("zoom-reset").textContent = zoom + "×";
  $("zoom-out").disabled = zoom === 1;
  $("zoom-in").disabled = zoom === 4;
}


// A newer revision could belong to another reviewer. Only matching request IDs
// confirm a specific write. The local marker never contains an identity value.
const pendingKey=(job,field)=>"kk.workbench.match.write.v1:"+job+":"+field;
const deniedStorage={phase:"storage"};
function lastWrite(job,field){
  try{
    const raw=localStorage.getItem(pendingKey(job,field));
    if(raw===null)return null;
    const m=JSON.parse(raw);
    if(!m?.id||!Number.isSafeInteger(m.version))return deniedStorage;
    return m;
  }catch{return deniedStorage;}
}
function markWrite(job,field,m){
  try{localStorage.setItem(pendingKey(job,field),JSON.stringify(m));return lastWrite(job,field)?.id===m.id;}
  catch{return false;}
}
function finishWrite(job,field,m){
  if(!m.id||lastWrite(job,field)?.id!==m.id)return;
  try{localStorage.removeItem(pendingKey(job,field));}catch{}
}
function writeText(m){
  switch(m.phase){
    case "access":return "Access interrupted. Restore your session and check the save status.";
    case "conflict":return "The application has changed. Check the latest record.";
    case "ack":return "The server responded. The latest result is unavailable.";
    case "storage":return "Allow site storage to save decisions.";
    default:return "Save status unknown. Check again after reconnecting. The app will not resend the request.";
  }
}
function checkWrite(job,field,version,decision){
  const m=lastWrite(job,field);
  if(!m)return null;
  if((decision&&version>m.version)||(m.phase==="access"&&version===m.version)){
    finishWrite(job,field,m);
    return lastWrite(job,field);
  }
  return m;
}
function suspendWrite(job,field,m,err){
  const rejected=!m.ack&&[400,422].includes(err.status)&&err.message!=="REQUEST_FAILED";
  if(rejected){finishWrite(job,field,m);return null;}
  m.phase=err.access&&!m.ack&&[401,403].includes(err.status)?"access":
    err.status===409?"conflict":m.ack?"ack":"uncertain";
  if(lastWrite(job,field)?.id===m.id)markWrite(job,field,m);
  if(err.access)denyAccess();
  return m;
}
function denyAccess(){
  config=null;
  $("saved").hidden=true;
  $("empty").hidden=true;
  $("matching-start").disabled=true;
  $("load-recovery").hidden=false;
  $("reload-workspace").textContent="Check access";
  notify("global-notice","Access interrupted. Restore the session, then check the save status. The request will not be resent.",true);
}
function blockDecision(m){
  $("actions").hidden=true;
  $("correction-form").hidden=true;
  $("change-decision").hidden=true;
  $("recheck-decision").hidden=false;
  notify("review-notice",writeText(m),true);
}
const followCheck=el("button","Check save status");
followCheck.type="button";
followCheck.hidden=true;
followCheck.onclick=()=>refresh();
$("save-followup").after(followCheck);
function showFollowLock(m){
  followCheck.hidden=!m;
  if(m){
    $("save-followup").hidden=true;
    $("followup-status").textContent=writeText(m);
  }
}

function setReviewControls() {
  const held = !proofReady || saving || !config || !!(current && selectedCase && lastWrite(current.job,selectedCase.key));
  for (const id of ["confirm-nik", "correct-nik", "save-correction", "unreadable-nik", "change-decision"]) {
    $(id).disabled = held;
  }
  for (const id of ["corrected-nik", "cancel-correction", "matching-start", "refresh", "status-filter"]) {
    $(id).disabled = saving || !config;
  }
  $("refresh").disabled=saving;
  for (const button of document.querySelectorAll(".review-choice, .job")) button.disabled = saving;
}

function openCase(c) {
  selectedCase = c;
  const pointer=new URL(location.href);
  pointer.searchParams.set("job",current.job);
  pointer.searchParams.set("row",String(c.row));
  window.history.replaceState(null,"",pointer.pathname+pointer.search);
  $("detail-job").href = pointer.pathname+pointer.search;
  const pending = current.cases.filter(item => !item.decision);
  $("case-count").textContent = pending.length
    ? pending.length + " of " + current.cases.length + " rows need review"
    : "All rows reviewed";
  const picker = $("case-picker");
  picker.replaceChildren();
  for (const item of current.cases) {
    const state = item.decision ? actionLabels[item.decision.action] : "Needs review";
    const button = el("button", "Row " + item.row + " · " + state, "review-choice");
    button.dataset.row = item.row;
    button.setAttribute("aria-pressed", String(item.key === c.key));
    button.onclick = () => {
      if (saving || item.key === selectedCase.key || !mayLeave()) return;
      notify("review-notice");
      openCase(item);
    };
    picker.append(button);
  }
  $("case-title").textContent = "Row " + c.row + " · " + (c.member_name || "Unreadable name") +
    (current.member_row === c.row ? " (applicant)" : "");
  const reasons = Array.isArray(c.reasons) ? c.reasons.filter(Boolean).join(" ") : c.reasons;
  $("case-reason").textContent = c.decision ? "Flagged for review · " + (reasons || c.topic) :
    reasons || c.topic || "Check the name and NIK on the same row.";
  $("stored-nik").textContent = c.stored || "—";
  $("actions").hidden = !!c.decision;
  $("change-decision").hidden = !c.decision;
  $("recheck-decision").hidden = true;
  $("correction-form").hidden = true;
  $("corrected-nik").value = "";
  $("input-note").textContent = "";
  const history = $("decision-history");
  history.hidden = !c.decision;
  if (c.decision) {
    const decision = c.decision;
    const value = decision.action === "confirm" ? c.stored : decision.value;
    history.replaceChildren(
      el("b", actionLabels[decision.action] + (value ? " · " + value : "")),
      el("small", ["Revision " + c.revision, decision.operator, dateLabel(decision.time)].filter(Boolean).join(" · "))
    );
  }
  const waiting=checkWrite(current.job,c.key,c.revision,c.decision);
  if(waiting)blockDecision(waiting);
  proofReady = false;
  setReviewControls();
  $("proof-warning").textContent = "Loading the member row…";
  const row = el("img");
  const crop = el("img");
  row.alt = "Row " + c.row + " on the original KK";
  crop.alt = "Printed NIK on row " + c.row;
  $("row-proof").replaceChildren(row);
  $("digit-image").replaceChildren(crop);
  setZoom(1);
  row.src = asset(c.context, current.job);
  crop.src = asset(c.image, current.job);
  Promise.all([row.decode(), crop.decode()]).then(() => {
    if (!row.isConnected) return;
    proofReady = true;
    $("proof-warning").textContent = "";
    setReviewControls();
  }).catch(() => {
    if (row.isConnected) $("proof-warning").textContent = "Image unavailable. Refresh the page before checking this NIK.";
  });
}

function display(data, caseKey) {
  current = data;
  selectedCase = null;
  $("record").hidden = false;
  $("application-ref").textContent = [data.ref, dateLabel(data.created)].filter(Boolean).join(" · ");
  $("applicant").textContent = data.name;
  $("member-line").textContent = data.member_row
    ? "Applicant on row " + data.member_row + " of the KK" : "Applicant row not identified";
  $("match-status").textContent = "Applicant · " + (statusLabels[data.status] || "Unknown");
  const family = $("family-status");
  const rows = data.household_review_rows || [];
  family.dataset.status = data.household_status;
  const labels = {checking:"Checking",ready:"All NIKs verified",review:"Needs review",resubmit:"New photo needed"};
  family.textContent = (labels[data.household_status] || "Needs review") + (rows.length ? " · Rows " + rows.join(", ") : "");
  $("match-status").dataset.status = data.status;
  $("match-reason").textContent = data.next_step === "retake" && data.status === "review"
    ? "Consider asking for a clearer image. " + data.reason : data.reason;
  for (const key of ["extraction", "application", "consistency"]) {
    const check = $("check-" + key);
    check.dataset.check = data.checks?.[key] || "unknown";
    check.textContent = data.check_labels?.[key] || "Unchecked";
  }
  renderFields(data.fields);
  $("detail-job").href = "/matching?job=" + encodeURIComponent(data.job);
  $("export-job").href = asset(data.export_url);
  $("followup").hidden = !data.next_action && !data.followup;
  $("save-followup").hidden = !!data.followup;
  $("followup-label").textContent = data.followup?.label || data.followup_label || "";
  $("followup-status").textContent = data.followup
    ? "Recorded " + dateLabel(data.followup.time) + ". The application remains on hold."
    : "This records the next step without sending a message to the applicant.";
  showFollowLock(checkWrite(data.job,"followup",data.version,data.followup));
  $("review").hidden = !data.cases.length;
  $("correction-form").hidden = true;
  if (data.cases.length) {
    const reference=new URLSearchParams(location.search);
    const selectedRow=reference.get("job")===data.job?Number(reference.get("row")):null;
    const target = data.cases.find(c => c.key === caseKey) || data.cases.find(c=>c.row===selectedRow) ||
      data.cases.find(c => !c.decision && c.row === data.member_row) ||
      data.cases.find(c => !c.decision) || data.cases.find(c => c.row === data.member_row) || data.cases[0];
    openCase(target);
  }
  showJobs();
}

async function openJob(job, navigate = false, caseKey = null) {
  const sequence = ++detailSequence;
  if (navigate) history.replaceState(null, "", "/matching?job=" + encodeURIComponent(job));
  if (narrow.matches) $("queue").open = false;
  $("record").hidden = true;
  notify("review-notice");
  notify("detail-progress", "Loading results…");
  try {
    const data = await api("/api/matching/" + encodeURIComponent(job));
    if (sequence !== detailSequence) return;
    if (data.job !== job) throw Error("Wrong job");
    notify("detail-progress");
    display(data, caseKey);
    if (navigate) $("applicant").focus({preventScroll: false});
  } catch (err) {
    if (sequence !== detailSequence) return;
    if(err.access){denyAccess();return;}
    current = null;
    selectedCase = null;
    notify("detail-progress", "Unable to open this application. Refresh the list or select a different record.", true);
    showJobs();
  }
}

async function loadIndex() {
  const data = await api("/api/matching");
  applications = data.applications;
  jobs = data.jobs;
  verifyIntake();
  $("sample-ref").replaceChildren(new Option("All examples (" + applications.length + ")", ""));
  $("sample-list").replaceChildren();
  for (const app of applications) {
    const caption = app.ref + " · " + app.name;
    $("sample-ref").add(new Option(caption, app.ref));
    const button = el("button", caption);
    button.onclick = () => openSimulation(app.ref);
    $("sample-list").append(button);
  }
  $("matching-start").disabled = !applications.length || saving;
  $("load-recovery").hidden = true;
  showJobs();
}

async function refresh() {
  if (saving || !mayLeave()) return;
  const job = new URLSearchParams(location.search).get("job");
  const caseKey = selectedCase?.key;
  notify("global-notice");
  $("refresh").disabled = true;
  try {
    config = await api("/api/config");
    await loadIndex();
    if (job || jobs.length) await openJob(job || jobs[0].job, false, caseKey);
  } catch (err) {
    if(err.access){denyAccess();return;}
    $("loading").hidden = true;
    $("load-recovery").hidden = false;
    notify("global-notice", "Unable to load the applications. Check that the server is running.", true);
  } finally {
    $("refresh").disabled = saving;
  }
}

function chooseSample() {
  const selected = applications.find(app => app.ref === $("sample-ref").value);
  $("single-upload").hidden = !selected;
  $("sample-file").value = "";
  $("submission-status").textContent = "";
  if (selected) {
    $("download-sample").href = asset(selected.image);
    $("download-sample").download = selected.filename;
  }
  $("submit-simulation").textContent = selected ? "Process application" : "Process " + applications.length + " applications";
}

function openSimulation(ref = "") {
  if (saving || submitting || !mayLeave()) return;
  $("sample-ref").value = ref;
  chooseSample();
  $("simulation-dialog").showModal();
}

async function fileContent(file) {
  if (!file.size || file.size > config.max_upload_bytes) throw Error("SIZE");
  const reader = new FileReader();
  return new Promise((resolve, reject) => {
    reader.onload = () => resolve(reader.result.split(",")[1]);
    reader.onerror = () => reject(Error("FILE"));
    reader.readAsDataURL(file);
  });
}


async function exclusive(key,fn) {
  if(!navigator.locks?.request){
    notify("global-notice","Use a browser that supports Web Locks to save decisions.",true);
    return;
  }
  await navigator.locks.request("kk.workbench.match."+key,{ifAvailable:true},async lock=>{
    if(lock)await fn();
    else notify("global-notice","Another tab is processing this application. Refresh the list to check progress.",true);
  });
}
// Match the existing URL-namespace UUIDv5 used by MatchingService.submit.
// The job key identifies a request even if two rows have identical inputs.
async function intakeJob(id) {
  const namespace=Uint8Array.from([107,167,184,17,157,173,17,209,128,180,0,192,79,212,48,200]);
  const name=new TextEncoder().encode("kk-practice-v1/"+id);
  const data=new Uint8Array(namespace.length+name.length);
  data.set(namespace);data.set(name,namespace.length);
  const bytes=new Uint8Array(await crypto.subtle.digest("SHA-1",data)).slice(0,16);
  bytes[6]=(bytes[6]&15)|80;bytes[8]=(bytes[8]&63)|128;
  return Array.from(bytes,(v,i)=>([4,6,8,10].includes(i)?"-":"")+v.toString(16).padStart(2,"0")).join("");
}
function verifyIntake(){
  const held=[];
  for(const sample of applications){
    const m=lastWrite("intake",sample.ref);
    if(!m)continue;
    if(m.job&&jobs.some(x=>x.job===m.job&&x.ref===sample.ref))finishWrite("intake",sample.ref,m);
    else held.push(sample.ref);
  }
  if(held.length)notify("global-notice","Waiting for "+held.join(", ")+". Refresh the list to check the status. The request will not be resent.",true);
  return held;
}

function submitApplications(event){
  event.preventDefault();
  return exclusive("intake",submitSelected);
}
async function submitSelected() {
  if (submitting || saving) return;
  const ref = $("sample-ref").value;
  const samples = applications.filter(item => !ref || item.ref === ref);
  const file = ref && $("sample-file").files[0];
  const received = [];
  const failed = [];
  const uncertain = [];
  submitting = true;
  notify("global-notice");
  const progress = $("submission-status");
  if(samples.some(s=>lastWrite("intake",s.ref))){
    progress.textContent="An earlier request is still pending. Close this dialog and refresh the list.";
    submitting=false;
    return;
  }
  const controls = $("simulation-form").querySelectorAll("input,select,button");
  for (const control of controls) control.disabled = true;
  try {
    for (const [index, item] of samples.entries()) {
      progress.textContent = "Processing " + (index + 1) + " of " + samples.length + " applications…";
      const body = {ref: item.ref, request_id: crypto.randomUUID()};
      if (file) {
        try {
          body.content_base64 = await fileContent(file);
        } catch {
          progress.textContent = "Unable to read the file. Select the downloaded sample again.";
          return;
        }
      }
      const mark={id:body.request_id,job:await intakeJob(body.request_id),version:1,phase:"pending"};
      if(lastWrite("intake",item.ref)||!markWrite("intake",item.ref,mark)){
        uncertain.push(item.ref);break;
      }
      try {
        const saved = await api("/api/matching/submit", body);
        if (saved.job!==mark.job)throw Error("Missing receipt");
        finishWrite("intake",item.ref,mark);
        received.push(saved.job);
      } catch (err) {
        if(err.access){
          if([401,403].includes(err.status))finishWrite("intake",item.ref,mark);
          $("simulation-dialog").close();denyAccess();return;
        }
        if([400,422].includes(err.status)&&err.message!=="REQUEST_FAILED"){
          finishWrite("intake",item.ref,mark);
          failed.push(item.ref);
        } else {
          uncertain.push(item.ref);
          break;
        }
      }
    }
    if (failed.length && !received.length && !uncertain.length) {
      progress.textContent = file
        ? "The file was rejected. Use the original sample image for this application."
        : "Request rejected. Refresh the page before trying again.";
      return;
    }
    $("simulation-dialog").close();
    $("status-filter").value = "";
    let message = received.length + " of " + samples.length + " applications saved.";
    if (failed.length) message += " Rejected · " + failed.join(", ") + ".";
    if (uncertain.length) {
      message += " Status for " + uncertain.join(", ") + " is unknown. Processing stopped. Check the application list before continuing.";
    }
    notify("global-notice", message, !!(failed.length || uncertain.length));
    await loadIndex();
    const priority = received.find(id => jobs.some(job => job.job === id && job.status === "review"));
    if (received.length) await openJob(priority || received[0], true);
  } catch {
    $("simulation-dialog").close();
    $("load-recovery").hidden = false;
    notify("global-notice", "Refresh the list to check which applications were saved.", true);
  } finally {
    submitting = false;
    for (const control of controls) control.disabled = false;
  }
}

function saveDecision(action,value=null){
  const job=current?.job, field=selectedCase?.key;
  if(!job||!field||saving)return;
  return exclusive(pendingKey(job,field),async()=>{
    if(current?.job===job&&selectedCase?.key===field)await sendDecision(action,value);
  });
}
async function sendDecision(action, value = null) {
  if (saving || !proofReady || !selectedCase || !config) return;
  const item = selectedCase;
  const job = current.job;
  const body = {
    action, value, expected_revision: item.revision,
    request_id: crypto.randomUUID(), source_job_id: job
  };
  saving = true;
  setReviewControls();
  const m={id:body.request_id,version:item.revision,phase:"pending"};
  const prior=lastWrite(job,item.key);
  if(prior||!markWrite(job,item.key,m)){
    saving=false;blockDecision(prior||deniedStorage);setReviewControls();return;
  }
  notify("review-notice", "Saving review for row " + item.row + "…");
  try {
    const receipt = await api("/api/nik-review/" + encodeURIComponent(item.key) + "/decision", body);
    m.ack = true;
    if (receipt.request_id !== m.id || receipt.revision !== item.revision + 1) throw Error("Wrong revision");
    const data = await api("/api/matching/" + encodeURIComponent(job));
    const updated = data.cases.find(c => c.key === item.key && c.row === item.row);
    if (data.job !== job || !updated || updated.revision !== receipt.revision ||
        updated.decision?.request_id !== m.id || updated.decision?.action !== action || (action === "correct" && updated.decision.value !== value)) {
      throw Error("Unconfirmed state");
    }
    jobs = jobs.map(entry => entry.job === job ? {...entry, status: data.status, reason: data.reason, household_status: data.household_status} : entry);
    display(data, item.key);
    const remaining = data.cases.filter(c => !c.decision).length;
    const followup = remaining ? " Rows left to review · " + remaining : "";
    notify("review-notice","The latest record for row " + item.row + " has loaded." + followup);
  } catch(err) {
    const pending=suspendWrite(job,item.key,m,err);
    if(!pending){
      notify("review-notice","The decision was rejected. Check your selection and the digits you entered.",true);
    }else if(!err.access){
      blockDecision(pending);
    }
  } finally {
    saving=false;
    setReviewControls();
  }
}

$("save-followup").onclick=()=>{
  const job=current?.job;
  if(!job||saving)return;
  return exclusive(pendingKey(job,'followup'),async()=>{
    if(current?.job===job)await sendFollowup();
  });
};
async function sendFollowup(){
  if(!config||saving||!current?.next_action||current.followup)return;
  const {job,version,next_action}=current;
  const prior=lastWrite(job,"followup");
  const m={id:crypto.randomUUID(),version,phase:"pending"};
  if(prior||!markWrite(job,"followup",m)){showFollowLock(prior||deniedStorage);return;}
  saving=true;
  setReviewControls();
  $("save-followup").disabled=true;
  try {
    const url="/api/matching/"+encodeURIComponent(job);
    const saved=await api(url+"/followup",{action:next_action,expected_version:version,request_id:m.id});
    m.ack=true;
    const latest=await api(url);
    if(saved.request_id!==m.id||latest.followup?.request_id!==m.id||latest.version!==saved.version||latest.job!==job||latest.version!==version+1)throw Error("Receipt changed");
    display(latest);
  }catch(err){
    const pending=suspendWrite(job,"followup",m,err);
    if(!pending)$("followup-status").textContent="The update was rejected. Check the selected follow-up.";
    else if(!err.access)showFollowLock(pending);
  }finally{
    saving=false;
    setReviewControls();
    $("save-followup").disabled=false;
  }
};

function editCorrection(enabled) {
  $("input-note").textContent = "";
  $("corrected-nik").value = "";
  $("actions").hidden = enabled || !!selectedCase.decision;
  $("change-decision").hidden = enabled || !selectedCase.decision;
  $("correction-form").hidden = !enabled;
  if (enabled) $("corrected-nik").focus();
}

for (const [value, label] of Object.entries(statusLabels)) {
  $("status-filter").add(new Option(label, value));
}
$("status-filter").onchange = showJobs;
$("refresh").onclick = refresh;
$("reload-workspace").onclick = refresh;
$("matching-start").onclick = () => openSimulation();
$("simulation-form").onsubmit = submitApplications;
$("sample-ref").onchange = chooseSample;
$("cancel-simulation").onclick = () => $("simulation-dialog").close();
$("simulation-dialog").oncancel = event => { if (submitting) event.preventDefault(); };
$("zoom-in").onclick = () => setZoom(zoom + 1);
$("zoom-out").onclick = () => setZoom(zoom - 1);
$("zoom-reset").onclick = () => setZoom(1);
$("confirm-nik").onclick = () => saveDecision("confirm");
$("unreadable-nik").onclick = () => saveDecision("unreadable");
$("correct-nik").onclick = () => editCorrection(true);
$("cancel-correction").onclick = () => editCorrection(false);
$("change-decision").onclick = () => {
  $("change-decision").hidden = true;
  $("actions").hidden = false;
  $("confirm-nik").focus();
};
$("recheck-decision").onclick = refresh;
$("correction-form").onsubmit = event => {
  event.preventDefault();
  const value = $("corrected-nik").value;
  if (!/^000000[0-9]{10}$/.test(value)) {
    $("input-note").textContent = "Enter the 16-digit sample NIK starting with 000000, without spaces.";
    return;
  }
  if (value === String(selectedCase.stored).replace(/[ .-]/g, "")) {
    $("input-note").textContent = "The digits match the original reading. Select Cancel, then Matches image.";
    return;
  }
  saveDecision("correct", value);
};
$("source-open").onclick = () => {
  const image = el("img");
  image.alt = "Family card for application " + current.ref;
  image.src = asset(current.image);
  $("full-source").replaceChildren(image);
  $("source-title").textContent = "Family card · " + current.ref;
  $("source-dialog").showModal();
};
$("close-source").onclick = () => $("source-dialog").close();
narrow.addEventListener("change", () => { $("queue").open = !narrow.matches; });
refresh();
