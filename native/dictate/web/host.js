// Page inside the floating panel. overlay.py calls dictate.setTheme() and dictate.render();
// the page reports its size back so the window can wrap the theme exactly.
//
// A theme is a folder with theme.json, its scripts and styles. A script registers:
//   DictateThemes.register({id, mount(root, options) -> {update(state), destroy()}})
// state = {phase, title, hint (HTML), detail, timer, timerShown, warning, inputWarning,
//          busy, hover, level, levels[], progress (0..1 of the recording limit), jobs, solid}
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

window.dictate = (() => {
  const post = message => window.webkit.messageHandlers.dictate.postMessage(message);
  const loaded = new Map();     // url -> Promise
  let instance = null, state = null, root = null, generation = 0, size = '';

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
      instance?.destroy();
      root.replaceChildren();
      instance = theme.mount(root, spec.options || {});
      if (state) instance.update(state);
      post({ type: 'theme', id: spec.id });
      report();
    } catch (error) {
      post({ type: 'theme-error', id: spec.id, message: String(error.message || error) });
    }
  }

  function render(next) {
    state = next;
    instance?.update(state);
    report();
  }

  // Measured synchronously after every change: a hidden view gets no resize callbacks.
  function report() {
    const box = root.getBoundingClientRect();
    const next = `${Math.ceil(box.width)}x${Math.ceil(box.height)}`;
    if (next === size) return;
    size = next;
    post({ type: 'size', width: Math.ceil(box.width), height: Math.ceil(box.height) });
  }

  addEventListener('DOMContentLoaded', () => {
    root = document.getElementById('root');
    new ResizeObserver(report).observe(root);
    post({ type: 'ready' });
  });
  return { setTheme, render };
})();
