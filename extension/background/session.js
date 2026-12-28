import {CHATGPT_URL,connection} from './connection.js';
import {mark,pause,EMPTY_MS,STABLE_MS,OUTAGE_MS,PAGE_LOAD_MS,RECORD_LIMIT_MS} from './timing.js';
import {BUILD,createBackend,createBackendTab,idleEditor,onChatGPT,page,nextState} from './backend.js';
import {captureEditor,target,insertVerified,bindDesktopEditor,editorHint} from './targets.js';
import {routeMic,startCapture} from './recording.js';
import {awaitTranscript} from './transcription.js';

export const SESSION_KEY='dictationSession';
const watchdog=id=>'dictation-watchdog-'+id;

// The primary keeps the stable storage keys used by the popup and older releases.
// Each spare key is independent, so concurrent saves cannot overwrite a sibling.
function scoped(area,number){
  if(number===1)return area;
  const key=name=>'spare.'+name;
  return {
    async get(names){
      const keys=[names].flat();
      const data=await area.get(keys.map(key));
      return Object.fromEntries(keys.map(name=>[name,data[key(name)]]));
    },
    set:data=>area.set(Object.fromEntries(Object.entries(data).map(([k,v])=>[key(k),v]))),
    remove:names=>area.remove([names].flat().map(key))
  };
}

export function createLane(number,host){
  const state=scoped(chrome.storage.session,number);
  const local=scoped(chrome.storage.local,number);
  let limitTimer;
  async function recordLimit(){
    if(host.limit>0)return host.limit;
    const {recordLimitMs}=await chrome.storage.local.get('recordLimitMs');return recordLimitMs>0?recordLimitMs:RECORD_LIMIT_MS;
  }
  let busy=false;
  let cleaning=false, nextStart;
  const PAGE_CLOSED='听写页已关闭，录音已停止。下次 F9 会重新打开。';
  let cancelRequested=false;
  // In-memory copy of the running session; it carries timing marks not yet persisted.
  let activeSession;
  let wakeCancel=()=>{};
  let cancelSignal=new Promise(()=>{});
  const ownedBackendTabs=new Set();
  const {rememberBackend,rememberOwned,findStandby,bindOwned,backendBinding,isolateBackend,closeUnusedPage}=
    createBackend({number,host,state,local,ownedBackendTabs,settings,onWarm(tabId){
      if(number===2){warmTab=tabId;lane.warm=tabId!=null;}
    }});
  // Visiting or navigating the spare invalidates the last idle check. Leave
  // work queued for the primary until the spare is safely hidden and empty.
  if(number===2){
    chrome.tabs.onActivated.addListener(({tabId})=>{if(tabId===warmTab)lane.warm=false;});
    chrome.tabs.onUpdated.addListener((id,change)=>{
      if(id===warmTab && (change.url || change.discarded || change.frozen))lane.warm=false;
    });
  }
  chrome.tabs.onRemoved.addListener(async id=>{
    ownedBackendTabs.delete(id);
    if(number===2 && id===warmTab)lane.warm=false;
    if(host.closing || cleaning)return;
    if(activeSession?.backendTabId===id && !activeSession.inserting && !cancelRequested){
      activeSession.backendClosed=true;
      requestCancel();
      return;
    }
    const s=await session();
    if(!busy && !host.closing && s?.backendTabId===id && s.phase==='recording')
      await run('backend-closed',null,{sessionId:s.id});
  });
  let settingsCache;
  function settings(){return settingsCache??=chrome.storage.local.get(['selectors']).then(v=>({selectors:{},...v}));}
  chrome.storage.onChanged.addListener((changes,area)=>{if(area==='local' && changes.selectors)settingsCache=undefined;});
  async function session(){return (await state.get(SESSION_KEY))[SESSION_KEY];}
  async function save(s){await state.set({[SESSION_KEY]:s});}
  async function badge(text,color='#176b55'){if(!host.foreground(lane))return;await Promise.all([chrome.action.setBadgeText({text}),chrome.action.setBadgeBackgroundColor({color})]);}
  function requestCancel(){cancelRequested=true;wakeCancel();}
  function checkCancelled(){if(cancelRequested || host.closing)throw Error('听写已取消。');}
  async function waitFor(tabId,selectors,done,timeoutMs,timeoutMessage,{cancellable=true,initial,starting=false}={}){
    const began=Date.now(),deadline=began+timeoutMs;
    let st=initial || await page(tabId,'state',selectors);
    while(!done(st)){
      if(cancellable && cancelRequested)throw Error('听写已取消。');
      if(Date.now()>deadline)throw Error(timeoutMessage);
      // Hidden tabs throttle the observer's trailing timer. Poll faster only during startup.
      const fallback=starting && Date.now()-began<1000?100:400;
      const next=await Promise.race([nextState(tabId,selectors,st,fallback),...(cancellable?[cancelSignal]:[])]);
      if(next)st=next;
    }
    return st;
  }
  // The desktop panel already shows progress; the in-page bubble is only a fallback without the native host.
  async function toast(s,text,error=false,ttl=0){
    if(!host.port)await target(s,'status',text,error,ttl).catch(()=>{});
  }
  function reportTiming(s,outcome,error){
    const t=s?.t;if(!t)return;
    const span=(a,b)=>t[a] && t[b]?t[b]-t[a]:undefined;
    const entry={at:new Date().toISOString(),version:chrome.runtime.getManifest().version,sessionId:s.id,
      lane:t.lane,queueMs:t.queueMs,firstAudioMs:t.firstAudioMs,audioDurationMs:t.audioDurationMs,backlogMs:t.backlogMs,inputAudio:t.inputAudio,cleanupMs:span('inserted','cleaned'),
      offlineMs:t.offlineMs,networkWaitMs:t.networkWaitMs,networkIssue:t.networkIssue,pageReloads:t.reloads,webRetries:t.webRetries,offlineReplay:t.offlineReplay,
      idleMs:t.idleMs,recoveryReason:t.recoveryReason,recoveryBlock:t.recoveryBlock,reconnectMs:t.reconnectMs,
      startRecovery:t.startRecovery,micState:t.micState,renewedMic:t.renewedMic,pageBlocked:t.pageBlocked,
      pageReason:t.pageReason,editorBound:!!s.targetDocumentId || !!s.desktopBound,desktopBound:s.desktopBound,
      editorIssue:s.editorIssue,delivery:t.delivery,verifyMs:span('written','inserted'),candidate:t.candidate,outcome,sink:s.sink || 'web',coldStart:!!t.opened,...(t.autoFinish?{autoFinish:t.autoFinish}:{}),
      startupMs:span('key','recording'),openPageMs:span('opened','pageReady'),recordMs:span(s.mic?'key':'recording','stopKey'),
      ...(s.mic?{bufferedMic:true,drainMs:span('stopKey','finishClick')}:{}),
      startClickMs:span('key','startClick'),firstTextMs:span('finishClick','firstText'),
      elapsedMs:Date.now()-t.key,phase:s.phase,
      ...(t.startState?{startState:t.startState}:{}),
      transcribeMs:span('finishClick','text'),settleMs:span('text','stable'),insertMs:span('stable','inserted'),stopToInsertMs:span('stopKey','inserted'),
      ...(t.trace?{trace:t.trace}:{}),...(t.discardWaitMs!==undefined?{discardWaitMs:t.discardWaitMs}:{}),
      ...(error?{error}:{})};
    chrome.storage.session.set({lastTiming:entry}).catch(()=>{});
    try{host.port?.postMessage({type:'timing',entry});}catch{}
  }
  async function cleanup(s){
    s.finished=true;
    clearTimeout(limitTimer);
    await Promise.all([target(s,'forget',s.id).catch(()=>{}),chrome.alarms.clear(watchdog(s.id)),state.remove(SESSION_KEY)]);
  }
  // ---- Discarding a cancelled transcription -------------------------------------------------
  // ChatGPT cannot abort a transcription in flight: after F8 its result still lands in the
  // backend editor. Rather than leave it there as a draft that blocks the next F9, wait for it
  // (event-driven, in the background), remove it, and keep it recoverable in the panel history.
  const DISCARD_KEY='discardJob';
  const DISCARD_TIMEOUT_MS=90000;
  // F9 right after F8 waits this long for the discard, then moves on to a fresh backend page.
  const DISCARD_WAIT_MS=2500;
  let discardRun=null;  // {job, promise}
  async function startDiscard(s){
    const job={id:s.id,backendTabId:s.backendTabId,documentId:s.backendDocumentId,userEdits:s.backendUserEdits,
      since:Date.now(),deadline:Date.now()+DISCARD_TIMEOUT_MS};
    await state.set({[DISCARD_KEY]:job});
    runDiscard(job);
  }
  function runDiscard(job){
    if(discardRun?.job.id===job.id)return discardRun.promise;
    const promise=discard(job).catch(e=>finishDiscard(job,'failed',undefined,e.message)).finally(()=>{
      if(discardRun?.job.id===job.id)discardRun=null;
    });
    discardRun={job,promise};
    return promise;
  }
  // The discard still running for this backend page (resumed after a service-worker restart),
  // as {done: Promise}; wrapped so awaiting this lookup does not also wait for the discard.
  async function pendingDiscard(backendTabId){
    if(discardRun && (!backendTabId || discardRun.job.backendTabId===backendTabId))return {done:discardRun.promise};
    const {[DISCARD_KEY]:job}=await state.get(DISCARD_KEY);
    if(!job || (backendTabId && job.backendTabId!==backendTabId))return null;
    if(job.deadline<=Date.now()){await finishDiscard(job,'timeout');return null;}
    return {done:runDiscard(job)};
  }
  async function discard(job){
    const {selectors}=await settings();
    const idle=st=>st.start && !st.finish && !st.cancel && !st.retry;
    let lastText,changedAt=Date.now(),emptySince=0;
    // Settled: the dictation button is back and the editor text has been quiet, or it stayed empty.
    const settled=st=>{
      if(st.text!==lastText){lastText=st.text;changedAt=Date.now();}
      if(!idle(st)){emptySince=0;return false;}
      if(!(st.text || '').trim()){emptySince=emptySince || Date.now();return Date.now()-emptySince>=EMPTY_MS;}
      return Date.now()-changedAt>=STABLE_MS;
    };
    let st;
    try{st=await waitFor(job,selectors,settled,Math.max(0,job.deadline-Date.now()),'timeout',{cancellable:false});}
    catch(e){return finishDiscard(job,e.message==='timeout'?'timeout':'failed',undefined,e.message);}
    const text=st.text || '';
    if(!text.trim())return finishDiscard(job,'empty');
    // Only the transcript we started may be erased silently: same document, no edits by a person.
    if(st.userEdits===job.userEdits && await page(job,'clear',text,job.userEdits).catch(()=>false)){
      await keepRecovered(text,'cancelled');
      return finishDiscard(job,'cleared',text);
    }
    return finishDiscard(job,'isolated',text);
  }
  async function finishDiscard(job,result,text,error){
    // An empty editor can still receive an old result. Only reuse a confirmed clean page.
    if(result!=='cleared')await isolateBackend(job.backendTabId);
    else await rememberBackend(job.backendTabId,job.documentId);
    const {[DISCARD_KEY]:stored,backendTabId}=await state.get([DISCARD_KEY,'backendTabId']);
    if(stored?.id===job.id)await state.remove(DISCARD_KEY);
    // A page left behind by DISCARD_WAIT_MS is no longer bound; close it once it is clean.
    if(backendTabId!==job.backendTabId && ['cleared','empty'].includes(result)){
      setTimeout(()=>closeUnusedPage(job.backendTabId,job.documentId,job.userEdits),result==='empty'?DISCARD_TIMEOUT_MS:0);
    }
    const entry={at:new Date().toISOString(),outcome:'discarded',result,discardMs:Date.now()-job.since,
      ...(text?{textLength:text.length}:{}),...(error?{error}:{})};
    try{host.port?.postMessage({type:'timing',entry});}catch{}
    return result;
  }
  // Recovered text goes to the panel's 最近转写 (and the session) so nothing is lost.
  async function keepRecovered(text,tag,sessionId){
    const {recoveredResults=[]}=await chrome.storage.session.get('recoveredResults');
    await chrome.storage.session.set({recoveredResults:[{text,tag,at:Date.now()},...recoveredResults].slice(0,10)});
    try{host.port?.postMessage({type:'history',text,tag,sessionId});}catch{}
  }
  async function stopCapture(s){
    const {selectors}=await settings();
    const st=await page(s,'state',selectors);
    if(st.retry && !st.finish && s.phase==='transcribing' && !cancelRequested)return true;
    if(st.cancel || st.finish){
      await page(s,'click','cancel',selectors);
      await waitFor(s,selectors,st=>!st.cancel && !st.finish,2000,'录音界面尚未退出',{cancellable:false});
    }else if(s.phase==='starting'){
      if(s.mic && !cancelRequested && !s.t.startRecovery && await reloadStalledPage(s,selectors))return true;
      // The click can succeed AFTER the user cancelled or the startup timeout expired.
      await isolateBackend(s.backendTabId);
      if(st.visibility==='hidden' && ownedBackendTabs.has(s.backendTabId) && st.userEdits===s.backendUserEdits && !st.text?.trim()){
        await chrome.tabs.remove(s.backendTabId);
      }else{
        await page(s,'cancelLateStart',selectors);
        return false;
      }
    }
    return true;
  }
  async function abort(s,message){
    const cancelled=message==='听写已取消。';
    if(s){
      if(s.backendClosed)await isolateBackend(s.backendTabId);
      if(!s.backendClosed && s.mic && s.backendDocumentId)await routeMic(s,s.clickedStart?'abort':'release').catch(()=>{});
      if(s.clickedStart && !s.backendClosed && !host.closing){
        try{
          if(!await stopCapture(s))message+=' 尚未确认停录，请检查原听写页。';
          else if(cancelled && s.phase==='recording')await rememberBackend(s.backendTabId,s.backendDocumentId);
        }catch{
          await isolateBackend(s.backendTabId);
          message+=' 无法确认录音已停止，请检查原听写页。';
        }
      }
      if(s.phase==='transcribing' && !s.backendClosed && !host.closing){
        if(cancelled)await startDiscard(s);
        else {
          if(s.partial && !s.t.stable && !s.t.candidate){
            // The editor can contain a partial live transcript long before it is ready.
            // A timeout must never silently turn that text into a final delivery.
            await keepRecovered(s.partial,'candidate',s.desktopId);
            s.t.candidate=true;
            message+=' 未确认文字已保留在浮窗右键菜单。';
          }
          await isolateBackend(s.backendTabId);
          // Give a late result time to land. On the next explicit attempt we may
          // recycle this tab, but never reuse the document that accepted the audio.
          if(s.mic && s.t.finishClick && ownedBackendTabs.has(s.backendTabId)){
            await state.set({emptyBackend:{backendTabId:s.backendTabId,
              backendDocumentId:s.backendDocumentId,backendUserEdits:s.backendUserEdits,afterSubmit:true}});
          }else setTimeout(()=>closeUnusedPage(s.backendTabId,s.backendDocumentId,s.backendUserEdits),DISCARD_TIMEOUT_MS);
        }
      }
      await toast(s,message,true);
      await cleanup(s);
      reportTiming(s,cancelled?'cancelled':'error',cancelled?undefined:message);
    }
    await Promise.all([publishStatus(cancelled?'cancelled':'error',message,cancelled,{fix:cancelled?undefined:fixFor(message)}),badge('!', '#a02e2e')]);
  }
  // What a click on the error panel should do: problems inside the ChatGPT page are fixed
  // there; the text itself is always recoverable from the panel history.
  function fixFor(message){
    if(number===1 && /听写页有草稿|原页有未完成的转写/.test(message))return 'review-draft';
    if(/未返回文字|原听写页|网页已变化/.test(message))return;
    if(/焦点|窗口|标签页|插入|本机/.test(message))return 'copy';
    if(/ChatGPT|听写页|草稿|按钮|麦克风|录音|登录|超时/.test(message))return 'open-backend';
  }
  async function publishStatus(phase,status,ok=true,extra={}){
    if(host.closing && !['closing','sleeping'].includes(phase))return;
    const fields=Object.fromEntries(Object.entries(extra).filter(([,v])=>v!==undefined));
    try{host.port?.postMessage({type:'status',sessionId:activeSession?.desktopId,phase,status,ok,...fields});}catch{}
    if(host.foreground(lane))await chrome.storage.session.set({lastStatus:status});
  }
  async function networkNotice(s,detail,waiting=false){
    if(s.warming)return;
    if(s.phase==='starting')await publishStatus('starting',detail,true,{detail,waiting});
    else {
      try{host.port?.postMessage({type:'progress',sessionId:s.desktopId,detail,waiting});}catch{}
      await toast(s,detail);
    }
  }

  // Starting and replaying can wait for connectivity. Once submitted, keep
  // watching the same page: its response is authoritative even during an outage.
  async function waitOnline(s,deadline){
    const issue=connection();
    if(issue==='online')return;
    const began=Date.now();
    s.t.networkIssue=issue;
    await networkNotice(s,'连接中断，网络恢复后继续处理',true);
    while(connection(true)!=='online'){
      checkCancelled();
      if(Date.now()>=deadline)throw Error('等待网络恢复超时。');
      await Promise.race([pause(500),cancelSignal]);
    }
    checkCancelled();
    s.t.offlineMs=(s.t.offlineMs || 0)+Date.now()-began;
    await networkNotice(s,'已恢复连接，正在接入听写页…');
  }

  function failedDocument(e){
    return /cannot access|cannot be scripted|frame.*removed|error page|cannot find frame/i.test(e.message);
  }
  async function waitForBackend(s,selectors,deadline,previousDocument){
    // Keep the same tab across failed navigations. Only reload a failed document,
    // never a working ChatGPT page, login screen, draft or unrelated tab.
    const id=s.backendTabId;
    let wake,failedSince=0,delay=1200,documentId,loadedAt;
    const updated=(tabId,change)=>{if(tabId===id && change.status)wake?.();};
    chrome.tabs.onUpdated.addListener(updated);
    try{
      while(Date.now()<deadline){
        checkCancelled();
        await waitOnline(s,deadline);
        const navigation=new Promise(resolve=>{wake=resolve;});
        const tab=await chrome.tabs.get(id);
        if(tab.url && !onChatGPT(tab.url) && !onChatGPT(tab.pendingUrl))
          throw Error('听写页已离开 ChatGPT，请检查登录状态。');
        const st=await page(s,'state',selectors).catch(e=>{
          if(!failedDocument(e) && tab.status==='complete')throw e;
          return null;
        });
        if(st && st.documentId===previousDocument){
          await Promise.race([pause(150),navigation,cancelSignal]);
          continue;
        }
        if(st){
          if(st.text!==null && (st.start || st.text.trim() || st.finish || st.cancel || st.retry))return st;
          if(st.documentId!==documentId){documentId=st.documentId;loadedAt=Date.now();}
          if(tab.status==='complete' && Date.now()-loadedAt>30000)
            throw Error('听写页未就绪，请确认 ChatGPT 登录状态。');
          await Promise.race([nextState(s,selectors,st,500).catch(()=>pause(250)),navigation,cancelSignal]);
          continue;
        }
        if(tab.status==='complete' && !tab.pendingUrl && onChatGPT(tab.url) && !tab.active){
          if(!failedSince){
            failedSince=Date.now();
            await networkNotice(s,'听写页连接失败，正在原页重试…');
          }
          if(Date.now()-failedSince>=delay){
            checkCancelled();
            await chrome.tabs.reload(id);
            s.t.reloads=(s.t.reloads || 0)+1;
            delay=Math.min(15000,delay*2);
            failedSince=Date.now();
          }
        }
        await Promise.race([pause(750),navigation,cancelSignal]);
      }
      throw Error('连接 ChatGPT 超时，请检查网络和登录状态。');
    }finally{chrome.tabs.onUpdated.removeListener(updated);}
  }

  async function start(tab,desktopTarget,keyAt){
    const t={key:keyAt,lane:number,queueMs:desktopTarget?.queueMs};
    const s={id:desktopTarget?.sessionId || crypto.randomUUID(),desktopId:desktopTarget?.sessionId,
      phase:'starting',startedAt:Date.now(),t};
    activeSession=s;
    if(desktopTarget){
      s.sink='desktop';s.desktopTarget={};
      if(desktopTarget.nativeEditor)s.desktopTarget.nativeEditor=true;
      s.mic=desktopTarget.mic;
      s.copyOnly=desktopTarget.copyOnly;
      Object.assign(s,await (desktopTarget.binding || bindDesktopEditor(desktopTarget,s.id)));
    }else if(tab?.id){
      await captureEditor(s,tab.id);
    }
    checkCancelled();
    await publishStatus('starting',s.mic?'正在接入本机录音…':'正在准备后台 ChatGPT 听写页，请等待录音提示。');
    const config=await settings();
    await waitOnline(s,Date.now()+OUTAGE_MS);
    const deadline=Date.now()+PAGE_LOAD_MS;
    const bound=await backendBinding(t);
    const discarding=bound?await pendingDiscard(bound):null;
    if(discarding){
      // F9 right after F8: the cancelled result is usually a few seconds away. Wait for it to be
      // removed, then start in the same warm page; if it takes too long, use a fresh page.
      t.discardWait=Date.now();
      await publishStatus('starting','正在丢弃上一段转写…',true,{detail:'正在丢弃上一段转写，马上开始…'});
      const finished=await Promise.race([discarding.done.then(()=>true),pause(DISCARD_WAIT_MS).then(()=>false),cancelSignal]);
      if(cancelRequested)throw Error('听写已取消。');
      if(!finished){t.pageReason='discard-timeout';await isolateBackend(bound);}
      t.discardWaitMs=Date.now()-t.discardWait;
    }
    let {backendTabId,emptyBackend}=await state.get(['backendTabId','emptyBackend']);
    let previousDocument;
    if(emptyBackend){
      await state.remove('emptyBackend');
      if(!backendTabId && s.mic && await reloadIdleTab(emptyBackend,config.selectors)){
        backendTabId=emptyBackend.backendTabId;
        previousDocument=emptyBackend.backendDocumentId;
        ownedBackendTabs.add(backendTabId);
        await state.set({backendTabId,ownedBackendId:backendTabId});
        t.pageReason='recycle';
        t.reloads=1;
      }
    }
    let backend=backendTabId?await chrome.tabs.get(backendTabId).catch(()=>null):null;
    if(backend && !onChatGPT(backend.url) && !onChatGPT(backend.pendingUrl)){
      await isolateBackend(backendTabId);
      backend=null;
      t.pageReason='navigated';
    }
    if(backend?.discarded && onChatGPT(backend.url)){
      t.pageReason='wake';
      await chrome.tabs.reload(backendTabId);
    }else if(backend?.frozen){
      t.pageReason='suspended';
      await isolateBackend(backendTabId);
      backend=null;
    }
    if(!backend){
      const spare=await findStandby(config.selectors,backendTabId);
      if(spare){
        checkCancelled();
        backend=spare.tab;
        backendTabId=backend.id;
        await bindOwned(backendTabId);
        t.pageReason='standby';
      }
    }
    checkCancelled();
    t.pageReason??=backend?'reuse':'new';
    if(!backend){
      if(number===2)throw Error('备用听写页已关闭，录音已保留。');
      // No separate setup step: ChatGPT login and microphone permission live in the Chrome profile,
      // so the first F9 opens the page itself; a missing login is reported once the page loads.
      // Cold start (first use, after closing, or after Chrome restarts): say why it takes longer.
      t.opened=Date.now();
      await publishStatus('starting','正在打开 ChatGPT 听写页…',true,{detail:'正在打开 ChatGPT…'});
      backend=await createBackendTab();backendTabId=backend.id;ownedBackendTabs.add(backendTabId);
      s.backendTabId=backendTabId;
      await state.set({backendTabId,ownedBackendId:backendTabId});
    }
    s.backendTabId=backendTabId;
    let loaded;
    if(t.opened || previousDocument || t.pageReason==='wake' || backend.status==='loading'){
      loaded=await waitForBackend(s,config.selectors,deadline,previousDocument);
      backend=await chrome.tabs.get(backendTabId);
      t.pageReady=Date.now();
    }

    if(!desktopTarget && !tab?.id)throw Error('无法取得当前标签页。');
    if((desktopTarget?s.desktopTabId:tab.id)===backendTabId)throw Error('请在专用听写页以外的输入框中使用快捷键。');
    if(!/^https:\/\/chatgpt\.com(?:\/|$)/.test(backend.url || ''))throw Error('绑定的听写页已关闭或离开 ChatGPT，请重新绑定。');
    checkCancelled();
    // Independent setup steps run concurrently. allSettled keeps every write finished
    // before a failure reaches abort(), so the session is never left half-saved.
    const steps=await Promise.allSettled([
      loaded || page(backendTabId,'state',config.selectors).catch(async e=>{
        if(!failedDocument(e))throw e;
        return waitForBackend(s,config.selectors,deadline);
      }),
      save(s),
      badge('…'),
      chrome.tabs.update(backendTabId,{autoDiscardable:false})
    ]);
    const failed=steps.find(r=>r.status==='rejected');if(failed)throw failed.reason;
    let initial=steps[0].value;
    if(initial.text===null)throw Error('专用 ChatGPT 页没有输入编辑器，请确认已登录并进入普通聊天。');
    if(initial.text.trim()){
      const {pendingDraftCleanup:pending}=await state.get('pendingDraftCleanup');
      // Matching lastResult alone does not establish ownership of a user's draft.
      if(pending && pending.build===BUILD && pending.backendTabId===backendTabId &&
         pending.documentId===initial.documentId && pending.userEdits===initial.userEdits &&
         pending.text===initial.text && Date.now()-pending.at<10*60*1000 &&
         initial.start && !initial.finish && !initial.cancel){
        if(await page(pending,'clear',pending.text,pending.userEdits)){
          await state.remove('pendingDraftCleanup');
          initial=await page(backendTabId,'state',config.selectors);
        }
      }
    }
    if(initial.text.trim() || initial.retry){
      t.pageBlocked=initial.retry?'retry':'draft';
      const spare=await findStandby(config.selectors,backendTabId);
      checkCancelled();
      if(!spare){
        // A new tab may restore the exact same draft. Keep this binding so repeated F9
        // doesn't multiply tabs. The user can fix it via Open, or explicitly detach it.
        if(number===2)lane.warm=false;
        if(initial.retry)throw Error('原页有未完成的转写，请右键打开专用页处理。');
        throw Error('听写页有草稿，已保留。请右键打开专用页处理后重试。');
      }
      await isolateBackend(backendTabId);
      s.backendTabId=backendTabId=spare.tab.id;
      initial=spare.st;
      t.pageReason='standby';
      await bindOwned(backendTabId);
      await chrome.tabs.update(backendTabId,{autoDiscardable:false});
    }
    if(number===2 && (initial.visibility!=='hidden' || initial.userEdits)){
      lane.warm=false;
      throw Error('备用听写页正在使用，录音已保留。');
    }
    if(!initial.start || initial.finish || initial.cancel)throw Error('听写页不是空闲状态，或按钮未识别。请查看面板诊断。');
    if(cancelRequested)throw Error('听写已取消。');
    await toast(s,'正在启动 ChatGPT 后台听写…');
    s.backendDocumentId=initial.documentId;s.backendUserEdits=initial.userEdits;
    const {idleBackend}=await local.get('idleBackend');
    if(idleBackend?.at && idleBackend.documentId===initial.documentId)t.idleMs=Math.max(0,t.key-idleBackend.at);
    await waitOnline(s,deadline);
    try{
      await beginRecording(s,config);
    }catch(e){
      if(!s.mic || !s.desktopId || !e.startFailure)throw e;
      checkCancelled();
      t.micState=e.micState || await routeMic(s,'status').catch(()=>'unknown');
      if(t.micState==='denied')throw Error('ChatGPT 麦克风权限被拒绝，请允许后重试。');
      t.recoveryReason=e.startFailure;
      await reconnect(s,config,deadline,e);
    }
  }

  // Only an unsubmitted session can be restarted. Keep its target snapshot and
  // replace the page document so no delayed microphone request can consume PCM.
  async function reconnect(s,config,deadline,cause,replacement){
    const began=Date.now();
    await waitOnline(s,deadline);
    checkCancelled();
    if(!await reloadStalledPage(s,config.selectors))throw cause;
    s.t.startRecovery=true;
    await networkNotice(s,'听写页未响应，已保留录音，正在原页重新接入…');
    const old=s.backendDocumentId;
    delete s.backendDocumentId;
    if(replacement){
      s.mic=replacement;
      s.t.renewedMic=true;
    }else if(s.t.micState!=='not-requested'){
      const output=await host.request({type:'renew-audio',sessionId:s.desktopId,mic:s.mic});
      checkCancelled();
      if(!output.ok)throw Error('临时麦克风重连失败，已保留录音。');
      s.mic=output.mic;
      s.t.renewedMic=true;
    }
    const fresh=await waitForBackend(s,config.selectors,deadline,old);
    checkCancelled();
    if(!idleEditor(fresh))throw Error('重新连接后听写页有未完成的内容，已保留。');
    s.backendDocumentId=fresh.documentId;
    s.backendUserEdits=fresh.userEdits;
    s.t.reconnectMs=Date.now()-began;
    await beginRecording(s,config);
  }

  async function reconnectOutput(s,replacement){
    clearTimeout(limitTimer);
    await chrome.alarms.clear(watchdog(s.id));
    const config=await settings();
    const st=await page(s,'state',config.selectors);
    checkCancelled();
    if(st.userEdits!==s.backendUserEdits || st.retry || st.text?.trim() || !st.cancel)
      throw Error('无法安全重接原听写页，请核对原页。');
    // Cancel first, and require proof of an empty idle page before rewinding.
    await page(s,'click','cancel',config.selectors);
    await waitFor(s,config.selectors,idleEditor,3000,'未确认网页已停录。');
    s.phase='starting';
    s.clickedStart=false;
    s.t.recoveryReason='output-interrupted';
    await reconnect(s,config,Date.now()+PAGE_LOAD_MS,Error('听写页暂时无法重新接入。'),replacement);
  }

  async function reloadIdleTab(s,selectors){
    const id=s.backendTabId;
    const st=await page(s,'state',selectors).catch(()=>null);
    // A stalled post-submit page can have no buttons at all. It is safe to replace
    // only an owned, unchanged, empty, hidden document on the next explicit request.
    const blocked=reason=>{if(s.t)s.t.recoveryBlock=reason;return false;};
    const blankStall=s.afterSubmit && st?.text?.trim()==='' && !st.finish && !st.cancel && !st.retry;
    if(!st)return blocked('document-unavailable');
    if((!idleEditor(st) && !blankStall) || st.userEdits!==s.backendUserEdits)return blocked('not-idle');
    if(st.visibility!=='hidden')return blocked('visible');
    const tab=await chrome.tabs.get(id).catch(()=>null);
    if(!tab || tab.pendingUrl || !onChatGPT(tab.url) || new URL(tab.url).pathname!=='/')return blocked('navigated');
    if(tab.active){
      const win=await chrome.windows.get(tab.windowId).catch(()=>null);
      if(!ownedBackendTabs.has(id) || win?.state!=='minimized')return blocked('active');
    }
    if(s.mic)await routeMic(s,'abort').catch(()=>{});
    checkCancelled();
    await chrome.tabs.reload(id);
    return true;
  }
  async function reloadStalledPage(s,selectors){
    if(s.t.recoveryBlock || !await reloadIdleTab(s,selectors))return false;
    s.clickedStart=false;
    s.t.reloads=(s.t.reloads || 0)+1;
    return true;
  }

  async function beginRecording(s,config){
    await startCapture(s,config,{local,save,checkCancelled,waitFor,cancelSignal});
    const limitMs=await recordLimit();
    checkCancelled();
    s.limitMs=limitMs;
    s.phase='recording';
    // The timer ends the recording on time; the alarm is a fallback if the worker was suspended.
    clearTimeout(limitTimer);limitTimer=setTimeout(()=>autoFinish(s.id),limitMs+(s.mic?1000:0));
    await Promise.all([save(s),publishStatus('recording','现在可以讲话，按 F9 结束，F8 取消。',true,{limitMs,mic:s.mic,detail:editorHint(s)}),badge('REC'),toast(s,'正在听写 · F9 结束 · F8 取消'),
      chrome.alarms.create(watchdog(s.id),{delayInMinutes:Math.max(.5,limitMs/60000+.5)})]);
    checkCancelled();
  }
  async function finish(s,keyAt,reason){
    activeSession=s;
    clearTimeout(limitTimer);
    const {selectors}=await settings();
    if(!s.t.stopKey)mark(s,'stopKey',keyAt);
    // If the network is already down, don't submit a doomed request or record
    // minutes of silence. Only rewind an explicitly unsubmitted local recording.
    if(s.mic && s.desktopId && s.t.inputAudio && navigator.onLine===false){
      if(s.t.offlineReplay)throw Error('网络再次中断，请恢复后重试。');
      await chrome.alarms.clear(watchdog(s.id));
      await page(s,'click','cancel',selectors);
      await waitFor(s,selectors,st=>st.start && !st.cancel && !st.finish,3000,'未确认网页已停录。');
      s.clickedStart=false;
      s.phase='waiting';
      s.t.offlineReplay=true;
      await save(s);
      await publishStatus('transcribing','已停录，等待网络恢复。',true,{detail:'已停录，等待网络恢复…'});
      await waitOnline(s,Date.now()+OUTAGE_MS);
      checkCancelled();
      const replay=await host.request({type:'replay-audio',sessionId:s.desktopId});
      checkCancelled();
      if(!replay.ok)throw Error('无法重新接入录音，请稍后重试。');
      s.mic=replay.mic;
      s.phase='starting';
      await beginRecording(s,{selectors});
      return;
    }
    s.phase='transcribing';
    // Stop the recording first: everything else can happen while ChatGPT transcribes.
    const clicking=page(s,'click','finish',selectors,s.backendUserEdits).then(()=>mark(s,'finishClick'));
    const detail=reason==='limit'?`已到 ${Math.round(s.limitMs/60000)} 分钟上限，自动结束并转写`:
      editorHint(s);
    if(reason)(s.t??={}).autoFinish=reason;
    await Promise.all([chrome.alarms.clear(watchdog(s.id)),save(s),clicking.then(()=>publishStatus('transcribing','正在等待 ChatGPT 返回文字，F8 可以取消。',true,{detail})),badge('…'),toast(s,'ChatGPT 正在转写…')]);
    const st=await awaitTranscript(s,selectors,{host,state,checkCancelled,cancelSignal,
      isCancelled:()=>cancelRequested,networkNotice,waitOnline});
    mark(s,'stable');
    const transcript=st.text;
    if(cancelRequested)throw Error('听写已取消。');
    if(host.closing)throw Error('听写已关闭。');
    await state.set({lastResult:transcript,lastResultAt:Date.now()});
    await chrome.storage.session.set({latestText:transcript});
    checkCancelled();
    let status=s.sink==='desktop'?'已执行粘贴。':'文字已填入原输入框。';
    let outcome='done';
    try{
      if(s.sink==='desktop'){
        const web=!!s.targetDocumentId;
        s.t.delivery=web?'web-requested':s.desktopTarget.nativeEditor?'desktop-unverified':'unbound';
        const sameTab=!s.desktopTabId || await chrome.tabs.get(s.desktopTabId).then(tab=>tab.active,()=>false);
        checkCancelled();
        // Native still decides cancellation and copy-only mode. Never paste into the new tab.
        s.inserting=true;
        const inserted=await host.request({type:'insert',sessionId:s.desktopId,text:transcript,web,
          target:!web && sameTab?s.desktopTarget:null});
        if(inserted.cancelled){outcome='cancelled';status='听写已取消。';}
        else if(!inserted.ok)throw Error(!web && !sameTab?'未绑定原输入框，请回到目标位置按 F8。':inserted.error);
        else if(inserted.copied){outcome='copied';status='已复制到剪贴板。';}
        else if(inserted.desktopBound){
          s.desktopBound=true;
          s.t.delivery='desktop-verified';
          status='已填入原输入框。';
        }else if(web){
          try{
            await insertVerified(s,transcript);
            status='已填入原网页。';
          }catch(e){
            try{host.port?.postMessage({type:'retain',sessionId:s.desktopId,text:transcript});}catch{}
            // Report only known reasons. An arbitrary page exception can include user data.
            const reason=['原输入框已被移除或替换','原网页地址已改变','原会话已改变','原输入框内容已改变',
              '原输入框不可编辑','原编辑器选区已失效','原网页已刷新','网页未保留插入结果']
              .find(prefix=>e.message?.startsWith(prefix));
            throw Error((reason || '未能确认填入原输入框')+'。请核对后按 F8 重新插入文字。');
          }
        }
      }else{
        checkCancelled();
        s.inserting=true;
        await insertVerified(s,transcript);
      }
      if(outcome!=='cancelled')mark(s,'inserted');
      await toast(s,status,false,3000);
    }catch(e){checkCancelled();status=e.message;outcome='error';await toast(s,status,true);}
    const failed=outcome==='error';
    cleaning=true;
    await Promise.all([publishStatus(outcome,status,!failed,{fix:failed?'copy':undefined}),
      badge(failed?'COPY':outcome==='cancelled'?'':'✓',failed?'#966000':'#176b55')]);
    await Promise.all([(async()=>{
      if(await page(s,'clear',transcript,s.backendUserEdits).catch(()=>false)){
        await Promise.all([state.remove('pendingDraftCleanup'),
          rememberBackend(s.backendTabId,s.backendDocumentId).catch(()=>{})]);
      }else{
        const remaining=await page(s,'state',selectors).catch(()=>null);
        if(remaining?.text===transcript && remaining.documentId===st.documentId && remaining.userEdits===st.userEdits){
          await state.set({pendingDraftCleanup:{build:BUILD,backendTabId:s.backendTabId,
            documentId:remaining.documentId,userEdits:remaining.userEdits,text:transcript,at:Date.now()}});
        }
      }
    })(),cleanup(s)]);
    mark(s,'cleaned');
    reportTiming(s,outcome,failed?status:undefined);
  }
  // Reaching the recording limit finishes and transcribes instead of discarding.
  async function autoFinish(id){
    const s=await session();
    if(s?.id!==id || s.phase!=='recording')return;
    if(busy){setTimeout(()=>autoFinish(id),500);return;}
    await run('toggle',null,null,Date.now(),'limit');
  }
  // From the panel: show the dedicated page so the user can log in, clear a draft, etc.
  async function openBackend(){
    const backendTabId=await backendBinding();
    let tab=backendTabId?await chrome.tabs.get(backendTabId).catch(()=>null):null;
    if(!tab || !(onChatGPT(tab.url) || onChatGPT(tab.pendingUrl))){
      if(busy)return {ok:false,error:'正在连接听写页。'};
      const spare=await findStandby((await settings()).selectors,backendTabId);
      tab=spare?.tab || await chrome.tabs.create({url:CHATGPT_URL,active:true});
      await bindOwned(tab.id);
      await local.set({backendInitialized:true});
    }
    await chrome.tabs.update(tab.id,{active:true});
    await chrome.windows.update(tab.windowId,{focused:true,state:'normal'});
    return {ok:true};
  }
  async function run(action,tab,desktopTarget,keyAt=Date.now(),reason){
    if(host.closing)return {ok:false,error:'正在关闭听写，请稍候。'};
    if(busy){
      // The native relay is already recording. Only one start may follow a delivered result.
      if((cleaning || cancelRequested) && action==='toggle' && desktopTarget && !nextStart &&
         (!desktopTarget.sessionId || desktopTarget.sessionId!==activeSession?.desktopId)){
        // A short second phrase may end before the previous draft is cleared.
        if(desktopTarget.sessionId)desktopTarget.binding=bindDesktopEditor(desktopTarget,desktopTarget.sessionId);
        return new Promise(resolve=>{nextStart={desktopTarget,keyAt,resolve};});
      }
      if(action==='cancel' && nextStart && (!desktopTarget?.sessionId || desktopTarget.sessionId===nextStart.desktopTarget.sessionId)){
        const pending=nextStart;nextStart=undefined;
        pending.desktopTarget.binding?.then(ref=>target(ref,'forget',ref.id)).catch(()=>{});
        await publishStatus('cancelled','听写已取消。',true,{sessionId:pending.desktopTarget.sessionId});
        pending.resolve({ok:false,error:'听写已取消。'});
        return {ok:true};
      }
      if(desktopTarget?.sessionId && activeSession?.desktopId && desktopTarget.sessionId!==activeSession.desktopId)
        return {ok:false,error:'本次听写已结束。'};
      // Repeated toggles must not overwrite a final status or reset the retry state.
      if(action==='cancel' && !activeSession?.inserting && !cleaning){
        requestCancel();
        await publishStatus('cancelling','正在取消当前任务…');
        return {ok:true};
      }
      return {ok:false,error:'当前任务正在处理中，请稍候。'};
    }
    busy=true;cancelRequested=action==='cancel';
    cancelSignal=new Promise(resolve=>{wakeCancel=()=>resolve(null);});
    try{
      const s=await session();
      if(desktopTarget?.sessionId && s && s.id!==desktopTarget.sessionId)return {ok:false,error:'本次听写已结束。'};
      if(s)activeSession=s;
      if(action==='backend-closed'){
        if(s){s.backendClosed=true;await abort(s,PAGE_CLOSED);}
        return {ok:false,error:PAGE_CLOSED};
      }
      if(action==='cancel'){
        if(s)await abort(s,desktopTarget?.failure || '听写已取消。');
        else if(await pendingDiscard())await publishStatus('cancelled','上一段转写正在丢弃，不会填入。');
        else {
          const {backendTabId}=await state.get('backendTabId');
          const st=backendTabId?await page(backendTabId,'state',(await settings()).selectors).catch(()=>null):null;
          if(st?.text?.trim() && !st.finish && !st.cancel){
            await isolateBackend(backendTabId);
            await publishStatus('cancelled','后台草稿已隔离，下次听写自动打开新页；原文字保留。');
          }else await publishStatus('cancelled','当前没有进行中的听写。');
        }
        return {ok:true};
      }
      if(action==='reconnect-mic'){
        if(!s?.mic || s.phase!=='recording' || s.mic!==desktopTarget.previousMic || s.t.finishClick || s.t.recoveryReason==='output-interrupted')
          return {ok:false,error:'原录音已结束。'};
        await reconnectOutput(s,desktopTarget.mic);
        return {ok:true};
      }
      if(action==='finish-mic' && (!s?.mic || s.mic!==desktopTarget?.finishMic || s.phase!=='recording'))return {ok:false};
      if(s?.phase==='recording'){
        if(action==='finish-mic')Object.assign(s.t,{firstAudioMs:desktopTarget.firstAudioMs,
          backlogMs:desktopTarget.backlogMs,inputAudio:desktopTarget.inputAudio,audioDurationMs:desktopTarget.audioDurationMs});
        await finish(s,keyAt,reason);
      }
      else if(s)throw Error('上次任务尚未完成，请点击取消，再重新开始。');
      else await start(tab,desktopTarget,keyAt);
      return {ok:true};
    }catch(e){
      const saved=await session();
      const message=activeSession?.backendClosed?PAGE_CLOSED:cancelRequested && !host.closing?'听写已取消。':e.message;
      await abort(activeSession || saved,message);return {ok:false,error:message};
    }
    finally{
      const ended=activeSession?.finished && activeSession.desktopId;
      busy=cleaning=cancelRequested=false;activeSession=undefined;
      if(ended || !lane.owner)host.ended(lane,ended);
      if(nextStart){
        const pending=nextStart;nextStart=undefined;
        run('toggle',null,pending.desktopTarget,pending.keyAt).then(pending.resolve);
      }
    }
  }

  async function close(){
    const retire=async()=>{
      const {backendTabId}=await state.get('backendTabId');
      if(backendTabId){
        const tab=await chrome.tabs.get(backendTabId).catch(()=>null);
        if(!tab || ![tab.url,tab.pendingUrl].some(url=>/^https:\/\/chatgpt\.com(?:\/|$)/.test(url || '')))return;
        const st=await page(backendTabId,'state',(await settings()).selectors).catch(()=>null);
        if(!st || st.retry || (st.text?.trim() && !st.finish && !st.cancel)){
          await isolateBackend(backendTabId);
          return;
        }
        await chrome.tabs.remove(backendTabId);
      }
    };
    await retire();
    while(busy){await retire();await pause(50);}
    // Starting may have created a new page while the close request was arriving.
    await retire();
    const remaining=await session();if(remaining)await cleanup(remaining);
    await state.remove(['backendTabId','ownedBackendId','emptyBackend']);
    await local.remove(['idleBackend','dictationPages']);

    lane.warm=false;
    warmTab=null;
    cancelRequested=false;
    cancelSignal=new Promise(()=>{});
  }

  let warmTab;
  async function prepare(){
    // Warm the page only. No microphone is requested before a job is assigned.
    const {selectors}=await settings();
    let id=await backendBinding();
    let tab=id && await chrome.tabs.get(id).catch(()=>null);
    if(tab && (tab.active || tab.frozen || tab.discarded || (tab.pendingUrl || tab.url)!==CHATGPT_URL))return false;
    if(!tab){
      const {emptyBackend}=await state.get('emptyBackend');
      if(emptyBackend){
        if(await reloadIdleTab(emptyBackend,selectors)){
          id=emptyBackend.backendTabId;
          await bindOwned(id);
          tab=await chrome.tabs.get(id);
        }else if(await chrome.tabs.get(emptyBackend.backendTabId).catch(()=>null))return false;
        await state.remove('emptyBackend');
      }
      if(!tab){
        checkCancelled();
        tab=await createBackendTab();
        id=tab.id;
        await bindOwned(id);
      }
    }
    warmTab=id;
    const st=await waitForBackend({backendTabId:id,warming:true,t:{}},selectors,Date.now()+25000);
    if(host.closing || !idleEditor(st) || st.visibility!=='hidden' || st.userEdits)return false;
    await rememberBackend(id,st.documentId);
    armExpiry();
    return true;
  }

  function armExpiry(){
    if(number===2)chrome.alarms.create('dictate-spare-idle',{delayInMinutes:5});
  }

  const expire=()=>releaseIdle(true);
  // Promotion and expiry require the same exact, unmodified idle document.
  async function releaseIdle(closeTab=false){
    if(number!==2 || lane.owner || busy || host.closing)return;
    if(!lane.warm){
      // An alarm may have outlived the in-memory worker.
      warmTab=await backendBinding();
      if(!warmTab)return;
    }
    const {idleBackend:idle}=await local.get('idleBackend');
    if(!idle?.owned || idle.tabId!==warmTab)return;
    const st=await page({backendTabId:warmTab,documentId:idle.documentId},'state',(await settings()).selectors).catch(()=>null);
    const tab=await chrome.tabs.get(idle.tabId).catch(()=>null);
    if(!tab || tab.active || tab.frozen || tab.discarded || tab.pendingUrl || tab.url!==CHATGPT_URL ||
       st?.documentId!==idle.documentId || !idleEditor(st) || st.userEdits || st.visibility!=='hidden')return;
    if(lane.owner || busy || host.closing || warmTab!==idle.tabId)return;
    busy=true;
    lane.warm=false;
    try{
      await chrome.alarms.clear('dictate-spare-idle');
      await isolateBackend(tab.id);
      ownedBackendTabs.delete(tab.id);
      warmTab=null;
      if(closeTab)await chrome.tabs.remove(tab.id).catch(()=>{});
      else return {tab,st};
    }finally{
      busy=false;
      host.ended(lane);
    }
  }

  function disconnected(){
    if(activeSession?.mic && ['starting','waiting','transcribing'].includes(activeSession.phase))requestCancel();
    else if(!busy)session().then(s=>{
      if(!busy && s?.mic && s.phase==='recording')return run('cancel');
    }).catch(()=>{});
  }

  chrome.alarms.onAlarm.addListener(async alarm=>{
    if(number===2 && alarm.name==='dictate-spare-idle')return expire();
    if(!alarm.name.startsWith('dictation-watchdog-'))return;
    const s=await session();
    if(s?.phase==='recording' && alarm.name===watchdog(s.id))return autoFinish(s.id);
  });
  const lane={number,run,session,bindDesktopEditor,editorHint,backendBinding,rememberBackend,
    settings,page,badge,publishStatus,openBackend,pendingDiscard,requestCancel,disconnected,
    close,prepare,armExpiry,expire,releaseIdle,warm:false,owner:null,id:()=>warmTab,busy:()=>busy,
    forget:ref=>target(ref,'forget',ref.id).catch(()=>{})};
  return lane;
}
