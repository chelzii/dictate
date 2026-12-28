// 小兔: lop ears while asleep, an ear turned toward the voice while listening,
// nibbles a carrot while transcribing, crossed ears when something goes wrong.
DictatePets.register({
  id: 'bunny',
  name: '小兔',
  colors: { light: '#eef4ff', color: '#8fb6ff', deep: '#5a86f0' },
  svg: (G, ink) => `
    <g class="pet-all b-all"><g class="b-sq">
      <g class="b-ear b-ear-l"><ellipse cx="39" cy="27" rx="7.5" ry="17" fill="${G}"/><ellipse cx="39" cy="29" rx="3.2" ry="11" fill="#ffb8d0" opacity=".6"/></g>
      <g class="b-ear b-ear-r"><ellipse cx="61" cy="27" rx="7.5" ry="17" fill="${G}"/><ellipse cx="61" cy="29" rx="3.2" ry="11" fill="#ffb8d0" opacity=".6"/></g>
      <path d="M22 64 C22 42 34 32 50 32 C66 32 78 42 78 64 C78 80 66 88 50 88 C34 88 22 80 22 64 Z" fill="${G}"/>
      <g class="b-cheeks"><ellipse cx="33" cy="70" rx="5" ry="3" fill="#ff8fb0" opacity=".4"/><ellipse cx="67" cy="70" rx="5" ry="3" fill="#ff8fb0" opacity=".4"/></g>
      <g class="f b-open"><g class="b-blink"><g class="b-look">
        <ellipse cx="41" cy="59" rx="3.4" ry="4.4" fill="${ink}"/><ellipse cx="59" cy="59" rx="3.4" ry="4.4" fill="${ink}"/>
        <circle cx="42.2" cy="57.4" r="1.2" fill="#fff"/><circle cx="60.2" cy="57.4" r="1.2" fill="#fff"/>
      </g></g></g>
      <g class="f b-sleep" fill="none" stroke="${ink}" stroke-width="2.2" stroke-linecap="round"><path d="M36.5 59 Q41 63 45.5 59"/><path d="M54.5 59 Q59 63 63.5 59"/></g>
      <g class="f b-happy" fill="none" stroke="${ink}" stroke-width="2.4" stroke-linecap="round"><path d="M36.5 60 Q41 54 45.5 60"/><path d="M54.5 60 Q59 54 63.5 60"/></g>
      <g class="f b-flat" stroke="${ink}" stroke-width="2.4" stroke-linecap="round"><path d="M37 60 H45"/><path d="M55 60 H63"/></g>
      <g class="f b-brow" stroke="${ink}" stroke-width="2" stroke-linecap="round"><path d="M35 51 L45 48"/><path d="M65 51 L55 48"/></g>
      <path class="f b-mouth" d="M46.5 67 q1.75 2.2 3.5 0 q1.75 2.2 3.5 0" fill="none" stroke="${ink}" stroke-width="1.6" stroke-linecap="round"/>
      <path class="f b-wobble" d="M45 69 q2.5 -2.5 5 0 q2.5 2.5 5 0" fill="none" stroke="${ink}" stroke-width="1.6" stroke-linecap="round"/>
      <path class="f b-smile" d="M44.5 66.5 Q50 73.5 55.5 66.5 Z" fill="#7a2a3a" stroke="${ink}" stroke-width="1.4" stroke-linejoin="round"/>
      <ellipse class="f b-chew" cx="50" cy="68.5" rx="2.8" ry="2" fill="#7a2a3a"/>
      <g class="f b-carrot"><g class="b-carrot-eat"><g class="b-carrot-jit">
        <path d="M51 70 L80 64 Q84 69.5 80 75 Z" fill="#ff9a3c"/>
        <path d="M61 69.6 l3 -1 M69 70.8 l3 -1.1 M74 67.6 l2.4 -.8" stroke="#d9661c" stroke-width="1.2" stroke-linecap="round"/>
        <path d="M80 66.5 l8 -6 M81.5 69.5 h10 M80 72.5 l8 6" stroke="#4cc97a" stroke-width="3" stroke-linecap="round"/>
      </g></g></g>
    </g></g>
    <g class="f z"><text x="74" y="40">z</text><text x="83" y="30" style="font-size:9px">z</text></g>
    <g class="f b-waves" fill="none" stroke-width="2.4" stroke-linecap="round"><path d="M82 15 q5 7 0 14"/><path d="M89 10 q9 12 0 24"/></g>
    <g class="f b-crumbs" fill="#ffad5c"><circle cx="53" cy="77" r="1.4"/><circle cx="57" cy="76" r="1"/><circle cx="50" cy="78" r="1"/></g>
    <g class="f b-spark" fill="#fff6c2"><path d="M80 26 l2 5 5 2 -5 2 -2 5 -2 -5 -5 -2 5 -2z"/><path class="s2" d="M18 34 l1.4 3.4 3.4 1.4 -3.4 1.4 -1.4 3.4 -1.4 -3.4 -3.4 -1.4 3.4 -1.4z"/></g>
    <path class="f b-sweat" d="M77 40 q4 6 0 8 q-4 -2 0 -8z" fill="#bfe3ff"/>
    <g class="f b-sigh" fill="rgba(255,255,255,.55)"><circle cx="30" cy="74" r="3"/><circle cx="25" cy="72" r="3.6"/><circle cx="20" cy="75" r="2.6"/></g>`,
});
