// No network: use only synthetic in-memory fixtures at a different loopback origin.
const {chromium}=require('playwright');
const fs=require('fs'),path=require('path'),assert=require('node:assert/strict');
const root='http://127.0.0.1:47831';
const assets=Object.fromEntries(['html','js','css'].map(k=>[k,fs.readFileSync(path.join(__dirname,"..","web","cross."+k),'utf8')]));
const clone=x=>JSON.parse(JSON.stringify(x));
const makeRow=(n)=>{
 const differences=['nik_raw','full_name','birth_date_raw','kk_number_raw','relationship_to_head'].map((key,i)=>{
   const val=['0000000101000001','SAMPLE PERSON','01-01-2000','0000000000000100','ANAK'][i];
   return {key,kk:val,ktp:i>2?null:val,application:i===2?'02-01-2000':val,original:i===2?'02-01-2000':val,
           card_state:i>2?'absent':'same',application_state:i===2?'different':'same'};
 });
 return {ref:'KK-'+String(n).padStart(2,'0'),title:'SAMPLE PERSON '+n,source:String(n).padStart(64,'0'),version:1,event:null,
   row:2,members:3,initial_state:'review',state:'review',household_holds:0,reason:'Check date of birth.',
   actions:['correct_application','return_application'],focus_digits:[],fields:differences,
   checks:{photo:'supported',ktp:'match',application:'different',consistency:'consistent'},prefill:null};
};
const fresh=()=>({policy:'cross-1',batch:'QA-SIM-01',fingerprint:'a'.repeat(64),count:2,simulated:true,
  items:[makeRow(5),makeRow(11)],action_labels:{correct_application:'Correct the date of birth',return_application:'Return application'}});
function commit(db,req,changes={}){
  const r=db.items[0];
  r.before_review=clone(r);
  r.version=2;r.recorded_at='2026-12-30T08:00:00Z';r.state='corrected';r.actions=[];r.reason='Data sudah diperiksa.';
  r.event={...req,policy:db.policy,scope:'applicant',batch:db.batch,actor:'Practice reviewer',row:r.row,ref:r.ref,final_state:'corrected',
    field:'birth_date_raw',old_value:'02-01-2000',new_value:'01-01-2000',...changes};
  r.fields[2].application=r.fields[2].kk;r.fields[2].application_state='same';r.checks.application='match';
  r.prefill=Object.fromEntries(r.fields.map(x=>[x.key,x.kk]));
}
async function setup(b,mode,width=390){
 const ctx=await b.newContext({viewport:{width,height:890},isMobile:width<700,hasTouch:width<700,serviceWorkers:'block'});
 const t={ctx,mode,posts:[],gets:0,db:fresh(),denyGet:false,errors:[],unexpected:[],sent:0};
 if(mode.startsWith('batch'))t.db.items=[];
 await ctx.route('**/*',async route=>{
    const r=route.request(),u=new URL(r.url());
    if(u.origin!==root){t.unexpected.push('foreign origin');return route.abort()}
    const payload=(value,status=200)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(value)});
    if(r.method()==='GET'){
      const ext={'/cross':'html','/cross.js':'js','/cross.css':'css'}[u.pathname];
      if(ext)return route.fulfill({status:200,contentType:{html:'text/html',css:'text/css',js:'text/javascript'}[ext],body:assets[ext]});
      if(u.pathname==='/api/config')return payload({csrf_token:'qa-only'});
      if(u.pathname==='/api/cross'){
         t.gets++;
         if(t.denyGet===true)return route.abort();
         if(t.denyGet===403)return route.fulfill({status:403,contentType:'text/html',body:'Access ended'});
         if(t.denyGet===500)return payload({},500);
         return payload(t.db);
      }
      if(u.pathname==='/favicon.ico')return route.fulfill({status:204,body:''});
    }
    if(r.method()!=='POST'||!['/api/cross/KK-05/review','/api/cross/process'].includes(u.pathname)){
      t.unexpected.push(r.method()+' '+u.pathname);return route.abort();
    }
    const req=r.postDataJSON();t.posts.push(req);t.sent++;
    if(mode==='redirect')return route.fulfill({status:307,headers:{Location:root+'/follow'}});
    if(mode==='rejected') return payload({error:{code:'BAD_REQUEST'}},400);
    if(mode==='conflict'){commit(t.db,req,{request_id:crypto.randomUUID()});return payload({error:{code:'SOURCE_CHANGED'}},409)}
    if(mode==='empty-conflict')return payload({error:{code:'SOURCE_CHANGED'}},409);
    if(mode==='other')commit(t.db,req,{request_id:crypto.randomUUID()});
    if(mode==='wrong-action')commit(t.db,req,{action:'return_application'});
    if(mode==='wrong-source')commit(t.db,req,{source:'9'.repeat(64)});
    if(mode==='no-proof'){commit(t.db,req);t.db.items[0].event=null}
    if(mode==='missing')t.db.items.shift();
    if(mode==='expired')return route.fulfill({status:401,contentType:'text/html',body:'Sign in'});
    if(mode==='forbidden')return payload({error:{code:'FORBIDDEN'}},403);
    if(mode==='post-ack'||mode==='success'||mode==='delayed-get'){
      commit(t.db,req);
      if(mode==='post-ack')t.denyGet=true;
      if(mode==='delayed-get')t.denyGet=403;
      return payload({created:true,version:2},201);
    }
    if(mode==='lost-both'||mode==='batch-lost')t.denyGet=true;
    if(mode==='immediate')commit(t.db,req);
    if(mode==='bad-json')return route.fulfill({status:201,contentType:'application/json',body:'{'});
    if(mode==='server')return payload({error:{code:'TEMPORARY'}},503);
    return route.abort();
 });
 t.page=await ctx.newPage();
 t.page.setDefaultTimeout(4200);
 t.page.on('pageerror',e=>t.errors.push(e.message));
 await t.page.goto(root+'/cross'+(mode.startsWith('batch')?'':'?case=KK-05'));
 await t.page.locator(mode.startsWith('batch')?'#process':'#record').waitFor();
 return t;
}
async function send(t){
 const p=t.page;
 if(t.mode.startsWith('batch'))await p.locator('#process').click();
 else{
    await p.locator('input[value=correct_application]').check();
    await p.locator('#save').click();
 }
 await p.waitForFunction(()=>!document.getElementById('reload').disabled);
 assert.equal(t.sent,1);
}
async function finish(t){
 assert.deepEqual(t.errors,[]);assert.deepEqual(t.unexpected,[]);assert.equal(t.sent,1);
 await t.ctx.close();
}

const modes=['lost-both','other','success','post-ack','delayed-get','immediate','expired','forbidden','rejected','conflict','empty-conflict','server','bad-json','delayed','no-proof','wrong-action','wrong-source','missing','batch-lost','newtab','two-tabs','redirect','race'];
async function trial(b,mode){
 const t=await setup(b,mode,mode==='other'?1366:mode==='rejected'?320:390);
 const p=t.page;
 const hidden=async id=>assert.equal(await p.locator('#'+id).isVisible(),false,'must hide '+id);
 const phase=async exp=>assert.equal(await p.locator('#save-state').getAttribute('data-state'),exp,mode);
 const checked=async()=>await p.waitForFunction(()=>!document.getElementById('reload').disabled);
 const click=async sel=>{await p.locator(sel).click();await checked()};
 const reload=async()=>{await p.reload();await checked()};

 let second;
 if(mode==='two-tabs'||mode==='race'){
   second=await t.ctx.newPage();
   await second.goto(root+'/cross?case=KK-05');
   await second.locator('#record').waitFor();
   await second.locator('input[value=correct_application]').check();
 }
 if(mode==='race'){
    await p.locator('input[value=correct_application]').check();
    await Promise.all([p,second].map(o=>o.locator('#review').evaluate(f=>f.requestSubmit())));
    await p.waitForTimeout(280);
    assert.equal(t.sent,1);
 }else await send(t);
 const q=t.posts[0];
 const initial=await p.locator('#save-state').getAttribute('data-state');
 assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
 const store=await p.evaluate(()=>JSON.stringify(localStorage));
 assert.doesNotMatch(store,/SAMPLE PERSON|01-01-2000|02-01-2000|qa-only/);
 if(['other','conflict'].includes(mode)){
   await phase('conflict');await hidden('save');
   const msg=await p.locator('#result-message').innerText();
   assert.match(msg,/Another request/);assert.doesNotMatch(msg,/saved by you|matches this request/i);

   await reload();await hidden('save');
   assert.equal(await p.locator('#receipt').isVisible(),true);
   assert.notEqual(await p.locator('#save-state').getAttribute('data-state'),'confirmed');
 }else if(mode==='immediate'||mode==='success'){
   await phase('confirmed'); await hidden('save');
   assert.equal(await p.locator('#receipt').isVisible(),true);
 }else if(mode==='expired'||mode==='forbidden'||mode==='delayed-get'){
   await hidden('workspace');await hidden('save');
   assert.match(await p.locator('#notice').innerText(),/Access interrupted/);
   t.denyGet=false;
   await click('#reload');
   await phase(mode==='delayed-get'?'confirmed':'rejected');
   if(mode==='delayed-get')await hidden('save');
 }else if(mode==='rejected'){
   await phase('rejected');assert.doesNotMatch(store,/kk\.workbench\.cross\.receipt/);
   assert.equal(await p.locator('#save').isDisabled(),true);
   await p.locator('input[value=correct_application]').check();
   assert.equal(await p.locator('#save').isEnabled(),true);
   assert.match(await p.locator('#preview').innerText(),/date of birth on the application/);

 }else if(mode==='batch-lost'){
   await phase('pending');await hidden('process'); t.denyGet=false;
   await reload();await hidden('process');
   await click('#check-save');await hidden('process');
   t.db=fresh();await click('#check-save');await hidden('process');
   assert.equal(await p.locator('#record').isVisible(),true);
 }else if(mode==='missing'){
   t.denyGet=false;await hidden('save');assert.doesNotMatch(await p.locator('body').innerText(),/SAMPLE PERSON 11/);
   await reload();await hidden('save');
 }else if(mode==='two-tabs'||mode==='race'){
   await second.locator('#check-save').waitFor();
   assert.equal(await second.locator('#save').isVisible(),false);
   await second.reload();
   await second.locator('#check-save').waitFor();
   assert.equal(await second.locator('#save').isVisible(),false);
 }else if(mode==='newtab'){
   const next=await t.ctx.newPage();await next.goto(root+'/cross?case=KK-05');
   await next.locator('#check-save').waitFor();
   assert.equal(await next.locator('#save').isVisible(),false);
   await next.locator('#jump').selectOption('KK-11');
   assert.equal(await next.locator('#review').isVisible(),true);
   await next.locator('#jump').selectOption('KK-05');
   assert.equal(await next.locator('#save').isVisible(),false);
 }else{
   await hidden('save');
   if(['no-proof','wrong-action','wrong-source','empty-conflict'].includes(mode)){
     await phase('conflict');
     assert.doesNotMatch(await p.locator('#result-message').textContent(),/saved by you|matches this request/i);
     await hidden('handoff');await reload();await phase('conflict');await hidden('save');
   }else{
      await phase(mode==='post-ack'?'ack':'pending');

      t.denyGet=false;
      if(mode!=='post-ack'){
        await reload();await phase('pending');await hidden('save');
        await click('#check-save');await hidden('save');
        await p.locator('#review').evaluate(f=>f.dispatchEvent(new Event('submit',{cancelable:true,bubbles:true})));
        assert.equal(t.sent,1);
        commit(t.db,q);
      }
      await click('#check-save');await phase('confirmed');await hidden('save');
      assert.equal(await p.locator('#receipt').isVisible(),true);
   }
 }
 await finish(t);return {mode,posts:t.sent,gets:t.gets,initial};
}

(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.CHROMIUM_PATH||undefined});
  try {
    for (const mode of modes) {
      try { await trial(browser, mode); }
      catch (error) { throw new Error("Case " + mode + " failed", {cause:error}); }
    }
    console.log(modes.length + " recovery scenarios passed. Each issued exactly one simulated POST.");
  } finally { await browser.close(); }
})().catch(err=>{console.error(err); process.exitCode=1;});
