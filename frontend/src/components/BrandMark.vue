<!--
  应用标识：造型与 desktop/assets/icon.svg、frontend/public/favicon.svg 完全一致
  （暖黑圆角方底 + 金色卡通 Agent 机器人：圆眼带菱形星光高光、头顶四角星天线、菱形耳与胸口灯 + 两颗伴星）。
  尺寸由外部容器控制，svg 铺满容器；天线星缓慢呼吸、眼睛偶发眨动、伴星错峰闪烁。
-->
<template>
  <svg viewBox="0 0 64 64" aria-hidden="true">
    <defs>
      <linearGradient id="brand-bg" x1="0.1" y1="0" x2="0.9" y2="1">
        <stop offset="0" stop-color="#2c2431" />
        <stop offset="0.5" stop-color="#16121c" />
        <stop offset="1" stop-color="#09070f" />
      </linearGradient>
      <radialGradient id="brand-glow" cx="0.5" cy="0.5" r="0.5">
        <stop offset="0" stop-color="#ffd989" stop-opacity="0.26" />
        <stop offset="0.55" stop-color="#ffb24d" stop-opacity="0.07" />
        <stop offset="1" stop-color="#ffb24d" stop-opacity="0" />
      </radialGradient>
      <linearGradient id="brand-gold" x1="0.22" y1="0" x2="0.78" y2="1">
        <stop offset="0" stop-color="#fff8e0" />
        <stop offset="0.42" stop-color="#ffdf8e" />
        <stop offset="0.8" stop-color="#f6b646" />
        <stop offset="1" stop-color="#e39a2e" />
      </linearGradient>
      <linearGradient id="brand-gold2" x1="0.2" y1="0" x2="0.8" y2="1">
        <stop offset="0" stop-color="#fff4d2" />
        <stop offset="1" stop-color="#f3b244" />
      </linearGradient>
      <linearGradient id="brand-face" x1="0.2" y1="0" x2="0.8" y2="1">
        <stop offset="0" stop-color="#261e2b" />
        <stop offset="1" stop-color="#0f0b14" />
      </linearGradient>
      <linearGradient id="brand-edge" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stop-color="#ffe2a0" stop-opacity="0.55" />
        <stop offset="0.45" stop-color="#ffe2a0" stop-opacity="0.02" />
        <stop offset="1" stop-color="#ffe2a0" stop-opacity="0.2" />
      </linearGradient>
      <filter id="brand-glowgold" x="-40%" y="-40%" width="180%" height="180%">
        <feDropShadow dx="0" dy="0.4" stdDeviation="1.5" flood-color="#ffb24d" flood-opacity="0.42" />
      </filter>
    </defs>
    <rect x="2" y="2" width="60" height="60" rx="15.4" fill="url(#brand-bg)" />
    <circle cx="32" cy="32" r="27" fill="url(#brand-glow)" />
    <rect x="31.1" y="15" width="1.8" height="5.4" rx="0.9" fill="url(#brand-gold2)" />
    <g class="bm-main" filter="url(#brand-glowgold)">
      <path
        d="M32 7.2 Q31.55 12.05 37 12.5 Q31.55 12.95 32 17.6 Q32.45 12.95 27 12.5 Q32.45 12.05 32 7.2 Z"
        fill="url(#brand-gold)"
      />
    </g>
    <path d="M10.4 28.6 L13.4 32 L10.4 35.4 L7.4 32 Z" fill="url(#brand-gold2)" opacity="0.92" />
    <path d="M53.6 28.6 L56.6 32 L53.6 35.4 L50.6 32 Z" fill="url(#brand-gold2)" opacity="0.92" />
    <path
      d="M21 47 L43 47 Q47 47 48.5 52.5 L49 54.8 Q32 58.5 15 54.8 L15.5 52.5 Q17 47 21 47 Z"
      fill="url(#brand-gold)"
      opacity="0.95"
    />
    <path class="bm-core" d="M32 49.2 L34.4 51.6 L32 54 L29.6 51.6 Z" fill="#fff8e0" opacity="0.92" />
    <rect x="12" y="19" width="40" height="29" rx="11.5" fill="url(#brand-gold)" stroke="url(#brand-edge)" stroke-width="0.9" />
    <path d="M17 22.8 Q32 19.2 47 22.8" fill="none" stroke="#fff8e0" stroke-opacity="0.55" stroke-width="1.2" stroke-linecap="round" />
    <rect x="16.2" y="23.6" width="31.6" height="18.6" rx="7.6" fill="url(#brand-face)" />
    <rect
      x="16.2"
      y="23.6"
      width="31.6"
      height="18.6"
      rx="7.6"
      fill="none"
      stroke="#ffe2a0"
      stroke-opacity="0.28"
      stroke-width="0.8"
    />
    <g class="bm-eyes">
      <circle cx="24.6" cy="31.2" r="4.4" fill="#fff8e0" />
      <circle cx="24.6" cy="31.8" r="2.35" fill="#1b1520" />
      <path d="M23.4 29.4 L24.15 30.75 L23.4 32.1 L22.65 30.75 Z" fill="#ffffff" />
      <circle cx="39.4" cy="31.2" r="4.4" fill="#fff8e0" />
      <circle cx="39.4" cy="31.8" r="2.35" fill="#1b1520" />
      <path d="M38.2 29.4 L38.95 30.75 L38.2 32.1 L37.45 30.75 Z" fill="#ffffff" />
    </g>
    <path d="M29.4 38 Q32 40.2 34.6 38" fill="none" stroke="#ffdf8e" stroke-width="1.5" stroke-linecap="round" />
    <g class="bm-s1" filter="url(#brand-glowgold)">
      <path
        d="M48.3 7.8 Q47.96 13.74 53.9 13.4 Q48.64 13.06 48.3 19 Q47.96 13.06 42.7 13.4 Q48.64 13.74 48.3 7.8 Z"
        fill="url(#brand-gold2)"
      />
    </g>
    <g class="bm-s2">
      <path
        d="M11.3 45.9 Q11.1 49.4 14.6 49.2 Q11.5 49 11.3 52.5 Q11.1 49 8 49.2 Q11.5 49.4 11.3 45.9 Z"
        fill="#ffdc92"
        opacity="0.82"
      />
    </g>
    <rect x="2" y="2" width="60" height="60" rx="15.4" fill="none" stroke="url(#brand-edge)" stroke-width="1.2" />
  </svg>
</template>

<style scoped>
.bm-main {
  transform-box: view-box;
  transform-origin: 32px 12.5px;
  animation: bmBreath 5.2s var(--ease-soft, ease-in-out) infinite;
}
.bm-core {
  transform-box: view-box;
  transform-origin: 32px 51.6px;
  animation: bmCorePulse 5.2s var(--ease-soft, ease-in-out) infinite;
}
.bm-eyes {
  transform-box: view-box;
  transform-origin: 32px 31.2px;
  animation: bmBlink 6.4s ease-in-out infinite;
}
.bm-s1 {
  transform-box: view-box;
  transform-origin: 48.3px 13.4px;
  animation: bmTwinkle 3.8s var(--ease-soft, ease-in-out) -0.7s infinite;
}
.bm-s2 {
  transform-box: view-box;
  transform-origin: 11.3px 49.2px;
  animation: bmTwinkle 3.8s var(--ease-soft, ease-in-out) -2.3s infinite;
}

@keyframes bmBreath {
  0%,
  100% {
    transform: scale(1);
    opacity: 1;
  }
  50% {
    transform: scale(0.86);
    opacity: 0.88;
  }
}
@keyframes bmCorePulse {
  0%,
  100% {
    opacity: 0.92;
  }
  50% {
    opacity: 0.45;
  }
}
@keyframes bmBlink {
  0%,
  92%,
  100% {
    transform: scaleY(1);
  }
  95% {
    transform: scaleY(0.08);
  }
}
@keyframes bmTwinkle {
  0%,
  100% {
    transform: scale(1);
    opacity: 1;
  }
  48% {
    transform: scale(0.62);
    opacity: 0.42;
  }
}

@media (prefers-reduced-motion: reduce) {
  .bm-main,
  .bm-core,
  .bm-eyes,
  .bm-s1,
  .bm-s2 {
    animation: none;
  }
}
</style>
