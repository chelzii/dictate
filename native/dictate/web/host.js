// Page inside the floating panel. overlay.py calls dictate.setTheme() and dictate.render();
// the page lays out the capsule and its note bubble and reports the window size together with
// where the capsule sits inside it, so the panel keeps the capsule still on screen.
//
// A theme is a folder with theme.json, its scripts and styles. A script registers:
//   DictateThemes.register({id, mount(root, options), handle?(root, options), bubbleHint?})
// mount() draws the expanded capsule, handle() the small tab shown while docked and idle; both
// return {update(state), destroy()}. Themes without handle() get the default grip. Details
// always appear in the note bubble; with bubbleHint the key hints go there too (on hover or
// when they ask for action) instead of inside the capsule.
// state = {phase, title, hint (HTML), hintImportant, detail, timer, timerShown, warning, inputWarning,
//          busy, hover, level, levels[], progress (0..1 of the recording limit), jobs, solid,
//          edge (left|right|top|bottom|null), folded, pending, full}
window.DictateThemes = (() => {
  const themes = new Map();
  return { register: theme => themes.set(theme.id, theme), get: id => themes.get(id) };
})();

window.DictateKit = {
  el(tag, cls, html) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (html) node.innerHTML = html;
    return node;
  },
};

// The default folded handle: a narrow tab with a coloured line.
const defaultHandle = root => {
  const node = DictateKit.el('div', 'grip', '<i></i>');
  root.appendChild(node);
  return {
    update(s) {
      node.className = `grip ${s.edge || 'right'}`;
      for (const name of ['hover', 'pending', 'full']) node.classList.toggle(name, !!s[name]);
    },
    destroy() { node.remove(); },
  };
};

window.dictate = (() => {
  const post = message => window.webkit.messageHandlers.dictate.postMessage(message);
  const loaded = new Map();     // url -> Promise
  const OFFSCREEN = { right: 'translateX(100%)', left: 'translateX(-100%)', top: 'translateY(-100%)', bottom: 'translateY(100%)' };
  const NOTE_MS = 4500, WARNING_MS = 6500, BUBBLE_GAP = 2;
  let theme = null, panel = null, handle = null, state = null, generation = 0;
  let root, panelBox, handleBox, bubble, folded = null, folding = 0;
  let note = '', noteUntil = 0, noteTimer = 0, bubbleShown = false;
  let posted = '', spare = { w: 0, h: 0 };

  function load(url, tag) {
    if (!loaded.has(url)) {
      loaded.set(url, new Promise((resolve, reject) => {
        const node = document.createElement(tag);
        if (tag === 'link') { node.rel = 'stylesheet'; node.href = url; } else { node.src = url; }
        node.dataset.asset = url;
        node.onload = resolve;
        node.onerror = () => reject(new Error(`cannot load ${url}`));
        document.head.appendChild(node);
      }));
    }
    return loaded.get(url);
  }

  async function setTheme(spec) {
    const mine = ++generation;
    const urls = { styles: (spec.styles || []).map(s => spec.base + s), scripts: (spec.scripts || []).map(s => spec.base + s) };
    try {
      await Promise.all(urls.styles.map(url => load(url, 'link')));
      for (const url of urls.scripts) await load(url, 'script');
      const next = DictateThemes.get(spec.id);
      if (!next) throw new Error(`theme ${spec.id} did not register`);
      if (mine !== generation) return;
      // Only the current theme's styles apply; others stay loaded for a quick switch back.
      for (const link of document.querySelectorAll('link[data-asset]')) link.disabled = !urls.styles.includes(link.dataset.asset);
      // Theme and options as body attributes let a theme style the shared note bubble.
      for (const key of Object.keys(document.body.dataset)) if (key !== 'edge') delete document.body.dataset[key];
      Object.assign(document.body.dataset, { theme: spec.id, ...(spec.options || {}) });
      panel?.destroy(); handle?.destroy();
      panelBox.replaceChildren(); handleBox.replaceChildren();
      theme = next;
      panel = theme.mount(panelBox, spec.options || {});
      handle = (theme.handle || defaultHandle)(handleBox, spec.options || {});
      if (state) render(state);
      post({ type: 'theme', id: spec.id });
      layout();
    } catch (error) {
      post({ type: 'theme-error', id: spec.id, message: String(error.message || error) });
    }
  }

  // Swap capsule and handle. The outgoing part slides to the docked edge out of the layout,
  // the incoming part slides in from it; undocked, they simply swap.
  function fold(next, edge) {
    if (next === folded) return;
    const first = folded === null;
    folded = next;
    const [show, hide] = folded ? [handleBox, panelBox] : [panelBox, handleBox];
    for (const node of [show, hide]) node.getAnimations().forEach(a => a.cancel());
    show.classList.remove('gone', 'leaving');
    if (first || !edge) { hide.classList.add('gone'); hide.classList.remove('leaving'); return; }
    // Keep room for the outgoing part until it has left.
    spare = { w: Math.max(spare.w, hide.offsetWidth), h: Math.max(spare.h, hide.offsetHeight) };
    const mine = ++folding;
    hide.classList.add('leaving');
    hide.animate([{ transform: 'none', opacity: 1 }, { transform: OFFSCREEN[edge], opacity: 0 }],
                 { duration: folded ? 240 : 140, easing: 'cubic-bezier(.4,0,.9,.6)', fill: 'forwards' })
        .finished.then(() => {
          hide.classList.add('gone'); hide.classList.remove('leaving');
          if (mine === folding) { spare = { w: 0, h: 0 }; layout(); }
        }, () => {});
    show.animate([{ transform: OFFSCREEN[edge], opacity: 0 }, { transform: 'none', opacity: 1 }],
                 { duration: folded ? 200 : 280, delay: folded ? 120 : 0, easing: 'cubic-bezier(.2,.9,.25,1)', fill: 'backwards' });
  }

  // Notes pop up beside the capsule for a few seconds, come back while the pointer is on the
  // capsule, and stay during errors. The capsule itself never grows for them.
  function updateBubble(s) {
    const text = s.detail || '';
    if (text !== note) {
      note = text;
      noteUntil = text ? Date.now() + (s.warning || s.inputWarning ? WARNING_MS : NOTE_MS) : 0;
    }
    const keys = theme?.bubbleHint && s.phase !== 'idle' && (s.hintImportant || s.hover) ? s.hint : '';
    const want = !s.folded && !!(note || keys) && (s.phase === 'error' || s.hover || Date.now() < noteUntil);
    clearTimeout(noteTimer);
    if (want && s.phase !== 'error' && !s.hover) noteTimer = setTimeout(() => state && render(state), noteUntil - Date.now() + 20);
    if (want) {
      bubble.querySelector('.note').textContent = note;
      bubble.querySelector('.keys').innerHTML = keys;
      bubble.classList.toggle('warn', !!(s.warning || s.inputWarning));
    }
    if (want === bubbleShown) return;
    bubbleShown = want;
    bubble.getAnimations().forEach(a => a.cancel());
    const below = s.edge === 'top';
    const away = `translateY(${below ? -6 : 6}px)`;
    if (want) {
      bubble.classList.remove('gone');
      bubble.animate([{ opacity: 0, transform: away }, { opacity: 1, transform: 'none' }], { duration: 180, easing: 'ease-out' });
    } else {
      bubble.animate([{ opacity: 1, transform: 'none' }, { opacity: 0, transform: away }], { duration: 220, easing: 'ease-in', fill: 'forwards' })
        .finished.then(() => { if (!bubbleShown) { bubble.classList.add('gone'); layout(); } }, () => {});
    }
  }

  function render(next) {
    state = next;
    document.body.dataset.edge = state.edge || 'none';
    fold(!!state.folded, state.edge);
    panel?.update(state);
    handle?.update(state);
    updateBubble(state);
    layout();
  }

  // Window = capsule (or handle) plus the bubble beside it, plus room for a part still sliding
  // away. The bubble sits above the capsule, below it when docked at the top, aligned with the
  // docked side. The panel is told where the capsule is, so it stays put whatever the window does.
  function layout() {
    const w = root.offsetWidth, h = root.offsetHeight;
    if (!w || !h) return;
    const edge = state?.edge || null;
    let W = Math.max(w, spare.w), H = Math.max(h, spare.h);
    const along = (outer, inner) => edge === 'right' ? outer - inner : edge === 'left' ? 0 : Math.round((outer - inner) / 2);
    let x = along(W, w), y = edge === 'bottom' ? H - h : edge === 'top' ? 0 : Math.round((H - h) / 2);
    if (!bubble.classList.contains('gone')) {
      const bw = bubble.offsetWidth, bh = bubble.offsetHeight, below = edge === 'top';
      W = Math.max(W, bw);
      x = along(W, w);
      bubble.style.left = `${along(W, bw)}px`;
      if (below) { bubble.style.top = `${h + BUBBLE_GAP}px`; y = 0; H = Math.max(H, h + BUBBLE_GAP + bh); }
      else { y = bh + BUBBLE_GAP; bubble.style.top = '0px'; H = Math.max(H, y + h); }
    }
    root.style.left = `${x}px`;
    root.style.top = `${y}px`;
    const message = { type: 'size', width: W, height: H, box: [x, y, w, h] };
    const key = JSON.stringify(message);
    if (key !== posted) { posted = key; post(message); }
  }

  addEventListener('DOMContentLoaded', () => {
    root = document.getElementById('root');
    panelBox = document.getElementById('panel');
    handleBox = document.getElementById('handle');
    bubble = document.getElementById('bubble');
    new ResizeObserver(layout).observe(root);
    new ResizeObserver(layout).observe(bubble);
    post({ type: 'ready' });
  });
  return { setTheme, render };
})();
