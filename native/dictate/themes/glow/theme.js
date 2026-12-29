// 浮光: dark tinted glass with light inside, one colour for the whole flow.
DictateThemes.register({
  id: 'glow',
  mount(root, opts) {
    const ICONS = {
      done: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 8.5l3.2 3L13 4.5"/></svg>',
      copied: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="5" y="5" width="8" height="8" rx="2"/><path d="M3 10V4a1 1 0 011-1h6"/></svg>',
      cancelled: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 4l8 8M12 4l-8 8"/></svg>',
      error: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M8 2.5l6 11H2z" stroke-linejoin="round"/><path d="M8 7v3M8 12v.1"/></svg>',
    };
    const node = DictateKit.el('div', 'glow', `
      <div class="glow-aura"></div>
      <div class="glow-body">
        <div class="glow-light"></div><div class="glow-light b"></div><div class="glow-sweep"></div>
        <span class="glow-orb"></span><span class="glow-icon"></span>
        <div class="glow-text"><span class="glow-title"></span><span class="glow-sub"></span><span class="glow-hint"></span></div>
        <div class="glow-wave">${'<i></i>'.repeat(14)}</div>
        <div class="glow-meta"><div class="glow-jobs"></div><span class="glow-time"></span><span class="glow-key"></span></div>
        <div class="glow-limit"><i></i></div>
      </div>
      <div class="glow-rim"></div>`);
    node.dataset.tone = opts.tone || 'violet';
    root.appendChild(node);
    const $ = s => node.querySelector(s);
    const bars = [...node.querySelectorAll('.glow-wave i')];
    let phase = null;
    return {
      update(s) {
        if (s.phase !== phase) {
          phase = s.phase;
          node.dataset.phase = phase;
          node.classList.toggle('iconic', !!ICONS[phase]);
          $('.glow-icon').innerHTML = ICONS[phase] || '';
          node.classList.remove('flash'); void node.offsetWidth;
          if (ICONS[phase]) node.classList.add('flash');
        }
        // Key hints only take room when they ask for action, or while the pointer is on the capsule.
        const hint = phase !== 'idle' && (s.hintImportant || s.hover) ? s.hint : '';
        node.classList.toggle('warn', !!s.warning);
        node.classList.toggle('has-sub', !!(s.detail || hint));
        $('.glow-title').textContent = s.title;
        $('.glow-sub').textContent = s.detail;
        $('.glow-hint').innerHTML = hint;
        node.style.setProperty('--lv', (phase === 'recording' ? s.level : 0).toFixed(3));
        if (phase === 'recording') {
          const levels = s.levels.slice(-bars.length);
          bars.forEach((bar, i) => { bar.style.height = `${3 + (levels[i] || 0) * 18}px`; });
          $('.glow-limit i').style.width = `${Math.min(100, s.progress * 100)}%`;
        }
        $('.glow-time').textContent = s.timerShown ? s.timer : '';
        $('.glow-key').innerHTML = phase === 'idle' ? s.hint : '';
        $('.glow-jobs').innerHTML = phase === 'transcribing' && s.jobs > 1 ? '<i></i>'.repeat(Math.min(s.jobs, 5)) : '';
      },
      destroy() { node.remove(); },
    };
  },
  // Docked and idle: a slim glass tab with the colour's light inside.
  handle(root, opts) {
    const node = DictateKit.el('div', 'glow-tab', '<div class="glow-tab-body"><i></i></div>');
    node.dataset.tone = opts.tone || 'violet';
    root.appendChild(node);
    return {
      update(s) {
        node.dataset.edge = s.edge || 'right';
        for (const name of ['hover', 'pending', 'full']) node.classList.toggle(name, !!s[name]);
      },
      destroy() { node.remove(); },
    };
  },
});
