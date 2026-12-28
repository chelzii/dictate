// 小猫: curls into a loaf to sleep (tail tip twitching), stretches and yawns awake, big pupils and a swishing
// tail while listening, bats a yarn ball while transcribing, puffs up when something goes wrong.
(() => {
  const spikes = (() => {
    const pts = [];
    for (let i = 0; i < 22; i++) {
      const a = (i / 22) * Math.PI * 2, r = i % 2 ? 1 : 1.2;
      pts.push(`${(50 + Math.cos(a) * 30 * r).toFixed(1)} ${(62 + Math.sin(a) * 28 * r).toFixed(1)}`);
    }
    return 'M' + pts.join(' L') + ' Z';
  })();

  DictatePets.register({
    id: 'kitty',
    name: '小猫',
    colors: { light: '#fff2e6', color: '#ffa16b', deep: '#ee6a3a' },
    svg: (G, ink) => `
      <g class="pet-all k-all"><g class="k-sq">
        <path class="f k-fur" d="${spikes}" fill="${G}" stroke="${G}" stroke-width="3" stroke-linejoin="round"/>
        <g class="k-tail"><path d="M70 80 C86 82 93 70 88 56" stroke="${G}" stroke-width="7" fill="none" stroke-linecap="round"/></g>
        <g class="k-ear k-ear-l"><path d="M28 48 L31 22 L48 35 Z" fill="${G}" stroke="${G}" stroke-width="5" stroke-linejoin="round"/><path d="M32.5 41 L33.5 29 L42 35.5 Z" fill="#ffb3a7" opacity=".7"/></g>
        <g class="k-ear k-ear-r"><path d="M72 48 L69 22 L52 35 Z" fill="${G}" stroke="${G}" stroke-width="5" stroke-linejoin="round"/><path d="M67.5 41 L66.5 29 L58 35.5 Z" fill="#ffb3a7" opacity=".7"/></g>
        <path d="M22 64 C22 42 34 33 50 33 C66 33 78 42 78 64 C78 80 66 88 50 88 C34 88 22 80 22 64 Z" fill="${G}"/>
        <g class="k-face">
          <ellipse cx="33" cy="70" rx="5" ry="3" fill="#ff8fa0" opacity=".35"/><ellipse cx="67" cy="70" rx="5" ry="3" fill="#ff8fa0" opacity=".35"/>
          <g class="f k-open"><g class="k-blink"><g class="k-look">
            <ellipse cx="41" cy="59" rx="3.3" ry="4.6" fill="${ink}"/><ellipse cx="59" cy="59" rx="3.3" ry="4.6" fill="${ink}"/>
            <circle cx="42.1" cy="57.3" r="1.2" fill="#fff"/><circle cx="60.1" cy="57.3" r="1.2" fill="#fff"/>
          </g></g></g>
          <g class="f k-big"><g class="k-blink">
            <ellipse cx="41" cy="59" rx="5" ry="5.6" fill="${ink}"/><ellipse cx="59" cy="59" rx="5" ry="5.6" fill="${ink}"/>
            <circle cx="42.8" cy="56.8" r="1.9" fill="#fff"/><circle cx="60.8" cy="56.8" r="1.9" fill="#fff"/>
            <circle cx="39.3" cy="61" r=".9" fill="#fff"/><circle cx="57.3" cy="61" r=".9" fill="#fff"/>
          </g></g>
          <g class="f k-wide"><circle cx="41" cy="59" r="5.2" fill="#fff" stroke="${ink}" stroke-width="1.4"/><circle cx="59" cy="59" r="5.2" fill="#fff" stroke="${ink}" stroke-width="1.4"/>
            <circle cx="41" cy="59" r="1.5" fill="${ink}"/><circle cx="59" cy="59" r="1.5" fill="${ink}"/></g>
          <g class="f k-sleep" fill="none" stroke="${ink}" stroke-width="2.2" stroke-linecap="round"><path d="M36.5 59 Q41 63 45.5 59"/><path d="M54.5 59 Q59 63 63.5 59"/></g>
          <g class="f k-happy" fill="none" stroke="${ink}" stroke-width="2.4" stroke-linecap="round"><path d="M36.5 60 Q41 54 45.5 60"/><path d="M54.5 60 Q59 54 63.5 60"/></g>
          <g class="f k-meh"><path d="M35.5 58 H46.5 M53.5 58 H64.5" stroke="${ink}" stroke-width="2" stroke-linecap="round"/>
            <path d="M38 58.5 a3 2.6 0 0 0 6 0z M56 58.5 a3 2.6 0 0 0 6 0z" fill="${ink}"/></g>
          <path d="M48 64 h4 l-2 2.4z" fill="#ff7f93"/>
          <path class="f k-mouth" d="M46 67.5 Q48 70.2 50 67.5 Q52 70.2 54 67.5" fill="none" stroke="${ink}" stroke-width="1.5" stroke-linecap="round"/>
          <ellipse class="f k-yawn" cx="50" cy="71" rx="3.6" ry="4.6" fill="#7a2a3a"/>
          <ellipse class="f k-o" cx="50" cy="70.5" rx="2" ry="2.5" fill="#7a2a3a"/>
          <g stroke="${ink}" stroke-opacity=".45" stroke-width="1.1" stroke-linecap="round">
            <path d="M30 65 L19 63 M30 68.5 L19 70"/><path d="M70 65 L81 63 M70 68.5 L81 70"/></g>
        </g>
        <g class="f k-paw"><ellipse cx="38" cy="84" rx="5.5" ry="4.2" fill="${G}"/><path d="M36 82.5 v3 M39.5 82.5 v3" stroke="${ink}" stroke-opacity=".3" stroke-width="1"/></g>
      </g></g>
      <g class="f k-yarn"><g class="k-roll"><circle cx="25" cy="85" r="7" fill="#ff7aa8"/>
        <path d="M19.5 81.5 q5.5 3.5 11 0 M18.5 86 q6.5 3.5 13 0 M22 91 q3.5 -7 7 -11" stroke="#c9457a" fill="none" stroke-width="1.2"/></g>
        <path d="M31 88 q6 5 12 1" stroke="#ff7aa8" fill="none" stroke-width="1.2"/></g>
      <path class="f k-heart" d="M79 30 c-3 -4.5 -9.5 -1.5 -6.5 4 l6.5 6.5 6.5 -6.5 c3 -5.5 -3.5 -8.5 -6.5 -4z" fill="#ff7aa8"/>
      <g class="f k-purr" stroke="rgba(255,255,255,.6)" fill="none" stroke-width="1.6" stroke-linecap="round"><path d="M13 57 q-3 3.5 0 7"/><path d="M8 55 q-4 5.5 0 11"/><path d="M87 57 q3 3.5 0 7"/><path d="M92 55 q4 5.5 0 11"/></g>
      <g class="f z"><text x="75" y="38">z</text><text x="84" y="28" style="font-size:9px">z</text></g>
      <g class="f k-dots" fill="rgba(255,255,255,.7)"><circle cx="76" cy="30" r="1.8"/><circle cx="82" cy="30" r="1.8"/><circle cx="88" cy="30" r="1.8"/></g>
      <path class="f k-sweat" d="M80 38 q4 6 0 8 q-4 -2 0 -8z" fill="#bfe3ff"/>`,
  });
})();
