import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {mkdtemp,readFile,writeFile,copyFile,rm,readdir,cp} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import http from 'node:http';
const root=fileURLToPath(new URL('../../extension/',import.meta.url));
const temp=await mkdtemp(join(tmpdir(),'dictation-extension-test-'));
const profile=join(temp,'profile');const extension=join(temp,'extension');
const {mkdir}=await import('node:fs/promises');await mkdir(extension);
await cp(root,extension,{recursive:true});
const manifest=JSON.parse(await readFile(join(extension,'manifest.json'),'utf8'));
manifest.host_permissions.push('http://127.0.0.1/*','http://localhost/*'); // Test harness only; release uses activeTab.
await writeFile(join(extension,'manifest.json'),JSON.stringify(manifest));
const testHooks=`
globalThis.__queue=queue;globalThis.__dispatch=dispatch;globalThis.__testRun=run;
globalThis.__testBinding=backendBinding;
globalThis.__sleep=sleepDictation;
globalThis.deliveries=[];
globalThis.routeChecks=[];
globalThis.testRoute=200;
// Keep the synthetic service fully local, even when the OS says it is online.
globalThis.fetch=async (url,opts)=>{
  routeChecks.push([url,opts.method,opts.credentials,opts.body===undefined,opts.cache]);
  if(testRoute==='timeout')return new Promise((_,reject)=>opts.signal.addEventListener('abort',()=>reject(opts.signal.reason)));
  if(!testRoute)throw new TypeError('network unavailable');
  return new Response(null,{status:testRoute});
};
globalThis.__mockDesktop=()=>{
  clearTimeout(reconnectTimer);
  nativePort={postMessage(m){
    if(m.type==='replay-audio' || m.type==='renew-audio'){
      if(m.type==='renew-audio')globalThis.renewed=(globalThis.renewed||0)+1;
      const p=nativePending.get(m.requestId);
      clearTimeout(p.timeout);
      nativePending.delete(m.requestId);
      p.resolve({ok:true,mic:globalThis.testReplayLabel});
      return;
    }
    if(m.type==='preview'){globalThis.testPreview={id:m.sessionId,length:m.text.length};return;}
    if(!['insert','history','retain'].includes(m.type))return;
    deliveries.push(m);
    if(m.type==='insert'){
      const p=nativePending.get(m.requestId);
      clearTimeout(p.timeout);
      nativePending.delete(m.requestId);
      p.resolve({ok:!!m.target || m.web,error:m.target || m.web?undefined:'输入焦点已改变'});
    }
  }};
};`;
// Shorten the stalled-page deadline only in the two timeout fixtures.
const connectionFile=join(extension,'background/connection.js');
await writeFile(connectionFile,(await readFile(connectionFile,'utf8'))
  .replace('const PROBE_TIMEOUT_MS=4000;', 'const PROBE_TIMEOUT_MS=300;'));
const laneFile=join(extension,'background/lane.js');
const laneCode=await readFile(laneFile,'utf8');
await writeFile(laneFile,laneCode
  .replace('const STALL_MS=6000;', 'const STALL_MS=500;')
  .replace('const OUTAGE_MS=', 'let OUTAGE_MS=')
  .replace('const PREVIEW_MS=8000;', 'const PREVIEW_MS=200;').replace('const TRANSCRIBE_TIMEOUT_MS=', 'let TRANSCRIBE_TIMEOUT_MS=')+
  '\nglobalThis.setDeadline=ms=>TRANSCRIBE_TIMEOUT_MS=ms;globalThis.testOutage=ms=>OUTAGE_MS=ms;');
const background=await readFile(join(extension,'background/index.js'),'utf8');
await writeFile(join(extension,'background/index.js'),background+'\n'+testHooks);
const mock=`<!doctype html><meta charset="utf-8"><form><div role="textbox" contenteditable="true" data-composer-markdown><p><br></p></div><button type="button" id="start" aria-label="听写"></button><button type="button" id="finish" aria-label="停止听写" hidden></button><button type="button" id="cancel" aria-label="取消听写" hidden></button><button type="button" id="transcribeSend" aria-label="转录并发送" hidden></button></form><button type="button" id="send" aria-label="Send prompt">Send</button><script>
window.sent=0;window.recorded=0;window.lastTrusted=false;window.stream=null;
const start=document.querySelector('#start'),finish=document.querySelector('#finish'),cancel=document.querySelector('#cancel');
start.onclick=async e=>{lastTrusted=e.isTrusted;stream=await navigator.mediaDevices.getUserMedia({audio:true});recorded++;start.hidden=true;finish.hidden=false;cancel.hidden=false;transcribeSend.hidden=false;};
function stop(){stream?.getTracks().forEach(t=>t.stop());start.hidden=false;finish.hidden=true;cancel.hidden=true;transcribeSend.hidden=true;}
finish.onclick=()=>{
const editor=document.querySelector('[data-composer-markdown]');
if(window.renderMode==='early'){editor.textContent='今天的工作已经完成。';setTimeout(stop,500);}
else if(window.renderMode==='noResult'){stop();}
else if(window.renderMode==='late'){stop();setTimeout(()=>editor.textContent='今天的工作',20);setTimeout(()=>editor.textContent='今天的工作已经完成。',160);}
else {stop();setTimeout(()=>editor.textContent='今天的工作已经完成。',window.lateMs||200);}
};cancel.onclick=stop;send.onclick=()=>sent++;transcribeSend.onclick=()=>sent++;
</script>`;
const server=http.createServer(async(req,res)=>{res.setHeader('Content-Type','text/html; charset=utf-8');if(req.url.startsWith('/frame'))return res.end('<!doctype html><input id=frameTarget value=框><textarea id=frameArea></textarea>');
if(req.url.startsWith('/iframes'))return res.end('<!doctype html><input id=mainTarget value=主><iframe src="/frame"></iframe><iframe src="http://localhost:'+server.address().port+'/frame"></iframe>');
res.end('<!doctype html><meta charset="utf-8"><input id="target" value="开头结尾"><textarea id="area"></textarea><div id="editable" contenteditable="true">原文</div>');});
await new Promise(r=>server.listen(0,'127.0.0.1',r));
// Reloading an unpacked extension requires developer mode in this disposable profile.
await mkdir(join(profile,'Default'),{recursive:true});
await writeFile(join(profile,'Default','Preferences'),JSON.stringify({extensions:{ui:{developer_mode:true}}}));
const chrome=spawn('google-chrome',['--headless=new','--no-first-run','--no-default-browser-check','--disable-background-timer-throttling','--enable-unsafe-extension-debugging','--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream','--remote-debugging-port=0','--user-data-dir='+profile,'about:blank'],{stdio:['ignore','ignore','pipe']});
let stderr='';chrome.stderr.on('data',b=>stderr+=b);
const pause=ms=>new Promise(r=>setTimeout(r,ms));const sockets=[];
async function connect(url){const ws=new WebSocket(url);await new Promise((r,j)=>{ws.onopen=r;ws.onerror=j;});let id=0;const pending=new Map();const listeners=new Map();ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.id){const p=pending.get(m.id);if(p){pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}}else for(const fn of listeners.get(m.method)||[])fn(m.params,m.sessionId);};sockets.push(ws);return {close:()=>ws.close(),call:(method,params={},sessionId)=>new Promise((resolve,reject)=>{const n=++id;pending.set(n,{resolve,reject});ws.send(JSON.stringify({id:n,method,params,...(sessionId?{sessionId}:{})}));}),on:(name,fn)=>listeners.set(name,[...(listeners.get(name)||[]),fn])};}
async function evaluate(c,expression){const r=await c.call('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;}
try{
// Cold GitHub runners can take longer than a local browser to initialize a new profile.
let port;
const startupDeadline=Date.now()+45000;
while(Date.now()<startupDeadline){
  if(chrome.exitCode!==null || chrome.signalCode)throw Error('Chrome exited during startup: '+stderr.slice(-1000));
  const active=await readFile(join(profile,'DevToolsActivePort'),'utf8').catch(e=>{
    if(e.code!=='ENOENT')throw e;
    return '';
  });
  if(/^\d+\n/.test(active)){
    port=active.split('\n')[0];
    break;
  }
  await pause(100);
}
assert(port,'Chrome startup timed out: '+stderr.slice(-1000));
const endpoint='http://127.0.0.1:'+port;
const version=await (await fetch(endpoint+'/json/version')).json();const browser=await connect(version.webSocketDebuggerUrl);
const {id:extensionId}=await browser.call('Extensions.loadUnpacked',{path:extension});
async function tab(url){const t=await(await fetch(endpoint+'/json/new?'+encodeURIComponent(url),{method:'PUT'})).json();return {id:t.id,cdp:await connect(t.webSocketDebuggerUrl)};}
const backend=await tab('about:blank');
let failedLoads=0;
backend.cdp.on('Fetch.requestPaused',p=>{
  if(failedLoads>0){
    failedLoads--;
    return backend.cdp.call('Fetch.failRequest',{requestId:p.requestId,errorReason:'InternetDisconnected'});
  }
  backend.cdp.call('Fetch.fulfillRequest',{requestId:p.requestId,responseCode:200,responseHeaders:[{name:'Content-Type',value:'text/html; charset=utf-8'}],body:Buffer.from(mock).toString('base64')}).catch(()=>{});});
await backend.cdp.call('Fetch.enable',{patterns:[{urlPattern:'https://chatgpt.com/*',resourceType:'Document'}]});await backend.cdp.call('Page.navigate',{url:'https://chatgpt.com/'});await pause(300);
await tab('chrome-extension://'+extensionId+'/popup/popup.html');
let worker;for(let i=0;i<40;i++){const ts=(await browser.call('Target.getTargets')).targetInfos;const t=ts.find(t=>t.type==='service_worker' && t.url.includes(extensionId));if(t){worker=await connect('ws://127.0.0.1:'+port+'/devtools/page/'+t.targetId);break;}await pause(100);}assert(worker,'Extension service worker running');
const backendId=await evaluate(worker,"(async()=>{const t=await chrome.tabs.query({url:'https://chatgpt.com/*'});await chrome.storage.session.set({backendTabId:t[0].id});return t[0].id;})()");
const foreground=await tab('http://127.0.0.1:'+server.address().port+'/');
await foreground.cdp.call('Emulation.setFocusEmulationEnabled',{enabled:true}); // Stable headless window focus; frame focus still follows the active editor.
await pause(200);await foreground.cdp.call('Page.bringToFront');
const targetId=await evaluate(worker,"(async()=>{const t=await chrome.tabs.query({active:true,lastFocusedWindow:true});return t[0].id;})()");
const invoke=async action=>{await foreground.cdp.call('Page.bringToFront');return evaluate(worker,`__testRun(${JSON.stringify(action)},{id:${targetId}})`);};
const state=()=>evaluate(worker,"chrome.storage.session.get(null)");
async function overrideEditing(tabId,disabled){return evaluate(worker,`chrome.scripting.executeScript({target:{tabId:${tabId}},func:disabled=>{if(disabled){globalThis.testOriginalExec=document.execCommand;document.execCommand=()=>false;}else document.execCommand=globalThis.testOriginalExec;},args:[${disabled}]})`);}

await evaluate(foreground.cdp,"target.focus();target.setSelectionRange(2,2)");
const startResult=await invoke('toggle');assert.equal(startResult.ok,true,'start: '+JSON.stringify(startResult));
assert.equal((await state()).dictationSession.phase,'recording');
assert.equal(await evaluate(backend.cdp,'lastTrusted'),false,'DOM background click');
assert.equal((await invoke('toggle')).ok,true,'finish');
assert.equal(await evaluate(foreground.cdp,'target.value'),'开头今天的工作已经完成。结尾','insert at caret');
assert.equal(await evaluate(backend.cdp,'sent'),0,'never sent a chat message');
assert.equal(await evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').textContent"),'','draft cleared');
assert.equal((await state()).dictationSession,undefined,'session cleaned');
assert.equal(await evaluate(worker,'(async()=>{return (await chrome.tabs.query({active:true,lastFocusedWindow:true}))[0].id;})()'),targetId,'foreground tab unchanged');
console.log('PASS background start/finish, DOM click, insertion, no chat send, cleanup, no foreground switch');
await foreground.cdp.call('Page.bringToFront');await evaluate(foreground.cdp,'target.focus()');
await foreground.cdp.call('Input.dispatchKeyEvent',{type:'rawKeyDown',key:'z',code:'KeyZ',windowsVirtualKeyCode:90,modifiers:2});
await foreground.cdp.call('Input.dispatchKeyEvent',{type:'keyUp',key:'z',code:'KeyZ',windowsVirtualKeyCode:90,modifiers:2});
assert.equal(await evaluate(foreground.cdp,'target.value'),'开头结尾','native Ctrl+Z restores pre-dictation value');
console.log('PASS actual Ctrl+Z undoes input insertion');

// Actually reload the unpacked extension. session is gone, the clean document is still open.
const oldWorker=(await browser.call('Target.getTargets')).targetInfos.find(t=>t.type==='service_worker' && t.url.includes(extensionId));
const reloader=await tab('chrome-extension://'+extensionId+'/popup/popup.html');
await pause(220);
worker.close();
await evaluate(reloader.cdp,'setTimeout(()=>chrome.runtime.reload(),50);true');
await pause(650);
await tab('chrome-extension://'+extensionId+'/popup/popup.html');
await pause(200);
let replacement;
for(let n=0;n<60;n++){
  const info=(await browser.call('Target.getTargets')).targetInfos.find(t=>t.type==='service_worker' && t.url.includes(extensionId) && t.targetId!==oldWorker.targetId);
  if(info){
    const c=await connect('ws://127.0.0.1:'+port+'/devtools/page/'+info.targetId);
    if(await evaluate(c,'!!globalThis.__testRun')){replacement=c;break;}
  }
  await pause(100);
}
assert(replacement,'worker relaunched');
worker=replacement;
assert.equal((await state()).backendTabId,undefined);
await evaluate(foreground.cdp,'target.focus()');
assert((await invoke('toggle')).ok);
assert.equal((await state()).backendTabId,backendId);
assert.equal((await state()).dictationSession.t.pageReason,'restored');
assert.equal(await evaluate(worker,'chrome.tabs.query({url:"https://chatgpt.com/*"}).then(t=>t.length)'),1);
await invoke('cancel');
console.log('PASS extension reload restores the exact idle document without creating a duplicate');

await evaluate(worker,'globalThis.originalClock=Date.now;Date.now=()=>originalClock()+6*60*60*1000');
assert((await invoke('toggle')).ok);
assert.equal((await state()).dictationSession.t.pageReason,'reuse');
assert.equal((await state()).backendTabId,backendId);
await invoke('cancel');
await evaluate(worker,'Date.now=originalClock');
console.log('PASS six simulated hours of idle time do not invalidate the ready backend');

await evaluate(foreground.cdp,"target.focus();target.setSelectionRange(0,0)");assert.equal((await invoke('toggle')).ok,true,JSON.stringify(await state()));await evaluate(foreground.cdp,"target.value='用户修改的新文字'");assert.equal((await invoke('toggle')).ok,true,JSON.stringify(await state()));assert.equal(await evaluate(foreground.cdp,'target.value'),'用户修改的新文字');assert.equal((await state()).lastResult,'今天的工作已经完成。');assert.match((await state()).lastStatus,/焦点|内容已改变/);console.log('PASS changed input preserved, transcript available for copying');
await foreground.cdp.call('Page.bringToFront');await evaluate(foreground.cdp,"area.focus();area.setSelectionRange(0,0)");assert.equal((await invoke('toggle')).ok,true,JSON.stringify(await state()));assert.equal((await invoke('cancel')).ok,true);assert.equal(await evaluate(backend.cdp,'stream.getAudioTracks()[0].readyState'),'ended');assert.equal(await evaluate(foreground.cdp,'area.value'),'');console.log('PASS cancel stops recording and does not insert');
await evaluate(foreground.cdp,"editable.focus();const selection=window.getSelection();const range=document.createRange();range.selectNodeContents(editable);range.collapse(false);selection.removeAllRanges();selection.addRange(range)");assert.equal((await invoke('toggle')).ok,true,JSON.stringify(await state()));assert.equal((await invoke('toggle')).ok,true,JSON.stringify(await state()));assert.equal(await evaluate(foreground.cdp,'editable.textContent'),'原文今天的工作已经完成。');console.log('PASS contenteditable insertion');
await evaluate(worker,"chrome.storage.local.set({recordLimitMs:1500})");await evaluate(foreground.cdp,"area.value='';area.focus();area.setSelectionRange(0,0)");assert.equal((await invoke('toggle')).ok,true,JSON.stringify(await state()));for(let i=0;i<50 && (await state()).dictationSession;i++)await pause(100);assert.equal(await evaluate(foreground.cdp,'area.value'),'今天的工作已经完成。','recording limit transcribes instead of discarding');assert.equal((await state()).lastTiming.autoFinish,'limit');await evaluate(worker,"chrome.storage.local.remove('recordLimitMs')");console.log('PASS recording limit auto-finishes and transcribes');
await evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').textContent='个人草稿'");await evaluate(foreground.cdp,'area.focus()');const refused=await invoke('toggle');assert.equal(refused.ok,false);assert.match(refused.error,/草稿/);assert.equal(await evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').textContent"),'个人草稿');console.log('PASS non-empty backend draft refused without overwrite');

// Guarded setter fallback, cancelled events, and application rewrite protection.
await evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').textContent=''");
async function prepareArea(){await foreground.cdp.call('Page.bringToFront');await evaluate(foreground.cdp,"area.value='';area.focus();area.setSelectionRange(0,0)");}
await prepareArea();await overrideEditing(targetId,true);
assert.equal((await invoke('toggle')).ok,true);await invoke('toggle');
assert.equal(await evaluate(foreground.cdp,'area.value'),'今天的工作已经完成。');
await overrideEditing(targetId,false);
console.log('PASS unsupported native editing falls back to setter');
await prepareArea();await evaluate(foreground.cdp,"area.addEventListener('beforeinput',e=>e.preventDefault(),{once:true})");
assert.equal((await invoke('toggle')).ok,true);await invoke('toggle');assert.equal(await evaluate(foreground.cdp,'area.value'),'');
assert.match((await state()).lastStatus,/阻止/);
await prepareArea();await evaluate(foreground.cdp,"area.addEventListener('input',()=>area.value='应用改写',{once:true})");
assert.equal((await invoke('toggle')).ok,true);await invoke('toggle');assert.equal(await evaluate(foreground.cdp,'area.value'),'应用改写');
console.log('PASS cancellation and application rewrites are preserved');
// A real textarea native edit keeps undo and emits one input notification.
await prepareArea();await evaluate(foreground.cdp,"window.inputCount=0;area.oninput=()=>inputCount++");
assert.equal((await invoke('toggle')).ok,true);await invoke('toggle');
assert.equal(await evaluate(foreground.cdp,'inputCount'),1);
await foreground.cdp.call('Page.bringToFront');await evaluate(foreground.cdp,'area.focus()');
await foreground.cdp.call('Input.dispatchKeyEvent',{type:'rawKeyDown',key:'z',code:'KeyZ',windowsVirtualKeyCode:90,modifiers:2});
await foreground.cdp.call('Input.dispatchKeyEvent',{type:'keyUp',key:'z',code:'KeyZ',windowsVirtualKeyCode:90,modifiers:2});
assert.equal(await evaluate(foreground.cdp,'area.value'),'');
console.log('PASS textarea Ctrl+Z and single input notification');
// Blurring the original editor must not re-target the active element.
const front=expr=>evaluate(foreground.cdp,expr);
const phrase='今天的工作已经完成。';
await prepareArea();
await front("area.value='前原文后';area.setSelectionRange(1,3);inputCount=0");
assert((await invoke('toggle')).ok);
const blurFinish=invoke('toggle');
await pause(65);
for(const type of ['mousePressed','mouseReleased'])
  await foreground.cdp.call('Input.dispatchMouseEvent',{type,x:530,y:280,button:'left',clickCount:1});
assert(await front('document.activeElement===document.body'));
await blurFinish;
assert.deepEqual(await front('[area.value,inputCount,document.activeElement===document.body]'),['前'+phrase+'后',1,true]);
console.log('PASS click on page whitespace preserves original range and leaves focus outside');

await prepareArea();
await front("area.value='甲乙';area.setSelectionRange(1,1)");
assert((await invoke('toggle')).ok);
await front("target.value='另一个输入框';target.focus();target.setSelectionRange(1,4)");
await invoke('toggle');
assert.deepEqual(await front('[area.value,target.value,target.selectionStart,target.selectionEnd,document.activeElement===target]'),
  ['甲'+phrase+'乙','另一个输入框',1,4,true]);
console.log('PASS another input retains its focus, text and selection');

await prepareArea();
await front("area.value='01234';area.setSelectionRange(1,1)");
assert((await invoke('toggle')).ok);
await front('area.setSelectionRange(3,4)');
await invoke('toggle');
assert.deepEqual(await front('[area.value,area.value.slice(area.selectionStart,area.selectionEnd)]'),['0'+phrase+'1234','3']);
console.log('PASS moved selection in original textarea is preserved and insertion uses the original caret');

await front(`editable.innerHTML='<p><strong>开头结尾</strong></p>';editable.focus();
  getSelection().collapse(editable.querySelector('strong').firstChild,2);window.richInputs=0;editable.oninput=()=>richInputs++`);
assert((await invoke('toggle')).ok);
await front("target.focus();target.setSelectionRange(2,3)");
await invoke('toggle');
assert.deepEqual(await front('[editable.innerHTML,richInputs,document.activeElement===target,target.selectionStart,target.selectionEnd]'),
  ['<p><strong>开头'+phrase+'结尾</strong></p>',1,true,2,3]);
console.log('PASS blurred rich editor keeps formatting and never steals focus or selection');

for (const mode of ['veto','replace','readonly']){
  await front("editable.innerHTML='<p>原文</p>';editable.focus();getSelection().collapse(editable.firstChild.firstChild,1)");
  assert((await invoke('toggle')).ok);
  await front("target.focus()");
  if(mode==='veto')await front("editable.addEventListener('beforeinput',e=>e.preventDefault(),{once:true})");
  if(mode==='replace')await front("editable.innerHTML='<p>原文</p>'");
  if(mode==='readonly')await front("editable.contentEditable='false'");
  await invoke('toggle');
  assert.deepEqual(await front('[editable.textContent,document.activeElement===target]'),['原文',true]);
  assert.equal((await state()).lastTiming.outcome,'error');
  await front("editable.contentEditable='true'");
}
console.log('PASS cancelled beforeinput, replaced rich nodes and read-only fields preserve the original');

// Keep the full text-quiet window for late chunks; count already observed quiet time.
await prepareArea();await evaluate(backend.cdp,"window.renderMode='late'");
assert.equal((await invoke('toggle')).ok,true);await invoke('toggle');
assert.equal(await evaluate(foreground.cdp,'area.value'),'今天的工作已经完成。');
await prepareArea();await evaluate(backend.cdp,"window.renderMode='early'");
assert.equal((await invoke('toggle')).ok,true);await invoke('toggle');
const earlyTiming=(await state()).lastTiming;
assert(earlyTiming.settleMs<150,'early text avoids a fresh 250ms wait: '+JSON.stringify(earlyTiming));
console.log('PASS late text retained; early text reduces settle time to '+earlyTiming.settleMs+'ms');
await evaluate(backend.cdp,"window.renderMode='normal'");
// Model-aware draft clearing: empty paragraphs, cancellation, and failed cleanup ownership.
await evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').innerHTML='<p><br></p>'");
await prepareArea();assert.equal((await invoke('toggle')).ok,true);await invoke('cancel');
await overrideEditing(backendId,true);
await prepareArea();assert.equal((await invoke('toggle')).ok,true);await invoke('toggle');
assert((await state()).pendingDraftCleanup,'failed clear is recorded');
await overrideEditing(backendId,false);
await prepareArea();assert.equal((await invoke('toggle')).ok,true,'retry only known failed cleanup');await invoke('cancel');
assert.equal((await state()).pendingDraftCleanup,undefined);
await evaluate(worker,"chrome.storage.session.set({lastResult:'私人草稿'})");
await evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').textContent='私人草稿'");
await prepareArea();assert.equal((await invoke('toggle')).ok,false,'matching lastResult alone must not clear');
assert.equal(await evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').textContent"),'私人草稿');
await evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').textContent=''");
console.log('PASS whitespace drafts and scoped failed-cleanup retry; private drafts protected');
await evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').textContent=''");
await overrideEditing(backendId,true);await prepareArea();assert.equal((await invoke('toggle')).ok,true);await invoke('toggle');
await overrideEditing(backendId,false);
const ownedText=(await state()).pendingDraftCleanup.text;
await backend.cdp.call('Page.bringToFront');await evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').focus()");
await backend.cdp.call('Input.insertText',{text:'用户编辑'});
await evaluate(backend.cdp,`document.querySelector('[data-composer-markdown]').textContent=${JSON.stringify(ownedText)}`);
await prepareArea();assert.equal((await invoke('toggle')).ok,false,'trusted user edits revoke failed-cleanup ownership');
assert.equal(await evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').textContent"),ownedText);
await evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').textContent=''");
console.log('PASS user edits revoke automatic draft cleanup even when the text matches');

// Same-origin and authorized cross-origin frame documents, including focus/navigation changes.
await foreground.cdp.call('Page.navigate',{url:'http://127.0.0.1:'+server.address().port+'/iframes'});await pause(300);
async function frameAction(host,expression){return evaluate(worker,`chrome.scripting.executeScript({target:{tabId:${targetId},allFrames:true},world:'MAIN',func:(host,expression)=>location.hostname===host && !!document.querySelector('#frameTarget')?eval(expression):null,args:${JSON.stringify([host,expression])}})`);}
async function focusFrame(host){await foreground.cdp.call('Page.bringToFront');await frameAction(host,"frameTarget.focus();frameTarget.setSelectionRange(1,1)");}
for(const host of ['127.0.0.1','localhost']){
await focusFrame(host);assert.equal((await invoke('toggle')).ok,true,JSON.stringify(await state()));await invoke('toggle');
const values=await frameAction(host,'frameTarget.value');assert(values.some(v=>v.result==='框今天的工作已经完成。'),JSON.stringify(values));
}
await focusFrame('localhost');assert.equal((await invoke('toggle')).ok,true);
await evaluate(foreground.cdp,'mainTarget.focus()');await invoke('toggle');
assert.equal((await state()).lastStatus,'文字已填入原输入框。');
assert((await frameAction('localhost','frameTarget.value')).some(v=>v.result==='框今天的工作已经完成。今天的工作已经完成。'));
assert(await evaluate(foreground.cdp,'document.activeElement===mainTarget && mainTarget.value==="主"'));
await focusFrame('127.0.0.1');assert.equal((await invoke('toggle')).ok,true);
await evaluate(foreground.cdp,"document.querySelector('iframe').src='/frame?new'");await pause(150);await invoke('toggle');
assert.notEqual((await state()).lastStatus,'文字已填入原输入框。');
console.log('PASS same-origin and permitted cross-origin iframe insertion; focus/navigation guards');
// A second isolated extension has no cross-origin host grant. Never redirect into the parent.
const deniedPath=join(temp,'denied-extension');await cp(extension,deniedPath,{recursive:true});
const deniedManifest=JSON.parse(await readFile(join(deniedPath,'manifest.json'),'utf8'));
deniedManifest.host_permissions=deniedManifest.host_permissions.filter(x=>!x.includes('localhost'));
await writeFile(join(deniedPath,'manifest.json'),JSON.stringify(deniedManifest));
const {id:deniedId}=await browser.call('Extensions.loadUnpacked',{path:deniedPath});
await tab('chrome-extension://'+deniedId+'/popup/popup.html');
let deniedWorker;for(let i=0;i<40;i++){const info=(await browser.call('Target.getTargets')).targetInfos.find(t=>t.type==='service_worker'&&t.url.includes(deniedId));if(info){deniedWorker=await connect('ws://127.0.0.1:'+port+'/devtools/page/'+info.targetId);break;}await pause(100);}
assert(deniedWorker,'permission test worker');
let deniedReady=false;for(let i=0;i<50;i++){try{deniedReady=await evaluate(deniedWorker,'!!(chrome.storage?.session && globalThis.__testRun)');}catch{}if(deniedReady)break;await pause(100);}assert(deniedReady,'permission test APIs initialized');
await evaluate(deniedWorker,`chrome.storage.session.set({backendTabId:${backendId}})`);
await focusFrame('localhost');const recorded=await evaluate(backend.cdp,'recorded');
const deniedResult=await evaluate(deniedWorker,`__testRun('toggle',{id:${targetId}})`);
assert.equal(deniedResult.ok,false);assert.equal(await evaluate(backend.cdp,'recorded'),recorded);
assert.equal(await evaluate(foreground.cdp,'mainTarget.value'),'主');
console.log('PASS ungranted cross-origin iframe is refused without recording or parent insertion');

// Supply the same mock to fresh backend pages created after cancelling a transcription.
let onNewBackend;
browser.on('Target.targetCreated',async({targetInfo})=>{
  if(targetInfo.type!=='page' || [backend.id,foreground.id].includes(targetInfo.targetId) ||
     (targetInfo.url && targetInfo.url!=='about:blank' && !targetInfo.url.startsWith('https://chatgpt.com/')))return;
  const c=await connect('ws://127.0.0.1:'+port+'/devtools/page/'+targetInfo.targetId);
  c.on('Fetch.requestPaused',p=>c.call('Fetch.fulfillRequest',{requestId:p.requestId,responseCode:200,responseHeaders:[{name:'Content-Type',value:'text/html; charset=utf-8'}],body:Buffer.from(mock).toString('base64')}).catch(()=>{}));
  await c.call('Fetch.enable',{patterns:[{urlPattern:'https://chatgpt.com/*',resourceType:'Document'}]});
  await c.call('Page.navigate',{url:'https://chatgpt.com/'});
  if(onNewBackend){
    for(let i=0;i<100;i++){
      if(await evaluate(c,'!!window.finish').catch(()=>false))break;
      await pause(20);
    }
    await onNewBackend(c);
  }
});
await browser.call('Target.setDiscoverTargets',{discover:true});
await foreground.cdp.call('Page.navigate',{url:'http://127.0.0.1:'+server.address().port+'/'});await pause(150);
await evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').textContent=''");
const backendText=()=>evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').textContent");
async function discardDone(){for(let i=0;i<80;i++){if(!(await state()).discardJob)return;await pause(100);}throw Error('discard did not finish: '+JSON.stringify(await state()));}
await prepareArea();assert.equal((await invoke('toggle')).ok,true);
const finishingAfterCancel=invoke('toggle');await pause(50);await invoke('cancel');await finishingAfterCancel;
assert((await state()).discardJob,'cancelled transcription is being discarded');
await discardDone();
assert.equal(await evaluate(foreground.cdp,'area.value'),'','cancelled result is not inserted');
assert.equal(await backendText(),'','late cancelled result is removed from the backend editor');
assert.equal((await state()).backendTabId,backendId,'the warm backend page is kept');
const kept=(await state()).recoveredResults[0];assert.deepEqual([kept.text,kept.tag],['今天的工作已经完成。','cancelled'],'cancelled text stays recoverable');
await prepareArea();assert.equal((await invoke('toggle')).ok,true,'next F9 reuses the cleaned page');await invoke('toggle');
assert.equal(await evaluate(foreground.cdp,'area.value'),'今天的工作已经完成。');
console.log('PASS F8 during transcription: late result removed in place, kept for recovery; next recording reuses the warm page');
// F9 right after F8 waits for the late result to be removed instead of failing on a draft.
await evaluate(backend.cdp,'window.lateMs=900');
await prepareArea();assert.equal((await invoke('toggle')).ok,true);
const finishingQuick=invoke('toggle');await pause(50);await invoke('cancel');await finishingQuick;
const queued=await invoke('toggle');assert.equal(queued.ok,true,'F9 right after F8: '+JSON.stringify(queued));
assert.equal((await state()).dictationSession.phase,'recording');
await evaluate(backend.cdp,'window.lateMs=200');await invoke('toggle');
assert.equal(await evaluate(foreground.cdp,'area.value'),'今天的工作已经完成。','only the new transcript is inserted');
assert((await state()).lastTiming.discardWaitMs>0,'start waited for the discard: '+JSON.stringify((await state()).lastTiming));
console.log('PASS F9 right after F8 queues behind the discard, then records and inserts only the new text');
// Recording cancellation keeps the warm page, and never inserts a result.
await prepareArea();assert.equal((await invoke('toggle')).ok,true);await invoke('cancel');
assert.equal((await state()).backendTabId,backendId);assert.equal(await evaluate(foreground.cdp,'area.value'),'');
assert.equal((await state()).discardJob,undefined,'recording cancel has no late result to discard');
console.log('PASS F8 while recording keeps the reusable backend');
// A person typing into the backend during transcription: the text is not ours to erase. Without
// the desktop service it cannot be saved to history, so it is left alone and the page unbound.
await backend.cdp.call('Emulation.setFocusEmulationEnabled',{enabled:true});
await evaluate(backend.cdp,"window.renderMode='noResult'");
await prepareArea();assert.equal((await invoke('toggle')).ok,true);
const protectedFinishing=invoke('toggle');await pause(50);
await backend.cdp.call('Page.bringToFront');await evaluate(backend.cdp,"document.querySelector('[data-composer-markdown]').focus()");
await backend.cdp.call('Input.insertText',{text:'手动草稿'});
const editCheck=await evaluate(worker,`chrome.scripting.executeScript({target:{tabId:${backendId}},func:()=>__backgroundDictationPage.state({})})`);
assert(editCheck[0].result.userEdits>0,'native backend edit must be observed: '+JSON.stringify(editCheck));
await invoke('cancel');await protectedFinishing;await discardDone();
assert.equal(await evaluate(worker,`chrome.tabs.get(${backendId}).then(()=>true,()=>false)`),true,'manually edited page preserved');
assert.equal(await backendText(),'手动草稿');
assert.equal((await state()).backendTabId,undefined);
await prepareArea();assert.equal((await invoke('toggle')).ok,true,'preserved manual draft does not block the new backend');await invoke('cancel');
console.log('PASS manual backend drafts survive cancellation without blocking subsequent dictation');
const orphanedId=(await state()).backendTabId;
await evaluate(worker,`chrome.scripting.executeScript({target:{tabId:${orphanedId}},func:()=>document.querySelector('[data-composer-markdown]').textContent='旧草稿'})`);
await invoke('cancel');assert.equal((await state()).backendTabId,undefined);
assert.equal(await evaluate(worker,`chrome.tabs.get(${orphanedId}).then(()=>true,()=>false)`),true);
const orphanedText=await evaluate(worker,`chrome.scripting.executeScript({target:{tabId:${orphanedId}},func:()=>document.querySelector('[data-composer-markdown]').textContent})`);
assert.equal(orphanedText[0].result,'旧草稿');
await prepareArea();assert.equal((await invoke('toggle')).ok,true);await invoke('cancel');
console.log('PASS idle F8 isolates legacy drafts without erasing them; next recording starts');


// Desktop branch, fake native port. Capture delivery attempts without using X11.
const back=expression=>evaluate(backend.cdp,expression);
const work=expression=>evaluate(worker,expression);
const desktop=()=>work("__testRun('toggle',null,{window:1,focus:1})");
const resetBackend=async()=>{
  await work(`chrome.storage.session.set({backendTabId:${backendId}})`);
  await back("stop();start.onclick=realStart;finish.onclick=realFinish;renderMode='normal';lateMs=200;ed.textContent=''");
  await prepareArea();
};
await work('__mockDesktop()');
await back("window.realStart=start.onclick;window.realFinish=finish.onclick;window.ed=document.querySelector('[data-composer-markdown]')");
await resetBackend();
await back("ed.textContent='私人草稿'");
const beforeSpare=await work("chrome.tabs.query({url:'https://chatgpt.com/*'}).then(t=>t.length)");
assert((await desktop()).ok);
assert.notEqual((await state()).backendTabId,backendId);
assert.equal(await work("chrome.tabs.query({url:'https://chatgpt.com/*'}).then(t=>t.length)"),beforeSpare);
await invoke('cancel');
assert.equal(await backendText(),'私人草稿');
console.log('PASS dirty binding uses a known spare instead of opening a new page');
await work("chrome.storage.local.remove(['dictationPages','idleBackend'])");
await resetBackend();
await back("ed.textContent='私人草稿'");
assert.equal((await desktop()).ok,false);
assert.equal(await backendText(),'私人草稿');
await invoke('cancel');
assert.equal(await backendText(),'私人草稿');
assert.equal(await work("deliveries.length"),0);
console.log('PASS connected desktop does not move a private draft into history or clear it');

await resetBackend();
await back("start.onclick=async e=>{await new Promise(resolve=>window.allowStart=resolve);await realStart(e)}");
const delayedStart=desktop();
for(let i=0;i<60&&!await back("!!window.allowStart");i++)await pause(20);
assert(await back("!!window.allowStart"));
const initialCount=await back('recorded');
await invoke('cancel');
assert.equal((await delayedStart).ok,false);
await back("allowStart()");
for(let i=0;i<80;i++){
  if(await back(`recorded>${initialCount} && stream.getAudioTracks()[0].readyState==='ended'`))break;
  await pause(25);
}
assert.equal(await back('recorded'),initialCount+1);
assert.equal(await back('stream.getAudioTracks()[0].readyState'),'ended');
assert.equal((await state()).dictationSession,undefined);
console.log('PASS F8 before microphone permission resolves stops the delayed audio track');

await resetBackend();
await back("finish.onclick=()=>{finish.hidden=true;cancel.hidden=true;setTimeout(stop,600)}");
assert((await desktop()).ok);
const manual=desktop();
await pause(100);
await backend.cdp.call('Page.bringToFront');
await back('ed.focus()');
await backend.cdp.call('Input.insertText',{text:'手动编辑'});
await foreground.cdp.call('Page.bringToFront');
assert.equal((await manual).ok,false);
assert.equal(await backendText(),'手动编辑');
assert.equal(await work("deliveries.length"),0);
await pause(650);
console.log('PASS manual edits during transcription are neither pasted nor cleared');

await resetBackend();
await back("start.hidden=true;document.body.insertAdjacentHTML('beforeend','<div role=dialog><button>Cancel</button><button id=other>Confirm</button></div>')");
const inspectButtons=selectors=>work(`chrome.scripting.executeScript({target:{tabId:${backendId}},func:selectors=>__backgroundDictationPage.state(selectors),args:[${JSON.stringify(selectors)}]}).then(r=>r[0].result)`);
for(const selectors of [{},{finish:'#other'},{finish:'#send'}]){
  const controls=await inspectButtons(selectors);
  assert(!controls.finish && !controls.cancel);
}
await back("other.parentNode.remove();stop()");
console.log('PASS unrelated dialogs, custom send and confirm selectors are excluded');
await back("start.hidden=true;ed.hidden=true;ed.parentNode.insertAdjacentHTML('beforeend','<span id=controls><button>Cancel</button><button>Submit</button></span>')");
const generic=await inspectButtons({});
assert(generic.finish && generic.cancel);
await back("controls.remove();ed.hidden=false;stop()");
console.log('PASS paired recording controls inside the original composer still work');

await resetBackend();
await back("finish.onclick=()=>{stop();setTimeout(()=>ed.textContent='旧结果',2200)}");
assert((await desktop()).ok);
assert.match((await desktop()).error,/未返回文字/);
assert.equal((await state()).backendTabId,undefined);
assert((await desktop()).ok);
assert.notEqual((await state()).backendTabId,backendId);
await pause(800);
assert.equal(await backendText(),'旧结果');
assert((await desktop()).ok);
assert.deepEqual(await work("deliveries.map(m=>m.text)"),['今天的工作已经完成。']);
console.log('PASS late text after an empty result cannot leak into the following dictation');

await resetBackend();
await back("lateMs=600");
assert((await desktop()).ok);
const oldAlarm=await work("chrome.alarms.getAll().then(a=>a.find(x=>x.name.startsWith('dictation-watchdog')))");
assert(oldAlarm);
const normalFinish=desktop();
await pause(120);
assert.equal(await work(`chrome.alarms.get("${oldAlarm.name}").then(Boolean)`),false);
assert.equal((await desktop()).ok,false,'extra F9 during transcription should not queue a start');
assert((await normalFinish).ok);
assert.equal((await state()).lastTiming.outcome,'done');
console.log('PASS recording watchdog removed before slow transcription completes');

// Use a real hidden document. Focus emulation would mask cross-tab errors.
const other=await tab('http://127.0.0.1:'+server.address().port+'/');
await pause(150);
await foreground.cdp.call('Emulation.setFocusEmulationEnabled',{enabled:false});
async function switchWhileWaiting(){
  const finish=desktop();
  await pause(70);
  await other.cdp.call('Page.bringToFront');
  await evaluate(other.cdp,"area.value='别动';area.focus()");
  await finish;
  assert(await evaluate(foreground.cdp,'document.hidden && !document.hasFocus()'));
  assert.equal(await evaluate(other.cdp,"area.value"),'别动');
  assert(await evaluate(other.cdp,"document.hasFocus() && document.activeElement===area"));
  assert.equal(await work('deliveries.filter(m=>m.type==="insert").at(-1).target'),null);
}
await resetBackend();
await evaluate(foreground.cdp,"area.value='头尾';area.setSelectionRange(1,1)");
assert((await desktop()).ok);
assert.equal((await state()).dictationSession.desktopTabId,targetId);
assert((await state()).dictationSession.targetDocumentId);
await switchWhileWaiting();
assert.equal(await evaluate(foreground.cdp,'area.value'),'头今天的工作已经完成。尾',JSON.stringify((await state()).lastStatus));
console.log('PASS global F9 fills the hidden textarea at its caret without touching the active tab');

await resetBackend();
await evaluate(foreground.cdp,`editable.textContent='原文';editable.focus();
  getSelection().collapse(editable.firstChild,2);`);
assert((await desktop()).ok);
await switchWhileWaiting();
assert.equal(await evaluate(foreground.cdp,'editable.textContent'),'原文今天的工作已经完成。',(await state()).lastStatus);
console.log('PASS contenteditable background delivery does not activate the old page');

await resetBackend();
await evaluate(foreground.cdp,`editable.innerHTML='<p><br></p>';editable.focus();
  getSelection().collapse(editable.firstChild,0);`);
assert((await desktop()).ok);
await evaluate(foreground.cdp,"area.value='正在编辑';area.focus();area.setSelectionRange(1,3)");
await switchWhileWaiting();
assert.deepEqual(await evaluate(foreground.cdp,'[editable.textContent,area.value,area.selectionStart,area.selectionEnd,document.activeElement===area]'),
 [phrase,'正在编辑',1,3,true]);
assert.equal((await state()).lastTiming.outcome,'done');
console.log('PASS blurred empty rich editor receives text after leaving its tab without refocusing');

await resetBackend();
assert((await desktop()).ok);
await evaluate(foreground.cdp,"area.value='后续手改'");
await switchWhileWaiting();
assert.equal(await evaluate(foreground.cdp,'area.value'),'后续手改');
assert.match((await state()).lastStatus,/原输入框内容已改变/);
assert.equal(await work("deliveries.at(-1).type"),'retain');
assert.equal((await state()).lastTiming.outcome,'error');
await resetBackend();
assert((await desktop()).ok);
await evaluate(foreground.cdp,"history.pushState({},'', '/other-thread')");
await switchWhileWaiting();
assert.equal(await evaluate(foreground.cdp,'area.value'),'');
assert.equal(await work("deliveries.at(-1).type"),'retain');
assert.match((await state()).lastStatus,/原网页地址已改变/);
console.log('PASS background edits and same-document navigation retain F8 without unwanted insertion');

// A router can replace state without changing the URL or input node.
for(const change of ["history.replaceState({thread:'B'},'',location.href)",
                     "area.parentNode.dataset.conversationId='other'"]){
  await resetBackend();
  assert((await desktop()).ok);
  await front(change);
  await switchWhileWaiting();
  assert.equal(await front('area.value'),'');
  assert.equal(await work("deliveries.at(-1).type"),'retain');
  assert.match((await state()).lastStatus,/原会话已改变/);
}
await front("delete area.parentNode.dataset.conversationId");
console.log('PASS same URL and blank input reused by another chat cannot receive the previous result');

await resetBackend();
await evaluate(foreground.cdp,"area.blur()");
assert((await desktop()).ok);
assert.equal((await state()).dictationSession.targetDocumentId,undefined);
await switchWhileWaiting();
assert.equal((await state()).lastTiming.outcome,'error');
await foreground.cdp.call('Emulation.setFocusEmulationEnabled',{enabled:true});
console.log('PASS unbound editor never falls back to a paste on a different tab');

await resetBackend();
await browser.call('Browser.grantPermissions',{origin:'https://chatgpt.com',permissions:['audioCapture']});
const testDevice=await back("navigator.mediaDevices.enumerateDevices().then(ds=>ds.find(d=>d.kind==='audioinput' && d.deviceId!=='default' && d.deviceId!=='communications')?.toJSON())");
assert(testDevice?.label);
await back('window.originalCapture=navigator.mediaDevices.getUserMedia');
const startMic=label=>work(`__testRun('toggle',null,{window:1,focus:1,mic:${JSON.stringify(label)}})`);
assert.deepEqual(await startMic(testDevice.label),{ok:true});
assert.equal(await back("stream.getAudioTracks()[0].getSettings().deviceId"),testDevice.deviceId);
assert(await back('navigator.mediaDevices.getUserMedia===originalCapture'));
assert.equal((await work("__testRun('finish-mic',null,{finishMic:'wrong'})")).ok,false);
assert.equal((await state()).dictationSession.phase,'recording');
await invoke('cancel');
assert.equal(await back("stream.getAudioTracks()[0].readyState"),'ended');
const beforeMissing=await back('recorded');
assert.equal((await startMic('Dictate-absent')).ok,false);
assert.equal(await back('recorded'),beforeMissing);
assert(await back('navigator.mediaDevices.getUserMedia===originalCapture'));
console.log('PASS exact audio input, one-shot selection, stale stop and no unintended fallback');

await resetBackend();
await back("finish.onclick=()=>{stop();ed.textContent='第一段'}");
assert((await desktop()).ok);
assert((await desktop()).ok);
await back("finish.onclick=()=>{stop();ed.textContent='第一段补全';setTimeout(()=>ed.textContent='第二段',700)}");
assert((await desktop()).ok);
assert((await desktop()).ok);
assert.equal(await work('deliveries.at(-1).text'),'第二段');
console.log('PASS a late extension of the previous result is not inserted as the next one');

// Only an empty webpage result should turn the local measurements into an error.
await resetBackend();
await back("window.renderMode='noResult'");
assert((await startMic(testDevice.label)).ok);
const endWithLevel=issue=>work(`__testRun('finish-mic',null,{finishMic:${JSON.stringify(testDevice.label)},
  inputAudio:{issue:${JSON.stringify(issue)},channel:'left',volumePct:8,peakDbfs:-90.3}})`);
const tooQuiet=await endWithLevel('lowVolume');
assert.equal(tooQuiet.ok,false);
assert.match(tooQuiet.error,/网页未返回文字.*8%/);
assert.equal((await state()).lastTiming.inputAudio.issue,'lowVolume');
await resetBackend();
assert((await startMic(testDevice.label)).ok);
await back('window.lateMs=2050');
assert((await endWithLevel('quiet')).ok);
assert.equal(await work('deliveries.at(-1).text'),'今天的工作已经完成。');
console.log('PASS low volume explains empty results without rejecting a valid transcript');

await resetBackend();
await front("area.addEventListener('input',()=>setTimeout(()=>area.value='',100),{once:true})");
assert((await desktop()).ok);
assert((await state()).dictationSession.targetDocumentId);
await front("area.blur()");
await desktop();
assert.equal(await front('area.value'),'');
assert.equal((await state()).lastTiming.delivery,'web-not-retained');
assert.equal((await state()).lastTiming.outcome,'error');
assert.equal(await work('deliveries.at(-1).type'),'retain');
console.log('PASS late application rollback retains the result instead of reporting successful delivery');

// Real trusted typing in the verification window must not prompt a duplicate F8.
await resetBackend();
assert((await desktop()).ok);
const typed=desktop();
await front("new Promise(resolve=>area.addEventListener('input',()=>resolve(true),{once:true}))");
await foreground.cdp.call('Input.insertText',{text:'继续'});
await typed;
assert.equal(await front('area.value'),phrase+'继续');
assert.equal((await state()).lastTiming.delivery,'web-verified');
console.log('PASS immediate user typing after the transcript does not trigger duplicate recovery');

// Stop while device discovery is awaiting Chrome. The stale callback cannot install a route.
await resetBackend();
await back(`(async()=>{
  const m=navigator.mediaDevices, devices=await m.enumerateDevices();
  window.originalList=m.enumerateDevices;
  m.enumerateDevices=async()=>{await new Promise(resolve=>window.finishList=resolve);return devices;};
})()`);
const waitingForList=startMic(testDevice.label);
for(let i=0;i<100 && !await back('!!window.finishList');i++)await pause(10);
assert(await back('!!window.finishList'));
await invoke('cancel');
assert.equal((await waitingForList).ok,false);
await back('navigator.mediaDevices.enumerateDevices=originalList;finishList()');
await pause(80);
assert(await back('navigator.mediaDevices.getUserMedia===originalCapture && !navigator.mediaDevices.__dictateMic'));
console.log('PASS cancellation invalidates delayed device enumeration');

// Hold the previous clear open after delivery. F9 must accept one local start, or let F8 cancel it.
async function duringClear(cancelQueued){
  await resetBackend();
  assert((await desktop()).ok);
  const inject=body=>work(`chrome.scripting.executeScript({target:{tabId:${backendId}},func:()=>{${body}}})`);
  await inject(`const api=globalThis.__backgroundDictationPage, prev=api.clear;
    api.clear=async(...args)=>{api.clear=prev;await new Promise(r=>globalThis.resumeClear=r);return prev(...args)}`);
  const completing=desktop();
  let waiting;
  for(let i=0;i<150 && !waiting;i++){
    waiting=(await inject("return !!globalThis.resumeClear"))[0]?.result;
    if(!waiting)await pause(10);
  }
  assert(waiting);
  const begin=work("__testRun('toggle',null,{window:1,focus:1,sessionId:'queued'})");
  await pause(50);
  assert.equal((await desktop()).ok,false);
  if(cancelQueued)await invoke('cancel');
  await inject("resumeClear();delete globalThis.resumeClear");
  assert((await completing).ok);
  assert.equal((await begin).ok,!cancelQueued);
  assert.equal((await state()).dictationSession?.id,cancelQueued?undefined:'queued');
  if(!cancelQueued){
    assert.equal((await work("__testRun('cancel',null,{sessionId:'old'})")).ok,false);
    assert.equal((await state()).dictationSession.phase,'recording');
    await invoke('cancel');
  }
}
await duringClear(false);await duringClear(true);
console.log('PASS one next start during cleanup, cancellation, stale session rejection');

// Network trouble can precede F9, start mid-transcription or recur on a warm page.
const online=async value=>work(`Object.defineProperty(navigator,'onLine',{configurable:true,value:${value}});
  self.dispatchEvent(new Event('${value?'online':'offline'}'))`);
await resetBackend();
const prevRecorded=await back('recorded');
await online(false);
const waitingOffline=desktop();
await pause(250);
assert.equal(await back('recorded'),prevRecorded);
await invoke('cancel');
assert.match((await waitingOffline).error,/取消/);
await online(true);
assert.equal((await state()).backendTabId,backendId);
assert.equal(await back('recorded'),prevRecorded);
console.log('PASS cancelling offline startup releases the task without a late recording');

await resetBackend();
await work(`globalThis.testReplayLabel=${JSON.stringify(testDevice.label)}`);
const sessionStart=()=>work("__testRun('toggle',null,{mic:testReplayLabel,sessionId:'offline-stop'})");
const sessionEnd=()=>work("__testRun('finish-mic',null,{finishMic:testReplayLabel,sessionId:'offline-stop',inputAudio:{issue:'ok'}})");
await back('window.submitCount=0;finish.onclick=()=>{submitCount++;realFinish()}');
assert((await sessionStart()).ok);
await online(false);
const held=sessionEnd();
await pause(350);
assert.equal((await state()).dictationSession.phase,'waiting');
assert.deepEqual(await back("[submitCount,stream.getAudioTracks()[0].readyState]"),[0,'ended']);
await online(true);
assert((await held).ok);
assert.equal((await state()).dictationSession.phase,'recording');
assert((await sessionEnd()).ok);
assert.equal((await state()).lastTiming.offlineReplay,true);
assert.equal(await back('submitCount'),1);
assert.equal((await state()).backendTabId,backendId);
console.log('PASS known outage before submit shuts down input and submits just once on recovery');

await resetBackend();
const beforeRetry=await back('recorded');
const retryUI=`window.tries=0;window.bad=0;
  finish.onclick=()=>{
    stop();
    const error=document.createElement('div');error.role='alert';error.id='failure';
    error.innerHTML='语音转写失败 <button type="button">重试</button>';
    error.querySelector('button').onclick=()=>{tries++;error.remove();setTimeout(()=>ed.textContent='重试成功',150)};
    document.body.append(error);
  }`;
await back(retryUI);
const count=await work("deliveries.length");
assert((await desktop()).ok);
await online(false);
const waitingRetry=desktop();
await pause(1100);
assert.equal(await back('tries'),0);
await online(true);
assert((await waitingRetry).ok);
assert.equal((await state()).lastTiming.webRetries,1);
assert.equal((await state()).backendTabId,backendId);
assert.deepEqual(await back('[tries,recorded,sent]'),[1,beforeRetry+1,0]);
assert.equal(await work('deliveries.length'),count+1);
assert.equal(await work('deliveries.at(-1).text'),'重试成功');
console.log('PASS offline transcription waits and retries in place once without another recording');

// Online Wi-Fi is not proof that the configured proxy works. Keep the original
// page and check it for a late result without replaying the microphone.
const route=async value=>work('globalThis.testRoute='+JSON.stringify(value));
const waitProbe=async()=>{
  for(let n=0;n<130;n++){if(await work('routeChecks.length'))return;await pause(30);}
  throw Error('missing reachability probe');
};
await resetBackend();
await work("routeChecks.length=0");
assert((await sessionStart()).ok);
assert((await sessionEnd()).ok);
assert.equal(await work('routeChecks.length'),0);
console.log('PASS healthy recording needs no additional network check');

await resetBackend();
await work("setDeadline(1800);routeChecks.length=0");
await route('timeout');
const priorSubmits=await back('recorded');
await back("finish.onclick=()=>{stop();start.hidden=true;ed.textContent='前半句'}");
assert((await sessionStart()).ok);
const delayed=sessionEnd();
await waitProbe();await pause(1900);
assert.equal((await state()).dictationSession.phase,'transcribing');
assert.equal(await front('area.value'),'');
assert.deepEqual(await work('routeChecks[0]'),['https://chatgpt.com/','HEAD','omit',true,'no-store']);
await back("ed.textContent='前半句和完整结尾';start.hidden=false");
assert((await delayed).ok);
assert.equal(await front('area.value'),'前半句和完整结尾');
assert.equal(await back('recorded'),priorSubmits+1);
assert.equal((await state()).lastTiming.networkIssue,'unreachable');
assert((await state()).lastTiming.networkWaitMs>0);
console.log('PASS delayed result beats a timed-out proxy probe, no resubmit or premature insertion');
await route(200);await work('setDeadline(90000)');

await resetBackend();
await back(retryUI);
assert((await sessionStart()).ok);
await work("routeChecks.length=0");
await route(503);
const serviceRetry=sessionEnd();
await waitProbe();await pause(1500);
assert.deepEqual(await back('[tries,sent]'),[0,0]);
await route(200);
assert((await serviceRetry).ok);
assert.deepEqual(await back('[tries,sent]'),[1,0]);
assert.equal((await state()).lastTiming.webRetries,1);
assert.equal((await state()).lastTiming.networkIssue,'unreachable');
assert.equal(await front('area.value'),'重试成功');
console.log('PASS 503 holds the original retry action until recovery, then clicks just once');

// An outage still has a bound. Expiry must not click Retry or report an insert.
await resetBackend();
await back(retryUI);
assert((await sessionStart()).ok);
await work('testOutage(500)');
await route(0);
const expiredNetwork=await sessionEnd();
assert.match(expiredNetwork.error,/等待 ChatGPT 连接恢复超时/);
assert.deepEqual(await back('[tries,sent]'),[0,0]);
assert.equal(await front('area.value'),'');
await route(200);
await work('testOutage(600000)');
await back('failure.remove()');
console.log('PASS network wait has a separate limit and never clicks Retry while unreachable');

await resetBackend();
await back(retryUI);
assert((await desktop()).ok);
const cancelledRetry=desktop();
await pause(200);
await invoke('cancel');
assert.match((await cancelledRetry).error,/取消/);
await pause(900);
assert.equal(await back('tries'),0);
await back('failure.remove()');
await discardDone();
console.log('PASS F8 during retry backoff prevents any click or paste');

await resetBackend();
await back(`finish.onclick=()=>{
  stop();const el=document.createElement('article');el.id='unrelated';
  el.innerHTML='<div role="alert">Transcription error<button type="button">Retry</button></div><button aria-label="Retry transcription">Retry</button>';
  el.onclick=()=>bad++;document.body.append(el);
  const b=document.createElement('button');b.textContent='Retry';b.onclick=()=>bad++;b.id='chatRetry';document.body.append(b);
}`);
assert((await desktop()).ok);
assert.match((await desktop()).error,/未返回文字/);
assert.equal(await back('bad'),0);
await back('unrelated.remove();chatRetry.remove()');
console.log('PASS ordinary Retry and retry inside chat messages are never clicked');

await resetBackend();
await back(`window.tries=0;finish.onclick=()=>{
  stop();const b=document.createElement('button');b.id='persistentRetry';b.type='button';
  b.textContent='Retry transcription';b.onclick=()=>tries++;document.body.append(b);
}`);
assert((await desktop()).ok);
assert.match((await desktop()).error,/重试后仍未成功/);
assert.deepEqual(await back('[tries,sent]'),[3,0]);
await back('persistentRetry.remove()');
console.log('PASS retry budget stops at three attempts and preserves an unresolved result');

await resetBackend();
assert((await desktop()).ok);
await invoke('cancel');
const cleanMark=await work("chrome.storage.local.get('idleBackend').then(r=>r.idleBackend)");
assert(cleanMark?.documentId);
await work("chrome.storage.session.remove('backendTabId')");
await back("ed.textContent='个人草稿'");
assert.equal(await work('__testBinding()'),undefined);
assert.equal(await backendText(),'个人草稿');
await work(`chrome.storage.local.set({idleBackend:${JSON.stringify(cleanMark)}})`);
await backend.cdp.call('Page.navigate',{url:'https://chatgpt.com/'});
await pause(350);
assert.equal(await work('__testBinding()'),undefined);
assert.equal((await state()).backendTabId,undefined);
console.log('PASS stale idle reference never reclaims a draft or a different document at the same URL');

await work(`chrome.storage.session.set({backendTabId:${backendId}})`);
failedLoads=2;
await backend.cdp.call('Page.navigate',{url:'https://chatgpt.com/'});
await pause(300);
assert((await desktop()).ok);
assert((await desktop()).ok);
assert.equal((await state()).backendTabId,backendId);
assert.equal((await state()).lastTiming.pageReloads,2);
await back("window.realStart=start.onclick;window.realFinish=finish.onclick;window.ed=document.querySelector('[data-composer-markdown]')");
console.log('PASS two failed Chrome navigations recover in the original tab');

const rememberControls=()=>back("window.realStart=start.onclick;window.realFinish=finish.onclick;window.ed=document.querySelector('[data-composer-markdown]')");
const numberOfBackends=()=>work("chrome.tabs.query({url:'https://chatgpt.com/*'}).then(t=>t.length)");
const totalTabs=await numberOfBackends();
await resetBackend();
await backend.cdp.call('Emulation.setFocusEmulationEnabled',{enabled:false});
assert.equal(await back('document.visibilityState'),'hidden');
await back('start.onclick=()=>{}'); // UI stays idle after the first click
const recoveredStart=await sessionStart();
assert(recoveredStart.ok,JSON.stringify(recoveredStart));
assert.equal((await state()).backendTabId,backendId);
assert((await sessionEnd()).ok);
assert.equal((await state()).lastTiming.startRecovery,true);
assert.equal((await state()).lastTiming.micState,'not-requested');
assert.equal((await state()).lastTiming.pageReloads,1);
assert.equal(await numberOfBackends(),totalTabs);
assert.deepEqual(await back('[recorded,sent]'),[1,0]);
console.log('PASS stalled microphone startup recovers once in-place with the original session');

await rememberControls();
await resetBackend();
await work(`chrome.storage.session.set({ownedBackendId:${backendId}})`);
await work("chrome.storage.local.remove(['dictationPages','idleBackend'])");
await back("ed.textContent='保留草稿'");
for(let i=0;i<3;i++){
  assert.match((await sessionStart()).error,/草稿/);
  assert.equal((await state()).backendTabId,backendId);
  assert.equal(await numberOfBackends(),totalTabs);
}
assert.equal(await backendText(),'保留草稿');
console.log('PASS three starts with a draft preserve both the draft and the original tab count');
await resetBackend();
await back("renderMode='noResult'");
assert((await sessionStart()).ok);
assert.match((await sessionEnd()).error,/未返回文字/);
const afterEmpty=await state();
assert.equal(afterEmpty.backendTabId,undefined);
assert.equal(afterEmpty.emptyBackend.backendTabId,backendId);
assert((await sessionStart()).ok);
assert.notEqual((await state()).dictationSession.backendDocumentId,afterEmpty.emptyBackend.backendDocumentId);
assert((await sessionEnd()).ok);
assert.equal((await state()).backendTabId,backendId);
assert.equal((await state()).lastTiming.pageReason,'recycle');
assert.equal(await numberOfBackends(),totalTabs);
assert.equal(await back('sent'),0);
console.log('PASS explicit retry after empty result reuses the tab but replaces the old document');
await rememberControls();

await resetBackend();
await work("globalThis.testPreview=null");
await back("finish.onclick=()=>{stop();start.hidden=true;ed.textContent='甲'.repeat(307)}");
assert((await sessionStart()).ok);
const waitingForFinal=sessionEnd();
for(let i=0;i<120 && !(await work("testPreview"));i++)await pause(25);
assert.deepEqual(await work("testPreview"),{id:'offline-stop',length:307});
assert.equal(await front('area.value'),'');
await back("ed.textContent+='乙'.repeat(139);start.hidden=false");
assert((await waitingForFinal).ok);
assert.equal(await front('area.value'),'甲'.repeat(307)+'乙'.repeat(139));
console.log('PASS stalled live text is available for review before timeout and only the confirmed result is inserted');
await resetBackend();
await work('setDeadline(900)');
await back("finish.onclick=()=>{stop();start.hidden=true;ed.textContent='半'.repeat(86)}");
const deliveryCount=await work('deliveries.length');
assert((await sessionStart()).ok);
assert.match((await sessionEnd()).error,/转写等待超时/);
assert.equal((await state()).lastTiming.candidate,true);
assert.equal(await work("deliveries.length"),deliveryCount+1);
assert.deepEqual(await work("deliveries.map(m=>[m.type,m.tag,m.text.length]).at(-1)"),['history','candidate',86]);
assert.equal((await state()).recoveredResults[0].tag,'candidate');
assert.equal(await front('area.value'),'');
assert.equal((await backendText()).length,86);
console.log('PASS timeout retains 86 unconfirmed characters for review without inserting them');

await back("ed.textContent='';start.hidden=false");
await prepareArea();
assert((await sessionStart()).ok);
await back("finish.onclick=()=>{stop();start.hidden=true}");
assert.match((await sessionEnd()).error,/转写等待超时/);
await work('setDeadline(90000)');
assert((await sessionStart()).ok);
assert((await sessionEnd()).ok);
assert.equal((await state()).lastTiming.pageReason,'recycle');
assert.equal(await numberOfBackends(),totalTabs);
console.log('PASS stalled blank page without any controls is reconnected in the same tab');
await rememberControls();

await resetBackend();
await back("start.onclick=async()=>{window.hung=await navigator.mediaDevices.getUserMedia({audio:true})}");
assert((await sessionStart()).ok);
assert.equal(await work('renewed'),1);
assert((await sessionEnd()).ok);
assert.equal((await state()).lastTiming.renewedMic,true);
assert.equal((await state()).lastTiming.recoveryReason,'unconfirmed');
assert.equal(await numberOfBackends(),totalTabs);
console.log('PASS stalled startup after opening audio requests a replacement virtual source in the same tab');
await rememberControls();
await resetBackend();
await work("chrome.storage.session.remove(['backendTabId','ownedBackendId']);chrome.storage.local.remove('idleBackend')");
await pause(80);
assert((await sessionStart()).ok);
assert((await sessionEnd()).ok);
assert.equal((await state()).lastTiming.pageReason,'standby');
assert.equal((await state()).backendTabId,backendId);
assert.equal(await numberOfBackends(),totalTabs);
console.log('PASS lost binding finds the previously verified idle document without opening a new tab');

// Real extension, two separately controlled dictation documents and one shared
// native port. The synthetic audio device may be opened by both documents.
await resetBackend();
const queuePanel=await tab('chrome-extension://'+extensionId+'/popup/popup.html');
const onPanel=expression=>evaluate(queuePanel.cdp,expression);
await prepareArea();
await work("__queue.graceMs=2000");
// The extension itself must create a hidden spare. Intercept its document
// with the same local fixture as all other extension-created tabs.
let extra;
const secondary=body=>evaluate(extra,body);
const prepareExtra=async c=>{
  extra=c;
  await secondary("window.ed=document.querySelector('[data-composer-markdown]')");
  await secondary(holdResult);
};
onNewBackend=prepareExtra;
const schedule=(id,fields={})=>work('__dispatch('+JSON.stringify({sessionId:id,keyAt:Date.now(),action:'toggle',mic:testDevice.label,...fields})+')');
const stopJob=id=>schedule(id,{finishMic:testDevice.label,inputAudio:{issue:'ok'}});
const cancelJob=id=>schedule(id,{action:'cancel'});
const jobWait=async expression=>{
  for(let i=0;i<240;i++){if(await work(expression))return;await pause(25);}
  throw Error('queue wait timeout: '+expression+' '+JSON.stringify(await work("[...__queue.jobs].map(([id,j])=>[id,j.lane?.number,j.ref?.editorKey])")));
};
const started=(id,lane=1)=>jobWait(`chrome.storage.session.get(null).then(s=>{const x=s['${lane===1?'':'spare.'}dictationSession'];return x?.id==='${id}'&&x.phase==='recording'})`);
const captured=id=>jobWait(`!!__queue.jobs.get('${id}')?.ref?.targetDocumentId`);
const emptyQueue=()=>jobWait('__queue.jobs.size===0');
const holdResult="finish.onclick=()=>{stop();start.hidden=true;window.complete=text=>{ed.textContent=text;start.hidden=false;delete window.complete}}";
// Signal only after this turn's stop click. A fixed sleep can race Chrome on CI.
const deliverHeld=async (evaluatePage,text)=>{
  for(let i=0;i<200;i++){
    if(await evaluatePage("typeof window.complete==='function'")){
      await evaluatePage("complete("+JSON.stringify(text)+")");
      return;
    }
    await pause(20);
  }
  throw Error("Test page did not receive a stop click");
};
await resetBackend();
await work("chrome.storage.session.set({ownedBackendId:"+backendId+"})");
await schedule('broken-relay');await started('broken-relay');
const [repair,earlyStop]=await work(`Promise.all([
  __dispatch({sessionId:'broken-relay',action:'reconnect-mic',previousMic:testReplayLabel,mic:testReplayLabel}),
  __dispatch({sessionId:'broken-relay',action:'toggle',finishMic:testReplayLabel,keyAt:Date.now(),inputAudio:{issue:'ok'}})
])`);
assert(repair.ok,JSON.stringify(repair));
assert(earlyStop.ok,JSON.stringify(earlyStop));
await emptyQueue();
assert.equal(await front('area.value'),phrase);
assert.equal((await state()).lastTiming.recoveryReason,'output-interrupted');
assert.equal((await state()).lastTiming.renewedMic,true);
assert.equal(await numberOfBackends(),totalTabs);
assert.equal((await schedule('broken-relay',{action:'reconnect-mic',previousMic:testDevice.label})).ok,false);
console.log('PASS unsubmitted audio reconnects in the same tab with the same editor, finished jobs cannot rewind');
await rememberControls();
await resetBackend();
await back(holdResult);
assert((await schedule('quick1')).ok);await started('quick1');
await front("target.value='';target.focus()");
assert((await schedule('quick2')).ok);await captured('quick2');
const quickDone=stopJob('quick1');
await deliverHeld(back,'短句');
assert((await quickDone).ok);
await started('quick2');
assert.equal(await numberOfBackends(),totalTabs);
assert.equal(await front('area.value'),'短句');
await cancelJob('quick2');await emptyQueue();
console.log('PASS a short overlap reuses the primary without creating another page');

await work("__queue.graceMs=80");
await prepareArea();
assert((await schedule('one')).ok);await started('one');
const firstDone=stopJob('one');
await front("target.value='';target.focus()");
assert((await schedule('two')).ok);await started('two',2);
assert(extra);
onNewBackend=undefined;
const secondDone=stopJob('two');
await front("editable.innerHTML='';editable.focus();getSelection().collapse(editable,0)");
assert((await schedule('three')).ok);await captured('three');
await front("area.focus()");
assert((await schedule('drop')).ok);await captured('drop');
const summary=await onPanel("refresh().then(()=>[cancelId,$('status').textContent])");
assert.equal(summary[0],'drop');
assert.match(summary[1],/2 段处理中.*2 段排队中/);
assert((await cancelJob('drop')).ok);
await onPanel("$('cancel').click()");
for(let i=0;i<100 && await onPanel("$('cancel').disabled");i++)await pause(20);
assert.match(await onPanel("$('status').textContent"),/未取消其他听写/);
console.log('PASS popup reports both pages and stale cancellation does not cancel the next task');
assert.equal(await work('__queue.jobs.size'),3);
await deliverHeld(secondary,'乙');
assert((await secondDone).ok);
await started('three',2);
assert.deepEqual(await front('[area.value,target.value]'),['','乙']);
const thirdDone=stopJob('three');
await deliverHeld(secondary,'丙');
assert((await thirdDone).ok);
await deliverHeld(back,'甲');
assert((await firstDone).ok);
await emptyQueue();
assert.deepEqual(await front('[area.value,target.value,editable.textContent]'),['甲','乙','丙']);
assert.equal(await numberOfBackends(),totalTabs+1);
console.log('PASS third job queues behind two live pages, one queued cancellation, B C A completion order');

await prepareArea();
await back(holdResult);
assert((await schedule('same1')).ok);await started('same1');
const previousDone=stopJob('same1');
await pause(120);
assert((await schedule('same2')).ok);await captured('same2');
assert.equal(await work("__queue.jobs.get('same2').lane?.number || 0"),0);
await deliverHeld(back,'先');
assert((await previousDone).ok);
await started('same2');
const nextDone=stopJob('same2');
await pause(120);
await deliverHeld(back,'后');
assert((await nextDone).ok);await emptyQueue();
assert.equal(await front('area.value'),'先后');
assert.equal(await secondary('sent'),0);
console.log('PASS same textarea reuses only a verified preceding change and preserves speaking order');
// The first insert creates a text node inside an initially empty contenteditable.
await front("editable.innerHTML='';editable.focus();getSelection().collapse(editable,0)");
assert((await schedule('rich1')).ok);await started('rich1');
const richDone=stopJob('rich1');
await pause(120);
assert((await schedule('rich2')).ok);await captured('rich2');
await front("target.focus()");
await deliverHeld(back,'甲');
assert((await richDone).ok);await started('rich2');
const appended=stopJob('rich2');
await deliverHeld(back,'乙');
assert((await appended).ok);await emptyQueue();
assert.deepEqual(await front('[editable.textContent,document.activeElement===target]'),['甲乙',true]);
console.log('PASS two overlapping dictations in an empty rich editor append without stealing focus');

// Cancel one active stream and let its sibling finish normally.
await prepareArea();
assert((await schedule('stay')).ok);await started('stay');
await front("target.value='';target.focus()");
assert((await schedule('cancel-me')).ok);await started('cancel-me',2);
await cancelJob('cancel-me');
await jobWait("!__queue.jobs.has('cancel-me')");
assert(await back("stream.active"));
assert(!await secondary("stream.active"));
const keptJob=stopJob('stay');
await deliverHeld(back,'保留');
assert((await keptJob).ok);await emptyQueue();
assert.deepEqual(await front('[area.value,target.value]'),['保留','']);
assert.equal(await numberOfBackends(),totalTabs+1);
console.log('PASS cancelling an active spare stops only its own stream and cannot change the other target');

// A page visited and edited after prewarming must not absorb the next task.
await extra.call('Page.bringToFront');
await secondary("ed.textContent='用户草稿'");
await jobWait("!__queue.spare.warm");
await prepareArea();
assert((await schedule('occupied')).ok);await started('occupied');
await front("target.value='';target.focus()");
assert((await schedule('wait-for-main')).ok);await captured('wait-for-main');
await jobWait("__queue.retryAfter>Date.now()");
assert.equal(await work("__queue.jobs.get('wait-for-main').lane?.number || 0"),0);
await work("__queue.spare.expire()");
assert.equal(await secondary("ed.textContent"),'用户草稿');
await cancelJob('occupied');await started('wait-for-main');
await cancelJob('wait-for-main');await emptyQueue();
assert.equal(await secondary("ed.textContent"),'用户草稿');
console.log('PASS a visited spare with a draft preserves its content and the waiting job uses the primary');
await secondary("ed.textContent=''");
assert(await work("__queue.spare.prepare()"));
await work('__queue.spare.expire()');
assert.equal(await numberOfBackends(),totalTabs);
// A spare already prepared during overlap replaces a closed primary.
assert(await work("__queue.spare.prepare()"));
const promoted=await work("__queue.spare.id()");
const numberBeforePromotion=await numberOfBackends();
await work("chrome.storage.session.remove(['backendTabId','ownedBackendId'])");
await work("chrome.storage.local.remove(['idleBackend','dictationPages'])");
await prepareArea();
assert((await schedule('promote')).ok);await started('promote');
assert.equal((await state()).backendTabId,promoted);
assert.equal(await work("__queue.spare.id()"),null);
await cancelJob('promote');await emptyQueue();
await work("__queue.spare.expire()");
assert.equal(await numberOfBackends(),numberBeforePromotion);
await work("chrome.tabs.remove("+promoted+")");
await work("chrome.storage.session.remove('ownedBackendId')");
console.log('PASS missing primary adopts a verified spare once, without a new tab or stale expiry');
await work('__queue.graceMs=2000');
console.log('PASS clean hidden spare expires without closing the primary');

await resetBackend();
assert((await desktop()).ok);
await browser.call('Target.closeTarget',{targetId:backend.id});
for(let i=0;i<80 && !/听写页已关闭/.test((await state()).lastStatus);i++)await pause(20);
assert.equal((await state()).dictationSession,undefined);
assert.equal((await state()).backendTabId,undefined);
assert.match((await state()).lastStatus,/听写页已关闭/);
console.log('PASS closing the backend ends the recording and reports the real cause');

// Use a new, already bound page for the sleep/draft check.
assert((await desktop()).ok);
const freshTab=(await state()).backendTabId;
await invoke('cancel');
const fresh=body=>work(`chrome.scripting.executeScript({target:{tabId:${freshTab}},func:()=>{const ed=document.querySelector('[data-composer-markdown]');${body}}}).then(r=>r[0].result)`);
await fresh("ed.textContent='关闭后保留'");
assert((await work('__sleep()')).ok);
assert.equal(await fresh('return ed.textContent'),'关闭后保留');
assert.equal((await state()).backendTabId,undefined);
console.log('PASS sleeping preserves a draft and releases the binding');

console.log(JSON.stringify({chrome:version.Browser,scope:'Real unpacked extension; mock ChatGPT UI, fake microphone, test-only localhost host permission. Real ChatGPT and shortcut registration require user trial.'}));
}catch(e){console.error(e);process.exitCode=1;}finally{for(const s of sockets)s.close();chrome.kill('SIGTERM');server.close();await pause(400);await rm(temp,{recursive:true,force:true}).catch(()=>{});}
