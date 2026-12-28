// The original dark capsule: status dot / spinner / icon, title, timer, level meter, key hints and a detail line.
DictateThemes.register({
  id: 'classic',
  mount(root) {
    const ICONS = {
      done: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 8.5l3.2 3L13 4.5"/></svg>',
      copied: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="5" y="5" width="8" height="8" rx="2"/><path d="M3 10V4a1 1 0 011-1h6"/></svg>',
      cancelled: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 4l8 8M12 4l-8 8"/></svg>',
      error: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M8 2.5l6 11H2z" stroke-linejoin="round"/><path d="M8 7v3M8 12v.1"/></svg>',
    };
    const node = DictateKit.el('div', 'classic', `
      <div class="classic-panel">
        <div class="classic-row">
          <span class="classic-ind"><i class="classic-dot"></i><i class="classic-spin"></i><span class="classic-icon"></span></span>
          <span class="classic-title"></span><span class="classic-timer"></span>
          <span class="classic-meter">${'<i></i>'.repeat(5)}</span>
          <span class="classic-hint"></span>
        </div>
        <div class="classic-detail"></div>
      </div>`);
    root.appendChild(node);
    const $ = s => node.querySelector(s);
    const bars = [...node.querySelectorAll('.classic-meter i')];
    return {
      update(s) {
        node.dataset.phase = s.phase;
        const flags = { solid: s.solid, hover: s.hover, warning: s.warning, 'input-warning': s.inputWarning,
                        'has-detail': !!s.detail, busy: s.busy, iconic: !s.busy && !!ICONS[s.phase] };
        for (const [name, on] of Object.entries(flags)) node.classList.toggle(name, !!on);
        $('.classic-icon').innerHTML = ICONS[s.phase] || '';
        $('.classic-title').textContent = s.title;
        $('.classic-timer').textContent = s.timerShown ? s.timer : '';
        s.levels.slice(-5).forEach((level, i) => { bars[i].style.height = `${3 + Math.floor(11 * Math.min(1, (level / .5) ** .6))}px`; });
        $('.classic-hint').innerHTML = s.hint;
        $('.classic-detail').textContent = s.detail;
      },
      destroy() { node.remove(); },
    };
  },
});
