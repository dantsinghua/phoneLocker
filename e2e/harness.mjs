import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {createHash,randomUUID} from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';

const execute=promisify(execFile);
const titles={mine:'我的申请',approval:'审批处理',device:'设备办理',cabinets:'设备柜门映射',ledger:'已同意台账',proxy:'代填管理',reconcile:'手机柜核对'};
const defaultDoors={chensiyu:'018',zhangzihan:'019',liwenjing:'020',zhaoyuhang:'021',wangzhipeng:'022',zhouwanqing:'023',sunxiaomei:'024',xujianhua:'025',wangduo:'026',liumingyuan:'027',hejiayi:'028',wujunjie:'029',huyue:'030',zhuchenyu:'031'};
const requiredRow=reply=>{assert.ok(reply.status>=200&&reply.status<300,JSON.stringify(reply.error||reply.status));return reply.data};
const safeSlug=v=>String(v).replace(/[^A-Za-z0-9_.-]/g,'-').slice(0,90)||'step';
const endpoint=(response,method,route)=>response.request().method()===method&&new URL(response.url()).pathname==='/api/v1'+route;

export class BrowserCase {
  constructor({browser,baseURL,password,python,root,result,dir,rpc}){
    Object.assign(this,{browser,baseURL,password,python,root,result,dir,rpc});
    this.pages=new Map();this.owners=new WeakMap();this.contexts=[];this.runtimeErrors=[];
    this.result.screenshots=[];this.result.files=[];
  }
  async window(uid,viewport={width:1440,height:1000}){
    const context=await this.browser.newContext({baseURL:this.baseURL,locale:'zh-CN',timezoneId:'Asia/Shanghai',
      viewport,deviceScaleFactor:1,reducedMotion:'reduce',acceptDownloads:true});
    this.contexts.push(context);context.setDefaultTimeout(10000);
    const origin=new URL(this.baseURL).origin;
    await context.route(url=>['http:','https:'].includes(url.protocol)&&url.origin!==origin,
      route=>route.abort('blockedbyclient'));
    const page=await context.newPage();this.owners.set(page,uid||'anonymous');
    page.on('pageerror',error=>this.runtimeErrors.push(String(error.message)));
    await page.goto(this.baseURL,{waitUntil:'domcontentloaded'});await page.locator('#login-form').waitFor();
    if(uid)await this.login(page,uid);
    return page;
  }
  async login(page,uid){
    this.owners.set(page,uid);
    await page.locator('#login-id').fill(uid);
    await page.locator('#login-password').fill(this.password);
    const [res]=await Promise.all([page.waitForResponse(r=>endpoint(r,'POST','/login')),page.locator('#login-submit').click()]);
    assert.equal(res.status(),200,'测试账号登录失败：'+uid);await page.locator('#new-app').waitFor();
    return page;
  }
  async page(uid){
    if(!this.pages.has(uid))this.pages.set(uid,this.window(uid));
    return await this.pages.get(uid);
  }
  async close(page){
    if(await page.locator('#confirm-layer').isVisible())await page.locator('#confirm-no').click();
    if(await page.locator('#overlay').isVisible())await page.locator('#drawer .drawer-head [data-dismiss]').click();
    await page.locator('#overlay').waitFor({state:'hidden'});
  }
  async nav(page,view){
    await this.close(page);
    if(await page.locator('#nav-toggle').isVisible()&&!(await page.locator('#rail').evaluate(n=>n.classList.contains('open'))))
      await page.locator('#nav-toggle').click();
    await page.locator('[data-nav="'+view+'"]').click();
    if(view==='people'){await page.locator('#person-search').waitFor();return}
    if(view==='cabinets'){await page.locator('#cab-search').waitFor();return}
    if(view==='reconcile'){await page.locator('#rec-dropzone').waitFor();return}
    assert.ok(titles[view]);await page.locator('#main h1').filter({hasText:titles[view]}).waitFor();
    await page.locator('#data-area').waitFor();
  }
  async open(page,id,view){
    await this.nav(page,view);
    const status=page.locator('#status');
    if(await status.inputValue()!==''){
      await Promise.all([page.waitForResponse(r=>{
        const u=new URL(r.url());
        return u.pathname==='/api/v1/orders'&&u.searchParams.get('view')===view&&!u.searchParams.get('status')&&u.searchParams.get('size')!=='1';
      }),status.selectOption('')]);
    }
    await page.locator('#query').fill(id);
    await page.locator('[data-detail="'+id+'"]').click();await page.locator('#drawer .cf-record').waitFor();
    return page;
  }
  async form(page,input={}){
    await this.nav(page,'mine');await page.locator('#new-app').click();await page.locator('#cf-form').waitFor();
    const uid=this.owners.get(page),members=input.users||[uid];
    const checks=page.locator('#cf-form input[name=users]');
    for(const c of await checks.all()){
      if((await c.isChecked())!==members.includes(await c.inputValue()))await c.locator('..').click();
    }
    const start=input.start||'2026-11-19',end=input.end||start;
    if(end!==start)await page.locator('[data-mode=range]').click();
    await page.locator('#cf-start').fill(start);
    if(end!==start)await page.locator('#cf-end').fill(end);
    if(input.preset!==undefined)await page.locator('[data-preset="'+input.preset+'"]').click();
    if(input.take!==undefined)await page.locator('#cf-take').fill(input.take);
    if(input.back!==undefined)await page.locator('#cf-back').fill(input.back);
    if(!input.autoDoors){
      await page.locator('#cf-floor').fill(input.floor??'7');
      if(input.doors){
        for(const door of input.doors){await page.locator('#cf-door').fill(door);await page.locator('#cf-door-add').click()}
      }else if(input.door!==undefined){
        await page.locator('#cf-door').fill(input.door);
      }else if(members.length>1){
        for(const [idx,m] of members.entries()){await page.locator('#cf-door').fill(defaultDoors[m]||String(40+idx).padStart(3,'0'));await page.locator('#cf-door-add').click()}
      }else{
        await page.locator('#cf-door').fill(defaultDoors[members[0]]||'018');
      }
    }
    await page.locator('#cf-reason').selectOption(input.reason??'会议使用');
    if(input.reason==='其他'&&input.note!==undefined)await page.locator('#cf-note').fill(input.note);
    await page.locator('#cf-approver').selectOption(input.approver??(uid==='wangzhipeng'?'zhouwanqing':'wangzhipeng'));
    await page.locator('#cf-handler').selectOption(input.handler??'sunxiaomei');
  }
  async submit(page){
    const [res]=await Promise.all([page.waitForResponse(r=>endpoint(r,'POST','/orders')),(async()=>{
      await page.locator('#cf-form [type=submit]').click();
      if(await page.locator('#confirm-yes').isVisible()) await page.locator('#confirm-yes').click();
    })()]);
    const body=await res.json();assert.equal(res.status(),201,JSON.stringify(body.error));
    await page.locator('#overlay').waitFor({state:'hidden'});return body.data;
  }
  async clickAction(page,verb,arg){
    if(verb==='reject'){await page.locator('[data-cf-action=reject-open]').click();await page.locator('#cf-reject-note').fill(arg??'测试驳回')}
    if(verb==='reassign'){
      if(await page.locator('details.cf-details').getAttribute('open')===null)await page.locator('details.cf-details > summary').click();
      await page.locator('#cf-new-handler').selectOption(arg);
    }
    await page.locator('[data-cf-action="'+verb+'"]').click();
    const [res]=await Promise.all([page.waitForResponse(r=>r.request().method()==='POST'&&/^\/api\/v1\/orders\/KG-\d+\/actions$/.test(new URL(r.url()).pathname)),page.locator('#confirm-yes').click()]);
    const body=await res.json();assert.equal(res.status(),200,JSON.stringify(body.error));
    await page.locator('#overlay').waitFor({state:'hidden'});return body.data;
  }
  async api(uid,method,route,body,options={}){
    assert.ok(route.startsWith('/')&&!route.startsWith('//')&&!route.includes('://'));
    const page=await this.page(uid), req=page.context().request;
    const session=await req.get(this.baseURL+'/api/v1/session');const payload=await session.json();await session.dispose();
    const headers={'Accept':'application/json'};
    if(payload.data?.csrf)headers['X-CSRF-Token']=payload.data.csrf;
    if(method==='POST'&&(route==='/orders'||route.endsWith('/actions')))headers['Idempotency-Key']=options.key||randomUUID();
    const reply=await req.fetch(this.baseURL+'/api/v1'+route,{method,headers,...(body===undefined?{}:{data:body})});
    try{
      const responseHeaders=reply.headers(),status=reply.status();
      if(responseHeaders['content-type']?.includes('json'))return {status,headers:responseHeaders,...await reply.json()};
      return {status,headers:responseHeaders,bytes:(await reply.body()).length};
    }finally{await reply.dispose()}
  }
  async order(uid='chensiyu',changes={}){
    const users=changes.users||[uid];
    const hasDoorKey='door' in changes || 'doors' in changes || 'doorItems' in changes;
    const doorDefaults=hasDoorKey?{}:(users.length>1?{doors:users.map((u,i)=>defaultDoors[u]||String(40+i).padStart(3,'0'))}:{door:defaultDoors[users[0]]||'018'});
    const body={users:[uid],approver:uid==='wangzhipeng'?'zhouwanqing':'wangzhipeng',handler:'sunxiaomei',start:'2026-11-19',end:changes.start??'2026-11-19',take:'09:30',back:'11:30',floor:'7',...doorDefaults,reason:'会议使用',...changes};
    return requiredRow(await this.api(uid,'POST','/orders',body));
  }
  async act(uid,row,action,extra={}){
    return requiredRow(await this.api(uid,'POST','/orders/'+row.id+'/actions',{action,version:row.version,...extra}));
  }
  async snap(page,label){
    assert.equal(new URL(page.url()).origin,new URL(this.baseURL).origin);
    const name=String(this.result.screenshots.length+1).padStart(2,'0')+'-'+safeSlug(label)+'.png';
    const file=path.join(this.dir,name);
    const buf=await page.screenshot({path:file,fullPage:true,animations:'disabled',caret:'hide',mask:[page.locator('input[type=password]')]});
    assert.ok(buf.length>1000&&buf.subarray(0,8).equals(Buffer.from('89504e470d0a1a0a','hex')),'真实浏览器未返回有效 PNG');
    this.result.screenshots.push({file:this.result.id+'/'+name,role:this.owners.get(page)||'公开文档',width:buf.readUInt32BE(16),height:buf.readUInt32BE(20),sha256:createHash('sha256').update(buf).digest('hex')});
    return file;
  }
  async download(page,selector,label){
    const [item]=await Promise.all([page.waitForEvent('download'),page.locator(selector).click()]);
    const ext=path.extname(item.suggestedFilename()).toLowerCase();assert.ok(['.xlsx','.docx','.zip','.pdf'].includes(ext));
    const name=String(this.result.files.length+1).padStart(2,'0')+'-'+safeSlug(label)+ext;
    const dest=path.join(this.dir,name);await item.saveAs(dest);assert.equal(await item.failure(),null);
    const bytes=await fs.readFile(dest);
    this.result.files.push({file:this.result.id+'/'+name,bytes:bytes.length,sha256:createHash('sha256').update(bytes).digest('hex')});return dest;
  }
  async artifact(name,bytes){
    assert.match(name,/^[A-Za-z0-9._-]+$/);assert.ok(!name.includes('..'));
    await fs.writeFile(path.join(this.dir,name),bytes);
    this.result.files.push({file:this.result.id+'/'+name,bytes:bytes.length,sha256:createHash('sha256').update(bytes).digest('hex')});
  }
  async inspect(file){
    const {stdout}=await execute(this.python,['-B','-X','utf8',path.join(this.root,'e2e','inspect_files.py'),file],{cwd:this.root,timeout:15000,maxBuffer:4*1024*1024});
    return JSON.parse(stdout);
  }
  async countReceipts(id){return (await this.rpc('receiptCount',{orderId:id})).count}
  async dispose(){await Promise.allSettled(this.contexts.map(c=>c.close()))}
}
