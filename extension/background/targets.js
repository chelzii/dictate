import {onChatGPT} from './backend.js';
import {mark,pause} from './timing.js';

// Bind an editor at key-down, before backend loading or clearing can change the active tab.
export async function captureEditor(s,tabId){
  const results=await chrome.scripting.executeScript({target:{tabId,allFrames:true},files:['content/target.js']});
  const documents=results.map(r=>r.documentId).filter(Boolean);
  if(!documents.length)throw Error('无法取得目标文档标识。');
  const candidates=await chrome.scripting.executeScript({target:{tabId,documentIds:documents},
    func:token=>{
      const api=globalThis.__backgroundDictationTarget;
      if(!api?.focused())return null;
      try{return api.capture(token);}catch(e){return {error:e.message};}
    },args:[s.id]});
  const focused=candidates.filter(r=>r.result);
  if(focused.length!==1)throw Error('无法访问当前输入文档，跨域 iframe 需要相应站点权限。');
  if(focused[0].result.error)throw Error(focused[0].result.error);
  Object.assign(s,{targetTabId:tabId,targetDocumentId:focused[0].documentId,editorKey:focused[0].result.editorKey});
}
export async function target(s,method,...args){
  if(!s.targetDocumentId)return;
  const result=await chrome.scripting.executeScript({target:{tabId:s.targetTabId,documentIds:[s.targetDocumentId]},func:async(method,args)=>{
    try{const api=globalThis.__backgroundDictationTarget;if(!api)throw Error('原网页已刷新。');return {ok:true,value:await api[method](...args)};}catch(e){return {ok:false,error:e.message};}
  },args:[method,args]});
  if(!result[0]?.result?.ok)throw Error(result[0]?.result?.error || '原输入页面已失效。');
  return result[0].result.value;
}
export async function insertVerified(s,text){
  s.t.delivery='web-rejected';
  await target(s,'insert',s.id,text);
  mark(s,'written');
  // Time this in the worker. Background tabs can throttle their own timers.
  await pause(160);
  s.t.delivery='web-not-retained';
  if(!await target(s,'verify',s.id))
    throw Error('网页未保留插入结果，请核对原框，文字已保留。');
  s.t.delivery='web-verified';
}
export async function bindDesktopEditor(desktopTarget,id){
  const ref={id};
  if(desktopTarget.copyOnly)return {...ref,editorKey:'clipboard'};
  if(desktopTarget.nativeEditor)return {...ref,editorKey:'desktop:'+desktopTarget.editorKey};
  if(desktopTarget.lateBind)return ref;
  // Native F9 doesn't grant activeTab. Sites without access require manual insertion.
  const win=await chrome.windows.getLastFocused().catch(()=>null);
  if(win?.focused){
    const [tab]=await chrome.tabs.query({windowId:win.id,active:true}).catch(()=>[]);
    ref.desktopTabId=tab?.id;
    if(tab?.id){
      if(onChatGPT(tab.url)){
        const ids=await chrome.storage.session.get(['backendTabId','spare.backendTabId']);
        if(Object.values(ids).includes(tab.id))throw Error('请在专用听写页以外的输入框中使用快捷键。');
      }
      try{await captureEditor(ref,tab.id);}
      catch(e){ref.editorIssue=!tab.url?'access':/焦点|输入文档/.test(e.message)?'focus':'editor';}
    }
  }
  if(!ref.desktopTabId)ref.editorIssue='focus';
  return ref;
}

export function editorHint(s){
  if(s.targetDocumentId)return '已记住输入位置，可点击别处或切换标签页';
  if(s.editorIssue==='access')return '本站未授权，转写后请选好输入框按 F8';
  if((s.editorIssue || s.desktopTabId) && !s.copyOnly)return '未绑定输入框，转写后请选好输入框按 F8';
}
