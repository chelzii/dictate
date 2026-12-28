import {CHATGPT_URL} from './connection.js';
import {pause} from './timing.js';

// A fresh id per service-worker lifetime; the page script re-injects itself when it differs.
export const BUILD=crypto.randomUUID();
export const onChatGPT=url=>/^https:\/\/chatgpt\.com(?:\/|$)/.test(url || '');
export function idleEditor(st){
  return st?.start && !st.finish && !st.cancel && !st.retry && st.text?.trim()==='';
}
async function injectPage(tabId){
  await chrome.scripting.executeScript({target:{tabId},func:build=>{globalThis.__backgroundDictationBuild=build;},args:[BUILD]});
  await chrome.scripting.executeScript({target:{tabId},files:['content/chatgpt-page.js']});
}
// Bind clicks and deletion to the document captured at the start of the recording.
export async function page(ref,method,...args){
  const tabId=ref.backendTabId ?? ref;
  const documentId=ref.backendDocumentId ?? ref.documentId;
  const target=documentId?{tabId,documentIds:[documentId]}:{tabId};
  for(let attempt=0;;attempt++){
    const result=await chrome.scripting.executeScript({target,func:async(build,method,args)=>{
      try {const api=globalThis.__backgroundDictationPage;if(api?.build!==build)return {stale:true};return {ok:true,value:await api[method](...args)};}catch(e){return {ok:false,error:e.message};}
    },args:[BUILD,method,args]});
    const r=result[0]?.result;
    // Inject only when missing or outdated, instead of on every call.
    if(r?.stale && !attempt){await injectPage(tabId);continue;}
    if(!r?.ok)throw Error(r?.error || (r?.stale?'听写页面脚本未就绪。':'无法读取 ChatGPT 页面。'));
    if(['state','waitChange'].includes(method) && r.value && !r.value.disposed)r.value.documentId=result[0].documentId;
    return r.value;
  }
}
export const signature=st=>JSON.stringify([st.text,st.start,st.finish,st.cancel,st.retry,st.userEdits]);
// Next page state that differs from `st`, or null if nothing changed within `ms`.
// The page pushes changes via MutationObserver; the local timer bounds the wait
// because timers inside a hidden tab may be throttled.
export async function nextState(tabId,selectors,st,ms){
  const changed=await Promise.race([page(tabId,'waitChange',signature(st),selectors,1000).catch(()=>null),pause(ms).then(()=>null)]);
  if(changed?.error)throw Error(changed.error);
  const now=changed && !changed.disposed?changed:await page(tabId,'state',selectors);
  return now.documentId===st.documentId && signature(now)===signature(st)?null:now;
}
// Chrome started in the background by the daemon has no window yet; a minimized,
// unfocused window keeps the user's input window focused.
export async function createBackendTab(){
  const windows=await chrome.windows.getAll({windowTypes:['normal']});
  if(windows.length)return chrome.tabs.create({url:CHATGPT_URL,active:false});
  const created=await chrome.windows.create({url:CHATGPT_URL,focused:false,state:'minimized'});
  return created.tabs[0];
}


// Keep ownership and stored page references scoped to one transcription lane.
export function createBackend({number,host,state,local,ownedBackendTabs,settings,onWarm}){
  // Session storage is cleared on an extension reload. Keep only an idle page's
  // identifiers, never a URL, draft, recording or transcript. A tab id alone can
  // point at another document after navigation or a browser restart.
  async function rememberBackend(tabId,documentId){
    if(!tabId || !documentId || host.closing)return;
    if((await state.get('backendTabId')).backendTabId!==tabId)return;
    await local.set({idleBackend:{tabId,documentId,at:Date.now(),owned:ownedBackendTabs.has(tabId)}});
    await rememberOwned(tabId,documentId);
    onWarm(tabId);
  }
  // Keep only the identities of recent, extension-created documents. A URL alone
  // never authorizes us to repurpose a personal ChatGPT tab.
  async function rememberOwned(tabId,documentId){
    if(number===2 || !ownedBackendTabs.has(tabId) || !documentId || host.closing)return;
    const {dictationPages=[]}=await local.get('dictationPages');
    if(dictationPages[0]?.documentId===documentId)return;
    await local.set({dictationPages:[{tabId,documentId},
      ...dictationPages.filter(p=>p.tabId!==tabId)].slice(0,5)});
  }
  async function findStandby(selectors,exclude){
    if(number===2)return;
    const {dictationPages=[]}=await local.get('dictationPages');
    const {discardJob}=await state.get('discardJob');
    for(const {tabId,documentId} of dictationPages){
      if(tabId===exclude || tabId===discardJob?.backendTabId || tabId===host.spareId())continue;
      const tab=await chrome.tabs.get(tabId).catch(()=>null);
      if(!tab || tab.active || tab.frozen || tab.discarded || tab.pendingUrl || tab.url!==CHATGPT_URL)continue;
      const st=await page({backendTabId:tabId,documentId},'state',selectors).catch(()=>null);
      if(st?.documentId!==documentId || st.visibility!=='hidden' || !idleEditor(st) || st.userEdits)continue;
      return {tab,st};
    }
    // A still-warm spare can replace a lost primary without opening a third tab.
    return host.takeSpare();
  }
  async function bindOwned(tabId){
    ownedBackendTabs.add(tabId);
    await state.set({backendTabId:tabId,ownedBackendId:tabId});
  }
  async function backendBinding(t){
    const {backendTabId,ownedBackendId}=await state.get(['backendTabId','ownedBackendId']);
    if(backendTabId){
      if(ownedBackendId===backendTabId)
        ownedBackendTabs.add(backendTabId);
      return backendTabId;
    }
    const {idleBackend:saved}=await local.get('idleBackend');
    if(!saved?.documentId)return;
    const {tabId,documentId}=saved;
    const tab=await chrome.tabs.get(tabId).catch(()=>null);
    if(tab && !tab.frozen && !tab.discarded && onChatGPT(tab.url)){
      const st=await page({backendTabId:tabId,documentId},'state',(await settings()).selectors).catch(()=>null);
      if(st?.documentId===documentId && st.start && !st.finish && !st.cancel && !st.retry && st.text?.trim()===''){
        if(saved.owned)ownedBackendTabs.add(tabId);
        await state.set({backendTabId:tabId,ownedBackendId:saved.owned?tabId:null});
        if(t)t.pageReason='restored';
        return tabId;
      }
    }
    await local.remove('idleBackend');
  }
  async function isolateBackend(tabId){
    const {backendTabId}=await state.get('backendTabId');
    if(backendTabId!==tabId)return;
    onWarm(null);
    await Promise.all([state.remove(['backendTabId','pendingDraftCleanup','ownedBackendId']),
      local.remove('idleBackend')]);
    await chrome.tabs.update(tabId,{autoDiscardable:true}).catch(()=>{});
  }
  // Leave a late result or a user draft available in its original tab.
  async function closeUnusedPage(tabId,documentId,userEdits){
    if(!ownedBackendTabs.has(tabId))return;
    const tab=await chrome.tabs.get(tabId).catch(()=>null);
    if(!tab || tab.active || (await state.get('backendTabId')).backendTabId===tabId)return;
    const st=await page({backendTabId:tabId,backendDocumentId:documentId},'state',(await settings()).selectors).catch(()=>null);
    if(st?.start && !st.finish && !st.cancel && !st.retry && st.userEdits===userEdits && st.text?.trim()==='')
      await chrome.tabs.remove(tabId).catch(()=>{});
  }
  return {rememberBackend,rememberOwned,findStandby,bindOwned,backendBinding,isolateBackend,closeUnusedPage};
}
