// Real Playwright only. The controller binds the shipping application to loopback.
import fs from 'node:fs/promises';
import {existsSync,readFileSync} from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {createRequire} from 'node:module';
import {randomBytes,createHash} from 'node:crypto';
import {spawn} from 'node:child_process';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {createInterface} from 'node:readline';
import {performance} from 'node:perf_hooks';
import {BrowserCase} from './harness.mjs';
import {cases as workflow} from './cases/workflow.mjs';
import {cases as ledger} from './cases/ledger.mjs';
import {cases as extra} from './cases/extra.mjs';
import {cases as v14} from './cases/v14.mjs';

const root=path.dirname(path.dirname(fileURLToPath(import.meta.url))),req=createRequire(import.meta.url);
const codeHash=b=>createHash('sha256').update(b).digest('hex');
const catalog=[...workflow,...ledger,...extra,...v14].sort((a,b)=>a.id.localeCompare(b.id,'en'));
const expected=[...Array.from({length:41},(_,i)=>'V'+String(i+1).padStart(2,'0')),...Array.from({length:6},(_,i)=>'X0'+(i+1))];
if(catalog.map(c=>c.id).join()!==expected.join())throw Error('测试编号缺失或存在重复');
const groups=[
  ['核心三项裁决','V03 V24 V09 V25 V14'],
  ['身份、日期与流程','V01 V02 V04 V05 V10 V11 V06 V07 V08 V12 V13 V15 V16 V27 V28 V29 V30'],
  ['台账、纸单与改派','V17 V18 V19 V20 V21 V26'],
  ['并发及内网链路','V22 V23'],
  ['柜门映射、一人一柜带楼层、PDF双格式与手机柜核对联动','V31 V32 V33 V34 V35 V36 V37 V38 V39 V40 V41'],
  ['身份与界面补充','X01 X02 X03 X04 X05 X06']
];
const schedule=groups.flatMap(([phase,ids])=>ids.split(' ').map(id=>({id,phase})));
if(new Set(schedule.map(s=>s.id)).size!==catalog.length||schedule.length!==catalog.length)throw Error('分阶段排期与用例目录不符');
const ordered=schedule.map(({id,phase})=>({...catalog.find(c=>c.id===id),phase}));
const args=process.argv.slice(2);
function option(name,def){const i=args.indexOf(name);if(i<0)return def;if(!args[i+1]||args[i+1].startsWith('--'))throw Error('缺少参数值 '+name);return args[i+1]}
function selected(){
  const value=option('--cases','all');if(value==='all')return ordered;
  const ids=new Set();
  for(const s of value.split(',')){
    const [a,b]=s.split('-'),i=expected.indexOf(a),j=b?expected.indexOf(b):i;
    if(i<0||j<i||a[0]!==expected[j][0]||s.split('-').length>2)throw Error('用例范围错误：'+s);
    expected.slice(i,j+1).forEach(id=>ids.add(id));
  }
  return ordered.filter(c=>ids.has(c.id));
}
const chosen=selected();
if(args.includes('--list')||args.includes('--list-json')){
  const rows=chosen.map(({id,title,refs,phase})=>({id,title,refs,phase}));
  console.log(args.includes('--list-json')?JSON.stringify(rows,null,2):rows.map(c=>c.id+'  '+c.title+'  '+c.refs.join('/')).join('\n'));
  process.exit(0);
}
const stamp=new Date().toISOString().replace(/[:.]/g,'-');
const resultRoot=path.resolve(option('--out',process.env.CABINET_E2E_OUTPUT||path.join(root,'e2e-results')));
await fs.mkdir(resultRoot,{recursive:true});
const out=await fs.mkdtemp(path.join(resultRoot,stamp+'-'));
const work=await fs.mkdtemp(path.join(os.tmpdir(),'cabinet-e2e-'));
const python=process.env.CABINET_E2E_PYTHON || (process.platform==='win32'&&existsSync(path.join(root,'python','python.exe'))?path.join(root,'python','python.exe'):process.platform==='win32'?'python':'python3');
const secret='Q!'+randomBytes(24).toString('base64url');
const scrub=val=>String(val).replaceAll(secret,'[redacted]').replace(/\x1b\[[\d;]*m/g,'').replace(/(cabinet_session=)[^;\s]+/gi,'$1[redacted]');
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const report={started:new Date().toISOString(),transport:'正式 DepartmentServer HTTP / Chromium / SQLite',node:process.version,platform:process.platform,baseline:'1.4.0',preflight:{},cases:chosen.map(({id,title,refs,phase})=>({id,title,refs,phase,status:'NOT_RUN',screenshots:[],files:[]}))};
const statusLabel={PASS:'通过',FAIL:'失败',BLOCKED:'环境阻断',NOT_RUN:'未执行',RUNNING:'运行中'};
async function writeReport(){
  report.counts=Object.fromEntries(Object.keys(statusLabel).map(k=>[k,report.cases.filter(x=>x.status===k).length]));
  report.screenshotCount=report.cases.reduce((n,r)=>n+r.screenshots.length,0);
  report.downloadCount=report.cases.reduce((n,r)=>n+r.files.length,0);
  const main=JSON.stringify(report,null,2);
  await fs.writeFile(path.join(out,'results.json'),main);
  const fileLink=s=>s.split('/').map(encodeURIComponent).join('/');
  const html=report.cases.map(c=>'<section><h2>'+esc(c.id)+'　'+esc(c.title)+'　<span class="'+c.status+'">'+esc(statusLabel[c.status])+'</span></h2><small>'+esc(c.phase)+'　'+esc(c.refs.join(' / '))+(c.ms!==undefined?'　'+(c.ms/1000).toFixed(1)+' s':'')+'</small>'+
    (c.reason?'<p>'+esc(c.reason)+'</p>':'')+
    c.screenshots.map(s=>'<a href="'+fileLink(s.file)+'"><img loading="lazy" src="'+fileLink(s.file)+'" alt="'+esc(s.role+' '+s.file)+'"><br>'+esc(s.role+' · '+s.file)+'</a>').join(' ')+
    c.files.map(f=>'<p><a href="'+fileLink(f.file)+'">下载产物 '+esc(f.file)+'</a></p>').join('')+'</section>').join('');
  await fs.writeFile(path.join(out,'index.html'),'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>开柜审批 Playwright 截图验收</title><style>body{max-width:1120px;margin:auto;padding:28px;color:#302821;background:#faf8f5;font:15px/1.6 system-ui,sans-serif}section{padding:15px;background:white;border:1px solid #ded9d7;border-radius:8px;margin:12px 0}h2{font-size:17px}span,small{font-size:13px;color:#635951}a{display:inline-block;color:#8d2337}img{width:235px;max-width:100%;max-height:170px;object-fit:contain;border:1px solid #ddd}.PASS{color:#17633e}.FAIL,.BLOCKED{color:#a12334}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style><h1>手机开柜审批 · Playwright 截图验收</h1><p>运行时间 '+esc(report.started)+'　通过 '+report.counts.PASS+'　失败 '+report.counts.FAIL+'　阻断 '+report.counts.BLOCKED+'　未执行 '+report.counts.NOT_RUN+'　真实截图 '+report.screenshotCount+' 张</p><details open><summary>运行身份与环境</summary><pre>'+esc(JSON.stringify({browser:report.browser||null,playwright:report.playwright||null,baseline:report.appIdentity,preflight:report.preflight},null,2))+'</pre></details>'+html+'</html>');
}
async function identity(){
  const manifest=path.join(root,'MANIFEST.json');
  const result={};if(existsSync(manifest))result.manifestSha256=codeHash(await fs.readFile(manifest));
  result.files={};
  for(const name of ['cabinet/web.py','cabinet/domain.py','cabinet/reconcile.py','cabinet/pdf_export.py','cabinet/schema.sql','cabinet/server.py','cabinet/static/index.html','cabinet/static/api.js','cabinet/static/app.js','cabinet/static/forms.js','cabinet/static/styles.css','e2e/fixtures/accounts.json','e2e/fixtures/scenarios.json','e2e/harness.mjs','e2e/run.mjs','e2e/fixture_service.py','e2e/inspect_files.py','e2e/cases/workflow.mjs','e2e/cases/ledger.mjs','e2e/cases/extra.mjs','e2e/cases/v14.mjs'])
    result.files[name]=codeHash(await fs.readFile(path.join(root,name)));
  if(existsSync(manifest)){
    const mf=JSON.parse(await fs.readFile(manifest,'utf8'));
    for(const [file,value] of Object.entries(mf.files)){
      const target=path.resolve(root,file);
      if(!target.startsWith(root+path.sep)||codeHash(await fs.readFile(target))!==value.sha256)throw Error('冻结软件清单不匹配：'+file);
    }
    result.release=mf.release;result.releaseFiles=Object.keys(mf.files).length;
  }
  const testManifest=path.join(root,'E2E-MANIFEST.json');
  if(existsSync(testManifest)){
    const bytes=await fs.readFile(testManifest),mf=JSON.parse(bytes);
    for(const [file,value] of Object.entries(mf.files)){
      const target=path.resolve(root,file);
      if(!target.startsWith(root+path.sep)||codeHash(await fs.readFile(target))!==value.sha256)throw Error('验收工具清单不匹配：'+file);
    }
    result.e2eManifestSha256=codeHash(bytes);result.e2eFiles=Object.keys(mf.files).length;
    result.originalReleaseZipSha256=mf.sourceAppArchiveSha256;
  }
  return result;
}
function loadPW(){
  const npxCandidates=[path.join(os.homedir(),'.npm/_npx/e41f203b7505f1fb/node_modules/playwright-core'),path.join(os.homedir(),'.npm/_npx/821cafdea3cf14eb/node_modules/playwright-core')];
  const pkg=process.env.CABINET_PLAYWRIGHT_ROOT || [path.join(root,'e2e-support','playwright-core'),...npxCandidates].find(p=>existsSync(path.join(p,'package.json'))) || 'playwright-core';
  const meta=req(pkg+'/package.json');report.playwright=meta.version;return req(pkg);
}
function browserOptions(){
  const opt={headless:!args.includes('--headed'),timeout:45000};
  if(process.platform==='linux')opt.args=['--no-sandbox','--disable-setuid-sandbox','--disable-dev-shm-usage'];
  if(process.env.CABINET_BROWSER_PATH)opt.executablePath=process.env.CABINET_BROWSER_PATH;
  else if(process.platform==='linux'){
    const cached=path.join(os.homedir(),'.cache/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell');
    if(existsSync(cached))opt.executablePath=cached;
  }
  else if(process.platform==='win32'){
    const candidates=[];
    for(const base of [process.env['ProgramFiles(x86)'],process.env.ProgramFiles,process.env.LOCALAPPDATA].filter(Boolean))
      candidates.push(path.join(base,'Microsoft','Edge','Application','msedge.exe'),path.join(base,'Google','Chrome','Application','chrome.exe'));
    const installed=candidates.find(existsSync);if(installed)opt.executablePath=installed;
  }
  if(opt.executablePath)report.browserPath=opt.executablePath;return opt;
}
const waiting=new Map();let child=null,dead=false,seq=0,stderr='',browser=null,activeCase=null,closeOnce=false;
function controller(){
  child=spawn(python,['-B','-X','utf8','-m','e2e.fixture_service','--run-dir',work],{cwd:root,stdio:['pipe','pipe','pipe'],
    env:{...process.env,PYTHONUNBUFFERED:'1',PYTHONDONTWRITEBYTECODE:'1',CABINET_E2E_PASSWORD:secret},windowsHide:true});
  const lines=createInterface({input:child.stdout});
  child.stderr.on('data',b=>{stderr=(stderr+scrub(b)).slice(-16000)});
  lines.on('line',line=>{
    let r;try{r=JSON.parse(line)}catch{return}
    const job=waiting.get(r.seq);if(!job)return;waiting.delete(r.seq);clearTimeout(job.timer);
    if(r.ok)job.resolve(r);else job.reject(Error(r.error||'测试夹具失败'));
  });
  const lost=e=>{dead=true;for(const job of waiting.values()){clearTimeout(job.timer);job.reject(Error('夹具退出：'+scrub(e)+' '+stderr.slice(-1000)))}waiting.clear()};
  child.on('error',lost);child.on('exit',(code,sig)=>lost(code??sig));child.stdin.on('error',()=>{});
}
function rpc(op,body={}){
  return new Promise((resolve,reject)=>{
    if(!child||dead)return reject(Error('测试夹具未运行'));
    const n=++seq;const timer=setTimeout(()=>{waiting.delete(n);reject(Error('测试夹具超时：'+op))},45000);
    waiting.set(n,{resolve,reject,timer});child.stdin.write(JSON.stringify({seq:n,op,...body})+'\n');
  });
}
function brief(e){
  return scrub(e?.stack||e).split('\n').filter(l=>!l.includes(' --')).slice(0,10).join('\n').slice(0,2200);
}
async function shutdown(){
  if(closeOnce)return;closeOnce=true;
  if(activeCase)await activeCase.dispose().catch(()=>{});
  try{await browser?.close()}catch{}
  if(child&&!dead){
    const exited=new Promise(resolve=>{child.once('exit',resolve);child.once('error',resolve)});
    try{await rpc('shutdown')}catch{} child.stdin.end();
    let timer;await Promise.race([exited,new Promise(resolve=>{timer=setTimeout(resolve,5000)})]);clearTimeout(timer);
  }
  // The Python fixture owns its SQLite temp tree. Remove only now-empty harness folders.
  await fs.rmdir(path.join(work,'fixture-data')).catch(()=>{});await fs.rmdir(work).catch(()=>{});
}
let interrupted=false;
process.on('SIGINT',()=>{if(!interrupted){interrupted=true;void browser?.close().catch(()=>{})}});
try{
  report.appIdentity=await identity();controller();
  try{const r=await rpc('seedCheck');const {seq,ok,...summary}=r;report.preflight.fixture=summary}
  catch(e){report.preflight.fixtureError=brief(e)}
  let chromium;
  try{
    chromium=loadPW().chromium;
    browser=await chromium.launch(browserOptions());report.browser=browser.version();
    const page=await browser.newPage();await page.setContent('<title>Playwright check</title><p>Render check</p>');
    assertPng(await page.screenshot());await page.close();report.preflight.browser='Renderer and screenshot encoder ready';
  }catch(e){report.preflight.browserError=brief(e)}
  try{
    const {baseURL}=await rpc('start',{caseId:chosen[0].id});
    const u=new URL(baseURL);
    if(u.protocol!=='http:'||u.hostname!=='127.0.0.1')throw Error('测试目标不是临时回环服务');
    const res=await fetch(u.origin+'/ready',{signal:AbortSignal.timeout(10000)});
    if(!res.ok||(await res.json()).data?.status!=='ready')throw Error('测试服务 /ready 未通过');
    report.preflight.http='Real loopback /ready passed';await rpc('stop');
  }catch(e){report.preflight.httpError=brief(e)}
  const blocked=Object.entries(report.preflight).filter(([k])=>k.endsWith('Error'));
  if(blocked.length){
    for(const c of report.cases){c.status='BLOCKED';c.reason='环境预检未通过，用例未执行。'}
    process.exitCode=2;
  }else{
    for(const [i,c] of chosen.entries()){
      const result=report.cases[i];
      if(interrupted){result.status='BLOCKED';result.reason='运行被中断';continue}
      let timeout;
      try{
        const link=await rpc('start',{caseId:c.id}),baseURL=new URL(link.baseURL).origin;
        if(!browser?.isConnected()){browser=await chromium.launch(browserOptions())}
        const dir=path.join(out,c.id);await fs.mkdir(dir);
        const t=new BrowserCase({browser,baseURL,password:secret,python,root,result,dir,rpc});activeCase=t;
        result.status='RUNNING';const begin=performance.now();
        try{
          await Promise.race([c.run(t),new Promise((_,reject)=>{timeout=setTimeout(()=>reject(Error('单例超过 240 秒')),240000)})]);
          if(!result.screenshots.length)throw Error('本例未取得实际浏览器截图');
          if(t.runtimeErrors.length)throw Error('浏览器脚本异常：'+t.runtimeErrors.join(' / '));
          result.status='PASS';
        }catch(e){
          result.status='FAIL';result.reason=brief(e);
          const live=t.contexts.flatMap(x=>x.pages()).filter(p=>!p.isClosed()&&p.url().startsWith(baseURL)).at(-1);
          if(live)await t.snap(live,'failure').catch(()=>{});
        }finally{clearTimeout(timeout);result.ms=Math.round(performance.now()-begin);await t.dispose();activeCase=null}
      }catch(e){result.status='BLOCKED';result.reason=brief(e)}
      finally{try{await rpc('stop')}catch(e){result.cleanupError=brief(e);if(result.status==='PASS')result.status='FAIL'}}
      console.log(c.id,result.status,result.title);await writeReport();
    }
    if(report.cases.some(c=>c.status!=='PASS'))process.exitCode=1;
  }
}catch(e){
  report.preflight.runnerError=brief(e);for(const c of report.cases)if(c.status==='NOT_RUN'){c.status='BLOCKED';c.reason='测试运行器未能就绪'}
  process.exitCode=2;
}finally{
  await shutdown();report.ended=new Date().toISOString();await writeReport();
  try{
    await promisify(execFile)(python,['-B','-X','utf8','-m','e2e.archive_evidence',out],{cwd:root,timeout:120000});
    await fs.writeFile(path.join(resultRoot,'latest-report.txt'),path.join(out,'index.html')+'\n');
  }catch(e){console.error('结果已写入目录，证据归档失败：'+brief(e));process.exitCode=process.exitCode||1}
  console.log(JSON.stringify({report:path.join(out,'index.html'),counts:report.counts,screenshots:report.screenshotCount,files:report.downloadCount}));
  if(args.includes('--show-report')&&process.platform==='win32'){
    const opener=spawn(python,['-B','-m','webbrowser','-t',pathToFileURL(path.join(out,'index.html')).href],{stdio:'ignore',windowsHide:true,detached:true});
    opener.on('error',()=>{});opener.unref();
  }
}
function assertPng(b){if(!b||b.length<70||b.subarray(0,8).toString('hex')!=='89504e470d0a1a0a')throw Error('浏览器截图编码失败')}
