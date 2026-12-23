const $=id=>document.getElementById(id);
async function send(type,extra={}){const r=await chrome.runtime.sendMessage({type,...extra});if(!r?.ok)throw Error(r?.error || '扩展未响应');return r;}
function show(text,error=false){$('status').textContent=text;$('status').classList.toggle('error',error);}
let cancelId;
async function refresh(){
  const state=await send('state');
  cancelId=state.cancelId;
  const at=state.startedAt && new Date(state.startedAt).toLocaleTimeString('zh-CN',{hour12:false});
  $('cancel').textContent=cancelId?(at?'取消 '+at+' 开始的听写':'取消本次听写'):'重置听写页';
  const active=state.taskCount-state.waitingCount;
  if(state.taskCount>1 || state.waitingCount){
    show(active+' 段处理中 · '+state.waitingCount+' 段排队中。右键浮窗可选择其他任务。');
  }else{
    show(state.lastStatus || (cancelId?'正在处理听写…':state.backendTabId?'专用页已绑定，可以听写。':'先初始化一个专用 ChatGPT 听写页。'));
  }
  $('result').value=state.lastResult || '';
  const t=state.lastTiming,sec=ms=>ms==null?'—':(ms/1000).toFixed(1)+' 秒';
  $('timing').textContent=t?`上次耗时：启动 ${sec(t.startupMs)}${t.coldStart?'（含打开 ChatGPT）':''} · 结束到填入 ${sec(t.stopToInsertMs)}（转写 ${sec(t.transcribeMs)}）`:'';
  for(const key of ['start','finish','cancel'])$(key+'Selector').value=state.selectors?.[key] || '';
  if(!state.nativeConnected)show('本机听写服务未连接，请检查本机服务安装。',true);
}
function button(id,fn){$(id).addEventListener('click',async()=>{const b=$(id);b.disabled=true;try{await fn();}catch(e){show(e.message,true);}finally{b.disabled=false;}});}
button('prepare',async()=>{await send('prepare');window.close();});
button('bind',async()=>{await send('bind');await refresh();});
button('cancel',async()=>{
  const response=await send('cancel',{sessionId:cancelId});
  await refresh();
  if(response.changed)show('任务状态已变化，已刷新列表，未取消其他听写。');
});
button('copy',async()=>{if(!$('result').value)throw Error('还没有转写文字。');await navigator.clipboard.writeText($('result').value);show('已复制。');});
button('diagnose',async()=>{const r=await send('diagnose');$('diagnostic').textContent=JSON.stringify(r.diagnostic,null,2);});
button('saveSelectors',async()=>{const selectors={};for(const key of ['start','finish','cancel'])selectors[key]=$(key+'Selector').value.trim();await send('selectors',{selectors});show('按钮选择器已保存。');});
refresh().catch(e=>show(e.message,true));

// Optional persistent access is requested for the displayed host only, on an explicit click.
async function showSiteAccess(){
  const [tab]=await chrome.tabs.query({active:true,currentWindow:true});
  if(!/^https?:\/\//.test(tab?.url || ''))return;
  const url=new URL(tab.url);
  const pattern=url.protocol+'//'+url.hostname+'/*';
  const required=chrome.runtime.getManifest().host_permissions.includes(pattern);
  const enabled=required || (await chrome.permissions.getAll()).origins?.includes(pattern);
  $('backgroundAccess').hidden=false;
  $('accessInfo').textContent=enabled
    ? url.hostname+' 已启用。按 F9 时记住原输入位置，点击别处或切换标签页后也可填回。'
    : '允许扩展访问 '+url.hostname+'，以后在本站按 F9 听写时，即可离开标签页等待结果。';
  const button=$('siteAccess');
  button.hidden=required;
  button.textContent=enabled?'撤销本站的后台回填授权':'为此网站开启后台回填';
  button.classList.toggle('secondary',!!enabled);
  button.onclick=async()=>{
    try{
      const access={origins:[pattern]};
      const changed=enabled?await chrome.permissions.remove(access):await chrome.permissions.request(access);
      if(changed)await showSiteAccess();
      else show('未更改网站权限。',true);
    }catch(e){show(e.message,true);}
  };
}
showSiteAccess().catch(e=>show(e.message,true));
