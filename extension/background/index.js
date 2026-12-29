import {createLane, SESSION_KEY} from './session.js';
import {DictationQueue} from './queue.js';

let closeRequested=false, sleepOperation, configuredLimitMs=0;
const host={
  get port(){return nativePort;},
  get closing(){return closeRequested;},
  get limit(){return configuredLimitMs;},
  request:nativeRequest,
  ended:(lane,id)=>queue.ended(lane,id),
  spareId:()=>spare.id(),
  takeSpare:()=>!queue.warming && spare.releaseIdle(),
  foreground:lane=>!queue.jobs.size || [...queue.jobs.keys()].at(-1)===lane.owner
};
const primary=createLane(1,host),spare=createLane(2,host);
const {session,run,backendBinding,settings,page,badge,publishStatus,openBackend,rememberBackend}=primary;
const queue=new DictationQueue(primary,spare,message=>nativePort?.postMessage(message));
self.addEventListener('online',()=>queue.pump());

async function sleepDictation(){
  if(sleepOperation)return sleepOperation;
  closeRequested=true;
  queue.clear();
  primary.requestCancel();
  spare.requestCancel();
  sleepOperation=(async()=>{
    await chrome.storage.local.set({dictationSleeping:true});
    await publishStatus('closing','正在停止听写并关闭专用页。');
    try{
      // A pending tabs.create must finish before retiring the two pages.
      if(queue.warming)await queue.warming;
      await Promise.all([primary.close(),spare.close()]);
      await badge('');
      await publishStatus('sleeping','听写已关闭，按 F9 重新打开。');
      return {ok:true};
    }catch(e){
      closeRequested=false;await chrome.storage.local.set({dictationSleeping:false});
      await publishStatus('error','关闭未完成：'+e.message,false);return {ok:false,error:e.message};
    }
  })();
  try{return await sleepOperation;}finally{sleepOperation=null;}
}

async function dispatch(message){
  const {sessionId:id,action,keyAt,mic,failure,copyOnly}=message;
  if(action==='sleep')return sleepDictation();
  if(action==='open-backend')return openBackend();
  if((message.finishMic || action==='reconnect-mic') && queue.jobs.has(id))return queue.relay(message);
  if(action==='reconnect-mic')return {ok:false,error:'原录音未连接。'};
  if(action==='cancel' && queue.jobs.has(id))return queue.cancel(id,failure);
  const dest={...message.target,sessionId:id,mic,failure,copyOnly};
  if(action==='toggle' && mic && id && !message.finishMic){
    if(sleepOperation)return {ok:false,error:'正在关闭听写。'};
    if(closeRequested){
      closeRequested=false;
      await chrome.storage.local.set({dictationSleeping:false});
    }
    return queue.enqueue(dest,keyAt);
  }
  if(queue.jobs.size)return {ok:false,error:'请先结束当前任务。'};
  if(message.finishMic)return run('finish-mic',null,message,keyAt,message.reason);
  return resumeAndRun(action,null,dest,keyAt);
}

async function resumeAndRun(action,tab,desktopTarget,keyAt){
  if(sleepOperation)return {ok:false,error:'正在关闭听写，请稍候。'};
  if(action==='toggle' && closeRequested){
    closeRequested=false;await chrome.storage.local.set({dictationSleeping:false});
  }else if(action==='cancel' && closeRequested)return {ok:true};
  if(queue.jobs.size){
    if(action==='cancel')return queue.cancel([...queue.jobs.keys()].at(-1));
    return {ok:false,error:'请使用全局 F9 开始下一段。'};
  }
  return run(action,tab,desktopTarget,keyAt);
}
chrome.commands.onCommand.addListener(async(command,tab)=>{
  const keyAt=Date.now();
  if(!tab)tab=(await chrome.tabs.query({active:true,lastFocusedWindow:true}))[0];
  await resumeAndRun(command==='cancel-dictation'?'cancel':'toggle',tab,undefined,keyAt);
});
chrome.runtime.onMessage.addListener((message,sender,respond)=>{
  if(sender.id!==chrome.runtime.id)return;
  if(sender.tab && !sender.url?.startsWith(chrome.runtime.getURL(''))){
    if(message.type!=='cancel-target')return;
    (async()=>{
      const job=queue.jobs.get(message.token);
      if(job){
        const ref=await job.dest.binding;
        if(sender.tab.id!==ref.targetTabId || sender.documentId!==ref.targetDocumentId)throw Error('输入框不匹配。');
        return queue.cancel(message.token);
      }
      const s=await session();
      if(!s || sender.tab.id!==s.targetTabId || sender.documentId!==s.targetDocumentId || message.token!==s.id)throw Error('取消请求与当前输入文档不匹配。');
      return run('cancel');
    })().then(respond).catch(e=>respond({ok:false,error:e.message}));
    return true;
  }
  if(!sender.url?.startsWith(chrome.runtime.getURL('')))return;
  (async()=>{
    switch(message.type){
      case 'state': {
        const state=await chrome.storage.session.get(['backendTabId',SESSION_KEY,'lastStatus','lastResult','latestText','lastResultAt','lastTiming']);
        const jobs=[...queue.jobs.values()];
        const latest=jobs.at(-1);
        const task=state[SESSION_KEY];
        return {ok:true,...state,lastResult:state.latestText??state.lastResult,
          taskCount:jobs.length,waitingCount:jobs.filter(j=>!j.lane).length,
          cancelId:latest?.id??task?.id,startedAt:latest?.keyAt??task?.startedAt,
          ...await settings(),commands:await chrome.commands.getAll(),nativeConnected:!!nativePort};
      }
      case 'prepare': {
        if(queue.jobs.size || primary.busy() || await session())throw Error('请先结束或取消当前听写。');
        await chrome.storage.session.set({lastStatus:'请在专用页登录并授权麦克风，清空草稿后即可使用。'});
        return openBackend();
      }
      case 'bind': {
        if(queue.jobs.size || primary.busy() || await session())throw Error('请先结束或取消当前听写。');
        const tab=(await chrome.tabs.query({active:true,currentWindow:true}))[0];
        if(tab?.id && tab.id===await spare.backendBinding())throw Error('这是备用听写页。');
        if(!/^https:\/\/chatgpt\.com(?:\/|$)/.test(tab?.url || ''))throw Error('先在一个专用 ChatGPT 空白聊天页打开此面板，再点击绑定。');
        await chrome.storage.local.set({backendInitialized:true});
        await chrome.storage.local.remove('idleBackend');
        await chrome.storage.session.set({backendTabId:tab.id,lastStatus:'已绑定。确保草稿为空，在任意常规输入框中按 F9。'});
        const idle=await page(tab.id,'state',(await settings()).selectors).catch(()=>null);
        if(idle?.start && !idle.finish && !idle.cancel && !idle.retry && idle.text?.trim()==='')
          await rememberBackend(tab.id,idle.documentId);
        return {ok:true};
      }
      case 'cancel': {
        // Never interpret an outdated popup as a request to cancel another job.
        const id=message.sessionId;
        if(id && queue.jobs.has(id))return queue.cancel(id);
        const task=await session();
        if(queue.jobs.size || task?.id!==id || primary.busy())return {ok:true,changed:true};
        return run('cancel',null,id?{sessionId:id}:undefined);
      }
      case 'selectors': await chrome.storage.local.set({selectors:message.selectors});return {ok:true};
      case 'diagnose': {
        const {backendTabId}=await chrome.storage.session.get('backendTabId');
        if(!backendTabId)throw Error('请先绑定专用页。');
        return {ok:true,diagnostic:await page(backendTabId,'inspect')};
      }
      default: throw Error('未知操作。');
    }
  })().then(respond).catch(e=>respond({ok:false,error:e.message}));
  return true;
});
// The native host owns global F9/F8 and desktop insertion. No private web API is replayed.
let nativePort;
const nativePending=new Map();
// Reconnect quickly with backoff; the alarm is only a fallback for when the worker was suspended.
const RECONNECT_ALARM='native-reconnect';
let reconnectDelay=1000,reconnectTimer;
function scheduleReconnect(){
  clearTimeout(reconnectTimer);
  reconnectTimer=setTimeout(connectNative,reconnectDelay);
  reconnectDelay=Math.min(reconnectDelay*2,30000);
  chrome.alarms.create(RECONNECT_ALARM,{delayInMinutes:1});
}
function nativeRequest(message){
  if(!nativePort)return Promise.reject(Error('本机听写服务未连接，文字已保留在扩展面板。'));
  const requestId=crypto.randomUUID();
  return new Promise((resolve,reject)=>{
    const timeout=setTimeout(()=>{nativePending.delete(requestId);reject(Error(message.type==='replay-audio'?'本机重试超时。':'本机文字插入超时，结果已保留。'));},10000);
    nativePending.set(requestId,{resolve,reject,timeout});
    try{nativePort.postMessage({...message,requestId});}catch(e){clearTimeout(timeout);nativePending.delete(requestId);reject(e);}
  });
}
// An update replaces these files on disk and restarts the native service, so the extension
// reconnects. When the files on disk are newer than the running code, reload once nothing is in
// progress: this does what the reload button in chrome://extensions does, keeping the ID and grants.
let reloadTimer=null;
async function reloadIfUpdated(){
  if(reloadTimer)return;
  const disk=await fetch(chrome.runtime.getURL('manifest.json'),{cache:'no-store'}).then(r=>r.json()).catch(()=>null);
  if(!disk || disk.version===chrome.runtime.getManifest().version)return;
  const attempt=async()=>{
    reloadTimer=null;
    if(queue.jobs.size || primary.busy() || spare.busy() || await session()){reloadTimer=setTimeout(attempt,2000);return;}
    chrome.runtime.reload();
  };
  reloadTimer=setTimeout(attempt,0);
}
function connectNative(){
  if(nativePort)return;
  clearTimeout(reconnectTimer);
  try{
    const port=chrome.runtime.connectNative('com.chelizi.chatgpt_dictation');nativePort=port;
    Promise.all([chrome.storage.local.get('dictationSleeping'),session()]).then(([state,s])=>{
      if(nativePort!==port)return;
      closeRequested=!!state.dictationSleeping;
      const mode={type:'mode',sleeping:closeRequested,version:chrome.runtime.getManifest().version,bufferedMic:true,parallel:true};
      if(s?.desktopId)mode.sessionId=s.desktopId;
      if(s?.phase==='recording'){
        Object.assign(mode,{phase:s.phase,limitMs:s.limitMs,elapsedMs:Math.max(0,Date.now()-s.t.recording)});
      }else if(s?.phase==='transcribing' && primary.busy())mode.phase=s.phase;
      try{port.postMessage(mode);}catch{}
    });
    port.onDisconnect.addListener(()=>{
      const error=chrome.runtime.lastError?.message || '本机服务断开';
      if(nativePort===port)nativePort=null;
      for(const pending of nativePending.values()){clearTimeout(pending.timeout);pending.reject(Error(error));}
      nativePending.clear();scheduleReconnect();
      queue.clear();
      primary.disconnected();
      spare.disconnected();
    });
    port.onMessage.addListener(message=>{
      if(message.type==='hello'){reconnectDelay=1000;configuredLimitMs=0;chrome.alarms.clear(RECONNECT_ALARM);reloadIfUpdated();return;}
      if(message.type==='config'){configuredLimitMs=Number(message.recordLimitMs) || 0;return;}
      if(message.type==='insert-result' || message.type==='replay-result'){
        const pending=nativePending.get(message.requestId);if(!pending)return;
        clearTimeout(pending.timeout);nativePending.delete(message.requestId);pending.resolve(message);return;
      }
      if(message.type==='retry-insert-result'){
        const ok=!!message.ok;
        const status=ok?(message.status || '文字已重新插入当前输入框。'):(message.error || '重新插入失败，请点击目标输入框后再按 F8。');
        Promise.all([publishStatus(ok?(message.copied?'copied':'done'):'error',status,ok,{fix:ok?undefined:'copy',retryInsert:ok?undefined:true}),
          badge(ok?'✓':'COPY',ok?'#176b55':'#966000')]).catch(()=>{});
        return;
      }
      if(message.type!=='desktop-command' || !['toggle','cancel','sleep','open-backend','reconnect-mic'].includes(message.action))return;
      (async()=>{
        const result=await dispatch(message).catch(e=>({ok:false,error:e.message}));
        port.postMessage({type:'command-result',sessionId:message.sessionId,requestId:message.requestId,action:message.action,mic:message.mic || message.finishMic,...result});
      })().catch(()=>{});
    });
  }catch{nativePort=null;scheduleReconnect();}
}
chrome.alarms.onAlarm.addListener(alarm=>{if(alarm.name===RECONNECT_ALARM)connectNative();});
chrome.runtime.onInstalled.addListener(connectNative);
chrome.runtime.onStartup.addListener(connectNative);
connectNative();
// Finish a discard interrupted by a service-worker restart.
for(const lane of [primary,spare])lane.pendingDiscard().catch(()=>{});
