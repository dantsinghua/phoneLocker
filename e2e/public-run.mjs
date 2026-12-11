// Public HTTPS acceptance. Local fixture servers are never used by this entry.
import fs from 'node:fs/promises';
import {existsSync} from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import {execFile, spawn} from 'node:child_process';
import {promisify} from 'node:util';
import {lookup} from 'node:dns/promises';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import {randomBytes,createHash} from 'node:crypto';

const runFile=promisify(execFile);
const app=path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const baseURL='https://infra.greydan.xin/phonelocker/';
const target=new URL(baseURL);
const runId=new Date().toISOString().replace(/[-:.]/g,'')+'-'+randomBytes(5).toString('hex');
const args=process.argv.slice(2);
if(args.length && !(args.length===2 && args[0]==='--existing' && /^KG-[0-9]{4,18}$/.test(args[1])))
  throw Error('用法：public-run.mjs [--existing KG-单号]');
const existingOrder=args[1];
const parent=path.resolve(process.env.CABINET_PUBLIC_RESULTS || path.join(app,'验收结果','公网网页E2E'));
const outDir=path.join(parent,runId);
const python=process.env.CABINET_E2E_PYTHON || (process.platform==='win32'?'python':'python3');
const accountReport=path.join(outDir,'accounts.json');
await fs.mkdir(parent,{recursive:true});
await fs.mkdir(outDir,{mode:0o700});
const report={target:baseURL,runId,mode:existingOrder?'既有测试单只读复核':'完整办理',started:new Date().toISOString(),status:'RUNNING',
  checks:{publicAccounts:{status:'NOT_RUN'},browserPage:{status:'NOT_RUN'},businessWorkflow:{status:'NOT_RUN'}},
  steps:[],screenshots:[],files:[],browserPosts:{},blockedBusinessWrites:0};
const labels={PASS:'通过',FAIL:'失败',BLOCKED:'受阻',NOT_RUN:'未执行',RUNNING:'进行中'};
const roleFile=process.env.CABINET_E2E_PASSWORD_FILE || [
  path.join(os.homedir(),'.local/state/phonelocker-publish/shared-password.txt'),
  path.join(os.tmpdir(),'anlin-phonelocker-9bwpG0V5/shared-password.txt')
].find(existsSync);
let password='';
let browser;
let pageReached=false;
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const scrub=s=>{
  let message=String(s).replace(/\x1b\[[\d;]*m/g,'');
  if(password) message=message.replaceAll(password,'[redacted]');
  return message.replace(/(?:cabinet_session[^=\s]*=|X-CSRF-Token:\s*)[^;\s,]+/gi,'[redacted]');
};
async function mark(name,details={}){
  report.steps.push({time:new Date().toISOString(),name,details:JSON.parse(scrub(JSON.stringify(details)))});
  if(details.orderId)report.orderId=details.orderId;
  if(typeof details.file==='string' && path.basename(details.file)===details.file && details.sha256)
    report.files.push({file:details.file,bytes:details.bytes,sha256:details.sha256});
  await fs.writeFile(path.join(outDir,'progress.json'),JSON.stringify({runId,steps:report.steps},null,2));
}
async function shot(page,stem){
  if(!/^[a-zA-Z0-9_-]+$/.test(stem))throw Error('截图名称不合法');
  const file=stem+'.png';
  const data=await page.screenshot({path:path.join(outDir,file),animations:'disabled',mask:[page.locator('input[type=password]')],timeout:15000});
  if(data.length<100||!data.subarray(0,8).equals(Buffer.from('89504e470d0a1a0a','hex')))throw Error('浏览器截图无效');
  report.screenshots.push({file,bytes:data.length,sha256:createHash('sha256').update(data).digest('hex')});
}
async function checkAccounts(){
  const args=['-B',path.join(app,'deploy','verify_public.py'),'--report',accountReport];
  if(roleFile)args.push('--password-file',roleFile);
  let exitCode=0;
  try{await runFile(python,args,{cwd:app,windowsHide:true,timeout:600000,maxBuffer:1024*1024});}
  catch(error){exitCode=error.code??'PROCESS_ERROR';}
  if(!existsSync(accountReport))return {status:'BLOCKED',reason:'公网身份核验程序没有完成，退出状态 '+exitCode};
  const outcome=JSON.parse(await fs.readFile(accountReport,'utf8'));
  return {status:outcome.exitCode===0?'PASS':outcome.exitCode===1?'FAIL':'BLOCKED',
    anonymous:outcome.public,passedAccounts:Object.values(outcome.accounts).filter(v=>v.endsWith('通过')).length,
    reason:outcome.error || (outcome.exitCode===3?'只完成匿名检查，未提供测试密码文件。':undefined),
    exitCode:outcome.exitCode,file:'accounts.json'};
}
function launchOptions(){
  const opt={headless:true,timeout:20000};
  if(process.platform==='linux')opt.args=['--no-sandbox','--disable-setuid-sandbox','--disable-dev-shm-usage'];
  const candidates=[process.env.CABINET_BROWSER_PATH];
  if(process.platform==='linux')candidates.push(path.join(os.homedir(),'.cache/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell'));
  if(process.platform==='win32'){
    for(const dir of [process.env['PROGRAMFILES(X86)'],process.env.ProgramFiles,process.env.LOCALAPPDATA].filter(Boolean))
      for(const rel of ['Microsoft/Edge/Application/msedge.exe','Google/Chrome/Application/chrome.exe'])candidates.push(path.join(dir,rel));
  }
  const installed=candidates.filter(Boolean).find(existsSync);
  if(installed)opt.executablePath=installed;
  return opt;
}
async function openContext(){
  const context=await browser.newContext({ignoreHTTPSErrors:false,serviceWorkers:'block',acceptDownloads:true,
    locale:'zh-CN',viewport:{width:1440,height:1000}});
  context.setDefaultTimeout(14000);
  context.setDefaultNavigationTimeout(25000);
  // The production JS uses fetch. Keep its transport and reject HTTP redirects before
  // a server could redirect a credential-bearing login or submission outside the site.
  await context.addInitScript(()=>{
    const send=window.fetch.bind(window);
    window.fetch=(input,init)=>send(input,{...init,redirect:'error'});
  });
  await context.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url());
    const inside=url.origin===target.origin && url.pathname.startsWith(target.pathname);
    const read=['GET','HEAD'].includes(request.method());
    const post=request.method()==='POST' && request.resourceType()==='fetch' &&
      /^\/phonelocker\/api\/v1\/(?:login|logout|orders|orders\/KG-\d+\/actions|exports\/(?:ledger|papers|paper-selection)|reconcile\/(?:analyze|export))$/.test(url.pathname);
    const businessWrite=/\/api\/v1\/orders(?:$|\/)/.test(url.pathname) && request.method()==='POST';
    if(inside && (read||post) && !(existingOrder && businessWrite)){
      if(post) report.browserPosts[url.pathname]=(report.browserPosts[url.pathname]||0)+1;
      await route.continue();
    }else{
      if(inside && existingOrder && businessWrite)report.blockedBusinessWrites++;
      await route.abort();
    }
  });
  return context;
}
async function visit(){
  let context;
  try{
    const req=createRequire(import.meta.url);
    const npxCandidates=[path.join(os.homedir(),'.npm/_npx/e41f203b7505f1fb/node_modules/playwright-core'),path.join(os.homedir(),'.npm/_npx/821cafdea3cf14eb/node_modules/playwright-core')];
    const pwRoot=process.env.CABINET_PLAYWRIGHT_ROOT || npxCandidates.find(p=>existsSync(path.join(p,'package.json'))) || 'playwright-core';
    const {chromium}=req(pwRoot);
    report.playwright=req(path.isAbsolute(pwRoot)?path.join(pwRoot,'package.json'):'playwright-core/package.json').version;
    browser=await chromium.launch(launchOptions());
    report.browser=browser.version();
    context=await openContext();
    const page=await context.newPage();
    const response=await page.goto(baseURL,{waitUntil:'domcontentloaded'});
    if(!response)throw Error('没有取得页面响应');
    pageReached=true;
    const http=response.status();
    if(http!==200 || page.url()!==baseURL)throw Error('公网入口 HTTP '+http+'，或入口发生重定向');
    await page.locator('#login-form').waitFor({state:'visible'});
    if((await page.locator('#login-title').innerText())!=='手机开柜审批')throw Error('登录页业务标识不符');
    await shot(page,'00-public-login');
    return {status:'PASS',http};
  }catch(error){
    const lines=scrub(error.message).split('\n');
    const diagnostic=lines.find(l=>/Operation not permitted|socket failed|ERR_NAME_NOT_RESOLVED|ERR_TUNNEL|ERR_CERT|ERR_CONNECTION|ERR_TIMED_OUT/.test(l));
    return {status:pageReached?'FAIL':'BLOCKED',reason:[lines[0],diagnostic].filter((v,i,list)=>v&&list.indexOf(v)===i).join(' · ').slice(0,900)};
  }finally{if(context)await context.close();}
}

async function finish(){
  report.ended=new Date().toISOString();
  const checks=Object.values(report.checks);
  report.status=checks.some(c=>c.status==='FAIL')?'FAIL':checks.every(c=>c.status==='PASS')?'PASS':'BLOCKED';
  const json=JSON.stringify(report,null,2);
  await fs.writeFile(path.join(outDir,'results.json'),json+'\n');
  const names={publicAccounts:'公网接口及测试账号',browserPage:'真实浏览器登录页',businessWorkflow:existingOrder?'只读核对原办结单及管理员全量导出':'网页申请、审批、归还和管理员全量导出'};
  const items=Object.entries(report.checks).map(([k,v])=>'<tr><td>'+esc(names[k])+'</td><td>'+esc(labels[v.status])+'</td><td>'+esc(v.reason || '')+(v.file?' <a href="accounts.json">逐项结果</a>':'')+'</td></tr>').join('');
  const steps=report.steps.map(s=>'<li>'+esc(s.name)+' '+esc(JSON.stringify(s.details))+'</li>').join('');
  const images=report.screenshots.map(x=>'<figure><a href="'+encodeURIComponent(x.file)+'"><img src="'+encodeURIComponent(x.file)+'"></a><figcaption>'+esc(x.file)+'</figcaption></figure>').join('');
  const downloads=report.files.map(f=>{const name=typeof f==='string'?f:f.file;return '<li><a href="'+encodeURIComponent(path.basename(name))+'">'+esc(path.basename(name))+'</a></li>';}).join('');
  const html='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>手机开柜审批 · 公网网页验收</title><style>body{max-width:980px;margin:40px auto;padding:0 24px;font:16px/1.7 system-ui;color:#332b2d}table{width:100%;border-collapse:collapse}td,th{padding:10px;border:1px solid #ddd;text-align:left}a{color:#89223a}img{max-width:480px;width:100%}figure{margin:12px 0}td{overflow-wrap:anywhere}</style><h1>手机开柜审批 · 公网网页验收</h1><p>'+esc(baseURL)+'　'+esc(report.started)+'</p><p>结果 '+esc(labels[report.status])+' · 页面截图 '+report.screenshots.length+' 张 · 下载文件 '+report.files.length+' 个</p><table><tr><th>项目</th><th>状态</th><th>实测详情</th></tr>'+items+'</table>'+(steps?'<h2>执行记录</h2><ol>'+steps+'</ol>':'')+images+(downloads?'<h2>本次下载</h2><ul>'+downloads+'</ul>':'')+'<p><a href="results.json">完整运行结果</a></p></html>';
  await fs.writeFile(path.join(outDir,'index.html'),html);
  console.log(labels[report.status],path.join(outDir,'index.html'));
  if(process.platform==='win32'&&process.env.CABINET_E2E_OPEN_REPORT==='1'){
    const child=spawn('explorer.exe',[path.join(outDir,'index.html')],{detached:true,stdio:'ignore'});
    child.on('error',()=>{});child.unref();
  }
  process.exitCode=report.status==='PASS'?0:report.status==='FAIL'?1:2;
}

try{
  try {
    await lookup(target.hostname);
    report.dns={resolved:true};
  } catch (error) {
    report.dns={resolved:false,error:error.code??'LOOKUP_FAILED'};
  }
  // Let the identity check finish before the browser opens its own TLS connections.
  for (const [name,probe] of [['publicAccounts',checkAccounts],['browserPage',visit]]) {
    try { report.checks[name]=await probe(); }
    catch { report.checks[name]={status:'BLOCKED',reason:'预检进程未完成'}; }
  }
  if(!report.dns.resolved && report.checks.publicAccounts.status==='BLOCKED')
    report.checks.publicAccounts.reason+='。本机 DNS 查询返回 '+report.dns.error+'。';
  if(report.checks.publicAccounts.status==='PASS' && report.checks.browserPage.status==='PASS'){
    password=(await fs.readFile(roleFile,'utf8')).replace(/\r?\n$/,'');
    const {runWorkflow}=await import('./public-workflow.mjs');
    report.checks.businessWorkflow={status:'RUNNING'};
    const result=await runWorkflow({browser,baseURL,password,shot,mark,runId,outDir,openContext,python,existingOrder});
    if(existingOrder && report.blockedBusinessWrites)throw Error('只读复核中曾尝试业务写入，已拦截。');
    report.orderId=result.orderId;
    report.files=result.files;
    if(!/^KG-\d+$/.test(result.orderId)||report.screenshots.length<4||report.files.length<2)
      throw Error('业务流程缺少真实单号、关键步骤截图或下载文件。');
    report.checks.businessWorkflow={status:'PASS',orderId:result.orderId};
  }else{
    report.checks.businessWorkflow={status:'NOT_RUN',reason:'尚未同时取得目标登录页和预期测试账号身份，未提交申请。'};
  }
}catch(error){
  report.checks.businessWorkflow={status:'FAIL',reason:scrub(error.message).split('\n').slice(0,2).join(' ').slice(0,500)};
}finally{
  if(browser)await browser.close().catch(()=>{});
  await finish();
}
