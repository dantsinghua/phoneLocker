// Optional independent DOM integration. Database, cookies and downloads use the real app.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import vm from 'node:vm';
import {pathToFileURL} from 'node:url';

const [python, db] = process.argv.slice(2);
const moduleName = process.env.CABINET_HAPPY_DOM;
const {Window} = await import(moduleName ? pathToFileURL(moduleName).href : 'happy-dom');
const child = spawn(python,['-X','utf8','-m','tests.test_acceptance_http','--browser-bridge',db],{stdio:['pipe','pipe','inherit']});
const responses = new Map(), source = createInterface({input:child.stdout}), browsers=[], history=[];
const downloadOwners = new WeakMap(), objectUrls = new Map();
let seq=0, requests=0;
source.on('line',line=>{
  let reply;
  try {reply=JSON.parse(line)} catch(error){for(const wait of responses.values())wait.reject(error);return}
  const work=responses.get(reply.seq);
  if(work){responses.delete(reply.seq);work.resolve(reply)}
});
child.on('exit',code=>{
  for(const promise of responses.values())promise.reject(new Error('WSGI bridge exit '+code));
  responses.clear();
});
function wire(window,method,path,body,headers={}){
  const id=++seq;
  return new Promise((resolve,reject)=>{
    responses.set(id,{resolve,reject});
    child.stdin.write(JSON.stringify({seq:id,window,method,path,body,headers})+'\n',err=>{
      if(err){responses.delete(id);reject(err)}
    });
  });
}
async function wait(predicate,description){
  const stop=Date.now()+8000;
  do{
    if(predicate())return;
    await new Promise(resolve=>setTimeout(resolve,20));
  } while(Date.now()<stop);
  throw Error('Timed out waiting for '+description);
}
async function browser(account){
  const w=new Window({url:'http://localhost/',settings:{disableCSSFileLoading:true,disableJavaScriptFileLoading:true}});
  browsers.push(w);
  const d=w.document,downloads=[];
  downloadOwners.set(d,downloads);
  w.URL.createObjectURL=blob=>{const key='blob:qa-'+objectUrls.size;objectUrls.set(key,blob);return key;};
  w.URL.revokeObjectURL=()=>{};
  const clickLink=w.HTMLAnchorElement.prototype.click;
  w.HTMLAnchorElement.prototype.click=function(){
    if(this.download){
      downloadOwners.get(this.ownerDocument).push({name:this.download,blob:objectUrls.get(this.href)||objectUrls.get(this.getAttribute('href'))});
      return;
    }
    clickLink.call(this);
  };
  w.scrollTo=()=>{};
  w.fetch=async (url,options={})=>{
    const parsed=new URL(url,'http://localhost/');
    assert.equal(parsed.origin,'http://localhost');
    const reply=await wire(account,options.method||'GET',parsed.pathname+parsed.search,
                            options.body?JSON.parse(options.body):undefined,options.headers||{});
    history.push([account,options.method||'GET',parsed.pathname,reply.status]);
    requests++;
    const bytes=Uint8Array.from(Buffer.from(reply.base64,'base64'));
    return new Response(bytes,{status:reply.status,headers:reply.headers});
  };
  const html=await (await w.fetch('/')).text();
  const files=Array.from(html.matchAll(/<script\b[^>]*\bsrc="([^"]+)"[^>]*><\/script>/gi),m=>m[1]);
  for(const file of ['/static/api.js','/static/app.js','/static/forms.js'])assert(files.includes(file));
  assert(files.every(file=>file.startsWith('/static/')&&!file.includes('..')));
  d.write(html.replace(/<script\b[^>]*\bsrc="[^"]+"[^>]*><\/script>/gi,''));d.close();
  for(const file of files)new vm.Script(await (await w.fetch(file)).text(),{filename:file}).runInContext(w);
  d.dispatchEvent(new w.Event('DOMContentLoaded'));
  const q=sel=>d.querySelector(sel);
  const tap=sel=>{const el=q(sel);assert(el,'Missing '+sel);assert(!el.disabled,'Disabled '+sel);el.click()};
  const put=(sel,val,type='input')=>{const el=q(sel);assert(el,'Missing '+sel);el.value=val;el.dispatchEvent(new w.Event(type,{bubbles:true}))};
  const rows=()=>Array.from(d.querySelectorAll('[data-detail]'),e=>e.dataset.detail);
  put('#login-id',account);put('#login-password',process.env.CABINET_QA_PASSWORD);tap('#login-submit');
  await wait(()=>!q('#app').hidden && !!q('#new-app'),'real login '+account+' '+(q('#login-error')?.textContent||''));
  const nav=async v=>{tap('[data-nav="'+v+'"]');await wait(()=>q('[data-nav="'+v+'"]')?.getAttribute('aria-current')==='page'&&!!q('#data-area'),'navigation '+v)};
  const item=async id=>{await wait(()=>rows().includes(id),'visible order '+id);tap('[data-detail="'+id+'"]');await wait(()=>!q('#overlay').hidden&&q('#panel-body').textContent.includes(id),'open order')};
  const action=async verb=>{tap('[data-cf-action="'+verb+'"]');await wait(()=>!q('#confirm-layer').hidden,'confirmation '+verb);tap('#confirm-yes');await wait(()=>q('#overlay').hidden,'action '+verb)};
  return {w,d,downloads,q,tap,put,rows,nav,item,action};
}
let report;
try {
  const a=await browser('a');
  assert(!a.q('#export-all')&&!a.q('#export-settings')&&!a.q('#preview-export'));
  a.tap('#new-app');await wait(()=>!!a.q('#cf-form'),'new application');
  a.tap('[data-mode="range"]');
  a.put('#cf-start','2026-11-25');a.put('#cf-end','2026-11-27');
  a.put('#cf-take','10:00');a.put('#cf-back','11:00');
  a.put('#cf-door','018');a.tap('#cf-door-add');
  a.put('#cf-door','026');
  assert.equal(a.d.querySelectorAll('[data-remove-door]').length,1);
  a.put('#cf-reason','会议使用','change');
  a.put('#cf-approver','e','change');a.put('#cf-handler','f','change');
  a.tap('#cf-form button[type=submit]');
  await wait(()=>!a.q('#cf-form-error').hidden,'strict 1-to-1 door count error');
  assert.equal(history.some(([,method,path])=>method==='POST'&&path==='/api/v1/orders'),false);
  a.put('#cf-door','');
  a.tap('#cf-form button[type=submit]');
  await wait(()=>a.q('#overlay').hidden&&a.rows().length===1,'submit via UI');
  const id=a.rows()[0];
  const e=await browser('e');await e.nav('approval');await e.item(id);await e.action('approve');
  const m=await browser('m');await m.nav('ledger');await wait(()=>m.rows().includes(id),'approved ledger row');
  assert.match(m.q('#data-area').textContent,/待归还/);
  assert(!m.q('[data-pick="'+id+'"]').disabled);
  m.tap('#paper-range');await wait(()=>!!m.q('#paper-range-count'),'paper scope: includes approved tasks');
  assert.match(m.q('#paper-range-count').textContent,/匹配已同意记录 1 笔.*待归还确认 1 笔/);
  assert(!!m.q('#paper-download-range'));
  m.tap('#drawer .drawer-head [data-dismiss]');
  m.put('#query','NO-MATCH-QA');
  await wait(()=>m.rows().length===0,'ledger list has no matches');
  m.tap('#export-all');await wait(()=>m.downloads.length===1,'actual workbook');
  assert.match(m.downloads[0].name,/\.xlsx$/i);
  assert.equal(Buffer.from(await m.downloads[0].blob.arrayBuffer()).subarray(0,2).toString(),'PK');
  m.tap('[data-clear]');await wait(()=>m.rows().includes(id),'reset ledger filter');
  const f=await browser('f');
  await f.nav('ledger');
  assert(!!f.q('#export-all')&&!!f.q('#export-settings'));
  await f.nav('device');await f.item(id);await f.action('return');
  m.tap('#sync');
  await wait(()=>m.q('[data-pick="'+id+'"]')&&!m.q('[data-pick="'+id+'"]').disabled,'return seen by other session');
  m.tap('[data-pick="'+id+'"]');m.tap('#batch-download');await wait(()=>m.downloads.length===2,'actual approval file');
  assert.match(m.downloads[1].name,/\.docx$/i);
  assert.equal(Buffer.from(await m.downloads[1].blob.arrayBuffer()).subarray(0,2).toString(),'PK');
  m.tap('#paper-range');await wait(()=>!!m.q('#paper-download-range'),'matching printable forms');
  assert.match(m.q('#paper-range-count').textContent,/匹配已同意记录 1 笔.*待归还确认 0 笔/);
  m.tap('#paper-download-range');await wait(()=>m.downloads.length===3,'actual scoped download');
  m.tap('#drawer .drawer-head [data-dismiss]');
  m.tap('#batch');await wait(()=>!!m.q('.cf-paper-table'),'paper preview');
  const cells=i=>[...m.q('.cf-paper-table').rows[i].cells].map(cell=>cell.textContent);
  assert.deepEqual(cells(5),['申请人签字：','林清','部门负责人签字：','周宁']);
  assert.equal(cells(2)[3],'7-018');
  a.tap('#identity');await wait(()=>!!a.q('#logout'),'account panel');a.tap('#logout');
  await wait(()=>a.q('#app').hidden&&!a.q('#login-screen').hidden,'logout clears business UI');
  report={approved:1,returned:1,xlsx:1,docx:1,scopeDownloads:1,requests};
} catch(error) {
  for(const w of browsers)console.error('UI status:',w.document.querySelector('#announcer')?.textContent);
  console.error('Last requests:',JSON.stringify(history.slice(-18)));
  throw error;
} finally {
  for(const w of browsers){await w.happyDOM.abort();w.close()}
  child.stdin.end();
  source.close();
}
console.log(JSON.stringify(report));
