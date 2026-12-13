(() => {
  // background.js sets a fresh build id per service-worker lifetime, so an
  // updated extension always replaces a stale script left in the tab.
  const BUILD=globalThis.__backgroundDictationBuild;
  if (BUILD && globalThis.__backgroundDictationPage?.build===BUILD) return;
  // Count only edits a person makes in the editor: trusted beforeinput (typing, paste, drop,
  // cut, IME) and composition. ChatGPT writing a transcript into the editor does not fire
  // beforeinput, so a late dictation result never looks like a user's own draft. The count
  // survives re-injection, so ownership checks still hold after a service-worker restart.
  let userEdits=globalThis.__backgroundDictationPage?.userEditCount?.() ?? 0,clearing=false;
  globalThis.__backgroundDictationPage?.dispose?.();
  const onUserEdit=event=>{if(event.isTrusted && !clearing && editor()?.contains(event.target))userEdits++;};
  const userEditEvents=['beforeinput','compositionstart'];
  for(const type of userEditEvents)document.addEventListener(type,onUserEdit,true);
  const visible = el => !!el && !el.disabled && el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
  function buttons() { return [...document.querySelectorAll('button,[role="button"]')].filter(visible); }
  function label(el) { return [el.getAttribute('aria-label'),el.getAttribute('title'),el.getAttribute('data-testid'),el.textContent].filter(Boolean).join(' ').trim(); }
  const patterns = {
    start: /\b(dictate|start dictation|dictation-button|voice-input-button)\b|听写|语音输入|使用麦克风/i,
    finish: /\b(submit dictation|confirm dictation|stop dictation|finish dictation|stop recording|dictation-submit|dictation-stop|dictation-confirm)\b|提交听写|确认听写|结束听写|停止听写|完成听写|停止录音/i,
    cancel: /\b(cancel dictation|dictation-cancel|cancel recording)\b|取消听写|取消录音/i
  };
  const excluded = /start voice|voice mode|语音模式|语音对话|发送|\bsend\b|composer-submit/i;
  const composerRoot='#composer-background,[data-testid="composer"]';
  let recordingRoot=null;
  // Resolve each label once. Dialog and chat-send controls are off limits even for overrides.
  function scan() {
    return buttons().map(el=>({el,label:label(el)})).filter(({el,label:text})=>
      !excluded.test(text) && !el.closest('dialog,[role="dialog"],[role="alertdialog"],[aria-disabled="true"]'));
  }
  // Never use a generic chat/regenerate action. The button must identify dictation
  // or belong to an error explicitly about a voice transcription.
  const retryLabel=/^(?:retry (?:dictation|transcription|audio transcription)|(?:重试|重新)(?:听写|转写|转录)(?:音频)?|(?:dictation|transcription)-retry(?:-button)?)$/i;
  function retryButton(items) {
    const matches=items.filter(({el,label:text})=>{
      if(!/retry|try again|重试|重新|再试一次/i.test(text))return false;
      if(el.closest('article,[data-message-author-role]') || (el.form && el.type==='submit'))return false;
      const labels=['aria-label','title','data-testid'].map(k=>el.getAttribute(k)?.trim());
      labels.push(el.textContent?.trim());
      if(labels.some(l=>l && retryLabel.test(l)))return true;
      if(!labels.some(l=>l && /^(?:retry|try again|重试|再试一次|重新尝试)$/i.test(l)))return false;
      const scope=el.closest('[role="alert"],[role="status"],[data-testid*="transcription"],[data-testid*="dictation"]') ||
        (recordingRoot?.contains(el)?recordingRoot:null);
      if(!scope)return false;
      if(/transcription|dictation/i.test(scope.getAttribute('data-testid') || ''))return true;
      const message=scope.innerText;
      return /transcri(?:be|ption)|dictation|听写|转录|转写|语音识别/i.test(message) &&
        /fail|error|couldn.t|unable|went wrong|失败|错误|无法|出错|中断/i.test(message);
    });
    return matches.length===1?matches[0].el:null;
  }
  function find(action, selectors={}, items=scan()) {
    if(action==='retry')return retryButton(items);
    if (selectors[action]) {
      const matches = items.filter(({el})=>el.matches(selectors[action]));
      if (matches.length > 1) throw Error(`自定义 ${action} 选择器必须匹配唯一可用按钮，现在匹配 ${matches.length} 个。`);
      return matches[0]?.el || null;
    }
    const isStart = text => !/retry|重试|重新/i.test(text) && patterns.start.test(text) && !patterns.finish.test(text) && !patterns.cancel.test(text);
    const matches = items.filter(({label:text}) => patterns[action].test(text) && (action !== 'start' || isStart(text)));
    if (matches.length === 1) return matches[0].el;
    if (matches.length > 1) throw Error(`找到多个 ${action} 按钮，请在扩展面板设置选择器。`);
    // Some ChatGPT builds label the recording controls simply Cancel / Submit.
    // Accept that pair only in a small shared recording control container,
    // with no Dictate button or visible composer and never a chat Send button.
    if (action !== 'start' && recordingRoot?.isConnected && !items.some(({label:text}) => isStart(text))) {
      items=items.filter(({el})=>recordingRoot.contains(el));
      const name=el=>(el.getAttribute('aria-label') || el.getAttribute('title') || el.textContent || '').trim();
      const cancels=items.filter(({el})=>/^(cancel|取消|取消录音)$/i.test(name(el))).map(i=>i.el);
      const finishes=items.filter(({el})=>/^(submit|confirm|done|提交|确认|完成)$/i.test(name(el)) && !/send-button|composer-submit/i.test(el.getAttribute('data-testid') || '')).map(i=>i.el);
      const composer=editor();
      const pairs=[];
      for(const c of cancels)for(const f of finishes){
        let container=c.parentElement;
        while(container && !container.contains(f))container=container.parentElement;
        if(container && container!==document.body && container.querySelectorAll('button,[role="button"]').length<=6 && !(composer && visible(composer) && container.contains(composer)))pairs.push({cancel:c,finish:f});
      }
      if(pairs.length===1)return pairs[0][action];
    }
    return null;
  }
  function editor() { return document.querySelector('form [data-composer-markdown][contenteditable="true"]') || document.querySelector('#prompt-textarea') || document.querySelector('form [role="textbox"][contenteditable="true"]') || document.querySelector('[contenteditable="true"][data-placeholder]') || document.querySelector('textarea[placeholder]'); }
  function text() { const el=editor(); return el ? ('value' in el ? el.value : el.innerText || el.textContent || '') : null; }
  function point(action,selectors) {
    const el=find(action,selectors);
    if (!el) throw Error(`未找到 ChatGPT ${action} 听写按钮。请检查专用页已登录、使用普通聊天，并在面板查看诊断。`);
    el.scrollIntoView({block:'center',inline:'center'});
    const r=el.getBoundingClientRect();
    return {x:r.x+r.width/2,y:r.y+r.height/2,label:label(el)};
  }
  function click(action,selectors,expectedEdits=userEdits) {
    const el=find(action,selectors);
    if(action==='retry' && (!el || text()?.trim() || find('finish',selectors)))return false;
    if(!el)throw Error(`未找到 ${action} 听写按钮。`);
    if(action!=='cancel' && (userEdits!==expectedEdits || (action==='start' && text()?.trim())))
      throw Error('听写页已被编辑，保留原文。');
    if((action==='start' || action==='finish') && retryButton(scan()))throw Error('听写页已有待重试的录音，请先处理。');
    if(action==='start'){
      stopWatching();
      recordingRoot=el.closest('form') || el.closest(composerRoot) || el.parentElement;
      if(recordingRoot===document.body)recordingRoot=null;
    }
    el.click();
    return {label:label(el)};
  }
  function state(selectors) {
    const items=scan();
    return {text:text(),retry:!!retryButton(items),start:!!find('start',selectors,items),finish:!!find('finish',selectors,items),cancel:!!find('cancel',selectors,items),visibility:document.visibilityState,focus:document.hasFocus(),userEdits};
  }
  const signature = st => JSON.stringify([st.text,st.start,st.finish,st.cancel,st.retry,st.userEdits]);

  // A manually bound page may still be awaiting microphone permission after F8.
  // Cancel its late start, but never a subsequent intentional recording.
  let lateStart;
  function stopWatching(){
    lateStart?.disconnect();
    document.removeEventListener('click',manualStart,true);
  }
  function manualStart(event){
    const button=event.target.closest('button,[role="button"]');
    if(event.isTrusted && button && patterns.start.test(label(button)))stopWatching();
  }
  function cancelLateStart(selectors){
    stopWatching();
    const checkCancel=()=>{
      const button=find('cancel',selectors);
      if(button){stopWatching();button.click();}
    };
    lateStart=new MutationObserver(checkCancel);
    lateStart.observe(document.documentElement,{childList:true,subtree:true,attributes:true,
      attributeFilter:['aria-label','disabled','hidden','class','data-state']});
    document.addEventListener('click',manualStart,true);
    checkCancel();
  }

  // Event-driven waiting: resolve as soon as the page's dictation state changes,
  // instead of the service worker polling on a fixed interval. Page timers are
  // throttled in hidden tabs, so the caller also races its own short timeout.
  let observer=null,waiter=null,lastCheck=0,trailing=0;
  function settle(st) {
    const current=waiter;if(!current)return;
    waiter=null;clearTimeout(current.timeout);clearTimeout(trailing);trailing=0;
    observer?.disconnect();observer=null;
    current.resolve(st);
  }
  function check() {
    if(!waiter)return;
    lastCheck=performance.now();
    let st;
    try{st=state(waiter.selectors);}catch(e){settle({error:e.message});return;}
    if(signature(st)!==waiter.since)settle(st);
  }
  function onMutation() {
    // Cap work at one state scan per 40 ms; a trailing check catches the last burst.
    if(performance.now()-lastCheck>=40)check();
    else if(!trailing)trailing=setTimeout(()=>{trailing=0;check();},40);
  }
  function waitChange(since, selectors={}, maxMs=1000) {
    if(waiter)settle(state(waiter.selectors));
    return new Promise(resolve=>{
      waiter={since,selectors,resolve,timeout:setTimeout(()=>settle(state(selectors)),maxMs)};
      observer=new MutationObserver(onMutation);
      observer.observe(document.documentElement,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['aria-label','data-testid','disabled','hidden','class','aria-hidden','data-state']});
      check();
      // Allow the first actual mutation immediately, even if it follows setup by only 10 ms.
      // The trailing setTimeout is often throttled in a background tab.
      lastCheck=-Infinity;
    });
  }
  function inspect() {
    return {url:location.href,visibility:document.visibilityState,focus:document.hasFocus(),userEdits,editorFound:!!editor(),buttons:buttons().map(el=>({label:label(el),testId:el.getAttribute('data-testid')}))};
  }
  function clear(expected,expectedEdits=userEdits) {
    const el=editor();
    if (!el || userEdits!==expectedEdits || text()!==expected) return false;
    if (!expected.trim()) return true;
    clearing=true;
    try {
      el.focus();
      if(text()!==expected || editor()!==el)return false;
      if ('value' in el) {
        const proto=el.matches('textarea')?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;
        Object.getOwnPropertyDescriptor(proto,'value').set.call(el,'');
        el.dispatchEvent(new InputEvent('input',{bubbles:true,inputType:'deleteContentBackward'}));
      } else {
        const selectAll=()=>{
          const sel=window.getSelection(),range=document.createRange();
          range.selectNodeContents(el);sel.removeAllRanges();sel.addRange(range);
        };
        selectAll();
        try { document.execCommand('delete'); } catch {}
        if (text()?.trim()==='') return true;
        // A user/application edit during deletion is not our transcript to erase.
        if (text()!==expected) return false;
        const allowed=el.dispatchEvent(new InputEvent('beforeinput',{bubbles:true,cancelable:true,inputType:'deleteContentBackward'}));
        if (text()?.trim()==='') return true;
        if (!allowed || text()!==expected) return false;
        selectAll();
        try { document.execCommand('delete'); } catch {}
        // Never directly replace ProseMirror DOM: the editor model owns its contents.
      }
      return text()?.trim()==='';
    } finally { clearing=false; }
  }
  function dispose() {
    stopWatching();
    if(waiter)settle({disposed:true});
    for(const type of userEditEvents)document.removeEventListener(type,onUserEdit,true);
  }
  globalThis.__backgroundDictationPage={build:BUILD,point,click,state,waitChange,inspect,clear,dispose,cancelLateStart,userEditCount:()=>userEdits};
})();
