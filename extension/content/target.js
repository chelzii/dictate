(() => {
  const BUILD='editing-7';
  if (globalThis.__backgroundDictationTarget?.build===BUILD) return;
  globalThis.__backgroundDictationTarget?.dispose?.();
  const snapshots = new Map();
  const editors = new WeakMap();
  let statusNode,statusTimer;
  // Fallback progress bubble; background.js only uses it when the desktop panel is unavailable.
  function status(text, error = false, ttl = 0) {
    if (!statusNode?.isConnected) {
      statusNode = document.createElement('div');
      statusNode.style.cssText = 'position:fixed;right:20px;bottom:20px;z-index:2147483647;padding:12px 18px;border-radius:10px;background:#132b28;color:white;font:14px system-ui;box-shadow:0 3px 20px #0003;pointer-events:none;max-width:420px;white-space:pre-wrap';
      document.documentElement.append(statusNode);
    }
    statusNode.textContent = text;
    statusNode.style.background = error ? '#8b2424' : '#132b28';
    clearTimeout(statusTimer);
    if (ttl) statusTimer = setTimeout(() => statusNode?.remove(), ttl);
  }
  function active() {
    let el = document.activeElement;
    while (el?.shadowRoot?.activeElement) el = el.shadowRoot.activeElement;
    return el;
  }
  function focused() {
    return document.hasFocus() && !active()?.matches('iframe,frame');
  }
  // A single-page app can reuse a blank composer for another recipient.
  // Keep identity in the page only. No DOM content or history state leaves the tab.
  const contextAttributes=['data-conversation-id','data-thread-id','data-chat-id','data-agent-id','data-channel-id'];
  function context(el){
    const ids=[window.navigation?.currentEntry?.id];
    for(let node=el;node;node=node.parentElement || node.getRootNode().host){
      for(const name of contextAttributes)if(node.hasAttribute(name))ids.push(name,node.getAttribute(name));
    }
    return JSON.stringify(ids);
  }
  function capture(token) {
    if (!focused()) throw Error('输入焦点已改变，请重新点击目标输入框。');
    const el = active();
    if (!el || el.disabled || el.readOnly) throw Error('请先点击一个可以编辑的输入框。');
    if (el.matches('input,textarea')) {
      if (el.matches('input') && !['text','search','url','tel','email',''].includes(el.type)) throw Error('此输入框类型不支持听写。');
      if (typeof el.selectionStart !== 'number') throw Error('此输入框不支持光标定位；请使用文本框或多行输入框。');
      snapshots.set(token, {url:location.href, el, type:el.type, kind:'value', original:el.value, start:el.selectionStart, end:el.selectionEnd});
    } else {
      const editor = el.closest('[contenteditable="true"],[contenteditable=""],[contenteditable="plaintext-only"]');
      const sel = window.getSelection();
      if (!editor || !sel?.rangeCount || !editor.contains(sel.anchorNode) || !editor.contains(sel.focusNode)) throw Error('目前支持文本框和常规可编辑区域。');
      const {startContainer,startOffset,endContainer,endOffset}=sel.getRangeAt(0);
      // A live cloned Range can silently move to the parent when an editor re-renders.
      const range=new StaticRange({startContainer,startOffset,endContainer,endOffset});
      snapshots.set(token,{url:location.href,el:editor,kind:'editable',original:editor.innerHTML,range});
    }
    const saved=snapshots.get(token);
    saved.context=context(saved.el);
    if(!editors.has(saved.el))editors.set(saved.el,token);
    return {ok:true,editorKey:editors.get(saved.el)};
  }
  function validate(s) {
    if (!s?.el.isConnected) throw Error('原输入框已被移除或替换，未自动插入。');
    if (s.url !== location.href) throw Error('原网页地址已改变，未自动插入。');
    const el=s.el;
    if (context(el)!==s.context) throw Error('原会话已改变，未自动插入。');
    if (el.disabled || el.readOnly || el.matches(':disabled') ||
        (s.kind==='value' ? el.type!==s.type : !el.isContentEditable))
      throw Error('原输入框不可编辑，未自动插入。');
    if ((s.kind==='value' ? el.value : el.innerHTML)!==s.original)
      throw Error('原输入框内容已改变，文字已保留在扩展面板。');
    if (s.range && (!el.contains(s.range.startContainer) || !el.contains(s.range.endContainer)))
      throw Error('原编辑器选区已失效。');
  }
  function sameSelection(s) {
    if (active()!==s.el) return false;
    if (s.kind==='value') return s.el.selectionStart===s.start && s.el.selectionEnd===s.end;
    const sel=window.getSelection();
    if (!sel?.rangeCount) return false;
    const now=sel.getRangeAt(0),saved=s.range;
    return now.startContainer===saved.startContainer && now.startOffset===saved.startOffset &&
      now.endContainer===saved.endContainer && now.endOffset===saved.endOffset;
  }
  function beforeInsert(s,text) {
    const event=new InputEvent('beforeinput',{bubbles:true,composed:true,cancelable:true,
      inputType:'insertText',data:text,targetRanges:s.range?[s.range]:[]});
    if (!s.el.dispatchEvent(event)) throw Error('网页阻止了插入，请从扩展面板复制。');
    validate(s); // the handler may have changed the editor or moved focus
  }
  function notify(el,text) {
    el.dispatchEvent(new InputEvent('input',{bubbles:true,composed:true,inputType:'insertText',data:text}));
  }
  function insertValue(s,text) {
    const {el,start,end,original}=s;
    const next=original.slice(0,start)+text+original.slice(end);
    if (el.maxLength>=0 && next.length>el.maxLength) throw Error('转写结果超过输入框长度限制，请从扩展面板复制。');
    beforeInsert(s,text);
    // execCommand acts on the live selection. Only use it when it still belongs to us.
    if (document.hasFocus() && sameSelection(s)) {
      let inputSeen=false;
      const observed=()=>{inputSeen=true;};
      el.addEventListener('input',observed);
      try { document.execCommand('insertText',false,text); }
      catch {} // Unsupported native editing falls back to the captured element.
      finally { el.removeEventListener('input',observed); }
      if (el.value===next) {
        if (!inputSeen) notify(el,text);
        return;
      }
      if (inputSeen) throw Error('网页改变了插入结果，文字已保留在扩展面板。');
      validate(s);
    }
    // Never focus the old field. Rebase a moved caret instead of replacing its new selection.
    const unchanged=el.selectionStart===start && el.selectionEnd===end;
    el.setRangeText(text,start,end,unchanged?'end':'preserve');
    notify(el,text);
  }
  function insertRich(s,text) {
    const {el,range}=s;
    if (document.hasFocus() && sameSelection(s)) {
      if (!document.execCommand('insertText',false,text) || (el.innerHTML===s.original && range.collapsed))
        throw Error('编辑器未确认插入，请检查原网页。');
      return;
    }
    beforeInsert(s,text);
    // Work on a private Range. Installing it in window.getSelection() can focus the
    // old editor, clear a user's selected text elsewhere, or switch the active frame.
    if (range.startContainer===range.endContainer && range.startContainer.nodeType===Node.TEXT_NODE) {
      range.startContainer.replaceData(range.startOffset,range.endOffset-range.startOffset,text);
    } else {
      const edit=document.createRange();
      edit.setStart(range.startContainer,range.startOffset);
      edit.setEnd(range.endContainer,range.endOffset);
      edit.deleteContents();
      edit.insertNode(document.createTextNode(text));
    }
    notify(el,text);
  }
  async function insert(token,text) {
    const s=snapshots.get(token);
    validate(s);
    if (s.kind==='value') insertValue(s,text);
    else insertRich(s,text);
    // Let synchronous framework updates and editor mutation observers settle.
    await Promise.resolve();
    if (!s.el.isConnected || (s.kind==='value'
        ? s.el.value!==s.original.slice(0,s.start)+text+s.original.slice(s.end)
        : s.range.collapsed && s.el.innerHTML===s.original))
      throw Error('网页未保留插入内容，请检查原输入框。');
    s.inserted=text;
    s.after = s.kind==='value' ? s.el.value : s.el.textContent;
    // Rich editors may store line breaks as elements, not text nodes.
    if (s.kind==='editable') {
      const plain=value=>value.replace(/[\r\n]/g,'').replace(/\u00a0/g,' ');
      if (!plain(s.after).includes(plain(text))) throw Error('网页未保留完整文字，请核对原框。');
    }
    // Remember actual user input during the short framework verification window.
    s.onEdit=event=>{if(event.isTrusted)s.edited=true;};
    s.el.addEventListener('input',s.onEdit);
    return {ok:true};
  }
  function forget(token){
    const s=snapshots.get(token);
    if(s?.onEdit)s.el.removeEventListener('input',s.onEdit);
    snapshots.delete(token);
  }
  function verify(token) {
    const s=snapshots.get(token);
    if (!s?.el.isConnected || location.href!==s.url || context(s.el)!==s.context || s.after===undefined) return false;
    const current=s.kind==='value' ? s.el.value : s.el.textContent;
    if(current!==s.after){
      // A user may already be typing. Require the entire post-insert value, not a
      // substring of the transcript. Never rebase queued edits across such input.
      return !!s.edited && !!s.after && (current.startsWith(s.after) || current.endsWith(s.after));
    }
    // Rebase later dictations only over a verified change we made ourselves.
    // Never shift a user's overlapping selection or resurrect a replaced editor.
    let seen=false;
    for(const other of snapshots.values()){
      if(other===s){seen=true;continue;}
      if(!seen || other.el!==s.el || other.original!==s.original || other.url!==s.url || other.context!==s.context)continue;
      if(s.kind==='value'){
        const delta=current.length-s.original.length;
        if(other.start===s.start && other.end===s.end){
          other.start=other.end=s.end+delta;
        }else if(other.start>=s.end){
          other.start+=delta;other.end+=delta;
        }else if(other.end>s.start)continue;
        other.original=current;
      }else if(s.range.collapsed && other.range.collapsed &&
          s.range.startContainer===other.range.startContainer && s.range.startOffset===other.range.startOffset){
        const container=s.range.startContainer;
        const inText=container.nodeType===Node.TEXT_NODE;
        const node=inText?container:container.childNodes[s.range.startOffset];
        const start=inText?s.range.startOffset:0;
        const end=start+s.inserted.length;
        if(node?.nodeType!==Node.TEXT_NODE || !s.el.contains(node) ||
            node.data.slice(start,end)!==s.inserted || (!inText && node.length!==end))continue;
        other.range=new StaticRange({startContainer:node,startOffset:end,endContainer:node,endOffset:end});
        other.original=s.el.innerHTML;
      }
    }
    return true;
  }
  const onKeyDown=event=>{
    if(event.key==='Escape' && event.isTrusted && snapshots.size){
      event.preventDefault();
      chrome.runtime.sendMessage({type:'cancel-target',token:[...snapshots.keys()].at(-1)}).catch(()=>{});
    }
  };
  document.addEventListener('keydown',onKeyDown,true);
  function dispose(){document.removeEventListener('keydown',onKeyDown,true);clearTimeout(statusTimer);statusNode?.remove();for(const token of snapshots.keys())forget(token);}
  globalThis.__backgroundDictationTarget = {build:BUILD,focused,capture,insert,verify,status,dispose,forget};
})();
