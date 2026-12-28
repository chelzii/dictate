import {page} from './backend.js';
import {mark,pause,OPENED_GRACE_MS} from './timing.js';

// Select just this session's virtual source for the dedicated page's next audio request.
// Chrome still handles getUserMedia permissions. No other tab or system default is changed.
export async function routeMic(s,action,expires=0){
  const target={tabId:s.backendTabId,documentIds:[s.backendDocumentId]};
  const [result]=await chrome.scripting.executeScript({target,world:'MAIN',args:[s.mic,action,expires],
    func:async(name,action,expires)=>{
      const media=navigator.mediaDevices;
      const key='__dictateMic';
      const route=media[key];
      if(action==='check')return route?.name===name && route.selected;
      if(action==='status')return route?.name===name?route.status:'expired';
      if(action==='release' || action==='abort'){
        if(route?.name!==name)return false;
        route.cancelled=action==='abort';
        if(route.cancelled)route.stream?.getTracks().forEach(track=>track.stop());
        // A delayed request must not open the physical microphone after F8.
        if(!route.cancelled || route.selected)route.restore();
        delete media[key];
        return route.selected;
      }
      // Register before awaiting enumeration. A concurrent F8 invalidates this token.
      route?.restore();
      const original=media.getUserMedia;
      const selected={name,selected:false,status:'not-requested',restore(){
        if(media.getUserMedia===capture)media.getUserMedia=original;
      }};
      async function capture(options){
        if(!options?.audio || options.video)return original.call(this,options);
        selected.restore();
        if(selected.cancelled)throw new DOMException('已取消听写','AbortError');
        const audio={...options.audio,deviceId:{exact:device.deviceId}};
        delete audio.groupId;
        selected.status='requested';
        let stream;
        try{stream=await original.call(this,{...options,audio});}
        catch(e){
          selected.status=e.name==='NotAllowedError'?'denied':'device-error';
          throw e;
        }
        selected.stream=stream;
        selected.status='opened';
        selected.selected=stream.getAudioTracks()[0]?.getSettings().deviceId===device.deviceId;
        if(!selected.selected || selected.cancelled){
          stream.getTracks().forEach(track=>track.stop());
          throw Error('录音设备与本次听写不匹配');
        }
        return stream;
      }
      media[key]=selected;
      const device=(await media.enumerateDevices()).find(d=>d.kind==='audioinput' && d.label===name);
      if(media[key]!==selected)return false;
      if(!device || Date.now()>=expires){delete media[key];return false;}
      media.getUserMedia=capture;
      setTimeout(()=>{
        selected.restore();
        if(media[key]===selected)delete media[key];
      },13000);
      return true;
    }});
  return result?.result;
}

const START_TIMEOUT='听写页未确认开始录音。';
function startFailure(startFailure,message,micState){
  return Object.assign(Error(message),{startFailure,micState});
}
export async function startCapture(s,config,{local,save,checkCancelled,waitFor,cancelSignal}){
  checkCancelled();
  if(s.mic){
    const discovery=s.t.startRecovery?4000:2000;
    const until=Date.now()+discovery;
    while(!await Promise.race([routeMic(s,'prepare',until),pause(discovery),cancelSignal])){
      checkCancelled();
      if(Date.now()>=until)throw startFailure('discovery','网页看不到临时麦克风。','device-error');
      await pause(50);
    }
  }
  checkCancelled();
  // Do not let a lost binding make an unfinished document eligible as a spare.
  const {dictationPages=[]}=await local.get('dictationPages');
  if(dictationPages.some(p=>p.tabId===s.backendTabId))
    await local.set({dictationPages:dictationPages.filter(p=>p.tabId!==s.backendTabId)});
  await local.remove('idleBackend');
  checkCancelled();
  s.clickedStart=true;
  await page(s,'click','start',config.selectors,s.backendUserEdits);
  if(!s.t.startClick)mark(s,'startClick');
  await save(s);
  const early=s.mic && s.desktopId && !s.t.startRecovery;
  const firstCheck=early?OPENED_GRACE_MS:12000;
  const started=st=>{
    s.t.startState={start:st.start,finish:st.finish,cancel:st.cancel,editor:st.text!==null,visibility:st.visibility};
    return st.finish || st.cancel;
  };
  try{
    await waitFor(s,config.selectors,started,firstCheck,START_TIMEOUT,{starting:true});
  }catch(e){
    if(!early || e.message!==START_TIMEOUT)throw e;
    checkCancelled();
    const state=await routeMic(s,'status').catch(()=>'unknown');
    if(state==='denied' || state==='device-error' ||
       (state==='opened' && s.t.startState.start && s.t.startState.visibility==='hidden'))
      throw startFailure('unconfirmed',START_TIMEOUT,state);
    // Permission requests and slow startup UIs can legitimately need longer.
    try{await waitFor(s,config.selectors,started,6000-firstCheck,START_TIMEOUT);}
    catch(late){
      if(late.message!==START_TIMEOUT)throw late;
      throw startFailure('unconfirmed',START_TIMEOUT);
    }
  }
  if(s.mic){
    // Some page versions display the stop button before the microphone promise resolves.
    const until=Date.now()+2000;
    while(!await routeMic(s,'check')){
      checkCancelled();
      if(Date.now()>=until)throw startFailure('device-mismatch','网页未使用本次录音设备。');
      await pause(40);
    }
    await routeMic(s,'release');
  }
  checkCancelled();
  if(!s.t.recording)mark(s,'recording');
}
