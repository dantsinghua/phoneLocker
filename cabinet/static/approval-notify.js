'use strict';
window.ApprovalNotify=(()=>{
  let viewer='',seen=0,initial=false,reading=false,registration,desktop=false;
  let pendingOpen=null,newest=null,lastPing=0,settingBusy=false;
  const swURL=MOUNT_PATH+'/notify-sw.js',scope=MOUNT_PATH+'/';
  const key=()=> 'cabinet.desktop'+scope;
  function capable(){return !!(window.isSecureContext && window.Notification && navigator.serviceWorker)}
  function remember(value){try{if(value)localStorage.setItem(key(),value);else localStorage.removeItem(key())}catch{}}
  function remembered(){try{return localStorage.getItem(key())}catch{return ''}}
  async function register(){
    if(!registration){
      registration=await navigator.serviceWorker.register(swURL,{scope});
    }
    // ready follows the most specific active registration for the current page.
    return navigator.serviceWorker.ready;
  }
  function ping(){
    if(!desktop||!capable()||Notification.permission!=='granted'||Date.now()-lastPing<2500)return;
    lastPing=Date.now();
    register().then(reg=>reg.active?.postMessage({type:'cabinet-notification-sync'})).catch(()=>{});
  }
  function closeToast(){const box=document.querySelector('#approval-alert');if(box)box.hidden=true}
  async function openNotice(item){
    if(!item||!/^KG-[0-9]{4,18}$/.test(item.orderId)||!/^N[1-9][0-9]{0,17}$/.test(item.id))return;
    if(!Store.user){
      pendingOpen=item;
      history.replaceState(null,'',location.pathname+location.search+'#'+new URLSearchParams({
        approval:item.orderId,notice:item.id,account:item.account}));
      return;
    }
    pendingOpen=null;
    if(location.hash.startsWith('#approval='))history.replaceState(null,'',location.pathname+location.search);
    closeToast();
    if(item.account!==Store.user.id||!Store.user.approve){toast('请使用收到此提醒的审批账号查看。');return}
    try{
      const notice=await Store.request('/messages/'+encodeURIComponent(item.id)+'/read',{method:'POST',body:{}});
      if(notice.view!=='approval'||notice.orderId!==item.orderId)throw Error('通知与审批单不符。');
      await navigate('approval');
      if(Store.user?.id===item.account && view==='approval'){
        await openRecord(item.orderId,'approval');
        if(!notice.pendingApproval)toast('该申请已处理，可查看办理结果。');
      }
    }catch(error){
      if(error.status===404){toast('该申请已取回或已移出你的审批范围。');void refresh()}
      else if(!error.obsolete)fail(error);
    }
  }
  function observe(items){
    const user=Store.user;
    if(!user?.approve){closeToast();return}
    if(viewer!==user.id){viewer=user.id;seen=0;initial=false}
    const highest=items.reduce((n,m)=>Math.max(n,Number(m.id.slice(1))),0);
    const fresh=items.filter(m=>m.pendingApproval&&!m.read&&Number(m.id.slice(1))>seen);
    if(initial && fresh.length){
      newest={...fresh[0],account:user.id};
      const box=document.getElementById('approval-alert');
      document.getElementById('approval-alert-text').textContent=fresh.length===1?'你有一笔新的开柜申请待审批。':'你有 '+fresh.length+' 笔新的开柜申请待审批。';
      box.hidden=false;
    }else if(newest&&!items.some(m=>m.id===newest.id&&m.pendingApproval&&!m.read)){
      newest=null;closeToast();
    }
    seen=Math.max(highest,seen);initial=true;ping();
  }
  async function poll(){
    if(!Store.user?.approve||reading)return;
    if(document.hidden){ping();return}
    const actor=Store.user.id,epoch=Store.epoch;
    reading=true;
    try{
      const data=await Store.request('/messages');
      if(Store.user?.id!==actor||!Store.live(epoch))return;
      const differs=JSON.stringify(Store.messages)!==JSON.stringify(data);
      observe(data);
      if(differs){
        Store.setContext(Store.people,data);refreshChrome();
        if(!settingBusy && !document.querySelector('#overlay').hidden && document.querySelector('#panel-title').textContent==='程序内消息')showMessages();
        else if(view==='approval' && document.querySelector('#overlay').hidden)void refresh(true);
      }
    }catch{/* The inbox remains durable until the next successful refresh. */}
    finally{reading=false}
  }
  function controls(){
    if(!Store.user?.approve)return '';
    return '<section class="notify-settings"><div><strong>Windows 通知</strong><p id="desktop-notify-state" class="subtle" role="status">正在读取本机设置…</p></div><button type="button" id="desktop-notify-toggle" class="btn secondary" disabled>启用 Windows 通知</button></section>';
  }
  function mount(root){
    const button=root.querySelector('#desktop-notify-toggle'),label=root.querySelector('#desktop-notify-state');
    if(!button)return;
    const actor=Store.user.id,epoch=Store.epoch;
    const current=()=>root.contains(button)&&button.isConnected&&Store.live(epoch)&&Store.user?.id===actor;
    if(!capable()){label.textContent='请用 Edge 或 Chrome 打开 HTTPS 工作台后启用。';return}
    let config;
    function show(message){
      if(!current())return;
      desktop=config.enabled && Notification.permission==='granted';
      remember(desktop?actor:'');
      button.disabled=settingBusy;
      button.textContent=config.enabled?'关闭 Windows 通知':'启用 Windows 通知';
      label.textContent=message||(desktop?(config.background?'已启用，关闭工作台标签页后可接收后台推送。':'已启用页面在线通知，后台推送尚未连接。'):
        Notification.permission==='denied'?'浏览器已阻止通知，请在地址栏的网站权限中允许通知。':'开启后，新审批会出现在这台电脑的 Windows 通知中心。');
    }
    Store.request('/push/config').then(data=>{config=data;show()}).catch(()=>{if(current())label.textContent='设置暂不可用，请关闭后重新打开消息。'});
    button.onclick=async()=>{
      if(!config||settingBusy||!current())return;
      settingBusy=true;button.disabled=true;
      let message;
      try{
        if(config.enabled){
          await Store.request('/push/unsubscribe',{method:'POST',body:{}});
          config={...config,enabled:false,background:false};remember('');desktop=false;
          const reg=await navigator.serviceWorker.getRegistration(scope);
          if(reg && current()){
            const sub=await reg.pushManager?.getSubscription();if(sub)await sub.unsubscribe();
            const notes=await reg.getNotifications();
            notes.filter(n=>n.data?.account===actor).forEach(n=>n.close());
          }
        }else{
          const allowed=await Notification.requestPermission();
          if(allowed!=='granted'){message=allowed==='denied'?'通知已被阻止，请在浏览器网站权限及 Windows 通知设置中允许。':'尚未获得通知权限。';return}
          if(!current())return;
          const reg=await register();
          if(!current())return;
          config={...config,...await Store.request('/push/subscribe',{method:'POST',body:{endpoint:null}})};
          remember(actor);desktop=true;
          if(current())label.textContent='页面在线提醒已开启，正在连接浏览器后台推送服务…';
          ping();
          if(reg.pushManager){
            try{
              const decode=s=>Uint8Array.from(atob(s.replace(/-/g,'+').replace(/_/g,'/')),c=>c.charCodeAt(0));
              let sub=await reg.pushManager.getSubscription();
              if(sub?.options.applicationServerKey && btoa(String.fromCharCode(...new Uint8Array(sub.options.applicationServerKey))).replace(/=+$/,'').replace(/\+/g,'-').replace(/\//g,'_')!==config.publicKey){
                await sub.unsubscribe(); sub=null;
              }
              if(!sub){
                let timer;
                try{
                  sub=await Promise.race([
                    reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:decode(config.publicKey)}),
                    new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('后台推送连接超时')),12000)})
                  ]);
                }finally{clearTimeout(timer)}
              }
              if(!current())return;
              config={...config,...await Store.request('/push/subscribe',{method:'POST',body:{endpoint:sub.endpoint,renew:true}})};
            }catch{message='页面在线提醒已开启。若需关闭页面后接收，请检查浏览器推送服务连接，关闭并重新启用。'}
          }
        }
      }catch(error){message=error.message||'通知设置暂未完成，请重试。'}
      finally{settingBusy=false;if(config)show(message)}
    };
  }
  function reset(){
    const old=viewer;
    viewer='';seen=0;initial=false;desktop=false;newest=null;settingBusy=false;closeToast();remember('');
    if(old && capable())navigator.serviceWorker.getRegistration(scope).then(reg=>{
      reg?.active?.postMessage({type:'cabinet-notification-clear',account:old});
    }).catch(()=>{});
  }
  function login(){
    if(!Store.user)return;
    desktop=Store.user.approve && remembered()===Store.user.id;
    if(desktop && capable() && Notification.permission==='granted')void register().then(reg=>{
      reg.active?.postMessage({type:'cabinet-notification-renew'});
    }).catch(()=>{});
    if(location.hash.startsWith('#approval=')){
      const p=new URLSearchParams(location.hash.slice(1));
      pendingOpen={orderId:p.get('approval'),id:p.get('notice'),account:p.get('account')};
    }
    if(pendingOpen)void openNotice(pendingOpen);
  }
  function start(){
    if(navigator.serviceWorker)navigator.serviceWorker.addEventListener('message',e=>{
      if(e.source?.scriptURL===new URL(swURL,location.href).href && e.data?.type==='cabinet-notification-open')void openNotice(e.data);
    });
    document.getElementById('approval-alert-open').onclick=()=>void openNotice(newest);
    document.getElementById('approval-alert-close').onclick=closeToast;
    window.setInterval(poll,8000);
    document.addEventListener('visibilitychange',()=>{if(!document.hidden)void poll()});
  }
  return {start,observe,controls,mount,reset,login};
})();
