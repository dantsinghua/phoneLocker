'use strict';

const MOUNT_PATH = document.documentElement.dataset.mountPath;
const LEDGER_COLUMNS = Object.freeze(['申请日期','取设备时间','还设备时间','保管柜楼层','柜门号码','申请原因','申请人','部门负责人','设备管理员']);
const Store = (() => {
  const prefix=MOUNT_PATH+'/api/v1';
  let user=null, csrf='', epoch=0;
  let directory=[], inbox=[], result={items:[],total:0,page:1,size:8}, counts={};
  const standard=new Set(['09:30/11:30','13:30/15:00','09:30/15:00']);
  const live=token=>token===epoch;
  const obsolete=()=>Object.assign(new Error('账号或工作区已变更。'),{obsolete:true});
  function discard(){
    ++epoch;
    user=null;csrf='';directory=[];inbox=[];result={items:[],total:0,page:1,size:8};counts={};
  }
  function setSession(session){
    if(!session?.user||!session.csrf)throw new Error('服务未返回有效登录信息。');
    if(!user||user.id!==session.user.id||csrf!==session.csrf)discard();
    user=session.user;csrf=session.csrf;
  }
  async function request(path,{method='GET',body,anonymous=false,binary=false,key}={}){
    const token=epoch,headers={Accept:binary?'application/octet-stream, application/json':'application/json'};
    if(!anonymous&&csrf)headers['X-CSRF-Token']=csrf;
    if(body!==undefined)headers['Content-Type']='application/json';
    if(key)headers['Idempotency-Key']=key;
    let response;
    try{
      response=await fetch(prefix+path,{method,headers,cache:'no-store',credentials:'same-origin',
        ...(body===undefined?{}:{body:JSON.stringify(body)})});
    }catch(error){
      if(!live(token))throw obsolete();
      throw Object.assign(new Error('无法连接审批服务。请检查连接后重试。'),{network:true});
    }
    if(!live(token))throw obsolete();
    if(!response.ok){
      const payload=await response.json().catch(()=>({}));
      if(!live(token))throw obsolete();
      const error=payload.error||{};
      if(!anonymous&&(response.status===401||error.code==='CSRF_FAILED')){
        discard();
        window.dispatchEvent(new Event('cabinet:expired'));
      }
      throw Object.assign(new Error(error.message||'请求失败，请刷新后重试。'),
        {status:response.status,code:error.code,field:error.field});
    }
    if(binary){
      const blob=await response.blob();
      if(!live(token))throw obsolete();
      return {blob,disposition:response.headers.get('Content-Disposition')||''};
    }
    let payload;
    try{payload=await response.json()}catch{
      if(!live(token))throw obsolete();
      throw Object.assign(new Error('服务响应未完整到达，请重试。'),{network:true});
    }
    if(!live(token))throw obsolete();
    return payload.data;
  }
  function selection(filters={}){
    const query={};
    for(const k of ['q','status','person','floor','door','from','to']){
      if(typeof filters[k]==='string'&&filters[k].trim())query[k]=filters[k].trim();
    }
    return query;
  }
  function list(v,f={},page=1,size=8){
    return request('/orders?'+new URLSearchParams({...selection(f),view:v,page:String(page),size:String(size)}));
  }
  function writeKey(){
    const bytes=new Uint8Array(16);crypto.getRandomValues(bytes);
    return Array.from(bytes,c=>c.toString(16).padStart(2,'0')).join('');
  }
  // Reuse idempotency key only when retrying the exact same payload after a network drop; never lock the form.
  function writer(path){
    let last='',key='';
    return async body=>{
      const signature=JSON.stringify(body);
      if(last!==signature||!key){last=signature;key=writeKey()}
      const data=await request(path,{method:'POST',body,key});
      key='';return data;
    };
  }
  function asFile({blob,disposition},fallback,volume=''){
    let name=fallback;
    const ext=disposition.match(/filename\*\s*=\s*UTF-8''([^;\s]+)/i);
    const simple=disposition.match(/filename\s*=\s*"([^"]+)"/i);
    if(ext){try{name=decodeURIComponent(ext[1])}catch{ /* use fallback */ }}
    else if(simple)name=simple[1];
    name=name.split(/[\\/]/).pop()||fallback;
    if(volume)name=name.replace(/(\.[^.]+)$/,volume+'$1');
    const a=document.createElement('a'),url=URL.createObjectURL(blob);
    a.href=url;a.download=name;document.body.append(a);a.click();a.remove();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  return {
    request,discard,setSession,live,obsolete,selection,list,writer,
    get user(){return user},get people(){return directory},get messages(){return inbox},
    get result(){return result},get counts(){return counts},get epoch(){return epoch},
    setContext(p,m){directory=p;inbox=m},
    setRows(r,c){result=r;counts=c},
    clearRows(){result={items:[],total:0,page:1,size:8};counts={}},
    name:id=>directory.find(p=>p.id===id)?.name||id||'—',
    route:(take,back)=>standard.has(take+'/'+back)?'auto':'manual',
    get:(id,v)=>request('/orders/'+encodeURIComponent(id)+'?'+new URLSearchParams({view:v})),
    async ledger(range={}){
      if(!(user?.admin||user?.ledger))throw new Error('当前账号无台账导出权限。');
      const filters=selection(range);
      const response=await request('/exports/ledger',{method:'POST',body:{filters},binary:true});
      asFile(response,'手机开柜审批-已同意台账.xlsx');
    },
    paperSelection:filters=>request('/exports/paper-selection',{method:'POST',body:{view:'ledger',filters:selection(filters)}}),
    async papers(ids,v,volume='',format='pdf'){
      const fmt=format==='docx'?'docx':'pdf';
      const response=await request('/exports/papers',{method:'POST',body:{ids,view:v,format:fmt},binary:true});
      const fallback=ids.length===1?`临时开柜审批表-${ids[0]}.${fmt}`:(fmt==='pdf'?'临时开柜审批表-PDF.zip':'临时开柜审批表.zip');
      asFile(response,fallback,volume);
    },
    listCabinets:()=>request('/cabinets'),
    saveCabinets:mappings=>request('/cabinets',{method:'POST',body:{mappings}}),
    reconcileAnalyze:payload=>request('/reconcile/analyze',{method:'POST',body:payload}),
    async reconcileExport(payload){
      const response=await request('/reconcile/export',{method:'POST',body:payload,binary:true});
      asFile(response,'手机柜记录核对报告.xlsx');
    }
  };
})();

function orderName(r,key){
  if(key==='users')return (r.applicantNames||r.users.map(Store.name)).join('、');
  const nameKey={by:'byName',approver:'approverName',handler:'handlerName',closedBy:'closedByName'}[key];
  return (nameKey&&r[nameKey])||Store.name(r[key]);
}
