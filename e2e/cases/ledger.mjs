import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const HEAD=['申请日期','取设备时间','还设备时间','保管柜楼层','柜门号码','申请原因','申请人','部门负责人','设备管理员'];
const DAY='2026-11-19';
const ok=r=>{assert(r.status>=200&&r.status<300,`HTTP ${r.status}: ${r.error?.code||''}`);return r.data};
const goldNames=Object.fromEntries(
  JSON.parse(readFileSync(new URL('../fixtures/accounts.json',import.meta.url),'utf8'))
    .accounts.map(p=>[p.id,p.name])
);
const fixed={start:DAY,end:DAY,floor:'7',approver:'wangzhipeng',handler:'sunxiaomei'};
const manual={...fixed,take:'10:00',back:'11:00',reason:'外出办事'};
const ids=rows=>rows.map(r=>r.id);
const short=(p,sel)=>p.locator(sel);
async function sameRows(page,expected){
  await page.waitForFunction(list=>{
    const table=document.querySelector('#data-area tbody');
    if(!table)return false;
    const got=[...table.querySelectorAll('[data-detail]')].map(b=>b.dataset.detail);
    return got.join(',')===list.join(',');
  },expected);
}
async function show(p,selector){await p.locator(selector).first().waitFor({state:'visible'})}
async function filtered(page,f){
  if((await short(page,'#filters').getAttribute('aria-expanded'))!=='true') await short(page,'#filters').click();
  await short(page,'#from').fill(f.from||'');await short(page,'#to').fill(f.to||'');
  await short(page,'#floor').fill(f.floor||'');await short(page,'#door-filter').fill(f.door||'');
  await short(page,'#person-filter').selectOption(f.person||'');
  await short(page,'#apply-filter').click();
}
async function createApproved(t,uid='chensiyu',changes={}){
  const row=await t.order(uid,{...manual,users:[uid],...changes});
  return t.act(row.approver||'wangzhipeng',row,'approve');
}
async function six(t){
  const spec=[
    ['s3','13:30','15:00','会议使用','sunxiaomei','approve'],
    ['s2','09:30','15:00','客户接待','xujianhua','approve'],
    ['s1','09:30','11:30','同业来访','sunxiaomei','approve'],
    ['s4','10:00','11:00','外出办事','sunxiaomei','approve'],
    ['s5','10:10','11:05','其他','sunxiaomei','reject'],
    ['s6','10:20','11:10','其他','sunxiaomei','withdraw']
  ];
  const data={};
  for(const [label,take,back,reason,handler,verb] of spec){
    const row=await t.order('chensiyu',{...fixed,users:['chensiyu'],take,back,reason,handler});
    const changed=await t.act(verb==='withdraw'?'chensiyu':'wangzhipeng',row,verb,verb==='reject'?{note:'测试安排调整'}:{});
    data[label]=changed||row;
  }
  return data;
}
const ordered=s=>[s.s1,s.s2,s.s4,s.s3];
async function accounts(t){
  const actual=Object.fromEntries(ok(await t.api('wangduo','GET','/people')).map(p=>[p.id,p.name]));
  for(const uid of ['chensiyu','zhangzihan','liwenjing','wangzhipeng','sunxiaomei','xujianhua'])assert.equal(actual[uid],goldNames[uid],uid+' 测试人员基线');
  return goldNames;
}
function expectedLedger(r,n){
  return [r.start,r.take,r.back,r.floor,r.door,r.reason,r.users.map(id=>n[id]).join('、'),n[r.approver],n[r.handler]];
}
async function expectSpreadsheet(t,page,button,records,people,label){
  const workbook=await t.inspect(await t.download(page,button,label));
  assert.equal(workbook.kind,'xlsx');
  assert.deepEqual(workbook.rows,[HEAD,...records.map(r=>expectedLedger(r,people))]);
  return workbook;
}
async function editRole(page,id,field,enabled){
  await short(page,`[data-edit-person="${id}"]`).click();
  const checkbox=short(page,`#person-form [name="${field}"]`);await checkbox.waitFor();
  assert.notEqual(await checkbox.isChecked(),enabled,`角色前置不符 ${id}/${field}`);
  await checkbox.setChecked(enabled);
  await short(page,'#person-form [type=submit]').click();
  const done=page.waitForResponse(r=>r.request().method()==='PATCH'&&new URL(r.url()).pathname==='/api/v1/people/'+id);
  await short(page,'#confirm-yes').click();assert.equal((await done).status(),200);
  await short(page,'#overlay').waitFor({state:'hidden'});
}

export const cases=[
  {id:'V17',title:'同意件全量台账与个人办理待办',refs:['F05','F06','F07'],async run(t){
    const s=await six(t);
    await t.order('chensiyu',{...manual,take:'10:30',back:'11:20',users:['chensiyu']});
    for(const uid of ['sunxiaomei','xujianhua']){
      const p=await t.page(uid);await t.nav(p,'ledger');
      await sameRows(p,ids(ordered(s)));
      assert.equal(await p.locator('#export-all,#export-settings').count(),2);
      if(uid==='sunxiaomei') await t.snap(p,'all-four-approved');
      await t.nav(p,'device');await sameRows(p,uid==='sunxiaomei'?[s.s4.id]:[]);
      await t.snap(p,'personal-task-'+uid);
    }
  }},
  {id:'V18',title:'业务日期、人员、柜位、状态及组合筛选',refs:['F02','F03','F07'],async run(t){
    const n=await accounts(t),rows=[];
    for(const day of ['19','24','25']){
      const date='2026-11-'+day;
      rows.push(await createApproved(t,'chensiyu',{floor:'8',door:'007',start:date,end:date,take:'09:30',back:'11:30'}));
    }
    const p=await t.page('liumingyuan');await t.nav(p,'ledger');
    for(const index of [0,2]){
      const r=rows[index];
      await filtered(p,{from:r.start,to:r.end});
      await sameRows(p,[r.id]);
      await p.locator('#export-settings').click();
      await p.locator('#export-from').fill(r.start);
      await p.locator('#export-to').fill(r.end);
      await expectSpreadsheet(t,p,'#export',[r],n,'business-day-'+r.start);
      await t.close(p);
    }
    await t.snap(p,'single-business-day');
    // A separate date isolates the UI-only counterexample group from the date-only cohort.
    const singleDay={start:'2026-12-01',end:'2026-12-01'};
    const x1=await createApproved(t,'chensiyu',{...singleDay,floor:'7',door:'018'});
    const x2=await createApproved(t,'zhangzihan',{...singleDay,floor:'7',door:'019'});
    const x3=await createApproved(t,'chensiyu',{...singleDay,floor:'8',door:'007'});
    const auto=await createApproved(t,'chensiyu',{...singleDay,floor:'7',door:'018',take:'13:30',back:'15:00'});
    await filtered(p,{from:x1.start,to:x1.end,person:'chensiyu'});await sameRows(p,[x1.id,x3.id,auto.id]);
    await filtered(p,{from:x1.start,to:x1.end,floor:'7',door:'7-018'});await sameRows(p,[x1.id,auto.id]);
    await short(p,'#status').selectOption('manual');await sameRows(p,[x1.id]);
    await filtered(p,{from:x1.start,to:x1.end,person:'chensiyu',floor:'7',door:'018'});await sameRows(p,[x1.id]);
    await expectSpreadsheet(t,p,'#export-all',[...rows,x1,x2,x3,auto],n,'all-despite-person-cabinet-status-and-date');
    await t.snap(p,'exact-person-cabinet-date-status');
  }},
  {id:'V19',title:'同日取时及还时的排序与录入顺序解耦',refs:['F03','F07'],async run(t){
    const s=await six(t),p=await t.page('liumingyuan'),n=await accounts(t);
    await t.nav(p,'ledger');await sameRows(p,ids(ordered(s)));
    await p.locator('#export-settings').click();
    assert.equal(await p.locator('#export-preview-body').isVisible(),false);
    await short(p,'#preview-export').click();await show(p,'#export-preview-body tr:first-child');
    const cells=await p.locator('#export-preview-body tr').evaluateAll(rr=>rr.map(r=>[...r.cells].map(c=>c.textContent)));
    const expected=ordered(s).map(r=>expectedLedger(r,n));assert.deepEqual(cells,expected);
    await t.snap(p,'ordered-ledger-preview');
    await t.close(p);
    const file=await expectSpreadsheet(t,p,'#export-all',ordered(s),n,'sorted-original-nine');
    assert.deepEqual(file.rows.slice(1).map(r=>r.slice(1,3)),[['09:30','11:30'],['09:30','15:00'],['10:00','11:00'],['13:30','15:00']]);
  }},
  {id:'V20',title:'仅管理员导出全部获准记录，与列表筛选、分页及勾选无关',refs:['F02','F06','F07'],async run(t){
    const s=await six(t),n=await accounts(t);
    const base=ordered(s);
    await t.order('zhangzihan',{...fixed,users:['zhangzihan']});
    for(const uid of ['zhangzihan','wangzhipeng']){
      const page=await t.page(uid);
      assert.equal(await page.locator('#export-all,#export-settings,#export,#preview-export,.schema-table').count(),0);
      assert.equal((await t.api(uid,'GET','/exports/headers')).status,403,uid+' 导出表头');
      assert.equal((await t.api(uid,'POST','/exports/ledger',{filters:{}})).status,403,uid+' 直接请求导出');
      await t.snap(page,'no-export-'+uid);
    }
    for(const uid of ['sunxiaomei','wujunjie']){
      const page=await t.page(uid);
      await t.nav(page,'ledger');await sameRows(page,ids(base));
      assert.equal(await page.locator('#export-all,#export-settings').count(),2);
      assert.equal((await t.api(uid,'GET','/exports/headers')).status,200,uid+' 导出表头');
      await t.snap(page,'ledger-export-enabled-'+uid);
    }
    const returned=await createApproved(t,'zhangzihan',{start:'2026-12-02',end:'2026-12-02'});
    const approved=[...base,await t.act('sunxiaomei',returned,'return')];
    for(let day=3;day<=8;day++){
      const d='2026-12-'+String(day).padStart(2,'0');
      approved.push(await createApproved(t,'zhangzihan',{start:d,end:d,take:'09:30',back:'11:30'}));
    }
    const p=await t.page('wangduo');await t.nav(p,'ledger');await sameRows(p,ids(approved.slice(0,8)));
    assert.deepEqual(ok(await t.api('wangduo','GET','/exports/headers')),HEAD);
    assert.equal(await p.locator('#preview-export').count(),0);
    await p.locator('#export-settings').click();await p.locator('#preview-export').click();
    await show(p,'#export-preview-body tr');assert.deepEqual(await p.locator('.schema-table th').allTextContents(),HEAD);
    const matrix=await p.locator('#export-preview-body tr').evaluateAll(rr=>rr.map(r=>Array.from(r.cells,c=>c.textContent)));
    assert.deepEqual(matrix,approved.slice(0,matrix.length).map(r=>expectedLedger(r,n)));
    assert(matrix.length>0);await t.close(p);
    await p.locator('[data-page="1"]').click();await sameRows(p,ids(approved.slice(8)));
    await p.locator('[data-pick="'+approved[8].id+'"]').check();
    const {rows}=await expectSpreadsheet(t,p,'#export-all',approved,n,'native-nine-columns-across-pages');
    assert.equal(rows[3][4],'7-018');assert.equal(rows.length,12);
    await t.snap(p,'all-export-paged-and-selection');
  }},
  {id:'V21',title:'最终归还前后制单、单份Word与批量ZIP实物',refs:['F05','F07'],async run(t){
    const s=await six(t),n=await accounts(t),f=await t.page('sunxiaomei'),m=await t.page('liumingyuan');
    await t.nav(m,'ledger');await sameRows(m,ids(ordered(s)));
    assert.equal(await short(m,`[data-pick="${s.s4.id}"]`).isDisabled(),false);
    assert.equal(await t.countReceipts(s.s4.id),0);
    const pendingRow=await t.order('chensiyu',{...fixed,users:['chensiyu'],take:'10:25',back:'11:15'});
    const mixed=await t.api('liumingyuan','POST','/exports/papers',{view:'ledger',ids:[s.s1.id,pendingRow.id]});
    assert.ok([404,409].includes(mixed.status));
    await t.snap(m,'approved-printable-in-ledger');
    await short(m,'#paper-range').click();
    await show(m,'#paper-download-range');
    const pdfScope=await t.inspect(await t.download(m,'#paper-download-range','filtered-pdf-bundle'));
    assert.equal(pdfScope.kind,'pdf-zip');assert.equal(pdfScope.files.length,4);
    await m.locator('input[name="paper-format"][value="docx"]').check();
    const scope=await t.inspect(await t.download(m,'#paper-download-range','filtered-docx-bundle'));
    assert.equal(scope.kind,'zip');assert.equal(scope.files.length,4);
    for(const row of [s.s1,s.s2,s.s3,s.s4]){
      const idx=scope.files.indexOf('临时开柜审批表-'+row.id+'.docx');assert(idx>=0);checkPaper(scope.papers[idx],row,n);
    }
    await t.snap(m,'filtered-batch-eligible');await t.close(m);
    await t.open(f,s.s4.id,'device');await t.clickAction(f,'return');
    assert.equal(await t.countReceipts(s.s4.id),1);assert.equal(await t.countReceipts(s.s1.id),0);
    for(const r of [s.s1,s.s4]){
      await t.open(m,r.id,'ledger');await short(m,'[data-cf-action=paper]').click();
      await show(m,'.cf-paper-preview .cf-paper-table');
      assert.equal(await short(m,'.cf-paper-preview .cf-paper-table tr').count(),7);
      assert.equal(await short(m,'.cf-paper-preview .cf-watermark').innerText(),'已审批');
      await t.snap(m,'paper-'+r.id);
      const paper=await t.inspect(await t.download(m,'#cf-download','paper-'+r.id));
      checkPaper(paper,r,n);await t.close(m);
    }
    await t.nav(m,'ledger');await sameRows(m,ids(ordered(s)));
    await short(m,`[data-pick="${s.s1.id}"]`).check();await short(m,`[data-pick="${s.s4.id}"]`).check();
    const bundle=await t.inspect(await t.download(m,'#batch-download','two-approved-papers'));
    assert.equal(bundle.kind,'zip');assert.equal(bundle.files.length,2);
    for(const r of [s.s1,s.s4]){
      const idx=bundle.files.indexOf('临时开柜审批表-'+r.id+'.docx');assert(idx>=0);
      checkPaper(bundle.papers[idx],r,n);
    }
    await t.snap(m,'two-selected-papers');
  }},
  {id:'V22',title:'并发撤回与同意、归还响应丢失后幂等重试',refs:['F04','F05'],async run(t){
    const a=await t.page('chensiyu'),e=await t.page('wangzhipeng'),f=await t.page('sunxiaomei');
    const pending=await t.order('chensiyu',{...fixed,users:['chensiyu']});
    await t.open(a,pending.id,'mine');await t.open(e,pending.id,'approval');
    await short(a,'[data-cf-action=withdraw]').click();await short(e,'[data-cf-action=approve]').click();
    await t.snap(e,'concurrent-decision-ready');
    const at='/api/v1/orders/'+pending.id+'/actions';
    const wait=page=>page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===at);
    const [left,right]=await Promise.all([wait(a),wait(e),short(a,'#confirm-yes').click(),short(e,'#confirm-yes').click()]);
    assert.equal([left,right].filter(r=>r.ok()).length,1);
    assert([404,409].includes([left,right].find(r=>!r.ok()).status()));
    const mine=ok(await t.api('chensiyu','GET','/orders?view=mine'));
    const ledger=ok(await t.api('liumingyuan','GET','/orders?view=ledger'));
    assert.equal(mine.total,ledger.total);assert.equal(ledger.total,right.ok()?1:0);
    const row=await createApproved(t);await t.open(f,row.id,'device');
    const path='**/api/v1/orders/'+row.id+'/actions';
    let firstKey,firstStatus,routeError;
    await f.route(path,async route=>{
      firstKey=route.request().headers()['idempotency-key'];
      try{
        const real=await route.fetch({timeout:10000});
        firstStatus=real.status();
        await real.dispose();
      }catch(err){routeError=err}
      await route.abort('failed');
    },{times:1});
    await short(f,'[data-cf-action=return]').click();
    await Promise.all([
      f.waitForEvent('requestfailed',{predicate:req=>req.method()==='POST'&&new URL(req.url()).pathname.endsWith('/'+row.id+'/actions'),timeout:15000}),
      short(f,'#confirm-yes').click()
    ]);
    if(routeError)throw routeError;
    assert.equal(firstStatus,200);assert(firstKey);
    await f.waitForFunction(()=>document.querySelector('#announcer')?.textContent.includes('无法连接'));
    await t.snap(f,'return-response-lost');
    await short(f,'[data-cf-action=return]').click();
    const [replay]=await Promise.all([
      f.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname.endsWith('/'+row.id+'/actions')),
      short(f,'#confirm-yes').click()
    ]);
    assert.equal(replay.status(),200);assert.equal(replay.request().headers()['idempotency-key'],firstKey);
    assert.equal(replay.headers()['idempotent-replay'],'true');
    assert.equal(await t.countReceipts(row.id),1);
    const done=ok(await t.api('sunxiaomei','GET','/orders/'+row.id+'?view=device'));
    assert.equal(done.status,'returned');assert.equal(done.closedBy,'sunxiaomei');
    await short(f,'#overlay').waitFor({state:'hidden'});await t.open(f,row.id,'device');await t.snap(f,'one-final-receipt');
  }},
  {id:'V23',title:'真实浏览器本地HTTP办理、下载与断线恢复',refs:['F08','F06','F07'],async run(t){
    const a=await t.page('chensiyu'),e=await t.page('wangzhipeng'),m=await t.page('liumingyuan');
    const base=new URL(a.url());assert.equal(base.protocol,'http:');assert(['localhost','127.0.0.1','[::1]'].includes(base.hostname));
    await t.form(a,{...fixed,users:['chensiyu'],reason:'会议使用',take:'09:30',back:'11:30'});
    const row=await t.submit(a);await t.open(e,row.id,'approval');await t.clickAction(e,'approve');
    await t.open(a,row.id,'mine');await short(a,'[data-cf-action=paper]').click();await show(a,'.cf-paper-preview .cf-paper-table');
    await t.snap(a,'real-paper-in-browser');await t.close(a);
    await t.nav(m,'ledger');await sameRows(m,[row.id]);
    const file=await t.inspect(await t.download(m,'#export-all','end-to-end-ledger'));
    assert.equal(file.rows.length,2);assert.equal(file.rows[1][4],'7-018');
    await short(m,'#help').click();await show(m,'#panel-body a[href="/client/install.zip"]');
    const installer=await t.inspect(await t.download(m,'#panel-body a[href="/client/install.zip"]','windows-client-installer'));
    assert.equal(installer.kind,'client-zip');
    assert.deepEqual(installer.files.sort(),['Install.vbs','Uninstall.vbs','使用说明.txt'].sort());
    await t.close(m);
    await m.context().setOffline(true);
    try{
      await short(m,'#sync').click();await show(m,'#retry-load');
      await t.snap(m,'offline-feedback');
    }finally{await m.context().setOffline(false)}
    await short(m,'#retry-load').click();await sameRows(m,[row.id]);
    await t.snap(m,'online-state-restored');
    for(const page of [a,e,m]){
      const origins=await page.evaluate(()=>performance.getEntriesByType('resource').map(r=>new URL(r.name).origin));
      assert(origins.every(o=>o===base.origin),'页面加载了非本机服务资源');
    }
  }},
  {id:'V26',title:'显式改派后旧经办失权、归还事实保持',refs:['F01','F05'],async run(t){
    const a=await t.page('chensiyu'),f=await t.page('sunxiaomei'),h=await t.page('xujianhua');
    const row=await createApproved(t);
    await t.open(f,row.id,'device');await t.open(a,row.id,'mine');await t.clickAction(a,'reassign','xujianhua');
    await short(f,'[data-cf-action=return]').click();
    const [deny]=await Promise.all([
      f.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname.endsWith('/'+row.id+'/actions')),
      short(f,'#confirm-yes').click()
    ]);
    assert.equal(deny.status(),403);assert.equal(await t.countReceipts(row.id),0);
    await t.close(f);await t.nav(f,'device');await sameRows(f,[]);
    await t.open(h,row.id,'device');await t.snap(h,'new-handler-before-confirm');
    await t.clickAction(h,'return');
    const final=ok(await t.api('xujianhua','GET','/orders/'+row.id+'?view=device'));
    assert.equal(final.status,'returned');assert.equal(final.handler,'xujianhua');assert.equal(final.closedBy,'xujianhua');
    assert.equal(await t.countReceipts(row.id),1);
  }},
  {id:'V29',title:'后台权限交接独立于手机的实物交接',refs:['F01','F05','F07'],async run(t){
    ok(await t.api('wangduo','PATCH','/people/liumingyuan',{admin:false}));
    ok(await t.api('wangduo','PATCH','/people/sunxiaomei',{admin:true}));
    const before=await createApproved(t,'chensiyu',{door:'018'}),after=await createApproved(t,'chensiyu',{door:'019'});
    // The second device is considered delivered by the test operator. There is no pickup click or DB event.
    const p=await t.page('wangduo');await t.nav(p,'people');
    await editRole(p,'liumingyuan','admin',true);await editRole(p,'sunxiaomei','admin',false);
    await t.snap(p,'management-roles-handed-over');
    const m=await t.page('liumingyuan'),f=await t.page('sunxiaomei');
    await t.nav(m,'ledger');await sameRows(m,[before.id,after.id]);
    assert.equal(await m.locator('[data-nav=device]').count(),0);await t.snap(m,'manager-ledger-without-device-task');
    assert.equal((await t.api('liumingyuan','GET','/orders?view=device')).status,403);
    assert.equal((await t.api('sunxiaomei','GET','/orders?view=proxy')).status,403);
    for(const row of [before,after]){
      const live=ok(await t.api('liumingyuan','GET','/orders/'+row.id+'?view=ledger'));
      assert.deepEqual([live.handler,live.status,live.closedBy,live.version],['sunxiaomei','manual','',row.version]);
      assert.equal(await t.countReceipts(row.id),0);
      assert.equal((await t.api('liumingyuan','POST','/orders/'+row.id+'/actions',{action:'return',version:row.version})).status,403);
    }
    await t.open(f,after.id,'device');await t.clickAction(f,'return');
    assert.equal(await t.countReceipts(after.id),1);assert.equal(await t.countReceipts(before.id),0);
  }},
  {id:'V30',title:'代填整单、结果消息、驳回删除与台账隔离',refs:['F02','F04','F06','F07'],async run(t){
    const yes=await t.order('chensiyu',{...fixed,users:['zhangzihan','liwenjing'],doors:['019','020'],reason:'客户接待',take:'09:30',back:'11:30'});
    const no=await t.order('chensiyu',{...fixed,users:['zhangzihan','liwenjing'],doors:['019','020'],reason:'会议使用',take:'13:30',back:'15:00'});
    await t.act('wangzhipeng',yes,'approve');await t.act('wangzhipeng',no,'reject',{note:'改日安排'});
    const m=await t.page('liumingyuan'),b=await t.page('zhangzihan');await t.nav(m,'proxy');await sameRows(m,[no.id,yes.id]);
    await short(m,'#bell').click();await show(m,'#panel-body [data-msg]');
    const messages=await short(m,'#panel-body').innerText();assert(messages.includes(yes.id)&&messages.includes(no.id));
    await t.snap(m,'proxy-result-notices');await t.close(m);await t.open(m,no.id,'proxy');
    assert((await short(m,'#panel-body').innerText()).includes('改日安排'));
    await t.snap(m,'admin-proxy-rejected-detail');
    assert.equal(await b.locator('[data-nav=proxy]').count(),0);await sameRows(b,[no.id,yes.id]);
    assert.equal((await t.api('zhangzihan','GET','/orders/'+no.id+'?view=proxy')).status,403);
    assert.equal((await t.api('zhangzihan','POST','/orders/'+no.id+'/actions',{action:'delete',version:2})).status,403);
    const before=ok(await t.api('liumingyuan','GET','/orders?view=ledger'));assert.deepEqual(ids(before.items),[yes.id]);
    await t.clickAction(m,'delete');await t.nav(m,'proxy');await sameRows(m,[yes.id]);
    await t.nav(m,'ledger');await sameRows(m,[yes.id]);
    const result=await t.inspect(await t.download(m,'#export-all','approved-proxy-only'));
    assert.equal(result.rows.length,2);assert.equal(result.rows[1][5],'客户接待');
    assert.equal((await t.api('liumingyuan','GET','/orders/'+no.id+'?view=proxy')).status,404);
    await t.snap(m,'only-approved-proxy-exported');
  }}
];

function checkPaper(paper,r,n){
  assert.equal(paper.kind,'docx');assert.equal(paper.title,'临时开柜审批表');assert.equal(paper.watermark,true);
  assert.equal(paper.watermarkSha256,'caebe2389066f1c88e683daf02ec14b28dd600b4bb4351e940dabaa756fa5589');
  assert.deepEqual(paper.rows,[
    ['申请时间：',r.start.replaceAll('-','/')],['申请人：',r.users.map(id=>n[id]).join('、')],
    ['保管柜楼层：',r.floor+' 楼','柜门号码：',r.door],
    ['取设备时间：',r.take,'还设备时间：',r.back],['申请原因：'+r.reason],
    ['申请人签字：',r.users.map(id=>n[id]).join('、'),'部门负责人签字：',n[r.approver]],['通讯设备管理员：',n[r.handler]]
  ]);
}
