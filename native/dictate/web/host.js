// Page inside the floating panel. overlay.py calls dictate.setTheme() and dictate.render();
// the page reports the size the window should have.
//
// A theme is a folder with theme.json, its scripts and styles. A script registers:
//   DictateThemes.register({id, mount(root, options), handle?(root, options)})
// mount() draws the expanded capsule, handle() the small tab shown while docked and idle; both
// return {update(state), destroy()}. Themes without handle() get the default grip.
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
  const SETTLE_MS = 320;        // longest exit animation; the window shrinks only after it
  let panel = null, handle = null, state = null, generation = 0;
  let root, panelBox, handleBox, folded = null;
  let posted = { w: 0, h: 0 }, settle = 0;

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
      const theme = DictateThemes.get(spec.id);
      if (!theme) throw new Error(`theme ${spec.id} did not register`);
      if (mine !== generation) return;
      // Only the current theme's styles apply; others stay loaded for a quick switch back.
      for (const link of document.querySelectorAll('link[data-asset]')) link.disabled = !urls.styles.includes(link.dataset.asset);
      panel?.destroy(); handle?.destroy();
      panelBox.replaceChildren(); handleBox.replaceChildren();
      panel = theme.mount(panelBox, spec.options || {});
      handle = (theme.handle || defaultHandle)(handleBox, spec.options || {});
      if (state) { panel.update(state); handle.update(state); }
      post({ type: 'theme', id: spec.id });
      report();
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
    hide.classList.add('leaving');
    hide.animate([{ transform: 'none', opacity: 1 }, { transform: OFFSCREEN[edge], opacity: 0 }],
                 { duration: folded ? 240 : 140, easing: 'cubic-bezier(.4,0,.9,.6)', fill: 'forwards' })
        .finished.then(() => { hide.classList.add('gone'); hide.classList.remove('leaving'); }, () => {});
    show.animate([{ transform: OFFSCREEN[edge], opacity: 0 }, { transform: 'none', opacity: 1 }],
                 { duration: folded ? 200 : 280, delay: folded ? 120 : 0, easing: 'cubic-bezier(.2,.9,.25,1)', fill: 'backwards' });
  }

  function render(next) {
    state = next;
    document.body.dataset.edge = state.edge || 'none';
    fold(!!state.folded, state.edge);
    panel?.update(state);
    handle?.update(state);
    report();
  }

  // The window grows at once and shrinks only after exit animations, so nothing is cut off
  // and the visible part never moves away from the docked edge.
  function report() {
    const w = root.offsetWidth, h = root.offsetHeight;
    if (!w || !h) return;
    const send = (width, height) => {
      if (width === posted.w && height === posted.h) return;
      posted = { w: width, h: height };
      post({ type: 'size', width, height });
    };
    clearTimeout(settle);
    send(Math.max(w, posted.w), Math.max(h, posted.h));
    if (w < posted.w || h < posted.h) settle = setTimeout(() => send(root.offsetWidth, root.offsetHeight), SETTLE_MS);
  }

  addEventListener('DOMContentLoaded', () => {
    root = document.getElementById('root');
    panelBox = document.getElementById('panel');
    handleBox = document.getElementById('handle');
    new ResizeObserver(report).observe(root);
    post({ type: 'ready' });
  });
  return { setTheme, render };
})();
