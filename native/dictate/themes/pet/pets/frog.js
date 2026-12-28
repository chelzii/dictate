// 小蛙: sleeps on a lily pad blowing a nose bubble, the bubble pops when it wakes,
// its throat sac inflates with your voice, it catches flies with its tongue while transcribing,
// leaps on success, sinks into the pond when cancelled and goes dizzy on errors.
DictatePets.register({
  id: 'frog',
  name: '小蛙',
  colors: { light: '#eafff1', color: '#6fe0a0', deep: '#2fb870' },
  svg: (G, ink) => `
    <ellipse cx="50" cy="91" rx="33" ry="7" fill="#1e5c42"/>
    <path d="M50 91 L80 88.5" stroke="#163f2f" stroke-width="1.4"/>
    <g class="pet-all r-all"><g class="r-sq">
      <g class="f r-legs" fill="${G}"><ellipse cx="37" cy="92" rx="4.5" ry="8"/><ellipse cx="63" cy="92" rx="4.5" ry="8"/></g>
      <g class="r-bump r-bump-l"><circle cx="35" cy="46" r="12" fill="${G}"/></g>
      <g class="r-bump r-bump-r"><circle cx="65" cy="46" r="12" fill="${G}"/></g>
      <path d="M18 72 C18 54 32 48 50 48 C68 48 82 54 82 72 C82 85 68 90 50 90 C32 90 18 85 18 72 Z" fill="${G}"/>
      <ellipse cx="50" cy="79" rx="18" ry="8.5" fill="#fff" opacity=".16"/>
      <g class="r-cheeks"><ellipse cx="28" cy="69" rx="5" ry="3" fill="#ff8fb0" opacity=".38"/><ellipse cx="72" cy="69" rx="5" ry="3" fill="#ff8fb0" opacity=".38"/></g>
      <g class="f r-open"><g class="r-blink"><g class="r-look">
        <ellipse cx="35" cy="46" rx="4.4" ry="5" fill="${ink}"/><ellipse cx="65" cy="46" rx="4.4" ry="5" fill="${ink}"/>
        <circle cx="36.6" cy="44.2" r="1.5" fill="#fff"/><circle cx="66.6" cy="44.2" r="1.5" fill="#fff"/>
      </g></g></g>
      <g class="f r-sleep" fill="none" stroke="${ink}" stroke-width="2.2" stroke-linecap="round"><path d="M30 46 Q35 50 40 46"/><path d="M60 46 Q65 50 70 46"/></g>
      <g class="f r-happy" fill="none" stroke="${ink}" stroke-width="2.4" stroke-linecap="round"><path d="M30 47 Q35 41 40 47"/><path d="M60 47 Q65 41 70 47"/></g>
      <g class="f r-flat" stroke="${ink}" stroke-width="2.4" stroke-linecap="round"><path d="M30 47 H40"/><path d="M60 47 H70"/></g>
      <g class="f r-spiral" fill="none" stroke="${ink}" stroke-width="1.4" stroke-linecap="round">
        <path class="sp" d="M35 46 m-1 0 a1 1 0 1 1 2 0 a2 2 0 1 1 -4 0 a3 3 0 1 1 6 0 a4 4 0 1 1 -8 0"/>
        <path class="sp" d="M65 46 m-1 0 a1 1 0 1 1 2 0 a2 2 0 1 1 -4 0 a3 3 0 1 1 6 0 a4 4 0 1 1 -8 0"/></g>
      <circle cx="46" cy="60" r="1.1" fill="${ink}" opacity=".55"/><circle cx="54" cy="60" r="1.1" fill="${ink}" opacity=".55"/>
      <path class="f r-mouth" d="M34 68 Q50 77 66 68" fill="none" stroke="${ink}" stroke-width="1.8" stroke-linecap="round"/>
      <path class="f r-grin" d="M34 67 Q50 83 66 67 Q50 73 34 67 Z" fill="#7a2a3a" stroke="${ink}" stroke-width="1.4" stroke-linejoin="round"/>
      <path class="f r-frown" d="M40 73 Q50 67 60 73" fill="none" stroke="${ink}" stroke-width="1.8" stroke-linecap="round"/>
      <ellipse class="f r-sac" cx="50" cy="79" rx="12" ry="8" fill="#effff5" opacity=".95"/>
    </g></g>
    <ellipse class="f r-water" cx="50" cy="94" rx="40" ry="10" fill="#14324a" opacity=".92"/>
    <g class="f r-bubble"><circle cx="61" cy="60" r="7" fill="rgba(200,240,255,.28)" stroke="rgba(255,255,255,.85)" stroke-width="1"/><circle cx="59" cy="57.5" r="1.4" fill="#fff"/></g>
    <g class="f r-popfx" stroke="#fff" stroke-width="1.6" stroke-linecap="round"><path d="M61 50 v-4 M70 54 l3 -3 M71 62 h4 M52 53 l-3 -3"/></g>
    <g class="f r-fly"><g class="r-fly-path"><ellipse class="w" cx="0" cy="-2.6" rx="3" ry="1.7" fill="rgba(255,255,255,.85)"/><circle r="2.3" fill="#2b2f45"/></g></g>
    <path class="f r-tongue" d="M55 71 L84 40" stroke="#ff7a9a" stroke-width="3.2" stroke-linecap="round" fill="none" stroke-dasharray="43"/>
    <ellipse class="f r-ripple" cx="50" cy="91" rx="33" ry="7" fill="none" stroke="rgba(170,255,215,.7)" stroke-width="1.4"/>
    <g class="f r-stars" fill="#fff3a8"><path d="M50 22 l1.4 3.4 3.4 1.4 -3.4 1.4 -1.4 3.4 -1.4 -3.4 -3.4 -1.4 3.4 -1.4z"/>
      <path d="M30 34 l1.2 2.8 2.8 1.2 -2.8 1.2 -1.2 2.8 -1.2 -2.8 -2.8 -1.2 2.8 -1.2z"/><path d="M70 34 l1.2 2.8 2.8 1.2 -2.8 1.2 -1.2 2.8 -1.2 -2.8 -2.8 -1.2 2.8 -1.2z"/></g>
    <g class="f r-sink" fill="none" stroke="rgba(200,240,255,.75)" stroke-width="1.2"><circle cx="40" cy="80" r="2.2"/><circle cx="58" cy="82" r="1.6"/><circle cx="50" cy="78" r="1.2"/></g>
    <path class="f r-sweat" d="M80 44 q4 6 0 8 q-4 -2 0 -8z" fill="#bfe3ff"/>`,
});
