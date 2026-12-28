import {connection,confirmed} from './connection.js';
import {page,nextState,signature} from './backend.js';
import {mark,pause,EMPTY_MS,STABLE_MS,TRANSCRIBE_TIMEOUT_MS,STALL_MS,OUTAGE_MS,
        PREVIEW_MS,READY_STABLE_MS} from './timing.js';

// Only this step can approve transcript delivery. Retry, delay and partial
// text all refer to the document that accepted this recording.
export async function awaitTranscript(s,selectors,{host,state,checkCancelled,cancelSignal,isCancelled,networkNotice,waitOnline}){
  const ready=st=>st.start && !st.finish && !st.cancel && !st.retry && (st.text || '').trim();
  const timeout='转写等待超时。请查看原听写页，若已有文字，可手动复制。';
  const input=s.t.inputAudio;
  const hint={
    muted:'麦克风已静音，请检查系统输入。',
    lowVolume:`麦克风输入仅 ${input?.volumePct}%，请调高后重试。`,
    silent:'本机几乎没有收到声音，请检查输入设备。',
    quiet:'本机收音偏小，请靠近麦克风再试。',
    hot:'输入多次接近满幅，请稍远离麦克风。',
    short:'录音过短，请再说一次。',
    ok:'本机收到了声音。'
  }[input?.issue];
  const empty='网页未返回文字。'+(hint || '请检查原听写页和麦克风，下次 F9 将换页重试。');
  // Hidden pages can defer a pending update even after the button looks idle.
  const emptyGrace=['ok','quiet','hot'].includes(input?.issue)?3000:EMPTY_MS;
  let deadline=Date.now()+TRANSCRIBE_TIMEOUT_MS;
  // Page states after stopping, for the timing log: [ms, start, finish, cancel, text length].
  const trace=s.t.trace=[];let last='';
  // An empty idle page does not tell us whether the microphone or the service failed.
  let emptySince=0,lastText,lastTextChangedAt=Date.now(),previewed=false;
  const nothing=st=>st.start && !st.finish && !st.cancel && !(st.text || '').trim();
  const observe=st=>{
    if(st.userEdits!==s.backendUserEdits){
      delete s.partial;
      throw Error('原听写页已被编辑，已保留草稿，未自动粘贴。');
    }
    if(st.text?.trim())s.partial=st.text;
    if(st.text?.trim() && !s.t.firstText){
      mark(s,'firstText');
      if(!st.start && !isCancelled()){
        try{host.port?.postMessage({type:'progress',sessionId:s.desktopId,detail:'已收到文字，正在整理…'});}catch{}
      }
    }
    if(st.text!==lastText){lastText=st.text;lastTextChangedAt=Date.now();previewed=false;}
    // The live draft can precede the final sentence. Let the user review it
    // while still waiting for confirmation. It never enters the insert path.
    if(!previewed && s.desktopId && st.text?.trim() && !st.start && !st.cancel && !st.finish &&
       !st.retry && Date.now()-lastTextChangedAt>=PREVIEW_MS){
      previewed=true;
      try{host.port?.postMessage({type:'preview',sessionId:s.desktopId,text:st.text});}catch{}
    }
    const sig=signature(st);if(sig!==last && trace.length<12){last=sig;trace.push([Date.now()-s.t.finishClick,+st.start,+st.finish,+st.cancel,(st.text || '').length]);}
    emptySince=nothing(st)?emptySince || Date.now():0;
  };
  // A network outage has a separate, bounded budget. An unchanged editor is
  // never enough to infer completion or authorize another audio submission.
  const awaitResult=async(initial)=>{
    let st=initial || await page(s,'state',selectors);
    let pausedAt=0,waited=s.t.networkWaitMs || 0;
    for(;;){
      checkCancelled();
      observe(st);
      const now=Date.now();
      const complete=ready(st);
      const retry=st.retry && !st.finish;
      const blank=!!emptySince && now-emptySince>=emptyGrace;
      const link=complete?'online':connection(pausedAt>0 || retry || blank || now-lastTextChangedAt>=STALL_MS);
      if(link==='offline' || link==='unreachable'){
        if(!pausedAt){
          pausedAt=now;
          s.t.networkIssue=link;
          await networkNotice(s,'连接中断，已保留录音，正在原页等待恢复',true);
        }
        s.t.networkWaitMs=waited+now-pausedAt;
        if(s.t.networkWaitMs>=OUTAGE_MS)throw Error('等待 ChatGPT 连接恢复超时。');
      }else if(link==='online'){
        if(pausedAt){
          waited+=now-pausedAt;
          s.t.networkWaitMs=waited;
          deadline+=now-pausedAt;
          pausedAt=emptySince=0;
          if(!complete)await networkNotice(s,'连接已恢复，正在核对原页结果…');
        }
        if(complete || retry || (blank && emptySince>0))return st;
        if(now>=deadline)throw Error(timeout);
      }
      const next=await Promise.race([nextState(s,selectors,st,pausedAt?1000:400),cancelSignal]);
      if(next)st=next;
    }
  };
  let st=await awaitResult();
  let attempts=0;
  while(!ready(st)){
    checkCancelled();
    if(st.retry && st.text?.trim())throw Error('听写页同时有文字和重试提示，请核对结果。');
    if(!st.retry)throw Error(empty);
    const attempt=++attempts;
    if(attempt>3)throw Error('听写页重试后仍未成功，请检查网络。');
    await networkNotice(s,'转写失败，正在原页重试（'+attempt+'/3）…');
    await Promise.race([pause([800,2500,6000][attempt-1]),cancelSignal]);
    checkCancelled();
    await waitOnline(s,Date.now()+OUTAGE_MS);
    checkCancelled();
    if(await page(s,'click','retry',selectors,s.backendUserEdits)){
      s.t.webRetries=(s.t.webRetries || 0)+1;
      await networkNotice(s,'正在等待网页返回文字…');
    }
    emptySince=0;
    deadline=Date.now()+TRANSCRIBE_TIMEOUT_MS;
    st=await awaitResult();
  }
  confirmed();
  mark(s,'text');
  let readySince=Date.now();
  deadline=Math.max(deadline,readySince+STABLE_MS+READY_STABLE_MS);
  // An immediate continuation of the last result can be a late edit from that recording.
  // Give only this candidate extra time. A fresh edit returns to the normal stability window.
  let possibleTail;
  if(s.t.text-s.t.finishClick<STABLE_MS){
    const {lastResult,lastResultAt}=await state.get(['lastResult','lastResultAt']);
    if(lastResult && Date.now()-lastResultAt<10000 && st.text!==lastResult && st.text.startsWith(lastResult))
      possibleTail=st.text;
  }
  for(;;){
    if(isCancelled())throw Error('听写已取消。');
    if(Date.now()>=deadline)throw Error(timeout);
    const stableMs=st.text===possibleTail?EMPTY_MS:STABLE_MS;
    const waitMs=Math.max(READY_STABLE_MS-(Date.now()-readySince),stableMs-(Date.now()-lastTextChangedAt),1);
    const next=await nextState(s,selectors,st,Math.min(waitMs,deadline-Date.now()));
    if(!next){if(Date.now()>=deadline)throw Error(timeout);break;}
    st=await awaitResult(next);
    if(!ready(st))throw Error(empty);
    readySince=Date.now();
  }
  if(st.text===possibleTail)throw Error('听写页疑似补写了上一段，已保留原文，请检查听写页。');
  return st;
}
