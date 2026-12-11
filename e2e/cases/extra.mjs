import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
const run=promisify(execFile);
export const cases=[
  {id:'X01',title:'无口令、停用、错误口令及退出',refs:['F01','身份'],async run(t){
    const unprovisioned='x01-pending';
    const created=await t.api('wangduo','POST','/people',{id:unprovisioned,name:'未设密测试人员',dept:'隔离测试'});
    assert.equal(created.status,201);
    const p=await t.window(null);
    for(const [uid,pw] of [[unprovisioned,t.password],['mahaiyan',t.password],['chensiyu',randomUUID()]]){
      await p.locator('#login-id').fill(uid);await p.locator('#login-password').fill(pw);
      const [res]=await Promise.all([p.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/login')),p.locator('#login-submit').click()]);
      assert.equal(res.status(),401);
      await p.locator('#login-error').filter({hasText:'账号或密码错误'}).waitFor();
      assert.equal(await p.locator('#app').isVisible(),false);
    }
    await t.snap(p,'login-refused');await t.login(p,'zhuchenyu');await p.locator('#identity').click();await p.locator('#logout').click();
    await p.locator('#login-form').waitFor();assert.equal(await p.locator('#app').isVisible(),false);
    assert.equal((await p.request.get(t.baseURL+'/api/v1/session')).status(),401);await t.snap(p,'signed-out');
  }},
  {id:'X02',title:'后台设置口令后双窗口会话同时失效',refs:['F01','会话'],async run(t){
    const first=await t.page('zhangzihan'),second=await t.window('zhangzihan'),admin=await t.page('wangduo');
    await t.nav(admin,'people');await admin.locator('[data-edit-person=zhangzihan]').click();await admin.locator('#set-password').click();
    const replacement=randomUUID()+randomUUID();
    await admin.locator('#password-form [name=new]').fill(replacement);await admin.locator('#password-form [name=repeat]').fill(replacement);
    const [reply]=await Promise.all([admin.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/people/zhangzihan/password')),admin.locator('#password-form button[type=submit]').click()]);
    assert.equal(reply.status(),200);
    for(const p of [first,second]){
      if(await p.locator('#sync').isVisible())await p.locator('#sync').click();
      await p.locator('#login-form').waitFor();assert.equal(await p.locator('#app').isVisible(),false);
    }
    await t.snap(first,'revoked-session');await t.snap(second,'other-window-revoked');
    await first.locator('#login-id').fill('zhangzihan');await first.locator('#login-password').fill(replacement);await first.locator('#login-submit').click();
    await first.locator('#new-app').waitFor();
  }},
  {id:'X03',title:'仅名单、仅台账、仅实物资格的相互隔离',refs:['F01','F05','F07'],async run(t){
    assert.equal((await t.api('wangduo','PATCH','/people/huyue',{device:true})).status,200);
    const row=await t.order('chensiyu',{handler:'huyue',take:'10:00',back:'11:00'});await t.act('wangzhipeng',row,'approve');
    for(const [uid,yes,no] of [['hejiayi','people',['approval','device','ledger','proxy','reconcile']],['wujunjie','ledger',['approval','device','people','proxy','cabinets']],['huyue','device',['approval','ledger','proxy','people','reconcile']]]){
      const p=await t.page(uid);await t.nav(p,yes);
      for(const view of no)assert.equal(await p.locator('[data-nav="'+view+'"]').count(),0);
      await t.snap(p,uid+'-only-scope');
    }
    assert.equal((await t.api('hejiayi','POST','/exports/ledger',{filters:{}})).status,403);
    assert.equal((await t.api('wujunjie','PATCH','/people/zhangzihan',{admin:true})).status,403);
    assert.equal((await t.api('huyue','GET','/orders?view=ledger')).status,403);
  }},
  {id:'X04',title:'窄屏导航、键盘关闭抽屉与无横向溢出',refs:['F02','界面'],async run(t){
    const p=await t.window('chensiyu',{width:390,height:844});
    await p.locator('#nav-toggle').click();await p.locator('#rail.open').waitFor();await t.snap(p,'mobile-navigation');
    await p.keyboard.press('Escape');await p.locator('#rail.open').waitFor({state:'detached'});
    await p.locator('#new-app').click();await p.locator('#cf-form').waitFor();
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1));
    await t.snap(p,'mobile-form');await p.keyboard.press('Escape');await p.locator('#overlay').waitFor({state:'hidden'});
  }},
  {id:'X05',title:'真实浏览器打印媒体、单页水印与下载范围',refs:['F07','打印'],async run(t){
    const row=await t.order('chensiyu');await t.act('wangzhipeng',row,'approve');const p=await t.page('liumingyuan');await t.open(p,row.id,'ledger');
    await p.locator('[data-cf-action=paper]').click();await p.locator('.cf-paper-preview .cf-paper-page').waitFor();
    assert.equal(await p.locator('#print-root .cf-paper-page').count(),0);
    // Hand the actual print-button request to Playwright's PDF backend instead of the OS print dialog.
    await p.evaluate(()=>{
      const nativePrint=window.print;
      window.print=()=>{
        window.print=nativePrint;
        document.documentElement.dataset.e2ePrintRequested='yes';
      };
    });
    await p.getByRole('button',{name:'打印 1 份',exact:true}).click();
    await p.waitForFunction(()=>document.documentElement.dataset.e2ePrintRequested==='yes');
    await p.emulateMedia({media:'print'});
    try{
      await p.locator('#print-root .cf-paper-page').waitFor();
      assert.equal(await p.locator('#app').isVisible(),false);assert.equal(await p.locator('#print-root .cf-paper-table tr').count(),7);
      assert.equal(await p.locator('#print-root .cf-watermark').innerText(),'已审批');
      await t.snap(p,'print-media');const pdf=await p.pdf({preferCSSPageSize:true,printBackground:true});
      assert.equal(pdf.subarray(0,4).toString(),'%PDF');assert.ok(pdf.length>1024);
      assert.equal((pdf.toString('latin1').match(/\/Type\s*\/Page\b/g)||[]).length,1,'单笔制单应为一页');
      await t.artifact('single-paper.pdf',pdf);
    }finally{await p.emulateMedia({media:'screen'})}
  }},
  {id:'X06',title:'离线接口文档、数据库字典和客户端下载',refs:['F08','API文档'],async run(t){
    const p=await t.page('chensiyu');await p.locator('#help').click();await p.locator('#panel-body a[href="/api-doc"]').waitFor();
    const file=await t.download(p,'a[href="/client/install.zip"]','windows-client');
    const answer=await run(t.python,['-c','import json,sys,zipfile; z=zipfile.ZipFile(sys.argv[1]); print(json.dumps(sorted(z.namelist()))); assert z.testzip() is None',file]);
    assert.deepEqual(JSON.parse(answer.stdout),['Install.vbs','Uninstall.vbs','使用说明.txt'].sort());
    const docs=await p.context().newPage();await docs.goto(t.baseURL+'/api-doc');
    await docs.locator('h1').filter({hasText:'API 对接规范'}).waitFor();await t.snap(docs,'api-documentation');
    await docs.locator('a[href="/db-doc"]').click();await docs.locator('h1').filter({hasText:'数据库'}).waitFor();await t.snap(docs,'database-dictionary');
    const spec=await (await p.request.get(t.baseURL+'/api/v1/openapi.json')).json();assert.equal(spec.openapi,'3.1.0');
    assert.ok(spec.paths['/api/v1/orders/{id}/actions'].post);await docs.close();
  }}
];
