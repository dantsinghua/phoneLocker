import assert from 'node:assert/strict';
import {execFile} from 'node:child_process';
import {createHash} from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {promisify} from 'node:util';

const execute = promisify(execFile);
const site = 'https://infra.greydan.xin/phonelocker/';
const api = new URL('api/v1/',site).href;
const inspectors = fileURLToPath(new URL('inspect_files.py',import.meta.url));
const offices = [
  ['zhangzihan','张子涵','产品管理部',[]],
  ['wangzhipeng','王志鹏','审批组',['approve']],
  ['sunxiaomei','孙晓梅','设备管理组',['device','roster','ledger']],
  ['wujunjie','吴俊杰','台账组',['ledger']],
  ['wangduo','王铎','系统配置组',['admin']]
];

async function waitAction(page,method,endpoint,action,status) {
  const [reply] = await Promise.all([
    page.waitForResponse(r => r.url()===api+endpoint && r.request().method()===method),
    action()
  ]);
  assert.equal(reply.status(),status,method+' '+endpoint+' 的 HTTP 状态异常');
  return (await reply.json()).data;
}

async function navigate(page,view) {
  await page.locator('[data-nav="'+view+'"]').click();
  await page.locator('[data-nav="'+view+'"][aria-current=page]').waitFor();
  await page.locator('#data-area').waitFor();
}

// Read the listing produced by the user's search. A previous poll or a count card is not this query.
async function search(page,view,value) {
  const [reply] = await Promise.all([
    page.waitForResponse(r => {
      const u=new URL(r.url());
      return u.origin+u.pathname===api+'orders' && r.request().method()==='GET'
        && u.searchParams.get('view')===view && u.searchParams.get('q')===value
        && Number(u.searchParams.get('size'))>1;
    }),
    page.locator('#query').fill(value)
  ]);
  assert.equal(reply.status(),200);
  return (await reply.json()).data;
}

async function allGrantedRows(page) {
  const records=await page.evaluate(async()=>{
    const rows=[];
    let total;
    for(let n=1;;n++){
      const res=await fetch('./api/v1/orders?view=ledger&size=200&page='+n);
      if(res.status!==200) throw Error('读取完整台账失败 HTTP '+res.status);
      const {data}=await res.json();
      if(n===1)total=data.total;
      if(total!==data.total || !Array.isArray(data.items))throw Error('验收期间台账内容变化');
      rows.push(...data.items);
      if(rows.length>=total)return rows;
      if(!data.items.length)throw Error('台账分页未完整返回');
    }
  });
  assert(records.every(r=>['auto','manual','returned'].includes(r.status)));
  assert.equal(new Set(records.map(r=>r.id)).size,records.length);
  return records.map(r=>[r.start,r.take,r.back,r.floor,r.door,r.reason,r.applicantNames.join('、'),r.approverName,r.handlerName]);
}

async function showOrder(page,view,id,marker,expectedStatus) {
  await navigate(page,view);
  const list=await search(page,view,id);
  assert(list.items.some(row=>row.id===id && row.note===marker && row.status===expectedStatus),'未找到本轮指定测试单或状态不符');
  const [reply]=await Promise.all([
    page.waitForResponse(r=>r.url()===api+'orders/'+id+'?view='+view && r.request().method()==='GET'),
    page.locator('[data-detail="'+id+'"]').click()
  ]);
  assert.equal(reply.status(),200);
  const row=(await reply.json()).data;
  assert.equal(row.id,id); assert.equal(row.note,marker); assert.equal(row.status,expectedStatus);
  assert.equal(await page.locator('.cf-number').innerText(),id);
  await page.locator('.cf-kv').getByText(marker,{exact:true}).waitFor();
}

async function decide(page,id,verb,status,marker) {
  await page.locator('[data-cf-action="'+verb+'"]').click();
  await page.locator('#confirm-message').filter({hasText:id}).waitFor();
  const row=await waitAction(page,'POST','orders/'+id+'/actions',()=>page.locator('#confirm-yes').click(),200);
  assert.equal(row.id,id); assert.equal(row.status,status); assert.equal(row.note,marker);
  await page.locator('#overlay').waitFor({state:'hidden'});
  return row;
}

async function download(page,button,expectedName,file,python) {
  const [d]=await Promise.all([page.waitForEvent('download'),button.click()]);
  assert.equal(d.suggestedFilename(),expectedName);
  await d.saveAs(file);
  assert.equal(await d.failure(),null);
  const bytes=await fs.readFile(file);
  const {stdout}=await execute(python,['-B','-X','utf8',inspectors,file],{timeout:20000,maxBuffer:1024*1024});
  return {data:JSON.parse(stdout),evidence:{file:path.basename(file),bytes:bytes.length,sha256:createHash('sha256').update(bytes).digest('hex')}};
}

async function logout(page) {
  if (!await page.locator('#app').isVisible()) return;
  if (await page.locator('#confirm-layer').isVisible()) await page.locator('#confirm-no').click();
  if (await page.locator('#overlay').isVisible()) await page.locator('#drawer .drawer-head [data-dismiss]').click();
  await page.locator('#identity').click();
  await waitAction(page,'POST','logout',()=>page.locator('#logout').click(),200);
  await page.locator('#login-form').waitFor();
}

export async function runWorkflow({baseURL,password,shot,mark,runId,outDir,openContext,existingOrder,
  python=process.env.CABINET_E2E_PYTHON || (process.platform==='win32'?'python':'python3')}) {
  assert.equal(new URL(baseURL).href,site,'公网业务验收仅支持既定 HTTPS 测试站');
  assert.equal(typeof runId,'string');
  assert(runId.length>0 && runId.length<=100 && !/[\x00-\x1f]/.test(runId),'无效的运行编号');
  let door='E2E-'+createHash('sha256').update(runId).digest('hex').slice(0,16);
  let marker='公网端到端虚构测试（无需实际开柜）：'+runId;
  let date=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
  const contexts=[],pages=[],files=[];
  let orderId,activePage,workflowFailed=false;
  try {
    // Verify every required account first, so known missing roles cannot strand an order.
    for (const [uid,name,dept,roles] of offices) {
      const context=await openContext();
      contexts.push(context);
      const page=await context.newPage();
      pages.push(page);
      const nav=await page.goto(site,{waitUntil:'domcontentloaded'});
      assert.equal(nav?.status(),200); assert.equal(page.url(),site);
      assert.equal(await page.locator('#login-title').innerText(),'手机开柜审批');
      assert.equal(await page.locator('html').getAttribute('data-mount-path'),'/phonelocker');
      await page.locator('#login-id').fill(uid);
      await page.locator('#login-password').fill(password);
      const {user}=await waitAction(page,'POST','login',()=>page.locator('#login-submit').click(),200);
      assert.equal(user.id,uid); assert.equal(user.name,name); assert.equal(user.dept,dept); assert.equal(user.active,true);
      for(const role of ['admin','approve','device','roster','ledger']) assert.equal(user[role],roles.includes(role),uid+' 岗位 '+role);
      await page.locator('#identity').filter({hasText:name}).waitFor();
      await page.locator('#new-app').waitFor();
    }
    await mark('五个测试身份已通过登录与岗位核验',{accounts:offices.map(r=>r[0])});
    const [applicant,approver,handler,ledger,admin]=pages;
    for(const page of pages){
      assert.equal(await page.locator('#export-all,#export-settings,#export,#preview-export,.schema-table').count(),0);
    }
    await shot(applicant,'applicant-home');
    if(existingOrder){
      assert.match(existingOrder,/^KG-[0-9]{4,18}$/);
      await navigate(ledger,'ledger');
      const history=await search(ledger,'ledger',existingOrder);
      const row=history.items.find(r=>r.id===existingOrder);
      assert(row && row.status==='returned' && row.by==='zhangzihan' && row.approver==='wangzhipeng' &&
        row.handler==='sunxiaomei' && row.closedBy==='sunxiaomei' && row.note.startsWith('公网端到端虚构测试（无需实际开柜）：'));
      orderId=row.id;door=row.door;date=row.start;marker=row.note;
      await mark('只读核对既有归还办结测试单',{orderId,door,date});
    }else{
    activePage=applicant;
    const existing=await search(applicant,'mine',door);
    assert.equal(existing.total,0,'该运行编号已产生测试申请，请按标记核对历史单据');
    await applicant.locator('#new-app').click();
    const form=applicant.locator('#cf-form');
    await form.waitFor();
    assert.deepEqual(await form.locator('[name=users]:checked').evaluateAll(items=>items.map(i=>i.value)),['zhangzihan']);
    for(const [selector,value] of [['#cf-start',date],['#cf-floor','7'],['#cf-door',door],['#cf-take','10:00'],['#cf-back','11:00']])
      await form.locator(selector).fill(value);
    await form.locator('#cf-reason').selectOption('其他');
    await form.locator('#cf-note').fill(marker);
    await form.locator('#cf-approver').selectOption('wangzhipeng');
    await form.locator('#cf-handler').selectOption('sunxiaomei');
    await shot(applicant,'form-ready');
    await mark('准备提交单笔虚构申请',{runId,door,date});
    const created=await waitAction(applicant,'POST','orders',()=>form.locator('[type=submit]').click(),201);
    assert.match(created.id,/^KG-[0-9]{4,18}$/);
    orderId=created.id;
    await mark('申请已创建',{orderId,runId,door});
    assert.deepEqual([created.by,created.users,created.approver,created.handler,created.status,created.note,created.door,created.start,created.take,created.back],
      ['zhangzihan',['zhangzihan'],'wangzhipeng','sunxiaomei','pending',marker,'7-'+door,date,'10:00','11:00']);
    door='7-'+door;
    await applicant.locator('#overlay').waitFor({state:'hidden'});

    activePage=approver;
    await showOrder(approver,'approval',orderId,marker,'pending');
    await shot(approver,'approval-pending');
    await decide(approver,orderId,'approve','manual',marker);
    await mark('指定审批人同意，申请转待归还',{orderId});

    activePage=handler;
    await showOrder(handler,'device',orderId,marker,'manual');
    await shot(handler,'return-pending');
    const returned=await decide(handler,orderId,'return','returned',marker);
    assert.equal(returned.closedBy,'sunxiaomei');
    await mark('本单经办人完成虚构归还',{orderId});

    }
    activePage=ledger;
    await navigate(ledger,'ledger');
    const found=await search(ledger,'ledger',door);
    assert.equal(found.total,1); assert.equal(found.items[0].id,orderId); assert.equal(found.items[0].status,'returned');
    await ledger.locator('tr').filter({has:ledger.locator('[data-detail="'+orderId+'"]')}).getByText('归还办结',{exact:true}).waitFor();
    await shot(ledger,'closed-ledger');
    assert.equal(await ledger.locator('#export-all,#export-settings').count(),2);
    activePage=admin;
    await navigate(admin,'ledger');
    const narrowed=await search(admin,'ledger',door);
    assert.equal(narrowed.total,1);assert.equal(narrowed.items[0].id,orderId);
    const granted=await allGrantedRows(admin);
    assert(granted.length>narrowed.total,'全量导出须能区别于列表筛选');
    await shot(admin,'admin-filtered-list-all-export');
    const book=await download(admin,admin.locator('#export-all'),'已同意开柜台账.xlsx',path.join(outDir,'ledger-'+orderId+'.xlsx'),python);
    assert.equal(book.data.kind,'xlsx');
    assert.deepEqual(book.data.rows.slice(1),granted);
    files.push(book.evidence);
    await mark('管理员列表仅命中一笔，九列 Excel 逐行覆盖所有获准记录',{orderId,filtered:1,exported:granted.length,...book.evidence});
    activePage=ledger;

    await ledger.locator('[data-detail="'+orderId+'"]').click();
    await ledger.locator('.cf-kv').getByText(marker,{exact:true}).waitFor();
    await ledger.locator('[data-cf-action=paper]').click();
    await ledger.locator('.cf-paper-table').waitFor();
    assert.equal(await ledger.locator('.cf-watermark').innerText(),'已审批');
    assert.equal(await ledger.locator('.cf-paper-table tr').count(),7);
    await shot(ledger,'approved-paper');
    const pdfDoc=await download(ledger,ledger.locator('#cf-download-pdf'),'临时开柜审批表-'+orderId+'.pdf',path.join(outDir,'paper-'+orderId+'.pdf'),python);
    assert.equal(pdfDoc.data.kind,'pdf'); assert.equal(pdfDoc.data.watermark,true);
    files.push(pdfDoc.evidence);
    const word=await download(ledger,ledger.locator('#cf-download'),'临时开柜审批表-'+orderId+'.docx',path.join(outDir,'paper-'+orderId+'.docx'),python);
    assert.equal(word.data.kind,'docx'); assert.equal(word.data.watermark,true);
    assert.deepEqual(word.data.rows[5],['申请人签字：','张子涵','部门负责人签字：','王志鹏']);
    const rows=word.data.rows;
    assert.deepEqual([rows[0][1],rows[1][1],rows[2][1],rows[2][3],rows[3][1],rows[3][3],rows[4][0],rows[6][1]],
      [date.replaceAll('-','/'),'张子涵','7 楼',door,'10:00','11:00','申请原因：其他 · '+marker,'孙晓梅']);
    files.push(word.evidence);
    await mark('审批单下载并核对七行纸样、水印与本次申请',{orderId,...word.evidence});
    if(existingOrder){
      // Existing synthetic Nov 19 fixtures: exercise the cross-page selection dialog without writing orders.
      await ledger.locator('#drawer .drawer-head [data-dismiss]').click();
      await navigate(ledger,'ledger');
      await ledger.locator('#filters').click();
      await ledger.locator('#from').fill('2026-11-19');await ledger.locator('#to').fill('2026-11-19');
      await ledger.locator('#floor').fill('7');await ledger.locator('#door-filter').fill('018');
      await ledger.locator('#apply-filter').click();
      const selection=await waitAction(ledger,'POST','exports/paper-selection',()=>ledger.locator('#paper-range').click(),200);
      assert(selection.printable>=2 && selection.printable<=200);
      assert.equal(selection.matched,selection.printable);
      assert(selection.pendingReturn>=0 && selection.pendingReturn<=selection.printable);
      await ledger.locator('[name=paper-format][value=docx]').check();
      await ledger.locator('[name=paper-scope][value=filtered]').check();
      await shot(ledger,'batch-download-scope');
      const bundle=await download(ledger,ledger.locator('#paper-download-range'),'临时开柜审批表-'+selection.printable+'份.zip',
        path.join(outDir,'approved-papers.zip'),python);
      assert.equal(bundle.data.kind,'zip');
      assert.deepEqual(bundle.data.files,selection.ids.map(id=>'临时开柜审批表-'+id+'.docx'));
      for(const [index,id] of selection.ids.entries()){
        const row=await ledger.evaluate(async oid=>(await (await fetch('./api/v1/orders/'+oid+'?view=ledger')).json()).data,id);
        assert.deepEqual(bundle.data.papers[index].rows[5],['申请人签字：',row.applicantNames.join('、'),'部门负责人签字：',row.approverName]);
      }
      files.push(bundle.evidence);
      await mark('筛选范围批量 ZIP 与每份申请人的姓名及审批人姓名核对通过',{matched:selection.matched,printable:selection.printable,pendingReturn:selection.pendingReturn,...bundle.evidence});

      // Read-only live verification of the new Phone Cabinet Reconciliation ("手机柜核对") module over public HTTPS
      activePage=admin;
      await admin.locator('[data-nav="reconcile"]').click();
      await admin.locator('#rec-dropzone').waitFor();
      const sampleCsv=[
        '记录id,操作时间,用户编号,用户姓名,操作类型,开箱类型,打开箱柜,操作截图地址',
        '501,2026-11-19 09:20:00,001,陈思雨,存,人脸验证,18,/shot/501.jpg',
        '502,2026-11-19 10:15:00,001,陈思雨,取,人脸验证,18,/shot/502.jpg',
        '503,2026-11-19 13:35:49,,管理员,管理员开,人脸验证,18,/shot/503.jpg',
        '504,2026-11-19 13:36:10,admin01,王铎1,管理员验证,人脸验证,,/shot/504.jpg',
        '505,2026-11-19 10:40:00,099,朱辰宇,取,人脸验证,29,/shot/505.jpg',
      ].join('\n');
      const recCsvPath=path.join(outDir,'7楼公网核对样本.csv');
      await fs.writeFile(recCsvPath,sampleCsv,'utf8');
      await admin.locator('#rec-file-input').setInputFiles(recCsvPath);
      await waitAction(admin,'POST','reconcile/analyze',()=>admin.locator('#rec-analyze').click(),200);
      await admin.locator('[data-rec-detail]').first().waitFor();
      await shot(admin,'public-reconcile-live');
      const recBook=await download(admin,admin.locator('#rec-export'),'手机柜记录核对报告.xlsx',
        path.join(outDir,'reconcile-live.xlsx'),python);
      assert.equal(recBook.data.kind,'reconcile-xlsx');
      assert(recBook.data.rows.length>=3);
      files.push(recBook.evidence);
      await mark('公网手机柜核对模块上传比对与十三列核对报告导出验证通过',{rows:recBook.data.rows.length-1,...recBook.evidence});

      // Read-only live verification of the Device Manager Cabinet Mapping ("设备柜门映射") workspace over public HTTPS
      assert.equal(await applicant.locator('[data-nav="cabinets"]').count(),0);
      assert.equal(await approver.locator('[data-nav="cabinets"]').count(),0);
      assert.equal(await ledger.locator('[data-nav="cabinets"]').count(),0);
      const deniedCabStatus=await applicant.evaluate(async()=>(await fetch('./api/v1/cabinets')).status);
      assert.equal(deniedCabStatus,403);
      activePage=handler;
      await handler.locator('[data-nav="cabinets"]').click();
      await handler.locator('[data-nav="cabinets"][aria-current=page]').waitFor();
      await handler.locator('#cabinets-rows tr').first().waitFor();
      const cabRes=await handler.evaluate(async()=>{
        const r=await fetch('./api/v1/cabinets');
        return {status:r.status,body:await r.json()};
      });
      assert.equal(cabRes.status,200);
      assert(Array.isArray(cabRes.body.data.items) && cabRes.body.data.items.length>=10);
      assert(cabRes.body.data.summary.mappedCount>=12,'公网预绑柜门人数应不少于12人');
      await shot(handler,'public-cabinets-live');
      await mark('公网设备管理员专属设备柜门映射页权限与只读加载验证通过',{totalActive:cabRes.body.data.summary.totalActive,mappedCount:cabRes.body.data.summary.mappedCount});

      // Read-only live verification of the fixed floor dropdown on pre-bound 吴俊杰 (7-007) in "人员与权限"
      activePage=admin;
      await admin.locator('[data-nav="people"]').click();
      await admin.locator('[data-nav="people"][aria-current=page]').waitFor();
      await admin.locator('[data-edit-person="wujunjie"]').click();
      await admin.locator('#person-form').waitFor();
      assert.equal(await admin.locator('#person-floor-input').inputValue(),'7');
      await admin.locator('#person-floor-input').click();
      const floorPop=admin.locator('#floor-combo-popover');
      await floorPop.waitFor({state:'visible'});
      for(const fl of ['6','7','8','9','10']){
        assert.equal(await floorPop.locator(`[data-floor-option="${fl}"]`).isVisible(),true);
      }
      await shot(admin,'public-person-floor-dropdown-live');
      await admin.locator('#drawer .drawer-head [data-dismiss]').click();
      await admin.locator('#overlay').waitFor({state:'hidden'});
      await mark('公网人员与权限已选7楼后点击楼层下拉仍完整展示全部楼层验证通过',{person:'wujunjie',cabinet:'7-007'});
    }
    return {orderId,runId,files};
  } catch (error) {
    workflowFailed=true;
    if(activePage) await shot(activePage,'workflow-failed').catch(()=>{});
    throw error;
  } finally {
    const signedOut=await Promise.allSettled(pages.map(logout));
    await Promise.allSettled(contexts.map(ctx=>ctx.close()));
    const failures=signedOut.filter(item=>item.status==='rejected').length;
    if(failures) await mark('部分会话退出未得到确认',{failures});
    if(!workflowFailed) assert.equal(failures,0,'有测试会话未完成退出');
  }
}
