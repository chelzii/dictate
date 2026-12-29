// 宠物: a black capsule with one animated pet. Each pet is its own drawing with its own
// per-phase animations (pets/<id>.js + pets/<id>.css), registered below and listed in theme.json.
window.DictatePets = (() => {
  const pets = new Map();
  return { register: p => pets.set(p.id, p), get: id => pets.get(id), first: () => pets.values().next().value };
})();

(() => {
  const VERBS = {
    idle: '在打盹', starting: '醒啦', recording: '正在听', transcribing: '在转写', cancelling: '在收拾',
    closing: '去睡啦', done: '写好啦', copied: '已复制', cancelled: '不写了', error: '卡住了',
  };
  // Phases without their own animation borrow the closest one.
  const LOOK = { cancelling: 'cancelled', closing: 'idle' };
  let seq = 0;

  function drawing(pet) {
    const gid = `petg${++seq}`;
    return `<svg class="pet-svg" viewBox="0 0 100 100">
      <defs><radialGradient id="${gid}" cx="38%" cy="28%" r="78%">
        <stop offset="0" stop-color="${pet.colors.light}"/><stop offset=".55" stop-color="${pet.colors.color}"/>
        <stop offset="1" stop-color="${pet.colors.deep}"/></radialGradient></defs>
      ${pet.svg(`url(#${gid})`, '#1b2238')}
    </svg>`;
  }

  DictateThemes.register({
    id: 'pet',
    mount(root, opts) {
      const pet = DictatePets.get(opts.pet) || DictatePets.first();
      const R = 25, C = 2 * Math.PI * R;
      const node = DictateKit.el('div', `pet pet-${pet.id}`, `
        <div class="pet-capsule">
          <div class="pet-stage">
            <svg class="pet-ring" viewBox="0 0 54 54"><circle class="track" cx="27" cy="27" r="${R}"/>
              <circle class="prog" cx="27" cy="27" r="${R}" stroke-dasharray="${C}" stroke-dashoffset="${C}"/></svg>
            ${drawing(pet)}
          </div>
          <div class="pet-text"><div class="pet-line"></div><div class="pet-sub"></div><div class="pet-hint"></div></div>
          <div class="pet-meta"><span class="pet-jobs"></span><span class="pet-time"></span><span class="pet-key"></span></div>
        </div>`);
      node.style.setProperty('--c', pet.colors.color);
      root.appendChild(node);
      const $ = s => node.querySelector(s);
      const prog = $('.pet-ring .prog');
      return {
        update(s) {
          // Key hints only take room when they ask for action, or while the pointer is on the capsule.
          const hint = s.phase !== 'idle' && (s.hintImportant || s.hover) ? s.hint : '';
          node.dataset.phase = LOOK[s.phase] || s.phase;
          node.classList.toggle('warn', !!s.warning);
          node.classList.toggle('has-sub', !!(s.detail || hint));
          $('.pet-line').textContent = VERBS[s.phase] || s.title;
          $('.pet-sub').textContent = s.detail;
          $('.pet-hint').innerHTML = hint;
          node.style.setProperty('--lv', (s.phase === 'recording' ? s.level : 0).toFixed(3));
          if (s.phase === 'recording') prog.style.strokeDashoffset = C * (1 - Math.min(1, s.progress));
          else if (s.phase === 'transcribing') prog.style.strokeDashoffset = C * 0.75;
          $('.pet-time').textContent = s.timerShown ? s.timer : '';
          const jobs = s.phase === 'transcribing' ? s.jobs : 0;
          $('.pet-jobs').textContent = jobs > 1 ? `${jobs} 段` : '';
          $('.pet-jobs').classList.toggle('on', jobs > 1);
          $('.pet-key').innerHTML = s.phase === 'idle' ? s.hint : '';
        },
        destroy() { node.remove(); },
      };
    },
    // Docked and idle: the pet keeps sleeping in a small tab against the screen edge.
    handle(root, opts) {
      const pet = DictatePets.get(opts.pet) || DictatePets.first();
      const node = DictateKit.el('div', `pet-tab pet-${pet.id}`, `<div class="pet-tab-body">${drawing(pet)}<i class="pet-tab-dot"></i></div>`);
      node.dataset.phase = 'idle';
      node.style.setProperty('--c', pet.colors.color);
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
})();
