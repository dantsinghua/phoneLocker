import assert from 'node:assert/strict';

const manual = {take:'10:00', back:'11:00'};
const presets = [['09:30','11:30'], ['13:30','15:00'], ['09:30','15:00']];
const originalReasons = ['同业来访','客户接待','会议使用','外出办事','其他'];
const caseOf = (id,title,refs,run) => ({id,title,refs,run});
const baseForm = {users:['chensiyu'],approver:'wangzhipeng',handler:'sunxiaomei',start:'2026-11-19',
  end:'2026-11-19',take:'09:30',back:'11:30',floor:'7',door:'018',reason:'会议使用'};

async function data(t,uid,method,path,body) {
  const reply = await t.api(uid,method,path,body);
  assert.ok(reply.status>=200 && reply.status<300, `${method} ${path}: ${reply.status} ${reply.error?.code||''}`);
  return reply.data;
}
async function listing(t,uid,view,filters={}) {
  const qs=new URLSearchParams({view,size:'200',...filters});
  return (await data(t,uid,'GET','/orders?'+qs)).items;
}
async function messages(t,uid,id) {
  return (await data(t,uid,'GET','/messages')).filter(m=>m.orderId===id);
}
async function uiOrder(t,page,fields={}) {
  await t.form(page,fields);
  return t.submit(page);
}
function relativeDay(offset) {
  const date=new Date();
  date.setUTCDate(date.getUTCDate()+offset);
  return date.toISOString().slice(0,10);
}
async function approve(t,row,uid='wangzhipeng') {
  const page=await t.page(uid);
  await t.open(page,row.id,'approval');
  return t.clickAction(page,'approve');
}
async function personSave(page,target,confirm) {
  const method=target?'PATCH':'POST', endpoint='/api/v1/people'+(target?'/'+target:'');
  await page.locator('#person-form button[type=submit]').click({trial:true});
  const response=page.waitForResponse(r=>r.request().method()===method && new URL(r.url()).pathname===endpoint);
  await page.locator('#person-form button[type=submit]').click();
  if(confirm) await page.locator('#confirm-yes').click();
  const reply=await response;
  assert.ok(reply.ok(),`${endpoint} returned ${reply.status()}`);
  await page.locator('#overlay').waitFor({state:'hidden'});
}
async function paper(t,uid,row,view) {
  const page=await t.page(uid);
  await t.open(page,row.id,view);
  await page.locator('[data-cf-action=paper]').click();
  await page.locator('.cf-paper-preview .cf-paper-table').waitFor();
  assert.equal(await page.locator('.cf-paper-preview .cf-paper-table tr').count(),7);
  assert.equal(await page.locator('.cf-paper-preview .cf-watermark').innerText(),'已审批');
  return page;
}

export const cases=[
  caseOf('V01','人员维护、资格与停用留史',['F01','F08'],async t=>{
    const s=await t.page('wangduo'),f=await t.page('sunxiaomei');
    const people=await data(t,'wangduo','GET','/people');
    assert.deepEqual(people.filter(p=>p.active&&p.device).map(p=>p.id).sort(),['sunxiaomei','xujianhua']);
    assert.ok(['wangzhipeng','zhouwanqing'].every(id=>people.some(p=>p.id===id&&p.approve&&p.active)));
    await t.nav(s,'people');
    await s.locator('#new-person').click();
    for(const [key,val] of Object.entries({id:'gaochengyu',name:'高承宇',dept:'验收部'}))
      await s.locator(`#person-form [name="${key}"]`).fill(val);
    await s.locator('#person-form [name=device]').check();
    await personSave(s,null,false);
    assert.equal((await data(t,'wangduo','GET','/people')).filter(p=>p.active&&p.device).length,3);
    const row=await t.order('chensiyu',{...manual,handler:'gaochengyu'});
    await s.locator('[data-edit-person=gaochengyu]').click();
    await s.locator('#person-form [name=active]').uncheck();
    await t.snap(s,'deactivate-with-history');
    await personSave(s,'gaochengyu',true);
    assert.equal((await data(t,'wangduo','GET','/people')).filter(p=>p.active&&p.device).length,2);
    assert.equal((await data(t,'chensiyu','GET','/orders/'+row.id+'?view=mine')).handlerName,'高承宇');
    await t.nav(f,'people');await f.locator('#new-person').click();
    assert.equal(await f.locator('#person-form [name=admin]').count(),0);
    for(const [key,val] of Object.entries({id:'zhengyutong',name:'郑雨桐',dept:'验收部'}))
      await f.locator(`#person-form [name="${key}"]`).fill(val);
    await personSave(f,null,false);
    const member=(await data(t,'wangduo','GET','/people')).find(p=>p.id==='zhengyutong');
    assert.ok(member.active && !member.approve && !member.device && !member.admin);
    const roster=await t.page('hejiayi');await t.nav(roster,'people');
    await roster.locator('[data-edit-person=zhengyutong]').click();
    assert.equal(await roster.locator('#person-form [name=approve]').count(),0);
    assert.equal((await t.api('hejiayi','PATCH','/people/zhengyutong',{approve:true})).status,403);
    assert.equal((await t.api('hejiayi','GET','/orders?view=ledger')).status,403);
    await t.snap(roster,'roster-only-person-management');
  }),
  caseOf('V02','同一账号兼任三种业务身份',['F01','F04','F05'],async t=>{
    await data(t,'wangduo','PATCH','/people/chensiyu',{approve:true,device:true});
    const a=await t.page('chensiyu'),mine=await uiOrder(t,a,{approver:'wangzhipeng'});
    const assigned=await t.order('zhangzihan',{approver:'chensiyu'});
    const task=await t.order('liwenjing',{...manual,approver:'zhouwanqing',handler:'chensiyu'});
    await t.act('zhouwanqing',task,'approve');
    await t.open(a,assigned.id,'approval');
    assert.equal((await t.clickAction(a,'approve')).status,'auto');
    await t.open(a,task.id,'device');await t.snap(a,'multi-role-assigned-task');
    assert.equal((await t.clickAction(a,'return')).closedBy,'chensiyu');
    assert.deepEqual((await listing(t,'chensiyu','approval')).map(r=>r.id),[assigned.id]);
    assert.ok((await listing(t,'wangzhipeng','approval')).some(r=>r.id===mine.id));
  }),
  caseOf('V03','单笔只交给选中的审批人',['F04','F06','R01'],async t=>{
    const a=await t.page('chensiyu'),one=await uiOrder(t,a,{approver:'wangzhipeng'}),two=await uiOrder(t,a,{approver:'zhouwanqing'});
    for(const [uid,visible,hidden] of [['wangzhipeng',one,two],['zhouwanqing',two,one]]){
      const p=await t.page(uid);await t.nav(p,'approval');
      await p.locator('[data-detail="'+visible.id+'"]').waitFor();
      assert.equal(await p.locator('[data-detail="'+hidden.id+'"]').count(),0);
      assert.deepEqual((await listing(t,uid,'approval')).map(r=>r.id),[visible.id]);
      await t.snap(p,uid+'-isolated-approvals');
    }
  }),
  caseOf('V04','两个柜位均可自由选经办人',['F01','F05'],async t=>{
    const made=[];
    for(const [floor,door,handler] of [['7','018','sunxiaomei'],['8','007','sunxiaomei'],['7','018','xujianhua']]){
      const row=await t.order('chensiyu',{...manual,floor,door,handler});made.push(await t.act('wangzhipeng',row,'approve'));
    }
    for(const [uid,expected] of [['sunxiaomei',made.slice(0,2)],['xujianhua',made.slice(2)]]){
      const p=await t.page(uid);await t.nav(p,'device');
      await p.locator('[data-detail="'+expected[0].id+'"]').waitFor();
      assert.equal(await p.locator('[data-detail]').count(),expected.length);
      assert.deepEqual((await listing(t,uid,'device')).map(r=>r.id).sort(),expected.map(r=>r.id).sort());
      assert.equal((await listing(t,uid,'ledger')).length,3);
      await t.snap(p,uid+'-cross-floor-tasks');
    }
  }),
  caseOf('V05','发起人代填全部字段与其他原因',['F02'],async t=>{
    const a=await t.page('chensiyu');await t.form(a,{users:['zhangzihan'],door:'018',reason:'其他',note:'客户会议临时协调'});
    const opts=await a.locator('#cf-reason option').allTextContents();
    assert.deepEqual(opts.filter(o=>originalReasons.includes(o)),originalReasons);
    assert.equal(await a.locator('#cf-note').inputValue(),'客户会议临时协调');
    await t.snap(a,'proxy-complete-form');const created=await t.submit(a);
    const actual=await data(t,'wangzhipeng','GET','/orders/'+created.id+'?view=approval');
    assert.deepEqual([actual.by,actual.users,actual.door,actual.approver,actual.handler,actual.note],
                     ['chensiyu',['zhangzihan'],'7-018','wangzhipeng','sunxiaomei','客户会议临时协调']);
    assert.equal(created.summaryOnly,false);
  }),
  caseOf('V06','历史及未来业务日期独立于系统日',['F03'],async t=>{
    const a=await t.page('chensiyu');
    // Keep the frozen November samples and exercise both directions of the actual run date.
    for(const day of new Set(['2026-11-19','2026-11-25',relativeDay(-5),relativeDay(1)])){
      const row=await uiOrder(t,a,{start:day,end:day,preset:0});
      assert.equal((await approve(t,row)).status,'auto');
      const visible=await listing(t,'liumingyuan','ledger',{from:day,to:day});
      assert.deepEqual(visible.map(v=>[v.id,v.start,v.end]),[[row.id,day,day]]);
      await t.open(a,row.id,'mine');
      assert.ok((await a.locator('.cf-highlight').innerText()).includes(day));
      await t.snap(a,'business-date-'+day);await t.close(a);
    }
  }),
  caseOf('V07','连续多日或跨年提交后均可保留待审',['F03','F05'],async t=>{
    const a=await t.page('chensiyu');
    for(const [start,end,preset] of [['2026-11-25','2026-11-27',0],['2026-12-31','2027-01-02',2]]){
      const row=await uiOrder(t,a,{start,end,preset});
      assert.deepEqual([row.start,row.end,row.status],[start,end,'pending']);
      await t.open(await t.page('wangzhipeng'),row.id,'approval');
      const p=await t.page('wangzhipeng'),txt=await p.locator('.cf-highlight').innerText();
      assert.ok(txt.includes(start)&&txt.includes(end));
      await t.snap(p,'pending-range-'+start);await t.close(p);
    }
  }),
  caseOf('V08','据开柜日查询和打印，不取系统提交日',['F03','F07'],async t=>{
    const a=await t.page('chensiyu'),r=await uiOrder(t,a,{start:'2026-11-19',end:'2026-11-19',preset:0});
    await approve(t,r);const m=await t.page('liumingyuan');await t.nav(m,'ledger');
    await m.locator('#filters').click();
    for(const day of ['2026-11-24','2026-11-19']){
      await m.locator('#from').fill(day);await m.locator('#to').fill(day);
      const [response]=await Promise.all([
        m.waitForResponse(res=>{
          const url=new URL(res.url()),q=url.searchParams;
          return url.pathname==='/api/v1/orders'&&q.get('view')==='ledger'&&q.get('from')===day&&q.get('to')===day;
        }), m.locator('#apply-filter').click()]);
      const payload=await response.json();
      assert.deepEqual(payload.data.items.map(x=>x.id),day==='2026-11-19'?[r.id]:[]);
      await m.locator('[data-detail="'+r.id+'"]').waitFor({state:day==='2026-11-19'?'visible':'hidden'});
      await t.snap(m,'ledger-date-'+day);
    }
    const p=await paper(t,'chensiyu',r,'mine');
    assert.equal(await p.locator('.cf-paper-preview .cf-paper-table tr').first().locator('td').innerText(),'2026/11/19');
    assert.ok(!('createdAt' in r)&&!('submittedAt' in r));
    await t.snap(p,'printed-business-date');
  }),
  caseOf('V09','三个快捷档与手填同值分别对照',['F03','F05','R03'],async t=>{
    const a=await t.page('chensiyu');const confirmed=[];
    for(const [i,[take,back]] of presets.entries()){
      for(const mode of ['preset','typed']){
        await t.form(a,mode==='preset'?{preset:i}:{take,back});
        assert.deepEqual([await a.locator('#cf-take').inputValue(),await a.locator('#cf-back').inputValue()],[take,back]);
        assert.equal(await a.locator('#cf-route').getAttribute('data-route'),'auto');
        if(mode==='typed') await t.snap(a,'matching-input-'+i);
        const row=await t.submit(a);confirmed.push(await approve(t,row));
      }
    }
    assert.equal(confirmed.length,6);
    for(const row of confirmed){assert.equal(row.status,'auto');assert.equal(await t.countReceipts(row.id),0)}
    assert.equal((await listing(t,'sunxiaomei','device')).length,0);
    assert.equal((await listing(t,'liumingyuan','ledger')).length,6);
    for(const row of confirmed){
      const p=await paper(t,'liumingyuan',row,'ledger');await t.close(p);
    }
  }),
  caseOf('V10','同段多人共用一笔审批决定且一人一柜',['F02','F04'],async t=>{
    const a=await t.page('chensiyu'),e=await t.page('wangzhipeng');
    await t.form(a,{users:['zhangzihan','liwenjing','zhaoyuhang'],doors:['018','026']});
    await a.locator('#cf-form [type=submit]').click();
    await a.locator('#cf-form-error').waitFor();
    assert.match(await a.locator('#cf-form-error').innerText(),/3.*2/);
    await t.snap(a,'three-applicants-two-doors-blocked');
    await a.locator('#cf-door').fill('037');await a.locator('#cf-door-add').click();
    const yes=await t.submit(a),no=await uiOrder(t,a,{users:['zhangzihan','liwenjing','zhaoyuhang'],preset:1,doors:['018','026','037']});
    assert.notEqual(yes.id,no.id);assert.equal((await listing(t,'wangzhipeng','approval',{status:'pending'})).length,2);
    await t.open(e,yes.id,'approval');
    const detail=await data(t,'wangzhipeng','GET','/orders/'+yes.id+'?view=approval');
    assert.deepEqual([...detail.users].sort(),['liwenjing','zhangzihan','zhaoyuhang']);
    assert.deepEqual(detail.doors,['7-018','7-026','7-037']);assert.equal(detail.doorCountMismatch,false);
    for(const name of detail.applicantNames) assert.ok((await e.locator('.cf-kv').innerText()).includes(name));
    await t.snap(e,'one-decision-three-members');
    assert.equal((await t.clickAction(e,'approve')).status,'auto');
    await t.open(e,no.id,'approval');assert.equal((await t.clickAction(e,'reject','安排冲突')).status,'rejected');
    const p=await paper(t,'liumingyuan',yes,'ledger');
    assert.equal(await p.locator('.cf-paper-preview .cf-paper-page').count(),1);
  }),
  caseOf('V11','不同取还时段从发起环节分两笔',['F02'],async t=>{
    const a=await t.page('chensiyu');await t.form(a,{users:['zhangzihan','liwenjing'],start:'2026-11-25',end:'2026-11-25'});
    assert.equal(await a.locator('#cf-form [name=take]').count(),1);
    assert.equal(await a.locator('#cf-form [name=back]').count(),1);
    await t.close(a);
    const one=await uiOrder(t,a,{users:['zhangzihan'],start:'2026-11-25',end:'2026-11-25',preset:0});
    const two=await uiOrder(t,a,{users:['liwenjing'],start:'2026-11-25',end:'2026-11-25',preset:1});
    assert.notEqual(one.id,two.id);
    const e=await t.page('wangzhipeng');await t.nav(e,'approval');
    await e.locator('[data-detail="'+two.id+'"]').waitFor();
    const tasks=await listing(t,'wangzhipeng','approval',{status:'pending'});
    assert.deepEqual(tasks.map(r=>[r.take,r.back]).sort(),presets.slice(0,2));
    await t.snap(e,'two-independent-approvals');
  }),
  caseOf('V12','指定审批人待办、申请人与经办人程序内消息',['F04','F06'],async t=>{
    const a=await t.page('chensiyu'),r=await uiOrder(t,a,manual),e=await t.page('wangzhipeng');
    await e.locator('#bell').click();
    const approval=e.locator('.message-item').filter({hasText:r.id});
    await approval.waitFor();assert.ok((await approval.innerText()).includes('待审批'));
    await approval.click();await e.locator('.cf-record').waitFor();
    assert.equal((await t.clickAction(e,'approve')).status,'manual');
    assert.equal((await messages(t,'zhouwanqing',r.id)).length,0);
    for(const [uid,phrase] of [['chensiyu','已同意'],['sunxiaomei','实际归还']]){
      const p=await t.page(uid);await t.nav(p,uid==='sunxiaomei'?'device':'mine');
      await p.locator('#bell').click();const m=p.locator('.message-item').filter({hasText:r.id});
      await m.waitFor();assert.ok((await m.innerText()).includes(phrase));
      await t.snap(p,uid+'-result-notice');await t.close(p);
    }
  }),
  caseOf('V13','多日半天及全天自动办结，实物登记为零',['F03','F05'],async t=>{
    const a=await t.page('chensiyu'), e=await t.page('wangzhipeng');
    for(const [i,[start,end,preset]] of [['2026-11-25','2026-11-27',0],['2026-12-31','2027-01-02',2]].entries()){
      const r=await uiOrder(t,a,{start,end,preset});
      await t.open(e,r.id,'approval');const done=await t.clickAction(e,'approve');
      assert.equal(done.status,'auto');assert.equal(await t.countReceipts(r.id),0);
      const p=await paper(t,'wangzhipeng',done,'approval');await t.snap(p,'crossday-auto-paper-'+i);await t.close(p);
    }
    assert.equal((await listing(t,'sunxiaomei','device')).length,0);
  }),
  caseOf('V14','人工件仅最终归还一次，台账与纸单资格分离',['F05','F07','R04'],async t=>{
    const a=await t.page('chensiyu'),r=await uiOrder(t,a,manual),done=await approve(t,r);
    assert.equal(done.status,'manual');
    assert.ok((await listing(t,'liumingyuan','ledger')).some(item=>item.id===r.id));
    assert.equal(await t.countReceipts(r.id),0);
    const f=await t.page('sunxiaomei');await t.open(f,r.id,'device');
    assert.equal(await f.locator('[data-cf-action=paper]').count(),1);
    await t.snap(f,'before-final-return');
    const returned=await t.clickAction(f,'return');assert.equal(returned.status,'returned');assert.equal(returned.closedBy,'sunxiaomei');
    assert.equal(await t.countReceipts(r.id),1);
    await paper(t,'liumingyuan',r,'ledger');await t.snap(await t.page('liumingyuan'),'after-final-return-paper');
  }),
  caseOf('V15','撤回删除使旧待办失效，历史开柜日的另一笔仍可审',['F04','F06'],async t=>{
    const a=await t.page('chensiyu'),first=await uiOrder(t,a,{start:'2026-11-16',end:'2026-11-16'});
    const keep=await uiOrder(t,a,{start:'2026-11-17',end:'2026-11-17'});
    const e=await t.page('wangzhipeng');await t.open(e,first.id,'approval');
    await t.open(a,first.id,'mine');await t.clickAction(a,'withdraw');
    assert.equal((await t.api('wangzhipeng','GET','/orders/'+first.id+'?view=approval')).status,404);
    await e.locator('[data-cf-action=approve]').click();
    const [stale]=await Promise.all([
      e.waitForResponse(res=>res.request().method()==='POST'&&new URL(res.url()).pathname==='/api/v1/orders/'+first.id+'/actions'),
      e.locator('#confirm-yes').click()]);
    assert.equal(stale.status(),404);
    assert.ok(!(await listing(t,'chensiyu','mine')).some(r=>r.id===first.id));
    assert.equal((await messages(t,'wangzhipeng',first.id)).length,0);
    await t.close(e);await t.nav(e,'approval');await e.locator('[data-detail="'+keep.id+'"]').waitFor();
    assert.equal(await e.locator('[data-detail="'+first.id+'"]').count(),0);
    await t.snap(e,'withdrawn-missing-other-pending');
    await t.open(e,keep.id,'approval');assert.equal((await t.clickAction(e,'approve')).status,'auto');
  }),
  caseOf('V16','驳回必须填意见，本人退回后可删',['F04','F06'],async t=>{
    const a=await t.page('chensiyu'),e=await t.page('wangzhipeng'),r=await uiOrder(t,a,manual);
    await t.open(e,r.id,'approval');await e.locator('[data-cf-action=reject-open]').click();
    await e.locator('[data-cf-action=reject]').click();
    await e.locator('#cf-record-error').waitFor();assert.ok((await e.locator('#cf-record-error').innerText()).includes('意见'));
    assert.equal((await data(t,'wangzhipeng','GET','/orders/'+r.id+'?view=approval')).status,'pending');
    await t.snap(e,'reject-opinion-required');await e.locator('[data-cf-action=reject-cancel]').click();
    await t.clickAction(e,'reject','用柜安排调整');await t.open(a,r.id,'mine');
    assert.ok((await a.locator('.cf-record').innerText()).includes('用柜安排调整'));
    await t.snap(a,'rejection-to-self');assert.equal((await listing(t,'liumingyuan','ledger')).length,0);
    await t.clickAction(a,'delete');assert.equal((await listing(t,'chensiyu','mine')).length,0);
  }),
  caseOf('V24','空审批人／多审批人均不建单',['F04','R01'],async t=>{
    const a=await t.page('chensiyu');await t.form(a);
    assert.equal(await a.locator('#cf-approver').evaluate(el=>el.multiple),false);
    await a.locator('#cf-approver').selectOption('');
    await a.locator('#cf-form button[type=submit]').click();await a.locator('#cf-form-error').waitFor();
    assert.ok((await a.locator('#cf-form-error').innerText()).includes('审批人'));
    await t.snap(a,'single-approver-required');
    for(const approver of ['', ['wangzhipeng','zhouwanqing']]){
      const denied=await t.api('chensiyu','POST','/orders',{...baseForm,approver});
      assert.equal(denied.status,400);
    }
    assert.equal((await listing(t,'chensiyu','mine')).length,0);assert.equal((await listing(t,'wangzhipeng','approval')).length,0);
    assert.equal((await data(t,'wangzhipeng','GET','/messages')).length,0);
    await a.locator('#cf-approver').selectOption('wangzhipeng');await a.locator('#cf-approver').selectOption('zhouwanqing');
    const r=await t.submit(a);assert.equal(r.approver,'zhouwanqing');
    assert.equal((await listing(t,'zhouwanqing','approval')).length,1);
  }),
  caseOf('V25','修改预设重新分流，任一端越界不得提交',['F03','F05','R03'],async t=>{
    const a=await t.page('chensiyu');await t.form(a,{preset:0});
    await a.locator('#cf-take').fill('10:00');await a.locator('#cf-back').fill('11:00');
    assert.equal(await a.locator('#cf-route').getAttribute('data-route'),'manual');
    await t.snap(a,'edited-preset-manual');const r=await t.submit(a);
    assert.equal((await approve(t,r)).status,'manual');
    for(const [key,bad] of [['take','09:29'],['back','15:01']]){
      await t.form(a);await a.locator('#cf-'+key).fill(bad);await a.locator('#cf-form button[type=submit]').click();
      await a.locator('#cf-form-error').waitFor();
      assert.equal(await a.locator('#cf-route').getAttribute('data-route'),'error');
      assert.equal((await t.api('chensiyu','POST','/orders',{...baseForm,[key]:bad})).status,400);
      await t.snap(a,'out-of-range-'+key);await t.close(a);
    }
    assert.equal((await listing(t,'chensiyu','mine')).length,1);assert.equal((await listing(t,'sunxiaomei','device')).length,1);
  }),
  caseOf('V27','跨日人工不逐日归还、最终只有一条实绩',['F03','F05','F07'],async t=>{
    const a=await t.page('chensiyu'),r=await uiOrder(t,a,{...manual,start:'2026-11-25',end:'2026-11-27'});
    await approve(t,r);const f=await t.page('sunxiaomei');await t.open(f,r.id,'device');
    assert.ok((await f.locator('.cf-highlight').innerText()).includes('2026-11-27'));
    assert.equal((await listing(t,'sunxiaomei','device',{status:'manual'})).length,1);assert.equal(await t.countReceipts(r.id),0);
    assert.equal(await f.locator('[data-cf-action=paper]').count(),1);
    await t.snap(f,'one-task-for-three-business-days');
    const returned=await t.clickAction(f,'return');assert.equal(returned.status,'returned');
    assert.equal(await t.countReceipts(r.id),1);
    const p=await paper(t,'liumingyuan',r,'ledger');await t.snap(p,'one-crossday-completion');
  }),
  caseOf('V28','禁止自审，审批列表、详情、消息和历史按本单隔离',['F01','F04','F06'],async t=>{
    const e=await t.page('wangzhipeng');await t.form(e,{users:['wangzhipeng'],approver:'zhouwanqing'});
    assert.equal(await e.locator('#cf-approver option[value=wangzhipeng]').count(),0);
    const denied=await t.api('wangzhipeng','POST','/orders',{...baseForm,users:['wangzhipeng'],approver:'wangzhipeng'});
    assert.equal(denied.status,400);
    assert.equal((await listing(t,'wangzhipeng','mine')).length,0);await t.snap(e,'self-excluded');
    const toG=await t.submit(e);const toE=await t.order('chensiyu',{approver:'wangzhipeng'});
    for(const [uid,mine,other] of [['wangzhipeng',toE,toG],['zhouwanqing',toG,toE]]){
      const p=await t.page(uid);await t.nav(p,'approval');await p.locator('[data-detail="'+mine.id+'"]').waitFor();
      assert.equal(await p.locator('[data-detail="'+other.id+'"]').count(),0);
      assert.equal((await t.api(uid,'GET','/orders/'+other.id+'?view=approval')).status,404);
      assert.equal((await t.api(uid,'POST','/orders/'+other.id+'/actions',{action:'approve',version:other.version})).status,403);
      assert.equal((await messages(t,uid,other.id)).filter(m=>m.view==='approval').length,0);
      await t.snap(p,'scoped-pending-'+uid);
    }
    await approve(t,toE,'wangzhipeng');await approve(t,toG,'zhouwanqing');
    for(const [uid,mine] of [['wangzhipeng',toE],['zhouwanqing',toG]]){
      const p=await t.page(uid);await t.open(p,mine.id,'approval');await t.snap(p,'scoped-history-'+uid);
      assert.deepEqual((await listing(t,uid,'approval',{status:'auto'})).map(r=>r.id),[mine.id]);
    }
  }),
];
