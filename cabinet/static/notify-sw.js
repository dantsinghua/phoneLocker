'use strict';
// Registration scope comes from the application (root or /phonelocker/).
const scopeURL = new URL(self.registration.scope);
const apiRoot = new URL('api/v1/',scopeURL);
let flushing = null, generation = 0;
self.addEventListener('install',event=>event.waitUntil(self.skipWaiting()));
self.addEventListener('activate',event=>event.waitUntil(self.clients.claim()));

async function api(route,csrf,body){
  const res=await fetch(new URL(route,apiRoot),{
    method:body===undefined?'GET':'POST',credentials:'same-origin',cache:'no-store',redirect:'error',
    headers:body===undefined?{}:{'Content-Type':'application/json','X-CSRF-Token':csrf},
    ...(body===undefined?{}:{body:JSON.stringify(body)})
  });
  if(!res.ok)return null;
  return (await res.json()).data;
}
async function flush(){
  const epoch=generation;
  const session=await api('session');
  if(!session?.user?.approve)return;
  const batch=await api('push/pending',session.csrf,{});
  if(!batch?.items.length)return;
  const shown=[];
  for(const event of batch.items){
    if(epoch!==generation)return;
    if(!/^N[1-9][0-9]*$/.test(event.id)||!/^KG-[0-9]+$/.test(event.orderId))continue;
    const tag='cabinet-approval-'+session.user.id+'-'+event.id;
    if(!(await self.registration.getNotifications({tag})).length){
      await self.registration.showNotification('手机开柜审批',{
        body:'你有一笔开柜申请待审批，点击查看。',tag,renotify:false,
        data:{account:session.user.id,id:event.id,orderId:event.orderId}
      });
    }
    if(epoch!==generation){
      for(const n of await self.registration.getNotifications({tag}))n.close();
      return;
    }
    shown.push(event.id);
  }
  if(shown.length)await api('push/ack',session.csrf,{ids:shown});
}
function sync(){if(!flushing)flushing=flush().finally(()=>{flushing=null});return flushing}
self.addEventListener('push',e=>e.waitUntil(sync()));

// Browsers may refresh their endpoint. Rebind only an already opted-in,
// still-authenticated approver. Never prompt from a background event.
async function renew(replacement){
  const session=await api('session');
  if(!session?.user?.approve || !self.registration.pushManager)return;
  const config=await api('push/config');
  if(!config?.enabled)return;
  const manager=self.registration.pushManager;
  let sub=replacement||await manager.getSubscription();
  if(!sub){
    const key=Uint8Array.from(atob(config.publicKey.replace(/-/g,'+').replace(/_/g,'/')),c=>c.charCodeAt(0));
    const options={userVisibleOnly:true,applicationServerKey:key};
    if(await manager.permissionState(options)!=='granted')return;
    try{sub=await manager.subscribe(options)}catch{return}
  }
  if(sub)await api('push/subscribe',session.csrf,{endpoint:sub.endpoint,renew:true});
}
self.addEventListener('pushsubscriptionchange',e=>e.waitUntil(renew(e.newSubscription)));
self.addEventListener('message',e=>{
  if(!e.source?.url||new URL(e.source.url).origin!==scopeURL.origin||new URL(e.source.url).pathname!==scopeURL.pathname)return;
  if(e.data?.type==='cabinet-notification-sync')e.waitUntil(sync());
  if(e.data?.type==='cabinet-notification-renew')e.waitUntil(renew());
  if(e.data?.type==='cabinet-notification-clear'){
    ++generation;
    e.waitUntil(self.registration.getNotifications().then(ns=>{
      ns.filter(n=>n.data?.account===e.data.account).forEach(n=>n.close());
    }));
  }
});
self.addEventListener('notificationclick',event=>{
  const data=event.notification.data||{};
  event.notification.close();
  if(!/^KG-[0-9]{4,18}$/.test(data.orderId)||!/^N[1-9][0-9]{0,17}$/.test(data.id))return;
  event.waitUntil((async()=>{
    const url=new URL(scopeURL);
    url.hash=new URLSearchParams({approval:data.orderId,notice:data.id,account:data.account}).toString();
    const windows=await self.clients.matchAll({type:'window',includeUncontrolled:true});
    const existing=windows.find(w=>{
      const p=new URL(w.url);return p.origin===url.origin&&p.pathname===url.pathname;
    });
    if(existing){
      await existing.focus();existing.postMessage({type:'cabinet-notification-open',...data});
    }else{await self.clients.openWindow(url.href)}
  })());
});
