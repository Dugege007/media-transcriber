'use strict'
const glyphs = {
  learning:'M3 6a3 3 0 0 1 3-3h13a2 2 0 0 1 2 2v16H6a3 3 0 0 1 0-6h15M3 6v12M8 8v3m4-5v7m4-5v3',
  library:'M3 4v16M7 4h4v16H7zM14 5l4-1 4 15-4 1z',
  queue:'M4 5h16M4 12h9M4 19h6M16 14v7l6-3.5z',
  series:'M3 10h18v11H3zM5 6h14M8 2h8M10 13l5 2.5-5 2.5z',
  person:'M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0M4 21c0-9 16-9 16 0',
  people:'M13 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0M2 20c0-8 14-8 14 0M16 4c5 1 5 7 0 8M18 15c3 1 4 3 4 5',
  notes:'M5 3h14v18H5zM3 7h4M3 12h4M3 17h4M10 8h5M10 12h4',
  settings:'M4 6h9m5 0h2M4 12h2m5 0h9M4 18h9m5 0h2M18 6a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M11 12a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M18 18a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0',
  link:'M10 13a5 5 0 0 0 7 .5l4-4a5 5 0 0 0-7-7L11.5 5M14 11a5 5 0 0 0-7-.5l-4 4a5 5 0 0 0 7 7l2.5-2.5',
  plus:'M5 12h14M12 5v14',cross:'M6 6l12 12M18 6 6 18',back:'M20 12H4m7-7-7 7 7 7',
  next:'M4 12h16m-7-7 7 7-7 7',down:'m6 9 6 6 6-6',right:'m9 6 6 6-6 6',
  play:'M7 4v16l13-8z',pause:'M8 5v14M16 5v14',stop:'M5 5h14v14H5z',
  video:'M3 5h13v14H3zM16 10l5-4v12l-5-4',
  audio:'M3 15v-4c0-12 18-12 18 0v4M3 13h4v7H5q-2 0-2-2zM21 13h-4v7h2q2 0 2-2z',
  upload:'M3 15v5h18v-5M12 15V3m-5 5 5-5 5 5',
  file:'M5 3h10l5 5v13H5zM14 3v6h6M9 14h7M9 17h4',
  folder:'M3 5h7l2 3h9v12H3z',menu:'M3 6h18M3 12h18M3 18h18',
  search:'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0m-2 5 6 6',
  save:'M4 15v5h16v-5M12 3v12m-5-5 5 5 5-5',edit:'M3 21l1-5L17 3l4 4L8 20zM14 6l4 4',
  check:'M4 12l5 5L20 6',clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v5l3 2',
  mic:'M9 6a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0zM5 10v2c0 9 14 9 14 0v-2M12 19v3',
  sound:'M3 10v4m4-8v12m5-15v18m5-15v12m4-8v4',star:'M5 3h14v18l-7-5-7 5z',
  device:'M3 4h18v13H3zM12 17v4M7 21h10',grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  list:'M3 5h2m4 0h12M3 12h2m4 0h12M3 19h2m4 0h12',
  copy:'M8 8h12v13H8zM15 8V3H3v13h5',off:'M12 2v10M6 5a9 9 0 1 0 12 0',
  lock:'M5 10h14v11H5zM8 10V7a4 4 0 1 1 8 0v3M12 14v3',
  globe:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M3 12h18M12 3q-8 9 0 18 8-9 0-18',
  history:'M4 10a8.5 8.5 0 1 1 2 8M4 4v6h6M12 8v5l3 1',
  help:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M9 9c0-4 6-4 6 0 0 2-3 2-3 5M12 17v.2'
}
function icon(name,size=19){
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${glyphs[name]||glyphs.file}"/></svg>`
}
// An original coastline built from curves. Scales with the local page and needs no CDN.
function coast() {
  const waves=Array.from({length:19},(_,i)=>`<path d="M0 ${205+i*2} Q120 ${115+i*7} 260 ${156+i*3}T580 ${160+i*5} T950 ${148+i*6}" fill="none" stroke="#e9ffde" stroke-width="1" opacity="${.44-i*.016}"/>`).join('')
  const bars=Array.from({length:53},(_,i)=>{
    const ht=6+(Math.cos(i/4)*.4+.6)*(Math.sin(i*7.31)+1.47)*27
    return `<path d="M${452+i*6} ${153-ht/2}v${ht}" stroke="#f5ffed" stroke-width="3" stroke-linecap="round" opacity=".87"/>`
  }).join('')
  return `<svg class="coast" viewBox="0 0 900 260" preserveAspectRatio="xMaxYMid slice" aria-hidden="true">
  <defs><linearGradient id="sky" x1=".08" x2=".95" y1=".6" y2=".2"><stop stop-color="#104f4c"/><stop offset=".58" stop-color="#438c7f"/><stop offset="1" stop-color="#add3ae"/></linearGradient><linearGradient id="fog"><stop offset=".07" stop-color="#104f4c"/><stop offset=".6" stop-color="#104f4c" stop-opacity="0"/></linearGradient></defs>
  <path fill="url(#sky)" d="M0 0h900v260H0z"/><circle cx="711" cy="88" r="49" fill="#ffe4a9"/>
  <path fill="#72a998" d="M280 150Q367 52 463 104T649 100Q700 77 749 99L846 61 900 88V260H0Z"/>
  <path fill="#34796e" d="M323 142Q367 91 435 120T620 136L719 111Q796 102 846 74T960 31V260H0Z"/>
  <path fill="#105a56" d="M0 145Q386 106 465 143T725 151Q803 137 860 101L900 85V260H0Z"/>
  <path fill="#0a4745" d="M0 203Q177 128 363 170T715 182Q836 215 900 168V260H0Z"/>
  <path d="M567 61q6-1 10 5 3-8 10-10m15-11q6-1 10 5 3-8 10-10" stroke="#235c51" stroke-width="2" fill="none"/>
  ${waves}${bars}<path fill="url(#fog)" d="M0 0h900v260H0z"/></svg>`
}
