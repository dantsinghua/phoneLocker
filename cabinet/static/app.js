const $ = (q, root=document) => root.querySelector(q);
const LOGIN_CHANGE_KEY = 'cabinet-login-change'+MOUNT_PATH;
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const paths = {
 refresh:'M20 7v5h-5 M4 17v-5h5 M5.2 8.2a7.5 7.5 0 0 1 12.9-2L20 9 M4 15l1.9 2.8a7.5 7.5 0 0 0 12.9-2',
 doc:'M6 3h9l4 4v14H6z M14 3v5h5 M9 12h7 M9 16h5',
 check:'m5 12 4 4L19 6', back:'m14 6-6 6 6 6', close:'m6 6 12 12 M18 6 6 18',
 calendar:'M4 6h16v15H4z M4 10h16 M8 3v5 M16 3v5', clock:'M12 3a9 9 0 1 0 .1 0 M12 7v6l4 2',
 user:'M12 3a4 4 0 1 0 .1 0 M4 21c0-8 16-8 16 0',
 users:'M10 4a3.5 3.5 0 1 0 .1 0 M3 20c0-7 14-7 14 0 M16 5c4-1 6 5 2 6 M18 15c3 0 4 2 4 5',
 print:'M7 8V3h10v5 M6 17H3V9h18v8h-3 M7 14h10v7H7z M17 11h1',
 plus:'M12 5v14 M5 12h14', arrow:'m9 5 7 7-7 7', down:'m6 9 6 6 6-6',
 shield:'m12 3 8 3v6c0 5-5 8-8 10-3-2-8-5-8-10V6z M8 12l3 3 5-6',
 cabinet:'M4 3h16v18H4z M12 3v18 M8 10v4 M16 10v4',
 list:'M4 5h16v15H4z M4 10h16 M10 10v10 M4 15h16',
 search:'M10 4a6 6 0 1 0 .1 0 M15 15l5 5', info:'M12 3a9 9 0 1 0 .1 0 M12 10v7 M12 6.7v.7',
 bell:'M5 16h14l-2-4V9a5 5 0 0 0-10 0v3z M10 19c1 2 3 2 4 0',
 menu:'M3 6h18 M3 12h18 M3 18h18', filter:'M3 6h18 M7 12h10 M10 18h4',
 folder:'M3 7h7l2 2h9v11H3z M3 7V4h8l2 2h7v3',
 download:'M12 3v12 M7 10l5 5 5-5 M4 16v4h16v-4',
 upload:'M12 16V4 M7 9l5-5 5 5 M4 16v4h16v-4',
 archive:'M3 4h18v5H3z M5 9v11h14V9 M10 13h4',
 lock:'M6 10h12v10H6z M8 10V7a4 4 0 0 1 8 0v3', swap:'M4 7h14l-3-3 M20 17H6l3 3',
 help:'M12 3a9 9 0 1 0 .1 0 M9 9c0-4 7-4 7 0 0 2-4 2-4 5 M12 17v1',
 inbox:'M4 5h16l2 13H2z M3 13h5l2 2h4l2-2h5', box:'m3 7 9-5 9 5-9 5z M3 7v10l9 5 9-5V7 M12 12v10',
 alert:'M12 3 2 20h20z M12 9v5 M12 17h.01'
};
function icon(name) {
  return '<span aria-hidden="true" class="icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="'+(paths[name]||paths.doc)+'"/></svg></span>';
}
const tags={pending:'待审批',manual:'待归还',auto:'自动办结',returned:'归还办结',rejected:'已驳回'};
function statusBadge(s){return '<span class="tag '+esc(s)+'">'+esc(tags[s]||s)+'</span>'}
const workspaces={
 mine:{title:'我的申请',ico:'doc',group:'业务办理',desc:'发起手机开柜申请，查看本人发起或包含本人的审批与归还进度。',list:'申请记录'},
 approval:{title:'审批处理',ico:'shield',group:'业务办理',desc:'只显示指定由本人审批的申请及历史。',list:'我的审批记录'},
 device:{title:'设备办理',ico:'cabinet',group:'业务办理',desc:'仅办理本单指派的实物事项，最终归还后确认一次。',list:'实物办理记录'},
 cabinets:{title:'设备柜门映射',ico:'box',group:'后台管理',desc:'维护全员设备柜门号（如 7-001）与人员的一对一映射关系，确保一人一柜，提单与核对自动关联。',list:'柜门人员映射'},
 ledger:{title:'已同意台账',ico:'list',group:'后台管理',desc:'查询所有审批已同意的申请，支持导出台账 Excel 及批量打包 PDF / Word 审批表。',list:'获准记录'},
 reconcile:{title:'手机柜核对',ico:'check',group:'后台管理',desc:'导入手机柜存取记录表，比对每日存取次数（存≥2、取≥2）与管制时段操作，排查疑似漏提。',list:'核对结果明细'},
 proxy:{title:'代填管理',ico:'folder',group:'后台管理',desc:'集中查看代填与多人合单申请、跟踪审批结果并处理驳回件。',list:'代填记录'},
 people:{title:'人员与权限',ico:'users',group:'后台管理',desc:'维护部门人员、默认手机柜楼层与柜门绑定及岗位业务资格。',list:'人员名单'}
};

let view='mine', currentFilter, rememberedFocus=null, onClosePanel=null, confirmFn=null, confirmBack=null, toastTimer;
const selected=new Set();

// Persistent state for the Phone Cabinet Reconciliation ("手机柜核对") workspace within current session
let reconcileState = {
  files: [], // [{name, floor, size, contentBase64}]
  from: '',
  to: '',
  includeRoster: false,
  data: null, // response from /reconcile/analyze
  q: '',
  verdict: '',
  date: '',
  busy: false
};
function resetReconcileState(){
  reconcileState = {files:[],from:'',to:'',includeRoster:false,data:null,q:'',verdict:'',date:'',busy:false};
}
let cabinetsState = {q:'',mode:'',floor:'',drafts:{},busy:false};
function resetCabinetsState(){
  cabinetsState = {q:'',mode:'',floor:'',drafts:{},busy:false};
}

function freshFilter(v){return {q:'',status:v==='device'?'manual':v==='approval'?'pending':'',person:'',floor:'',door:'',from:'',to:'',advanced:false,page:1}}
function access(v,p=Store.user){
 if(!p?.active)return false;
 return v==='mine'||(v==='approval'&&p.approve)||(v==='device'&&p.device)||
   (v==='cabinets'&&(p.admin||p.device||p.roster))||
   (v==='ledger'&&(p.admin||p.ledger))||
   (v==='reconcile'&&(p.admin||p.ledger))||
   (v==='people'&&(p.admin||p.roster))||
   (v==='proxy'&&p.admin);
}
function viewName(v){return v==='people'&&!Store.user?.admin&&Store.user?.roster?'人员与柜位':workspaces[v].title}
function toast(message){const n=$('#announcer');n.textContent=message;n.classList.add('on');clearTimeout(toastTimer);toastTimer=setTimeout(()=>n.classList.remove('on'),3400)}
function panel(title,subtitle,html,opts={}){
  ++panelSequence;
  const ov=$('#overlay'),drawer=$('#drawer'); if(ov.hidden) rememberedFocus=document.activeElement;
  else if(onClosePanel){ const cleanup=onClosePanel; onClosePanel=null; cleanup() }
  onClosePanel=opts.onClose||null;ov.hidden=false;drawer.classList.toggle('wide',!!opts.wide);
  $('#panel-title').textContent=title;$('#panel-sub').textContent=subtitle||'';$('#panel-body').innerHTML=html;
  $('#panel-body').scrollTop=0;$('#app').inert=true;document.body.style.overflow='hidden';drawer.focus();
  if(opts.onMount) opts.onMount(drawer);
}
function closePanel(){CabinetFloorCombo.close();++panelSequence;if($('#overlay').hidden)return;$('#overlay').hidden=true;$('#app').inert=false;document.body.style.overflow='';const cb=onClosePanel;onClosePanel=null;if(cb)cb();if(rememberedFocus?.isConnected)rememberedFocus.focus();else $('#main').focus();rememberedFocus=null}

/* ==================== Unfiltered Floor Combobox (replaces browser <datalist>) ==================== */
const CabinetFloorCombo=(()=>{
  let pop=null,activeInput=null,activeWrap=null,allowEmpty=false;
  const baseFloors=['6','7','8','9','10'];
  const cleanFloor=v=>{
    let s=String(v??'').trim();
    if(s.length>1&&(s.endsWith('楼')||s.endsWith('层')))s=s.slice(0,-1).trim();
    return s;
  };
  const allFloorOptions=(cur)=>{
    const set=new Set(baseFloors);
    for(const p of (Store.people||[])){
      const fl=cleanFloor(p.floor);
      if(fl&&!/[-,，、;；/\s]/.test(fl))set.add(fl);
    }
    if(cur&&!/[-,，、;；/\s]/.test(cur))set.add(cur);
    return [...set].sort((a,b)=>{
      const na=Number(a),nb=Number(b);
      if(!Number.isNaN(na)&&!Number.isNaN(nb))return na-nb;
      return a.localeCompare(b,'zh-CN');
    });
  };
  const ensurePopover=()=>{
    if(pop)return pop;
    pop=document.createElement('div');
    pop.id='floor-combo-popover';
    pop.className='floor-combo-popover';
    pop.setAttribute('role','listbox');
    pop.hidden=true;
    document.body.appendChild(pop);
    pop.addEventListener('mousedown',e=>{
      const item=e.target.closest('[data-floor-option]');
      if(!item)return;
      e.preventDefault();
      pick(item.dataset.floorOption);
    });
    document.addEventListener('mousedown',e=>{
      if(!pop||pop.hidden)return;
      if(pop.contains(e.target)||(activeWrap&&activeWrap.contains(e.target)))return;
      close();
    },true);
    document.addEventListener('keydown',e=>{
      if(!pop||pop.hidden)return;
      if(e.key==='Escape'){e.preventDefault();e.stopPropagation();const inp=activeInput;close();inp?.focus()}
      else if(e.key==='Tab'||e.key==='Enter'){close()}
    },true);
    window.addEventListener('resize',()=>position());
    document.addEventListener('scroll',e=>{if(pop&&!pop.hidden&&e.target!==pop)close()},true);
    return pop;
  };
  const position=()=>{
    if(!pop||pop.hidden||!activeWrap)return;
    const rect=activeWrap.getBoundingClientRect();
    const width=Math.max(rect.width,176);
    const left=Math.min(Math.max(8,rect.left),Math.max(8,window.innerWidth-width-8));
    pop.style.width=width+'px';
    pop.style.left=left+'px';
    const belowSpace=window.innerHeight-rect.bottom-12;
    if(belowSpace<190&&rect.top>210){
      pop.style.top='auto';
      pop.style.bottom=(window.innerHeight-rect.top+4)+'px';
    }else{
      pop.style.bottom='auto';
      pop.style.top=(rect.bottom+4)+'px';
    }
  };
  const render=()=>{
    if(!pop||!activeInput)return;
    const cur=cleanFloor(activeInput.value);
    const floors=allFloorOptions(cur);
    let html='';
    if(allowEmpty){
      html+='<button type="button" role="option" class="floor-combo-item is-clear'+(!cur?' is-selected':'')+'" data-floor-option="" aria-selected="'+(!cur)+'">'+
        '<span>未绑定（清空楼层）</span><small>'+(!cur?'当前未绑':'留空')+'</small></button>';
    }
    for(const fl of floors){
      const sel=cur===fl;
      html+='<button type="button" role="option" class="floor-combo-item'+(sel?' is-selected':'')+'" data-floor-option="'+esc(fl)+'" aria-selected="'+sel+'">'+
        '<span>'+esc(fl)+' 楼</span><small>'+(sel?'当前已选 ✓':esc(fl))+'</small></button>';
    }
    html+='<div class="floor-combo-tip">点击直接切换楼层，也可在框内输入其他楼层号</div>';
    pop.innerHTML=html;
    position();
  };
  const open=(wrap,inp)=>{
    const el=ensurePopover();
    activeWrap=wrap;
    activeInput=inp;
    allowEmpty=wrap.dataset.allowEmpty==='1';
    el.hidden=false;
    render();
  };
  const close=()=>{
    if(pop)pop.hidden=true;
    activeInput=null;
    activeWrap=null;
  };
  const pick=val=>{
    const inp=activeInput;
    close();
    if(!inp)return;
    inp.value=val;
    inp.dispatchEvent(new Event('input',{bubbles:true}));
    inp.dispatchEvent(new Event('change',{bubbles:true}));
  };
  const attach=(root=document)=>{
    root.querySelectorAll('[data-floor-combo]').forEach(wrap=>{
      if(wrap.dataset.floorComboBound==='1')return;
      wrap.dataset.floorComboBound='1';
      const inp=wrap.querySelector('input');
      const btn=wrap.querySelector('[data-floor-toggle]');
      if(!inp)return;
      inp.addEventListener('click',()=>open(wrap,inp));
      inp.addEventListener('keydown',e=>{if(e.key==='ArrowDown'){e.preventDefault();open(wrap,inp)}});
      inp.addEventListener('input',()=>{if(activeInput===inp&&pop&&!pop.hidden)render()});
      if(btn)btn.addEventListener('click',e=>{
        e.preventDefault();
        if(activeInput===inp&&pop&&!pop.hidden){close();return}
        inp.focus();
        open(wrap,inp);
      });
    });
  };
  return {attach,open,close};
})();
window.CabinetFloorCombo=CabinetFloorCombo;
function confirmAction(title,message,fn,labels={}){
  confirmBack=document.activeElement;confirmFn=fn;
  $('#confirm-title').textContent=title;$('#confirm-message').textContent=message;
  $('#confirm-yes').textContent=labels.yes||'确认';$('#confirm-no').textContent=labels.no||'取消';
  $('#confirm-layer').hidden=false;$('#app').inert=true;$('#drawer').inert=true;$('#confirm-no').focus();
}
function endConfirm(yes){const cb=confirmFn;confirmFn=null;$('#confirm-layer').hidden=true;$('#drawer').inert=false;$('#app').inert=!$('#overlay').hidden;if(confirmBack?.isConnected)confirmBack.focus();if(yes&&cb)run(cb)}
function toggleNav(open){$('#rail').classList.toggle('open',open);$('#mobile-shade').hidden=!open}
function personalRoles(p){return [p.approve?'审批人':'',p.device?'设备经办人':'',p.admin?'后台管理员':'',p.roster&&!p.admin?'名单维护':'',p.ledger&&!p.admin?'台账查询':''].filter(Boolean).join(' · ')||'申请人'}
function choices(pairs,value){return pairs.map(([v,t])=>'<option value="'+esc(v)+'" '+(v===value?'selected':'')+'>'+esc(t)+'</option>').join('')}
// All approved orders (auto, manual, returned) can export PDF/Word approval sheets
function isPrintable(r){return ['auto','manual','returned'].includes(r.status)}

function isoOffset(days){
  const d=new Date();
  d.setDate(d.getDate()+days);
  const y=d.getFullYear(),m=String(d.getMonth()+1).padStart(2,'0'),day=String(d.getDate()).padStart(2,'0');
  return `${y}-${m}-${day}`;
}
function monthBounds(offsetMonths=0){
  const now=new Date();
  const first=new Date(now.getFullYear(),now.getMonth()+offsetMonths,1);
  const last=new Date(now.getFullYear(),now.getMonth()+offsetMonths+1,0);
  const fmt=d=>`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
  return [fmt(first),fmt(last)];
}

function recordLine(r){
 const recipient=orderName(r,'users'), range=r.start===r.end?'':('至 '+r.end);
 const spot=r.floor+' 层 · '+r.door;
 const rowSelect=view==='ledger'?'<td class="row-pick"><input type="checkbox" data-pick="'+esc(r.id)+'" aria-label="选择 '+esc(r.id)+' 制单" '+(selected.has(r.id)?'checked ':'')+(isPrintable(r)?'':'disabled')+'></td>':'';
 const time='<span>'+esc(r.take)+'–'+esc(r.back)+'</span>';
 const action=view==='approval'&&r.status==='pending'?'去审批':view==='device'&&r.status==='manual'?'去办理':'查看';
 const subReason = r.reason + (r.isProxy && view==='mine' && r.by!==Store.user?.id ? ' · 他人代填' : '');
 return '<tr>'+rowSelect+'<td class="row-number"><strong class="row-id">'+esc(r.id)+'</strong><span class="subline">'+esc(subReason)+'</span></td>'+
   '<td class="row-date" data-label="开柜日期">'+esc(r.start)+'<span class="subline">'+esc(range||'单日')+'</span></td>'+
   '<td class="row-person" data-label="申请人 / 柜位">'+esc(recipient)+'<span class="subline">'+esc(spot)+'</span></td>'+
   '<td class="row-time" data-label="取还时段">'+time+'<span class="subline">'+(Store.route(r.take,r.back)==='auto'?'免交存':'实际取还')+'</span></td>'+
   '<td class="row-status">'+statusBadge(r.status)+'</td><td class="row-action"><button class="table-link" data-detail="'+esc(r.id)+'">'+action+' ›</button></td></tr>';
}

function canExportLedger(){
  const u=Store.user;
  return Boolean(u&&(u.admin||u.ledger));
}

function openExportSettings(){
  if(view!=='ledger'||!canExportLedger())return;
  const headers=LEDGER_COLUMNS.map(name=>'<th scope="col">'+esc(name)+'</th>').join('');
  const body='<form id="export-dates" class="export-dates"><p class="export-explanation">按开柜日期范围导出已同意的申请，可只填开始或结束日期，也可一键选择近期区间。</p>'+
    '<div class="quick-dates"><span>快捷区间：</span>'+
    '<button type="button" class="btn secondary xs" data-exp-quick="7">近一周</button>'+
    '<button type="button" class="btn secondary xs" data-exp-quick="30">近一个月</button>'+
    '<button type="button" class="btn secondary xs" data-exp-quick="month">本月</button>'+
    '<button type="button" class="btn secondary xs" data-exp-quick="prev-month">上月</button></div>'+
    '<div class="form-grid"><label class="field" for="export-from">开始日期<input type="date" id="export-from" value="'+esc(currentFilter.from||'')+'"></label>'+
    '<label class="field" for="export-to">结束日期<input type="date" id="export-to" value="'+esc(currentFilter.to||'')+'"></label></div>'+
    '<p id="export-error" class="error" role="alert" hidden></p><div class="panel-actions">'+
    '<button type="submit" id="export" class="btn primary">'+icon('download')+'按日期导出 Excel</button></div></form>'+
    '<section class="export-preview"><button type="button" class="preview-toggle" id="preview-export" aria-expanded="false" aria-controls="export-grid">'+
    icon('list')+'<span>预览导出字段与样例</span>'+icon('down')+'</button>'+
    '<div id="export-grid" hidden><h3 class="schema-title">导出表头如下：</h3><div class="schema-scroll"><table class="schema-table"><thead><tr>'+headers+
    '</tr></thead><tbody id="export-preview-body"></tbody></table></div><p id="export-preview-count" role="status"></p></div></section>';
  panel('Excel 导出选项','已同意台账',body,{wide:true,onMount:root=>{
    const token=panelSequence, from=$('#export-from'),to=$('#export-to'),error=$('#export-error');
    const toggle=$('#preview-export'),grid=$('#export-grid'),rows=$('#export-preview-body'),count=$('#export-preview-count');
    let generation=0;
    const range=()=>{
      const filters={};
      if(from.value)filters.from=from.value;
      if(to.value)filters.to=to.value;
      return filters;
    };
    const showError=text=>{error.textContent=text;error.hidden=!text};
    const hidePreview=()=>{++generation;grid.hidden=true;toggle.setAttribute('aria-expanded','false');rows.replaceChildren();count.textContent=''};
    for(const field of [from,to])field.oninput=()=>{showError('');hidePreview()};
    root.querySelectorAll('[data-exp-quick]').forEach(btn=>btn.onclick=()=>{
      const mode=btn.dataset.expQuick;
      if(mode==='7'){from.value=isoOffset(-6);to.value=isoOffset(0)}
      else if(mode==='30'){from.value=isoOffset(-29);to.value=isoOffset(0)}
      else if(mode==='month'){const [a,b]=monthBounds(0);from.value=a;to.value=b}
      else if(mode==='prev-month'){const [a,b]=monthBounds(-1);from.value=a;to.value=b}
      showError('');hidePreview();
    });
    const valid=()=>{
      if(from.value&&to.value&&from.value>to.value){showError('结束日期不能早于开始日期。');return false}
      showError('');return true;
    };
    $('#export-dates').onsubmit=e=>{
      e.preventDefault();
      if(!valid())return;
      if(!from.value&&!to.value){showError('请选择开始或结束日期。导出全部记录请使用台账页顶部的按钮。');from.focus();return}
      run(()=>Store.ledger(range()));
    };
    toggle.onclick=()=>run(async()=>{
      if(!grid.hidden){hidePreview();return}
      if(!valid())return;
      grid.hidden=false;toggle.setAttribute('aria-expanded','true');count.textContent='正在读取预览…';
      const preview=++generation;
      try{
        const data=await Store.list('ledger',range(),1,pageSize);
        if(token!==panelSequence||preview!==generation)return;
        rows.innerHTML=data.items.map(r=>'<tr>'+[r.start,r.take,r.back,r.floor,r.door,r.reason,orderName(r,'users'),orderName(r,'approver'),orderName(r,'handler')]
          .map(v=>'<td>'+esc(v)+'</td>').join('')+'</tr>').join('');
        count.textContent='范围内共 '+data.total+' 笔，预览前 '+data.items.length+' 笔。';
      }catch(err){
        if(token===panelSequence&&preview===generation){hidePreview();throw err}
      }
    });
  }});
}

function ordinaryApplicant(person){return !person.approve&&!person.device&&!person.admin&&!person.roster&&!person.ledger}

function peoplePage(){
 const full=Store.user.admin;
 const users=Store.people;
 const activeCount=users.filter(p=>p.active).length;
 const boundCount=users.filter(p=>p.active&&p.door).length;
 const roleCount=users.filter(p=>p.active&&(p.approve||p.device||p.admin)).length;
 const q=currentFilter.q.trim().toLowerCase();
 const matches=users.filter(p=>!q||[p.id,p.name,p.dept,p.floor,p.door,p.cabinetCode,personalRoles(p)].join(' ').toLowerCase().includes(q));
 const head='<div class="page-head"><div><h1>'+viewName('people')+'</h1><p class="subtitle">'+(full?workspaces.people.desc:'维护普通申请人资料，并为全员配置手机柜楼层、柜门号码及手机柜编号。')+'</p></div><button id="new-person" class="btn primary">'+icon('plus')+(full?'新增人员':'新增申请人')+'</button></div>';
 const kpi='<div class="stats" aria-label="人员概况">'+
   [['全部人员',users.length,'users','blue'],['启用账号',activeCount,'check','green'],['已绑定柜门',boundCount,'cabinet','amber'],['审批 / 经办 / 管理',roleCount,'shield','blue']].map(([label,num,ico,c])=>
     '<div class="stat static-stat"><span class="stat-icon t-'+c+'">'+icon(ico)+'</span><span class="stat-label">'+label+'</span><strong class="stat-number">'+num+'</strong></div>').join('')+'</div>';
 const cabinetCell=p=>{
   const cabCode=p.cabinetDoor||(p.door?((p.floor?p.floor+'-':'')+p.door):'');
   if(!cabCode&&!p.cabinetCode)return '<span class="cabinet-unbound">未配置柜门</span>';
   const badge=cabCode?'<span class="cabinet-badge">'+esc(cabCode)+'</span>':'';
   const code=p.cabinetCode?'<span class="subline">编号 '+esc(p.cabinetCode)+'</span>':'';
   return badge+code;
 };
 const line=p=>{
   const actionLabel=(!full&&!ordinaryApplicant(p))?'配柜号 ›':'编辑 ›';
   return '<tr><td><div class="cell-user"><span class="avatar">'+esc(p.name.slice(-1))+'</span><div><strong>'+esc(p.name)+'</strong><span class="subline">'+esc(p.id)+'</span></div></div></td>'+
     '<td>'+esc(p.dept)+'</td><td>'+cabinetCell(p)+'</td><td>'+esc(personalRoles(p))+'</td>'+
     '<td><span class="tag '+(p.active?'auto':'rejected')+'">'+(p.active?'启用':'停用')+'</span></td>'+
     '<td><button class="table-link" data-edit-person="'+esc(p.id)+'">'+actionLabel+'</button></td></tr>';
 };
 $('#main').innerHTML=head+kpi+'<article class="card"><div class="card-head"><div class="compact-head"><h2>人员名单</h2><span class="count">'+users.length+' 人</span></div></div>'+
   '<div class="toolbar"><label class="searchbox">'+icon('search')+'<input type="search" id="person-search" aria-label="搜索姓名、账号、柜号、部门或资格" placeholder="搜索姓名、账号、柜号、部门或资格" value="'+esc(currentFilter.q)+'"></label></div>'+
   '<div class="scroller"><table class="data-table"><thead><tr><th>姓名 / 账号</th><th>部门</th><th>默认柜位 / 编号</th><th>业务资格</th><th>账号状态</th><th>操作</th></tr></thead>'+
   '<tbody id="people-rows">'+(matches.map(line).join('')||'<tr><td colspan="6" class="empty">没有匹配人员</td></tr>')+'</tbody></table></div></article>'+
   '<div class="bottom-note">'+icon('info')+'<p><b>柜位绑定与历史隔离</b>配置人员的默认楼层与柜门后，发起申请选人会自动带出；更改人员柜位或权限不会影响历史已提单据的快照。</p></div>';
 $('#new-person').onclick=()=>editPerson();
 $('#person-search').oninput=e=>{
   currentFilter.q=e.target.value;
   const v=currentFilter.q.trim().toLowerCase();
   $('#people-rows').innerHTML=users.filter(p=>[p.id,p.name,p.dept,p.cabinetDoor,p.floor,p.door,p.cabinetCode,personalRoles(p)].join(' ').toLowerCase().includes(v)).map(line).join('')||'<tr><td colspan="6" class="empty">没有匹配人员</td></tr>';
 };
}

/* ==================== Cabinet-to-Person 1-to-1 Mapping ("设备柜门映射") Workspace ==================== */
function normalizeCabinetPairDraft(rawFloor, rawDoor){
  let fl=String(rawFloor||'').trim();
  if(fl.length>1&&(fl.endsWith('楼')||fl.endsWith('层'))&&fl.slice(0,-1).trim())fl=fl.slice(0,-1).trim();
  let dr=String(rawDoor||'').trim();
  if(!dr)return {floor:'',door:'',code:''};
  const emb=dr.match(/^([1-9][0-9]?)\s*(?:[-—]|楼|层)\s*(.+)$/);
  if(emb){
    fl=emb[1].trim();
    dr=emb[2].trim();
  }
  if(dr.length>1&&(dr.endsWith('号')||dr.endsWith('柜'))&&dr.slice(0,-1).trim())dr=dr.slice(0,-1).trim();
  if(/^[0-9]+$/.test(dr)&&Number(dr)>0&&dr.length<3)dr=dr.padStart(3,'0');
  const code=(fl&&dr)?(fl+'-'+dr):dr;
  return {floor:fl,door:dr,code};
}

function cabinetsPage(){
  const st=cabinetsState;
  const activeUsers=Store.people.filter(p=>p.active);
  const effectiveOf=p=>{
    const d=st.drafts[p.id];
    const rawFl=d?d.floor:(p.floor||'');
    const rawDr=d?d.door:(p.door||'');
    const rawCode=d?d.cabinetCode:(p.cabinetCode||'');
    const norm=normalizeCabinetPairDraft(rawFl,rawDr);
    const savedNorm=normalizeCabinetPairDraft(p.floor||'',p.door||'');
    const dirty=Boolean(d&&(norm.floor!==savedNorm.floor||norm.door!==savedNorm.door||rawCode.trim()!==(p.cabinetCode||'')));
    const incomplete=Boolean(rawDr.trim()&&!norm.floor);
    return {
      person:p,
      rawFloor:d?d.floor:(p.floor||''),
      rawDoor:d?d.door:(p.door||''),
      rawCode,
      floor:norm.floor,
      door:norm.door,
      code:norm.code,
      dirty,
      incomplete
    };
  };

  const rowsState=activeUsers.map(effectiveOf);
  rowsState.sort((a,b)=>{
    const ha=a.code?0:1, hb=b.code?0:1;
    if(ha!==hb)return ha-hb;
    const fa=/^\d+$/.test(a.floor)?Number(a.floor):999, fb=/^\d+$/.test(b.floor)?Number(b.floor):999;
    if(fa!==fb)return fa-fb;
    const da=/^\d+$/.test(a.door)?Number(a.door):999999, db=/^\d+$/.test(b.door)?Number(b.door):999999;
    if(da!==db)return da-db;
    return a.person.id.localeCompare(b.person.id,'en');
  });

  const ownersByCode=new Map();
  for(const r of rowsState){
    if(r.floor&&r.door){
      const key=r.floor+'-'+r.door;
      if(!ownersByCode.has(key))ownersByCode.set(key,[]);
      ownersByCode.get(key).push(r.person.name);
    }
  }
  const conflictMap=new Map();
  for(const [code,names] of ownersByCode.entries()){
    if(names.length>1)conflictMap.set(code,names);
  }

  const mappedCount=rowsState.filter(r=>r.floor&&r.door).length;
  const unmappedCount=rowsState.length-mappedCount;
  const allFloors=Array.from(new Set(rowsState.map(r=>r.floor).filter(Boolean))).sort((a,b)=>(Number(a)||99)-(Number(b)||99));
  const dirtyRows=rowsState.filter(r=>r.dirty);
  const hasIncomplete=rowsState.some(r=>r.incomplete);

  const q=st.q.trim().toLowerCase();
  const visible=rowsState.filter(r=>{
    if(st.mode==='mapped'&&!(r.floor&&r.door))return false;
    if(st.mode==='unmapped'&&(r.floor&&r.door))return false;
    if(st.floor&&r.floor!==st.floor)return false;
    if(q){
      const hay=[r.person.id,r.person.name,r.person.dept,r.code,r.floor,r.door,r.rawCode].join(' ').toLowerCase();
      if(!hay.includes(q))return false;
    }
    return true;
  });

  const actionBtns=dirtyRows.length
    ?'<button type="button" id="cab-discard-all" class="btn secondary" '+(st.busy?'disabled':'')+'>放弃修改</button>'+
      '<button type="button" id="cab-save-all" class="btn primary" '+((st.busy||conflictMap.size>0||hasIncomplete)?'disabled':'')+'>'+icon('check')+'保存全部修改（'+dirtyRows.length+' 项）</button>'
    :'';
  const head='<div class="page-head"><div><h1>'+workspaces.cabinets.title+'</h1><p class="subtitle">'+workspaces.cabinets.desc+'</p></div>'+
    '<div class="btn-row export-actions">'+actionBtns+'</div></div>';

  const kpi='<div class="stats" role="group" aria-label="按柜门绑定状态查看">'+
    [['','在岗总人数',rowsState.length,'users','blue',true],
     ['mapped','已绑定柜门',mappedCount,'cabinet','green',true],
     ['unmapped','待分配柜门',unmappedCount,'inbox','amber',true],
     ['floors','覆盖楼层',allFloors.length?(allFloors.join('/')+'楼'):'—','box','blue',false]].map(([m,label,num,ico,color,clickable])=>
      clickable
        ?'<button type="button" class="stat'+(st.mode===m?' selected':'')+'" data-cab-mode="'+m+'" aria-pressed="'+(st.mode===m)+'">'+
          '<span class="stat-icon t-'+color+'">'+icon(ico)+'</span><span class="stat-label">'+label+'</span><strong class="stat-number">'+num+'</strong></button>'
        :'<div class="stat static-stat"><span class="stat-icon t-'+color+'">'+icon(ico)+'</span><span class="stat-label">'+label+'</span><strong class="stat-number">'+esc(num)+'</strong></div>'
    ).join('')+'</div>';

  let banner='';
  if(conflictMap.size>0){
    const details=Array.from(conflictMap.entries()).map(([code,names])=>code+'（'+names.join('、')+'）').join('；');
    banner='<div class="cab-banner conflict" id="cab-conflict-alert" role="alert"><span><b>柜门重复占用冲突：</b>'+esc(details)+'。一个设备柜号只能对应一人，请调整或互换后再保存。</span></div>';
  }else if(hasIncomplete){
    banner='<div class="cab-banner conflict" role="alert"><span><b>楼层缺失：</b>填写柜门号码时须同时填写所属楼层（如 7），或直接输入 7-001 格式。</span></div>';
  }else if(dirtyRows.length>0){
    banner='<div class="cab-banner dirty"><span>已编辑 <b>'+dirtyRows.length+'</b> 名人员的柜门映射（支持多人直接互换柜门后一次保存）。</span>'+
      '<div class="btn-row"><button type="button" class="btn secondary sm" data-cab-discard>放弃</button><button type="button" class="btn primary sm" data-cab-commit>立即保存</button></div></div>';
  }

  const tableRows=visible.map(r=>{
    const p=r.person;
    const isConflict=Boolean(r.code&&conflictMap.has(r.code));
    const badgeHtml=isConflict
      ?'<span class="tag missing">'+esc(r.code)+' · 冲突</span>'
      :(r.incomplete
        ?'<span class="tag missing">缺楼层</span>'
        :(r.code?'<span class="cabinet-badge">'+esc(r.code)+'</span>':'<span class="cabinet-unbound">未分配</span>'));
    const trCls=[isConflict?'row-conflict':'',r.dirty?'row-dirty':''].filter(Boolean).join(' ');
    return '<tr class="'+trCls+'" data-cab-row="'+esc(p.id)+'">'+
      '<td>'+badgeHtml+(r.dirty?'<span class="subline" style="color:var(--brand)">待保存</span>':'')+'</td>'+
      '<td><div class="cell-user"><span class="avatar">'+esc(p.name.slice(-1))+'</span><div><strong>'+esc(p.name)+'</strong><span class="subline">'+esc(p.id)+' · '+esc(personalRoles(p))+'</span></div></div></td>'+
      '<td>'+esc(p.dept)+'</td>'+
      '<td><div class="floor-combo compact" data-floor-combo data-allow-empty="1"><input type="text" class="cab-inline-input cab-floor" autocomplete="off" data-cab-floor="'+esc(p.id)+'" aria-label="'+esc(p.name)+' 所属楼层" placeholder="如 7" value="'+esc(r.rawFloor)+'"><button type="button" class="floor-combo-btn" data-floor-toggle aria-label="切换 '+esc(p.name)+' 楼层" tabindex="-1">'+icon('down')+'</button></div></td>'+
      '<td><input type="text" class="cab-inline-input cab-door" data-cab-door="'+esc(p.id)+'" aria-label="'+esc(p.name)+' 柜门号码" placeholder="如 001 或 7-001" value="'+esc(r.rawDoor)+'"></td>'+
      '<td><input type="text" class="cab-inline-input cab-code" data-cab-code="'+esc(p.id)+'" aria-label="'+esc(p.name)+' 智能柜用户编号" placeholder="选填，如 001349947" value="'+esc(r.rawCode)+'"></td>'+
      '<td><div class="btn-row" style="gap:6px">'+
        '<button type="button" class="btn '+(r.dirty?'primary':'secondary')+' xs" data-cab-save="'+esc(p.id)+'" '+((st.busy||isConflict||r.incomplete)?'disabled':'')+'>保存</button>'+
        ((r.code||r.rawDoor||r.rawFloor)?'<button type="button" class="btn ghost xs" data-cab-clear="'+esc(p.id)+'" '+(st.busy?'disabled':'')+'>解绑</button>':'')+
      '</div></td></tr>';
  }).join('');

  $('#main').innerHTML=head+kpi+
    '<article class="card"><div class="card-head"><div class="compact-head"><h2>'+workspaces.cabinets.list+'</h2><span class="count">'+visible.length+' / '+rowsState.length+' 人</span></div></div>'+
    banner+
    '<div class="toolbar"><label class="searchbox">'+icon('search')+'<input type="search" id="cab-search" aria-label="搜索姓名、账号、部门或柜门号" placeholder="搜索姓名、账号、部门或柜门号（如 7-001）" value="'+esc(st.q)+'"></label>'+
    '<select id="cab-floor-filter" aria-label="按楼层筛选">'+choices([['','全部楼层'],...allFloors.map(f=>[f,f+' 楼'])],st.floor)+'</select>'+
    '<select id="cab-mode-filter" aria-label="按分配状态筛选">'+choices([['','全部状态'],['mapped','已绑定柜门'],['unmapped','待分配柜门']],st.mode)+'</select>'+
    ((st.q||st.floor||st.mode)?'<button type="button" class="btn ghost" id="cab-reset-filter">清除筛选</button>':'')+'</div>'+
    '<div class="scroller"><table class="data-table"><thead><tr><th>设备柜门号</th><th>姓名 / 账号</th><th>部门</th><th>楼层</th><th>柜门号码</th><th>智能柜用户编号</th><th>操作</th></tr></thead>'+
    '<tbody id="cabinets-rows">'+(tableRows||'<tr><td colspan="7" class="empty">当前筛选条件下没有人员记录</td></tr>')+'</tbody></table></div></article>'+
    '<div class="bottom-note">'+icon('info')+'<p><b>一人一柜规则与跨模块联动</b>每个设备柜门号（楼层-柜号，如 7-001）唯一对应一名在岗人员。绑定后：发起开柜申请选人自动带出对应柜门，手机柜记录核对中的“管理员开柜”自动归属到该柜门人员；调整映射不影响历史已提单据的快照。</p></div>';

  const preserveRender=(focusAttr,focusUid,selStart)=>{
    cabinetsPage();
    if(focusAttr&&focusUid){
      const el=$('#main').querySelector(`[${focusAttr}="${CSS.escape(focusUid)}"]`)||document.getElementById(focusAttr);
      if(el){
        el.focus();
        if(typeof selStart==='number'&&el.setSelectionRange){
          try{el.setSelectionRange(selStart,selStart)}catch{ /* ignore */ }
        }
      }
    }
  };

  const ensureDraft=uid=>{
    if(!st.drafts[uid]){
      const p=Store.people.find(x=>x.id===uid)||{};
      st.drafts[uid]={floor:p.floor||'',door:p.door||'',cabinetCode:p.cabinetCode||''};
    }
    return st.drafts[uid];
  };

  const commitMappings=async targetIds=>{
    const payload=targetIds.map(uid=>{
      const p=Store.people.find(x=>x.id===uid);
      const eff=effectiveOf(p);
      return {id:uid,floor:eff.floor,door:eff.door,cabinetCode:eff.rawCode.trim()};
    });
    st.busy=true;
    cabinetsPage();
    try{
      await Store.saveCabinets(payload);
      for(const uid of targetIds)delete st.drafts[uid];
      toast(payload.length===1?'设备柜门映射已保存。':`已保存 ${payload.length} 项设备柜门映射。`);
      await refresh();
    }finally{
      st.busy=false;
      if(view==='cabinets')cabinetsPage();
    }
  };

  $('#main').querySelectorAll('[data-cab-mode]').forEach(btn=>btn.onclick=()=>{
    const m=btn.dataset.cabMode;
    st.mode=(st.mode===m&&m!=='')?'':m;
    cabinetsPage();
  });
  $('#cab-search').oninput=e=>{
    st.q=e.target.value;
    const pos=e.target.selectionStart;
    cabinetsPage();
    const input=$('#cab-search');if(input){input.focus();input.setSelectionRange(pos,pos)}
  };
  $('#cab-floor-filter').onchange=e=>{st.floor=e.target.value;cabinetsPage()};
  $('#cab-mode-filter').onchange=e=>{st.mode=e.target.value;cabinetsPage()};
  if($('#cab-reset-filter'))$('#cab-reset-filter').onclick=()=>{st.q='';st.floor='';st.mode='';cabinetsPage()};

  $('#main').querySelectorAll('[data-cab-floor]').forEach(inp=>inp.oninput=e=>{
    const uid=inp.dataset.cabFloor;
    ensureDraft(uid).floor=e.target.value;
    preserveRender('data-cab-floor',uid,e.target.selectionStart);
  });
  $('#main').querySelectorAll('[data-cab-door]').forEach(inp=>inp.oninput=e=>{
    const uid=inp.dataset.cabDoor;
    const d=ensureDraft(uid);
    const val=e.target.value;
    const emb=val.trim().match(/^([1-9][0-9]?)\s*(?:[-—]|楼|层)\s*(.+)$/);
    if(emb){d.floor=emb[1].trim();d.door=emb[2].trim()}
    else d.door=val;
    preserveRender('data-cab-door',uid,e.target.selectionStart);
  });
  $('#main').querySelectorAll('[data-cab-code]').forEach(inp=>inp.oninput=e=>{
    const uid=inp.dataset.cabCode;
    ensureDraft(uid).cabinetCode=e.target.value;
    preserveRender('data-cab-code',uid,e.target.selectionStart);
  });
  $('#main').querySelectorAll('[data-cab-save]').forEach(btn=>btn.onclick=()=>run(()=>commitMappings([btn.dataset.cabSave])));
  $('#main').querySelectorAll('[data-cab-clear]').forEach(btn=>btn.onclick=()=>run(async()=>{
    const uid=btn.dataset.cabClear;
    const p=Store.people.find(x=>x.id===uid);
    st.drafts[uid]={floor:'',door:'',cabinetCode:st.drafts[uid]?.cabinetCode??(p?.cabinetCode||'')};
    await commitMappings([uid]);
  }));
  const saveAll=()=>run(()=>commitMappings(dirtyRows.map(r=>r.person.id)));
  const discardAll=()=>{st.drafts={};cabinetsPage()};
  if($('#cab-save-all'))$('#cab-save-all').onclick=saveAll;
  if($('#cab-discard-all'))$('#cab-discard-all').onclick=discardAll;
  if($('[data-cab-commit]'))$('[data-cab-commit]').onclick=saveAll;
  if($('[data-cab-discard]'))$('[data-cab-discard]').onclick=discardAll;
  CabinetFloorCombo.attach($('#main'));
}

/* ==================== Phone Cabinet Reconciliation ("手机柜核对") Workspace ==================== */
function readFileAsBase64(file){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>{
      const res=String(reader.result||'');
      const comma=res.indexOf(',');
      resolve(comma>=0?res.slice(comma+1):res);
    };
    reader.onerror=()=>reject(new Error('读取本地文件失败：'+file.name));
    reader.readAsDataURL(file);
  });
}

function guessFloorFromFilename(name){
  const m=String(name||'').match(/(?:^|[^0-9])([1-9][0-9]?)\s*[楼层Ff]/);
  return m?m[1]:'';
}

function openReconcileDetail(itemId){
  const data=reconcileState.data;
  if(!data)return;
  const item=data.items.find(x=>x.id===itemId);
  if(!item)return;
  const calloutCls=item.verdict==='missing'?'warn':(item.verdict==='normal'?'ok':'');
  let html='<div class="cf-record">';
  html+='<div class="cf-idline"><span class="cf-number">'+esc(item.date)+' · '+esc(item.userName)+'</span><span class="tag '+esc(item.verdict)+'">'+esc(item.verdictLabel)+'</span></div>';
  html+='<div class="cf-highlight"><span>当日存取统计</span><strong>存 '+item.depositCount+' 次 / 取 '+item.takeCount+' 次'+(item.adminOpenCount?' · 管理员开 '+item.adminOpenCount+' 次':'')+'</strong>'+
    '<p>箱柜：'+esc(item.boxDisplay)+' <i></i> 用户编号：'+esc(item.userCode)+' <i></i> '+(item.dept?esc(item.dept):'系统未建档')+'</p></div>';
  html+='<div class="callout '+calloutCls+'" style="margin-top:14px"><b>核对结论：</b>'+esc(item.hint)+'</div>';

  html+='<div class="cf-section-heading"><h3>手机柜硬件流水</h3><span>共 '+item.timeline.length+' 条记录</span></div>';
  if(!item.timeline.length){
    html+='<p class="subtle">当日在上传的手机柜记录表中无任何刷脸存取或开柜记录。</p>';
  }else{
    html+='<ol class="cf-trail">'+item.timeline.map(ev=>{
      const cls=ev.inRestrictedWindow?'warn':'done';
      const boxTxt=ev.boxNo?((ev.floor?ev.floor+'-':'')+(/^\d+$/.test(ev.boxNo)&&ev.boxNo.length<3?ev.boxNo.padStart(3,'0'):ev.boxNo)):'无箱号';
      const sub=[ev.openType||'—',boxTxt,ev.windowLabel,ev.recordId?('记录ID '+ev.recordId):''].filter(Boolean).join(' · ');
      const shot=ev.screenshot?'<span class="subline">'+esc(ev.screenshot)+'</span>':'';
      return '<li class="'+cls+'"><b>'+esc(ev.time)+'　'+esc(ev.opType||ev.kind)+'</b><span>'+esc(sub)+'</span>'+shot+'</li>';
    }).join('')+'</ol>';
  }

  const allOrders=[...(item.approvedOrders||[]),...(item.unapprovedOrders||[])];
  html+='<div class="cf-section-heading"><h3>当日关联线上申请单</h3><span>'+allOrders.length+' 笔</span></div>';
  if(!allOrders.length){
    html+='<p class="subtle">未查询到覆盖 '+esc(item.date)+' 的线上开柜申请单。</p>';
  }else{
    html+='<div style="display:grid;gap:8px">'+allOrders.map(o=>{
      const canJump=['auto','manual','returned'].includes(o.status);
      return '<div class="upload-item"><div><strong class="row-id">'+esc(o.id)+'</strong> · '+statusBadge(o.status)+
        '<span class="subline">'+esc(o.start+(o.end!==o.start?' 至 '+o.end:''))+'　'+esc(o.take+'–'+o.back)+' · '+esc(o.reason)+'</span></div>'+
        (canJump?'<button type="button" class="btn secondary sm" data-jump-order="'+esc(o.id)+'">查看审批单</button>':'')+'</div>';
    }).join('')+'</div>';
  }
  html+='<div class="panel-actions cf-actions"><button type="button" class="btn secondary" data-dismiss>关闭</button></div></div>';
  panel('核对详情',item.userName+' · '+item.date,html,{onMount:root=>{
    root.querySelectorAll('[data-jump-order]').forEach(btn=>btn.onclick=()=>run(async()=>{
      const oid=btn.dataset.jumpOrder;
      await navigate('ledger');
      if(view==='ledger')await openRecord(oid,'ledger');
    }));
  }});
}

function reconcilePage(){
  const st=reconcileState;
  const counts=st.data?.counts||{total:0,missing:0,covered:0,normal:0};
  const head='<div class="page-head"><div><h1>'+workspaces.reconcile.title+'</h1><p class="subtitle">'+workspaces.reconcile.desc+'</p></div>'+
    '<div class="btn-row export-actions">'+(st.data?'<button type="button" id="rec-export" class="btn primary">'+icon('download')+'导出核对结果 Excel</button>':'')+'</div></div>';

  const kpi='<div class="stats" role="group" aria-label="按核对结论筛选">'+
    [['','全部核对人天',counts.total,'list','blue'],
     ['missing','疑似漏提审批',counts.missing,'alert','red'],
     ['covered','已审批报备',counts.covered,'shield','amber'],
     ['normal','正常合规',counts.normal,'check','green']].map(([v,label,num,ico,color])=>
      '<button type="button" class="stat'+(st.verdict===v&&st.data?' selected':'')+'" data-rec-stat="'+v+'" aria-pressed="'+(st.verdict===v)+'">'+
      '<span class="stat-icon t-'+color+'">'+icon(ico)+'</span><span class="stat-label">'+label+'</span><strong class="stat-number">'+(st.data?num:'—')+'</strong></button>'
    ).join('')+'</div>';

  const fileRows=st.files.map((f,idx)=>
    '<div class="upload-item"><div class="upload-item-meta">'+icon('doc')+'<span>'+esc(f.name)+'</span><small>('+Math.max(1,Math.round(f.size/1024))+' KB)</small></div>'+
    '<div class="upload-item-controls"><label style="font-size:12px;color:var(--muted)">归属楼层 '+
    '<select data-rec-floor="'+idx+'">'+choices([['','自动/不限'],['7','7 楼'],['8','8 楼']],f.floor)+'</select></label>'+
    '<button type="button" class="btn danger xs" data-rec-remove="'+idx+'">移除</button></div></div>'
  ).join('');

  const uploadCard='<article class="card"><div class="card-head"><div class="compact-head"><h2>导入手机柜记录表</h2>'+
    (st.files.length?'<span class="count">已选 '+st.files.length+' 个文件</span>':'<span class="subtle">支持表样格式：记录id / 操作时间 / 用户编号 / 用户姓名 / 操作类型 / 开箱类型 / 打开箱柜</span>')+'</div>'+
    (st.files.length?'<button type="button" id="rec-clear-files" class="btn ghost sm">清空文件</button>':'')+'</div>'+
    '<div class="reconcile-panel"><label class="dropzone" id="rec-dropzone" for="rec-file-input">'+
    icon('upload')+'<strong>点击选择或拖拽手机柜导出表到此处（可多选 7 楼、8 楼表）</strong>'+
    '<span>支持标准 .xlsx、.csv 及文本型 .xls 表格，自动去重并关联管理员开柜箱号</span>'+
    '<input id="rec-file-input" type="file" accept=".xlsx,.csv,.tsv,.xls" multiple hidden></label>'+
    '<div class="upload-files" id="rec-file-list">'+fileRows+'</div>'+
    '<div class="reconcile-options">'+
    '<label class="date-opt">核对开始日期（选填）<input type="date" id="rec-from" value="'+esc(st.from)+'"></label>'+
    '<label class="date-opt">核对结束日期（选填）<input type="date" id="rec-to" value="'+esc(st.to)+'"></label>'+
    '<label class="check-opt"><input type="checkbox" id="rec-roster" '+(st.includeRoster?'checked':'')+'>纳入系统已绑柜但当日无刷脸记录人员（排查全天未存漏提）</label>'+
    '<div class="reconcile-submit"><button type="button" id="rec-analyze" class="btn primary" '+(!st.files.length||st.busy?'disabled':'')+'>'+
    icon('check')+(st.busy?'正在比对核对…':'开始比对核对')+'</button></div></div></div></article>';

  let resultCard='';
  if(st.data){
    const d=st.data;
    const q=st.q.trim().toLowerCase();
    const filtered=d.items.filter(it=>{
      if(st.verdict && it.verdict!==st.verdict)return false;
      if(st.date && it.date!==st.date)return false;
      if(q){
        const hay=[it.userName,it.userCode,it.boxDisplay,it.dept,it.hint,...it.approvedOrders.map(o=>o.id),...it.unapprovedOrders.map(o=>o.id)].join(' ').toLowerCase();
        if(!hay.includes(q))return false;
      }
      return true;
    });
    const summaryBar='<div class="reconcile-summary-bar">'+
      '<span>有效存取/开柜事件：<b>'+d.parsedEvents+'</b> 条</span>'+
      '<span>过滤管理员纯验证：<b>'+d.adminAuthCount+'</b> 条</span>'+
      '<span>覆盖日期：<b>'+(d.dates.length?esc(d.dates[0]+(d.dates.length>1?' 至 '+d.dates.at(-1)+'（共 '+d.dates.length+' 天）':'')):'无')+'</b></span>'+
      '<span>核对规则：<b>每日存 ≥2 次、取 ≥2 次；09:30–11:30 及 13:30–15:00 时段内操作须有线上已同意审批单</b></span></div>';

    const rowsHtml=filtered.map(it=>{
      const cntCls=it.lowCount?'count-pill warn':'count-pill';
      const winOps=[...it.morningOps.map(x=>'上午 '+x),...it.afternoonOps.map(x=>'下午 '+x)];
      const winHtml=winOps.length?winOps.map(w=>'<span class="window-chip">'+esc(w)+'</span>').join(''):'<span class="subtle">无时段内操作</span>';
      const ordHtml=it.approvedOrders.length
        ?it.approvedOrders.map(o=>'<span class="order-chip">'+esc(o.id)+' · '+esc(o.take+'–'+o.back)+'</span>').join('')
        :(it.unapprovedOrders.length
          ?'<span class="subline" style="color:var(--amber)">未获批：'+esc(it.unapprovedOrders.map(o=>o.id).join('、'))+'</span>'
          :'<span class="subtle">无已批单</span>');
      return '<tr class="'+(it.verdict==='missing'?'row-missing':'')+'">'+
        '<td><strong>'+esc(it.date)+'</strong></td>'+
        '<td><strong>'+esc(it.userName)+'</strong><span class="subline">编号 '+esc(it.userCode)+(it.dept?' · '+esc(it.dept):'')+'</span></td>'+
        '<td>'+esc(it.boxDisplay)+'</td>'+
        '<td><span class="'+cntCls+'">存 '+it.depositCount+' / 取 '+it.takeCount+'</span>'+(it.adminOpenCount?'<span class="subline">管理员开 '+it.adminOpenCount+' 次</span>':'')+'</td>'+
        '<td>'+winHtml+'</td>'+
        '<td>'+ordHtml+'</td>'+
        '<td><span class="tag '+esc(it.verdict)+'">'+esc(it.verdictLabel)+'</span><span class="subline">'+esc(it.hint)+'</span></td>'+
        '<td><button type="button" class="table-link" data-rec-detail="'+esc(it.id)+'">详情 ›</button></td></tr>';
    }).join('');

    resultCard='<article class="card"><div class="card-head"><div class="compact-head"><h2>核对结果明细</h2><span class="count">'+filtered.length+' / '+d.items.length+' 人天</span></div></div>'+
      summaryBar+
      '<div class="toolbar"><label class="searchbox">'+icon('search')+'<input type="search" id="rec-query" placeholder="搜索姓名、用户编号、箱柜或单号" value="'+esc(st.q)+'"></label>'+
      '<select id="rec-date-filter" aria-label="按日期查看">'+choices([['','全部日期'],...d.dates.map(dt=>[dt,dt])],st.date)+'</select>'+
      '<select id="rec-verdict-filter" aria-label="核对结论">'+choices([['','全部结论'],['missing','疑似漏提审批'],['covered','已审批报备'],['normal','正常合规']],st.verdict)+'</select>'+
      ((st.q||st.date||st.verdict)?'<button type="button" class="btn ghost" id="rec-reset-filter">清除筛选</button>':'')+'</div>'+
      '<div class="scroller"><table class="data-table"><thead><tr><th>日期</th><th>姓名 / 用户编号</th><th>箱柜</th><th>当日存取次数</th><th>管制时段内操作</th><th>线上已批单</th><th>核对结论与提示</th><th>操作</th></tr></thead>'+
      '<tbody>'+(rowsHtml||'<tr><td colspan="8" class="empty">当前筛选条件下无核对记录</td></tr>')+'</tbody></table></div></article>';
  }

  $('#main').innerHTML=head+kpi+uploadCard+resultCard;

  const addFiles=async fileList=>{
    const picked=Array.from(fileList||[]);
    if(!picked.length)return;
    for(const f of picked){
      const contentBase64=await readFileAsBase64(f);
      const existingIdx=st.files.findIndex(x=>x.name===f.name&&x.size===f.size);
      const entry={name:f.name,size:f.size,floor:guessFloorFromFilename(f.name),contentBase64};
      if(existingIdx>=0)st.files[existingIdx]=entry;
      else st.files.push(entry);
    }
    reconcilePage();
  };

  const fileInput=$('#rec-file-input'),dropzone=$('#rec-dropzone');
  fileInput.onchange=e=>run(()=>addFiles(e.target.files));
  dropzone.ondragover=e=>{e.preventDefault();dropzone.classList.add('dragover')};
  dropzone.ondragleave=()=>dropzone.classList.remove('dragover');
  dropzone.ondrop=e=>{e.preventDefault();dropzone.classList.remove('dragover');run(()=>addFiles(e.dataTransfer?.files))};

  if($('#rec-clear-files'))$('#rec-clear-files').onclick=()=>{st.files=[];st.data=null;reconcilePage()};
  $('#main').querySelectorAll('[data-rec-floor]').forEach(sel=>sel.onchange=()=>{
    const idx=Number(sel.dataset.recFloor);
    if(st.files[idx])st.files[idx].floor=sel.value;
  });
  $('#main').querySelectorAll('[data-rec-remove]').forEach(btn=>btn.onclick=()=>{
    st.files.splice(Number(btn.dataset.recRemove),1);
    if(!st.files.length)st.data=null;
    reconcilePage();
  });
  $('#rec-from').onchange=e=>{st.from=e.target.value};
  $('#rec-to').onchange=e=>{st.to=e.target.value};
  $('#rec-roster').onchange=e=>{st.includeRoster=e.target.checked};

  const buildPayload=()=>({
    files:st.files.map(f=>({name:f.name,floor:f.floor,contentBase64:f.contentBase64})),
    from:$('#rec-from').value,
    to:$('#rec-to').value,
    includeRoster:$('#rec-roster').checked,
    verdict:st.verdict
  });

  $('#rec-analyze').onclick=()=>run(async()=>{
    st.from=$('#rec-from').value;st.to=$('#rec-to').value;st.includeRoster=$('#rec-roster').checked;
    if(st.from&&st.to&&st.from>st.to){toast('核对结束日期不能早于开始日期。');return}
    st.busy=true;reconcilePage();
    try{
      st.data=await Store.reconcileAnalyze(buildPayload());
      toast(`核对完成：共 ${st.data.counts.total} 人天，发现 ${st.data.counts.missing} 项疑似漏提。`);
    }finally{
      st.busy=false;
      if(view==='reconcile')reconcilePage();
    }
  });

  if($('#rec-export'))$('#rec-export').onclick=()=>run(()=>Store.reconcileExport(buildPayload()));
  $('#main').querySelectorAll('[data-rec-stat]').forEach(btn=>btn.onclick=()=>{
    if(!st.data)return;
    const target=btn.dataset.recStat;
    st.verdict=(st.verdict===target&&target!=='')?'':target;
    reconcilePage();
  });
  if($('#rec-query'))$('#rec-query').oninput=e=>{
    st.q=e.target.value;
    const pos=e.target.selectionStart;
    reconcilePage();
    const input=$('#rec-query');if(input){input.focus();input.setSelectionRange(pos,pos)}
  };
  if($('#rec-date-filter'))$('#rec-date-filter').onchange=e=>{st.date=e.target.value;reconcilePage()};
  if($('#rec-verdict-filter'))$('#rec-verdict-filter').onchange=e=>{st.verdict=e.target.value;reconcilePage()};
  if($('#rec-reset-filter'))$('#rec-reset-filter').onclick=()=>{st.q='';st.date='';st.verdict='';reconcilePage()};
  $('#main').querySelectorAll('[data-rec-detail]').forEach(btn=>btn.onclick=()=>openReconcileDetail(btn.dataset.recDetail));
}
/* =============================================================================================== */

let panelSequence=0, loadSequence=0, debounceTimer, polling=false, loginBusy=false;
const pageSize=8;
function statGroups(v){
  if(v==='device')return [['manual','待归还','cabinet','blue'],['returned','已确认归还','check','green']];
  if(v==='ledger')return [['auto','免交存办结','check','green'],['manual','同意待归还','cabinet','blue'],['returned','归还办结','archive','green']];
  if(v==='proxy')return [['pending','待审批','clock','amber'],['rejected','已驳回','inbox','red'],['done','已办结','check','green']];
  return [['pending','待审批','clock','amber'],['manual','待归还','cabinet','blue'],['done','已办结','check','green']];
}
function stats(){
  return '<div class="stats" role="group" aria-label="按办理状态查看">'+statGroups(view).map(([s,label,ico,color])=>
    '<button class="stat'+(currentFilter.status===s?' selected':'')+'" data-stat="'+s+'" aria-pressed="'+(currentFilter.status===s)+'">'+
    '<span class="stat-icon t-'+color+'">'+icon(ico)+'</span><span class="stat-label">'+label+'</span><strong class="stat-number">'+(Store.counts[s]??'—')+'</strong></button>').join('')+'</div>';
}
function refreshChrome(){
  const p=Store.user;
  $('#crumb').textContent=viewName(view);
  $('#identity').innerHTML='<span class="avatar">'+esc(p.name.slice(-1))+'</span><span>'+esc(p.name)+'<small>'+esc(p.dept)+'</small></span>'+icon('down');
  const pendingApprovals=Store.messages.filter(m=>m.pendingApproval).length;
  $('#bell').innerHTML=icon('bell');$('#bell').classList.toggle('unread',Store.messages.some(m=>!m.read));
  $('#navigation').innerHTML=['业务办理','后台管理'].map(g=>{
    const items=Object.entries(workspaces).filter(([v,d])=>g===d.group&&access(v));
    if(!items.length)return '';
    return '<div class="nav-group"><span class="nav-label">'+g+'</span>'+items.map(([v,d])=>'<button class="nav-link '+(v===view?'active':'')+'" data-nav="'+v+'" '+(v===view?'aria-current="page"':'')+'>'+icon(d.ico)+viewName(v)+(v==='approval'&&pendingApprovals?'<span class="nav-approval-count" aria-label="'+pendingApprovals+' 笔待审批">'+(pendingApprovals>99?'99+':pendingApprovals)+'</span>':'')+'</button>').join('')+'</div>';
  }).join('');
  $('#help').innerHTML=icon('help')+'使用说明';
}
function navigate(v){
  if(!Store.user||!workspaces[v]||!access(v))return;
  toggleNav(false);closePanel();view=v;currentFilter=freshFilter(v);
  clearTimeout(debounceTimer);selected.clear();Store.clearRows();refreshChrome();
  $('#main').innerHTML='<p class="panel-loading" role="status">正在读取工作区…</p>';
  return refresh();
}
function signOutScreen(reason=''){
  window.ApprovalNotify?.reset();
  resetReconcileState();
  resetCabinetsState();
  ++loadSequence;clearTimeout(debounceTimer);Store.discard();selected.clear();
  if(!$('#confirm-layer').hidden)endConfirm(false);
  closePanel();toggleNav(false);$('#panel-body').replaceChildren();$('#print-root').replaceChildren();
  $('#main').replaceChildren();$('#navigation').replaceChildren();$('#identity').replaceChildren();
  $('#app').hidden=true;$('#app').inert=false;$('#login-screen').hidden=false;
  $('#login-password').value='';$('#login-error').textContent=reason;$('#login-id').focus();
}
function announceSessionRevoked(){
  try{localStorage.setItem(LOGIN_CHANGE_KEY,String(Date.now())+Math.random())}catch{ /* private browser mode */ }
}
function fail(error){
  if(error?.obsolete)return;
  if(error?.status===401&&!Store.user)return;
  toast(error?.message||'操作失败，请重试。');
  if(Store.user&&(error.status===409||error.status===403||error.status===404)){
    closePanel();void refresh();
  }
}
function run(fn){Promise.resolve().then(fn).catch(fail)}
async function refresh(quiet=false){
  if(!Store.user)return;
  const seq=++loadSequence, originalUser=Store.user.id;
  try{
    const session=await Store.request('/session');
    if(seq!==loadSequence)return;
    if(session.user.id!==originalUser){signOutScreen('登录账号已变更，请重新登录。');return}
    const changed=['active','approve','device','admin','ledger','roster'].some(k=>Store.user[k]!==session.user[k]);
    Store.setSession(session);
    if(changed){
      closePanel();$('#panel-body').replaceChildren();selected.clear();Store.clearRows();
      if(!access(view)){view='mine';currentFilter=freshFilter(view)}
      $('#main').innerHTML='<p class="panel-loading">权限已更新，正在重新读取…</p>';refreshChrome();
    }
    if(quiet&&!changed&&(!$('#overlay').hidden||view==='reconcile'||(view==='cabinets'&&Object.keys(cabinetsState.drafts).length>0)||document.activeElement?.matches('input,select,textarea')))return;
    const v=view,f={...currentFilter};
    const isListWorkspace=!['people','reconcile','cabinets'].includes(v);
    const countCalls=!isListWorkspace?[]:statGroups(v).map(async ([s])=>[s,(await Store.list(v,{status:s},1,1)).total]);
    const [people,messages,records,countPairs]=await Promise.all([
      Store.request('/people'),Store.request('/messages'),
      isListWorkspace?Store.list(v,f,f.page,pageSize):null,Promise.all(countCalls)]);
    if(seq!==loadSequence||Store.user?.id!==originalUser)return;
    Store.setContext(people,messages);window.ApprovalNotify?.observe(messages);refreshChrome();
    if(records){
      const pages=Math.max(1,Math.ceil(records.total/pageSize));
      if(currentFilter.page>pages){currentFilter.page=pages;return refresh()}
      Store.setRows(records,Object.fromEntries(countPairs));
    }
    const field=document.activeElement;
    const focusId=field?.id,cursor=focusId==='query'||focusId==='person-search'?field.selectionStart:null;
    if(v==='people')peoplePage();
    else if(v==='cabinets')cabinetsPage();
    else if(v==='reconcile')reconcilePage();
    else listPage();
    if(cursor!==null&&cursor!==undefined&&focusId){const input=document.getElementById(focusId);if(input){input.focus();input.setSelectionRange(cursor,cursor)}}
  }catch(error){
    if(seq!==loadSequence||error.obsolete||!Store.user)return;
    if(error.status===403){closePanel();$('#panel-body').replaceChildren();Store.clearRows();selected.clear()}
    if(!quiet||error.status===403){
      $('#main').innerHTML='<section class="card empty"><strong>工作区读取失败</strong>'+esc(error.message)+'<br><button type="button" class="btn secondary" id="retry-load">重新读取</button></section>';
      $('#retry-load').onclick=()=>refresh();
    }
  }
}
function queryChanged(debounce=false){
  currentFilter.page=1;selected.clear();++loadSequence;clearTimeout(debounceTimer);
  if(debounce)debounceTimer=setTimeout(()=>refresh(),200);else void refresh();
}
function filterBar(){
  const f=currentFilter;
  const allowed=Object.entries(tags).filter(([s])=>view==='device'?['manual','returned'].includes(s):view==='ledger'?['manual','auto','returned'].includes(s):true);
  if(view!=='device')allowed.push(['done','全部已办结']);
  const n=[f.person,f.floor,f.door,f.from,f.to].filter(Boolean).length;
  const clear=(n||f.q||f.status)&&Store.result.items.length?'<button class="btn ghost" data-clear>清除筛选</button>':'';
  const quickBar=view==='ledger'?'<button type="button" class="btn secondary sm" data-quick-range="30">近一个月</button><button type="button" class="btn secondary sm" data-quick-range="month">本月</button>':'';
  return '<div class="toolbar"><label class="searchbox">'+icon('search')+'<input id="query" type="search" aria-label="搜索编号、人员或柜门" placeholder="搜索编号、人员或柜门" value="'+esc(f.q)+'"></label><select id="status" aria-label="办理状态">'+choices([['','全部状态'],...allowed],f.status)+'</select>'+quickBar+'<button class="btn secondary" id="filters" aria-expanded="'+f.advanced+'">'+icon('filter')+'更多筛选'+(n?' · '+n:'')+'</button>'+clear+'</div>'+
  (f.advanced?'<div class="filter-grid"><label>表内申请人<select id="person-filter">'+choices([['','全部申请人'],...Store.people.map(p=>[p.id,p.name+' · '+p.id])],f.person)+'</select></label><label>保管柜楼层<input id="floor" value="'+esc(f.floor)+'" placeholder="如 7 或 8"></label><label>柜门号码<input id="door-filter" value="'+esc(f.door)+'" placeholder="精确门号"></label><label>开柜日期自<input type="date" id="from" value="'+esc(f.from)+'"></label><label>开柜日期至<input type="date" id="to" value="'+esc(f.to)+'"></label><button id="apply-filter" class="btn secondary">应用</button>'+
  '<div class="quick-dates"><span>快捷日期：</span><button type="button" class="btn secondary xs" data-quick-range="7">近一周</button><button type="button" class="btn secondary xs" data-quick-range="30">近一个月</button><button type="button" class="btn secondary xs" data-quick-range="month">本月</button><button type="button" class="btn secondary xs" data-quick-range="prev-month">上月</button></div></div>':'');
}
function emptyRecord(){
  const narrowed=Boolean(currentFilter.q||currentFilter.status||currentFilter.person||currentFilter.floor||currentFilter.door||currentFilter.from||currentFilter.to);
  const title=narrowed?'暂无符合条件的记录':view==='mine'?'暂无申请记录':'暂无记录';
  const hint=narrowed?'试试其他条件，或清除筛选查看全部。':view==='mine'?'点击“发起申请”后，可在这里查看办理进度。':'有新的办理记录时，会显示在这里。';
  return '<div class="empty-state"><span class="empty-emblem">'+icon('inbox')+'</span><strong>'+title+'</strong><p>'+hint+'</p>'+
    (narrowed?'<button type="button" class="table-link" data-clear>清除筛选</button>':'')+'</div>';
}
const paperVolumeSize=200;
function downloadPapers(ids,workspace,format='pdf'){
  if(ids.length<=paperVolumeSize)return Store.papers(ids,workspace,'',format);
  return openPaperBatch('selected',ids,format);
}
async function openPaperBatch(initial='filtered',checked=[...selected],defaultFormat='pdf'){
  if(view!=='ledger'||!access('ledger'))return;
  const filters=Store.selection(currentFilter);
  panel('批量下载审批表','已同意台账','<p class="panel-loading" role="status">正在核对当前筛选范围内的已同意记录…</p>');
  const loading=panelSequence;
  let summary;
  try{summary=await Store.paperSelection(filters)}catch(error){
    if(panelSequence===loading){closePanel();throw error}
    return;
  }
  if(panelSequence!==loading)return;
  const rangeNote=(filters.from||filters.to)?`（日期范围：${esc(filters.from||'不限')} 至 ${esc(filters.to||'不限')}）`:'';
  const body='<p class="paper-range-count" id="paper-range-count">当前筛选匹配已同意记录 <strong>'+summary.matched+
    '</strong> 笔'+rangeNote+'，均可导出审批单（其中待归还确认 <strong>'+summary.pendingReturn+'</strong> 笔）。</p>'+
    '<fieldset class="paper-scopes"><legend>导出文件格式</legend>'+
    '<label><input type="radio" name="paper-format" value="pdf"> PDF 审批单（推荐 · 供筛查验证工具与归档使用，多份自动打包 ZIP）</label>'+
    '<label><input type="radio" name="paper-format" value="docx"> Word 文档（.docx，多份自动打包 ZIP）</label></fieldset>'+
    '<fieldset class="paper-scopes"><legend>下载数据范围（仅含已审批同意单据）</legend>'+
    '<label><input type="radio" name="paper-scope" value="filtered"> 当前筛选范围全部已审批同意记录（'+summary.printable+' 份）</label>'+
    '<label><input type="radio" name="paper-scope" value="selected"> 已勾选的单据（'+checked.length+' 份）</label></fieldset>'+
    '<div id="paper-volumes" aria-live="polite"></div>';
  panel('批量下载审批表','已同意台账',body,{onMount:root=>{
    const mount=panelSequence, output=root.querySelector('#paper-volumes');
    const radios=[...root.querySelectorAll('[name="paper-scope"]')];
    const fmtRadios=[...root.querySelectorAll('[name="paper-format"]')];
    const completed=new Set();
    function render(){
      const scope=radios.find(r=>r.checked).value;
      const fmt=fmtRadios.find(r=>r.checked).value;
      const fmtUpper=fmt==='pdf'?'PDF':'Word';
      const ids=scope==='filtered'?summary.ids:checked;
      if(!ids.length){output.innerHTML='<p class="subtle">'+(scope==='filtered'?'当前筛选范围内没有已审批同意的单据。':'请返回台账，勾选需要下载的已同意单据。')+'</p>';return}
      const number=Math.ceil(ids.length/paperVolumeSize);
      output.replaceChildren();
      if(number>1){
        const note=document.createElement('p');note.className='subtle';
        note.textContent='共 '+ids.length+' 份，分为 '+number+' 卷。请逐卷下载，每卷最多 '+paperVolumeSize+' 份。';
        output.append(note);
      }
      for(let i=0;i<number;i++){
        const part=ids.slice(i*paperVolumeSize,(i+1)*paperVolumeSize);
        const key=scope+'-'+fmt+'-'+i;
        const label=(number>1?'下载第 '+(i+1)+' 卷 '+fmtUpper:'下载 '+fmtUpper+' 审批表')+'（'+part.length+' 份）';
        const button=document.createElement('button');
        button.type='button';button.className='btn '+(number>1?'secondary':'primary');
        if(number===1)button.id=scope==='filtered'?'paper-download-range':'paper-download-selected';
        button.dataset.paperPart=String(i+1);
        button.textContent=completed.has(key)?'重新'+label:label;
        button.onclick=async()=>{
          if(mount!==panelSequence||button.disabled)return;
          button.disabled=true;button.textContent='正在生成…';
          [...radios,...fmtRadios].forEach(r=>r.disabled=true);
          output.querySelectorAll('button').forEach(b=>b.disabled=true);
          try{
            await Store.papers(part,'ledger',number>1?'-第'+(i+1)+'卷-共'+number+'卷':'',fmt);
            completed.add(key);toast(part.length+' 份 '+fmtUpper+' 审批表已生成。');
          }catch(error){fail(error)}
          finally{if(mount===panelSequence){[...radios,...fmtRadios].forEach(r=>r.disabled=false);render()}}
        };
        output.append(button);
      }
    }
    radios.forEach(r=>{r.checked=r.value===initial;r.onchange=render});
    fmtRadios.forEach(r=>{r.checked=r.value===defaultFormat;r.onchange=render});
    render();
  }});
}
function drawRecords(){
  const {items,total}=Store.result,pages=Math.max(1,Math.ceil(total/pageSize)),ledger=view==='ledger';
  const eligible=items.filter(isPrintable);
  const pick=ledger?'<th class="pick-col"><input id="pick-all" type="checkbox" aria-label="勾选本页已批记录" '+(eligible.length&&eligible.every(r=>selected.has(r.id))?'checked ':'')+(!eligible.length?'disabled':'')+'></th>':'';
  const rowHead=pick+'<th>申请编号</th><th>开柜日期</th><th>申请人 / 柜位</th><th>取还时段</th><th>办理状态</th><th>操作</th>';
  const paperTools=ledger?'<div class="btn-row paper-actions"><button class="btn secondary sm" id="batch" '+(!selected.size?'disabled':'')+'>批量预览</button><button class="btn primary sm" id="batch-download-pdf" '+(!selected.size?'disabled':'')+'>'+icon('archive')+'下载 PDF（'+selected.size+' 份）</button><button class="btn secondary sm" id="batch-download" '+(!selected.size?'disabled':'')+'>下载 Word（'+selected.size+' 份）</button></div>':'';
  const pager=pages>1?'<div class="pager"><button aria-label="上一页" data-page="-1" '+(currentFilter.page===1?'disabled':'')+'>'+icon('back')+'</button><span>'+currentFilter.page+' / '+pages+'</span><button aria-label="下一页" data-page="1" '+(currentFilter.page>=pages?'disabled':'')+'>'+icon('arrow')+'</button></div>':'';
  const footer=total&&(ledger||pager)?'<div class="card-foot"><div class="foot-summary"><span>'+(ledger?'已选 '+selected.size:'共 '+total)+' 笔</span>'+paperTools+'</div>'+pager+'</div>':'';
  $('#data-area').innerHTML='<div class="scroller"><table class="data-table order-table'+(ledger?' ledger-table':'')+(items.length?'':' is-empty')+'"><thead><tr>'+rowHead+'</tr></thead><tbody>'+(
    items.length?items.map(recordLine).join(''):'<tr><td colspan="'+(ledger?7:6)+'" class="empty-cell">'+emptyRecord()+'</td></tr>')+
    '</tbody></table></div>'+footer;
  if(ledger&&total){
    $('#batch').onclick=()=>run(()=>showPaper([...selected],view));
    $('#batch-download-pdf').onclick=()=>run(()=>downloadPapers([...selected],view,'pdf'));
    $('#batch-download').onclick=()=>run(()=>downloadPapers([...selected],view,'docx'));
  }
}
function listPage(){
  const info=workspaces[view],ledger=view==='ledger';
  const exportAllowed=ledger&&canExportLedger();
  const mainAction=view==='mine'?'<button class="btn primary" id="new-app">'+icon('plus')+'发起申请</button>':
    exportAllowed?'<div class="btn-row export-actions"><button id="export-settings" class="btn secondary">'+icon('filter')+'导出选项</button><button id="export-all" class="btn primary">'+icon('download')+'导出全部已同意记录</button></div>':'';
  $('#main').innerHTML='<div class="page-head"><div><h1>'+info.title+'</h1><p class="subtitle">'+info.desc+'</p></div>'+mainAction+'</div>'+stats()+
    '<article class="card records-card"><div class="card-head"><div class="compact-head"><h2>'+info.list+'</h2><span class="count">'+Store.result.total+' 笔</span></div>'+
    (ledger?'<button type="button" id="paper-range" class="btn secondary sm">'+icon('archive')+'批量下载审批表 (PDF / Word)</button>':'')+'</div>'+filterBar()+'<div id="data-area"></div></article>';
  drawRecords();
  if($('#new-app'))$('#new-app').onclick=openForm;
  if(ledger)$('#paper-range').onclick=()=>run(()=>openPaperBatch('filtered',[...selected],'pdf'));
  $('#query').oninput=e=>{currentFilter.q=e.target.value;queryChanged(true)};
  $('#status').onchange=e=>{currentFilter.status=e.target.value;queryChanged()};
  $('#filters').onclick=()=>{currentFilter.advanced=!currentFilter.advanced;listPage()};
  $('#main').querySelectorAll('[data-quick-range]').forEach(btn=>btn.onclick=()=>{
    const mode=btn.dataset.quickRange;
    if(mode==='7'){currentFilter.from=isoOffset(-6);currentFilter.to=isoOffset(0)}
    else if(mode==='30'){currentFilter.from=isoOffset(-29);currentFilter.to=isoOffset(0)}
    else if(mode==='month'){const [a,b]=monthBounds(0);currentFilter.from=a;currentFilter.to=b}
    else if(mode==='prev-month'){const [a,b]=monthBounds(-1);currentFilter.from=a;currentFilter.to=b}
    currentFilter.advanced=true;
    queryChanged();
  });
  if($('#apply-filter'))$('#apply-filter').onclick=()=>{
    const from=$('#from').value,to=$('#to').value;
    if(from&&to&&to<from){toast('结束日期不能早于开始日期。');return}
    Object.assign(currentFilter,{from,to,person:$('#person-filter').value,floor:$('#floor').value.trim(),door:$('#door-filter').value.trim()});queryChanged();
  };
  if(exportAllowed){
    $('#export-settings').onclick=openExportSettings;
    $('#export-all').onclick=()=>run(()=>Store.ledger({}));
  }
}
function showMessages(){
  panel('程序内消息','当前账号 · '+Store.user.name,
    (window.ApprovalNotify?.controls()||'')+(Store.messages.length?Store.messages.map(m=>'<button class="message-item" data-msg="'+esc(m.id)+'"><i class="msg-dot '+(m.read?'read':'')+'"></i><span><strong>'+esc(m.text)+'</strong><span class="subline">'+esc(m.orderId)+' · '+(m.read?'已读':'未读')+'</span></span></button>').join(''):'<div class="empty">'+icon('bell')+'<strong>暂无消息</strong></div>'),
    {onMount:root=>{window.ApprovalNotify?.mount(root);root.querySelectorAll('[data-msg]').forEach(b=>b.onclick=()=>run(async()=>{
      const token=panelSequence,m=await Store.request('/messages/'+encodeURIComponent(b.dataset.msg)+'/read',{method:'POST',body:{}});
      if(token!==panelSequence)return;
      Store.setContext(Store.people,Store.messages.map(old=>old.id===m.id?m:old));refreshChrome();
      if(m.view&&access(m.view)){await navigate(m.view);if(Store.user&&view===m.view)await openRecord(m.orderId,m.view)}
      else showMessages();
    }))}});
}
function showHelp(){
  panel('办理说明','部门工作台','<div class="utility-section"><h3>一人一柜映射与带楼层柜门（如 7-001）</h3><p class="subtle">设备管理员、名单维护员或后台管理员可在“设备柜门映射”页面统一维护全员设备柜门号（如 7-001、8-002）与人员的一对一映射关系，同一设备柜门绝不绑定多人。发起申请勾选多人时，必须共用同一开柜时段，并自动带出每人对应的独立柜门。</p></div><div class="utility-section"><h3>台账与 PDF / Word 批量导出</h3><p class="subtle">标准上午、下午、全天审批同意后自动办结；临时时段在最终归还后确认一次。所有已审批同意的单据均可导出九列台账 Excel，或按日期区间（如“近一个月”）一键批量打包导出 PDF / Word 审批单压缩包。</p></div><div class="utility-section"><h3>手机柜记录防漏提核对</h3><p class="subtle">在“手机柜核对”上传手机柜导出的存取记录表（支持 7 楼、8 楼多表同传），系统按每日每人“存≥2次、取≥2次”及 09:30–11:30、13:30–15:00 管制时段内操作自动比对线上已同意审批单，提示疑似漏提并可导出核对报告。</p></div><div class="btn-row"><a class="btn secondary" href="'+MOUNT_PATH+'/client/install.zip" download>安装 Windows 客户端</a><a class="btn secondary" href="'+MOUNT_PATH+'/api-doc" target="_blank" rel="noopener">接口文档</a></div>');
}
function accountPanel(){
  const p=Store.user;
  const cabCode=p.cabinetDoor||(p.door?((p.floor?p.floor+'-':'')+p.door):'');
  const cab=cabCode?(' · 绑定柜门 '+cabCode):'';
  panel('账号设置',p.id,'<div class="callout">'+esc(p.name)+' · '+esc(p.dept)+' · '+esc(personalRoles(p)+cab)+'</div><div class="panel-actions"><button id="own-password" class="btn secondary">修改密码</button><button id="logout" class="btn primary">退出登录</button></div>',{onMount:()=>{
    $('#own-password').onclick=()=>passwordForm();
    $('#logout').onclick=()=>run(async()=>{await Store.request('/logout',{method:'POST',body:{}});signOutScreen('已退出登录。');announceSessionRevoked()});
  }});
}
function passwordForm(id){
  const target=id&&id!==Store.user.id?id:null;
  panel(target?'设置账号密码':'修改本人密码',target?Store.name(target):Store.user.id,
    '<form id="password-form" class="form-grid">'+(target?'':'<label class="field span2">当前密码<input name="current" type="password" required autocomplete="current-password"></label>')+
    '<label class="field span2">新密码（8–128 位，至少含字母、数字、符号中的两类）<input name="new" type="password" minlength="8" maxlength="128" required autocomplete="new-password"></label><label class="field span2">确认新密码<input name="repeat" type="password" maxlength="128" required autocomplete="new-password"></label><p id="password-error" class="error span2" role="alert"></p><div class="panel-actions span2"><button type="button" class="btn secondary" data-dismiss>取消</button><button class="btn primary" type="submit">保存密码</button></div></form>',
    {onMount:()=>{
      const form=$('#password-form');
      form.onsubmit=async e=>{
        e.preventDefault();const fields=form.elements,btn=form.querySelector('[type=submit]'),error=$('#password-error'),token=panelSequence;
        if(btn.disabled)return;
        if(fields.namedItem('new').value!==fields.namedItem('repeat').value){error.textContent='两次输入的新密码不同。';return}
        btn.disabled=true;
        try{
          const body={newPassword:fields.namedItem('new').value};
          if(!target)body.currentPassword=fields.namedItem('current').value;
          await Store.request(target?'/people/'+encodeURIComponent(target)+'/password':'/password',{method:'POST',body});
          form.reset();
          if(!target){signOutScreen('密码已修改，请重新登录。');announceSessionRevoked()}
          else if(token===panelSequence){closePanel();toast('账号密码已设置。')}
        }catch(err){if(token===panelSequence&&!err.obsolete)error.textContent=err.message}
        finally{btn.disabled=false}
      };
    }});
}
function editPerson(id){
  if(!access('people'))return;
  const isAdmin=Store.user.admin;
  const person=Store.people.find(p=>p.id===id)||{id:'',name:'',dept:'',floor:'',door:'',cabinetCode:'',active:true};
  const cabinetOnly=Boolean(id&&!isAdmin&&!ordinaryApplicant(person));
  const permissions=isAdmin
    ?[['approve','审批资格'],['device','设备办理资格'],['roster','申请人名单维护'],['ledger','同意件台账与核对'],['admin','后台管理权限'],['active','账号启用']]
    :(cabinetOnly?[]:[['active','账号启用']]);
  panel(id?(cabinetOnly?'配置人员柜位':'编辑人员'):'新增人员',viewName('people'),
    '<form id="person-form"><div class="form-grid">'+
    '<label class="field span2">登录账号<input name="id" required '+(id?'readonly':'')+' value="'+esc(person.id)+'" autocomplete="off"></label>'+
    '<label class="field">姓名<input name="name" required '+(cabinetOnly?'readonly':'')+' value="'+esc(person.name)+'"></label>'+
    '<label class="field">部门<input name="dept" required '+(cabinetOnly?'readonly':'')+' value="'+esc(person.dept)+'"></label></div>'+
    '<div class="person-cab-head"><h3 class="section-title">手机柜绑定（一人一柜 · 提单自动带出 & 记录核对匹配）</h3>'+
    '<button type="button" class="btn ghost xs" id="person-clear-cabinet">清空绑定</button></div>'+
    '<div class="form-grid">'+
    '<div class="field"><label for="person-floor-input">默认保管柜楼层</label>'+
    '<div class="floor-combo" data-floor-combo data-allow-empty="1"><input id="person-floor-input" name="floor" type="text" autocomplete="off" placeholder="点击选择或输入楼层（如 7、8）" value="'+esc(person.floor||'')+'">'+
    '<button type="button" class="floor-combo-btn" data-floor-toggle aria-label="展开全部楼层选项" tabindex="-1">'+icon('down')+'</button></div></div>'+
    '<label class="field">默认柜门号码<input name="door" autocomplete="off" placeholder="如 001 或 7-001（一人一柜）" value="'+esc(person.door||'')+'"></label>'+
    '<label class="field span2">手机柜用户编号 <small>选填，对应手机柜硬件导出表的“用户编号”如 001349947</small><input name="cabinetCode" placeholder="留空时按姓名与柜号自动匹配" value="'+esc(person.cabinetCode||'')+'"></label></div>'+
    '<div id="person-cabinet-hint" class="callout person-cab-hint" role="status" aria-live="polite"></div>'+
    (permissions.length?'<h3 class="section-title">资格及状态</h3><div class="perm-grid">'+
      permissions.map(([key,title])=>'<label class="perm-field"><input name="'+key+'" type="checkbox" '+(person[key]?'checked':'')+'>'+title+'</label>').join('')+'</div>':'')+
    '<p class="subtle form-note">'+(cabinetOnly?'该人员具有岗位权限，当前身份仅维护其手机柜楼层、柜门与用户编号。':id?'停用人员后自动释放其绑定柜门并保留历史单据快照。':'保存资料后，由系统管理员设置初始密码。')+'</p>'+
    '<p class="error" id="person-error" role="alert"></p>'+
    '<div class="panel-actions">'+(id&&isAdmin?'<button type="button" id="set-password" class="btn secondary">设置密码</button>':'')+
    '<button type="button" class="btn secondary" data-dismiss>取消</button><button type="submit" class="btn primary">保存</button></div></form>',
    {onMount:root=>{
      CabinetFloorCombo.attach(root);
      const form=$('#person-form'),token=panelSequence;if($('#set-password'))$('#set-password').onclick=()=>passwordForm(id);
      const floorField=form.elements.namedItem('floor'),doorField=form.elements.namedItem('door'),error=$('#person-error'),hint=$('#person-cabinet-hint');
      const cleanFl=v=>{let s=String(v??'').trim();if(s.length>1&&(s.endsWith('楼')||s.endsWith('层')))s=s.slice(0,-1).trim();return s};
      const cleanDr=v=>{
        let s=String(v??'').trim();
        if(s.length>1&&(s.endsWith('号')||s.endsWith('柜')))s=s.slice(0,-1).trim();
        if(/^\d+$/.test(s)&&Number(s)>0&&s.length<3)s=s.padStart(3,'0');
        return s;
      };
      const inspectCabinet=(syncFields=false)=>{
        let rawFl=floorField.value.trim(),rawDr=doorField.value.trim();
        if(rawDr&&/[,，、;；]/.test(rawDr)){
          hint.className='callout warn person-cab-hint';
          hint.textContent='每位人员只能绑定一个设备柜门号（一人一柜），请勿输入多个柜号。';
          return {ok:false,reason:'每位人员只能绑定一个设备柜门号。'};
        }
        const emb=rawDr.match(/^([0-9A-Za-z]+)\s*(?:[-—]|楼|层)\s*(.+)$/);
        let fl=cleanFl(rawFl),dr='';
        if(emb){
          const embFl=cleanFl(emb[1]);
          if(fl&&fl!==embFl&&!syncFields){
            // If user typed 8-001 in door box while floor had 7, auto-sync floor to 8 so switching is effortless
            fl=embFl;
            floorField.value=embFl;
          }else{
            fl=embFl;
            if(syncFields||!rawFl)floorField.value=embFl;
          }
          dr=cleanDr(emb[2]);
          if(syncFields)doorField.value=dr;
        }else{
          dr=cleanDr(rawDr);
          if(syncFields&&dr)doorField.value=dr;
        }
        if(!fl&&!dr){
          hint.className='callout person-cab-hint';
          hint.textContent='当前未绑定固定设备柜门（无固定手机柜人员保持留空即可）。';
          return {ok:true,floor:'',door:''};
        }
        if(fl&&/[-,，、;；/\s]/.test(fl)){
          hint.className='callout warn person-cab-hint';
          hint.textContent='单个设备柜门须指定单一楼层（如 7 或 8）。';
          return {ok:false,reason:'单个设备柜门须指定单一楼层（如 7 或 8）。'};
        }
        if(fl&&!dr){
          const taken=Store.people.filter(p=>p.active&&p.id!==person.id&&cleanFl(p.floor)===fl&&p.door)
            .map(p=>(p.cabinetDoor||(fl+'-'+cleanDr(p.door)))+'('+p.name+')');
          hint.className='callout person-cab-hint';
          hint.textContent='已选择 '+fl+' 楼，请继续填写柜门号码（如 001）；若不绑定手机柜请点击“清空绑定”。'+
            (taken.length?' 当前 '+fl+' 楼已绑定：'+taken.slice(0,6).join('、')+(taken.length>6?' 等 '+taken.length+' 个':'')+'。':'');
          return {ok:false,reason:'已选择 '+fl+' 楼，请同时填写默认柜门号码（如 001）；若不绑定柜门请将楼层留空。'};
        }
        if(!fl&&dr){
          hint.className='callout warn person-cab-hint';
          hint.textContent='请选择所属保管柜楼层（如 7 楼或 8 楼），或直接按 7-001 格式输入。';
          return {ok:false,reason:'绑定设备柜门时须填写所属楼层（如 7），或按 7-001 格式填写。'};
        }
        if(/^\d+$/.test(dr)&&Number(dr)===0){
          hint.className='callout warn person-cab-hint';
          hint.textContent='柜门号码不能为 0，请填写如 001。';
          return {ok:false,reason:'柜门号码不能为 0。'};
        }
        const code=fl+'-'+dr;
        const owner=Store.people.find(p=>p.active&&p.id!==person.id&&p.door&&cleanFl(p.floor)===fl&&cleanDr(p.door)===dr);
        if(owner){
          const msg='设备柜门 '+code+' 已绑定给 '+owner.name+'（'+owner.id+'），一个设备柜号只能对应一人。';
          hint.className='callout warn person-cab-hint';
          hint.textContent='柜门冲突：'+msg;
          return {ok:false,reason:msg};
        }
        hint.className='callout ok person-cab-hint';
        hint.textContent='将绑定设备柜门：'+code+'（当前空闲可用，一人一柜校验通过）';
        return {ok:true,floor:fl,door:dr};
      };
      floorField.addEventListener('input',()=>{error.textContent='';inspectCabinet(false)});
      doorField.addEventListener('input',()=>{error.textContent='';inspectCabinet(false)});
      doorField.addEventListener('change',()=>inspectCabinet(true));
      $('#person-clear-cabinet').onclick=()=>{
        floorField.value='';doorField.value='';error.textContent='';inspectCabinet(false);
      };
      inspectCabinet(false);
      form.onsubmit=e=>{
        e.preventDefault();const fields=form.elements,submit=form.querySelector('[type=submit]');if(submit.disabled)return;
        error.textContent='';
        const activeBox=fields.namedItem('active');
        const willBeActive=activeBox?activeBox.checked:(person.active!==false);
        const cabChanged=floorField.value.trim()!==(person.floor||'')||doorField.value.trim()!==(person.door||'');
        const check=inspectCabinet(true);
        if(!check.ok&&(willBeActive||cabChanged)){
          error.textContent=check.reason;
          if(!floorField.value.trim())floorField.focus();else doorField.focus();
          return;
        }
        const body={};
        if(!cabinetOnly){
          for(const key of ['name','dept']){
            const val=fields.namedItem(key).value.trim();if(!id||val!==person[key])body[key]=val;
          }
          if(!id)body.id=fields.namedItem('id').value.trim();
        }
        if(!id||check.floor!==(person.floor||''))body.floor=check.floor;
        if(!id||check.door!==(person.door||''))body.door=check.door;
        const codeVal=fields.namedItem('cabinetCode').value.trim();
        if(!id||codeVal!==(person.cabinetCode||''))body.cabinetCode=codeVal;
        for(const [key] of permissions){const b=fields.namedItem(key).checked;if(!id||b!==person[key])body[key]=b}
        if(!Object.keys(body).length){closePanel();return}
        const save=async()=>{
          if(submit.disabled||token!==panelSequence)return;submit.disabled=true;
          try{
            await Store.request('/people'+(id?'/'+encodeURIComponent(id):''),{method:id?'PATCH':'POST',body});
            if(token!==panelSequence)return;
            closePanel();toast('人员资料已保存。');await refresh();
          }catch(err){if(token===panelSequence&&!err.obsolete)error.textContent=err.message}
          finally{submit.disabled=false}
        };
        const roleChanged=id&&permissions.some(([k])=>Object.hasOwn(body,k));
        if(roleChanged)confirmAction('确认修改人员资格','将更新'+person.name+'的账号状态或岗位权限。',save);else run(save);
      };
    }});
}
function startApp(){
  window.ApprovalNotify?.start();
  currentFilter=freshFilter(view);$('#nav-toggle').innerHTML=icon('menu');$('#overlay button[data-dismiss]').innerHTML=icon('close');
  $('#sync').innerHTML=icon('refresh');$('#sync').onclick=()=>refresh();$('#nav-toggle').onclick=()=>toggleNav(true);$('#mobile-shade').onclick=()=>toggleNav(false);
  $('#identity').onclick=accountPanel;$('#bell').onclick=showMessages;$('#help').onclick=showHelp;
  $('#confirm-no').onclick=()=>endConfirm(false);$('#confirm-yes').onclick=()=>endConfirm(true);
  $('#overlay').addEventListener('click',e=>{if(e.target.closest('[data-dismiss]'))closePanel()});
  $('#navigation').addEventListener('click',e=>{const b=e.target.closest('[data-nav]');if(b)run(()=>navigate(b.dataset.nav))});
  $('#main').addEventListener('click',e=>{
    const b=e.target.closest('button');if(!b)return;
    if(b.hasAttribute('data-stat')){currentFilter.status=currentFilter.status===b.dataset.stat?'':b.dataset.stat;queryChanged()}
    else if(b.hasAttribute('data-clear')){currentFilter={...freshFilter(view),status:''};queryChanged()}
    else if(b.hasAttribute('data-detail'))run(()=>openRecord(b.dataset.detail,view));
    else if(b.hasAttribute('data-page')){
      const next=Math.max(1,Math.min(Math.max(1,Math.ceil(Store.result.total/pageSize)),currentFilter.page+Number(b.dataset.page)));
      if(next!==currentFilter.page){currentFilter.page=next;void refresh()}
    }
    else if(b.hasAttribute('data-edit-person'))editPerson(b.dataset.editPerson);
  });
  $('#main').addEventListener('change',e=>{
    const t=e.target;
    if(t.matches('[data-pick]')){t.checked?selected.add(t.dataset.pick):selected.delete(t.dataset.pick);drawRecords()}
    else if(t.id==='pick-all'){
      for(const r of Store.result.items.filter(isPrintable)){if(t.checked)selected.add(r.id);else selected.delete(r.id)}
      drawRecords();
    }
  });
  document.addEventListener('keydown',e=>{
    const cf=!$('#confirm-layer').hidden,dr=!$('#overlay').hidden;
    if(e.key==='Escape'){if(cf)endConfirm(false);else if(dr)closePanel();else toggleNav(false);return}
    if(e.key!=='Tab'||(!cf&&!dr))return;
    const pane=cf?$('#confirm-layer'):$('#drawer');
    const targets=[...pane.querySelectorAll('button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex="0"]')].filter(n=>!n.closest('[hidden]'));
    if(!targets.length)return;const first=targets[0],last=targets.at(-1);
    if(e.shiftKey&&(document.activeElement===first||document.activeElement===pane)){e.preventDefault();last.focus()}
    else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus()}
  });
  window.addEventListener('cabinet:expired',()=>signOutScreen('登录已失效，请重新登录。'));
  window.addEventListener('storage',e=>{if(e.key===LOGIN_CHANGE_KEY)signOutScreen('账号已在其他标签页退出或改密，请重新登录。')});
  const login=async session=>{
    Store.setSession(session);$('#login-password').value='';$('#login-screen').hidden=true;$('#app').hidden=false;await navigate('mine');window.ApprovalNotify?.login();
  };
  $('#login-form').onsubmit=async e=>{
    e.preventDefault();if(loginBusy)return;loginBusy=true;$('#login-submit').disabled=true;$('#login-error').textContent='';
    try{
      const session=await Store.request('/login',{method:'POST',anonymous:true,body:{id:$('#login-id').value.trim(),password:$('#login-password').value}});
      await login(session);
    }catch(err){if(!err.obsolete)$('#login-error').textContent=err.message}
    finally{loginBusy=false;$('#login-submit').disabled=false}
  };
  async function poll(){
    if(!Store.user||polling||document.hidden||$('#confirm-layer').hidden===false)return;
    polling=true;try{await refresh(true)}finally{polling=false}
  }
  window.setInterval(poll,30000);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)void poll()});
  Store.request('/session',{anonymous:true}).then(session=>{if(!loginBusy&&!Store.user)return login(session)})
   .catch(err=>{if(err.status!==401&&!err.obsolete&&!Store.user)$('#login-error').textContent=err.message});
}
document.addEventListener('DOMContentLoaded',startApp,{once:true});
