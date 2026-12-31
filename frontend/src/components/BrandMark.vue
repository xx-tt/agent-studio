<!--
  应用标识：造型与 desktop/assets/icon.svg、frontend/public/favicon.svg 完全一致
  （暖黑圆角方底 + 竖长圆角菱形悬浮机身、深色弧形面罩、发光大眼、菱形小翼、胸口四角星 + 两颗伴星）。
  尺寸由外部容器控制，svg 铺满容器；机身轻微悬浮、眼睛偶发眨动、胸口星与伴星呼吸闪烁。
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
      <linearGradient id="brand-gold" x1="0.18" y1="0.05" x2="0.82" y2="0.95">
        <stop offset="0" stop-color="#fff8e0" />
        <stop offset="0.4" stop-color="#ffdf8e" />
        <stop offset="0.78" stop-color="#f3b244" />
        <stop offset="1" stop-color="#df942b" />
      </linearGradient>
      <linearGradient id="brand-gold2" x1="0.2" y1="0" x2="0.8" y2="1">
        <stop offset="0" stop-color="#fff4d2" />
        <stop offset="1" stop-color="#f3b244" />
      </linearGradient>
      <linearGradient id="brand-visor" x1="0.15" y1="0" x2="0.85" y2="1">
        <stop offset="0" stop-color="#241c2a" />
        <stop offset="0.55" stop-color="#120d18" />
        <stop offset="1" stop-color="#08060d" />
      </linearGradient>
      <linearGradient id="brand-edge" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stop-color="#ffe2a0" stop-opacity="0.55" />
        <stop offset="0.45" stop-color="#ffe2a0" stop-opacity="0.02" />
        <stop offset="1" stop-color="#ffe2a0" stop-opacity="0.2" />
      </linearGradient>
      <filter id="brand-glowgold" x="-40%" y="-40%" width="180%" height="180%">
        <feDropShadow dx="0" dy="0.4" stdDeviation="1.5" flood-color="#ffb24d" flood-opacity="0.42" />
      </filter>
      <filter id="brand-gloweye" x="-60%" y="-60%" width="220%" height="220%">
        <feDropShadow dx="0" dy="0" stdDeviation="1.1" flood-color="#ffe7a8" flood-opacity="0.75" />
      </filter>
    </defs>
    <rect x="2" y="2" width="60" height="60" rx="15.4" fill="url(#brand-bg)" />
    <circle cx="32" cy="32" r="27" fill="url(#brand-glow)" />
    <g class="bm-body">
      <ellipse cx="32" cy="56.8" rx="10.5" ry="1.6" fill="#ffd989" opacity="0.16" />
      <path d="M16.2 29.2 L10.2 29.6 L4.6 35.6 L11.4 34.2 Z" fill="url(#brand-gold2)" opacity="0.95" />
      <path d="M47.8 29.2 L53.8 29.6 L59.4 35.6 L52.6 34.2 Z" fill="url(#brand-gold2)" opacity="0.95" />
      <path
        d="M32 10.6 Q33.6 10.7 34.8 12.4 L48.4 29.4 Q50.2 31.3 48.4 33.1 L34.4 51.6 Q32 54.6 29.6 51.6 L15.6 33.1 Q13.8 31.3 15.6 29.4 L29.2 12.4 Q30.4 10.7 32 10.6 Z"
        fill="url(#brand-gold)"
        stroke="url(#brand-edge)"
        stroke-width="0.8"
      />
      <path d="M30.8 13.4 L20.6 27.2" fill="none" stroke="#fff8e0" stroke-opacity="0.5" stroke-width="1.1" stroke-linecap="round" />
      <path
        d="M19.6 26.6 Q32 20.6 44.4 26.6 Q46.3 29.4 44.1 32.4 Q32 38.4 19.9 32.4 Q17.7 29.4 19.6 26.6 Z"
        fill="url(#brand-visor)"
        stroke="#ffe2a0"
        stroke-opacity="0.3"
        stroke-width="0.7"
      />
      <g class="bm-eyes" filter="url(#brand-gloweye)">
        <ellipse cx="26.6" cy="29.5" rx="3.5" ry="4.1" fill="#fff8e0" />
        <path d="M25.7 27.1 L26.5 28.6 L25.7 30.1 L24.9 28.6 Z" fill="#ffffff" />
        <ellipse cx="37.4" cy="29.5" rx="3.5" ry="4.1" fill="#fff8e0" />
        <path d="M36.5 27.1 L37.3 28.6 L36.5 30.1 L35.7 28.6 Z" fill="#ffffff" />
      </g>
      <g class="bm-core" filter="url(#brand-glowgold)">
        <path d="M32 39.7 Q31.75 43.25 35.8 43.5 Q31.75 43.75 32 47.3 Q32.25 43.75 28.2 43.5 Q32.25 43.25 32 39.7 Z" fill="#fff8e0" />
      </g>
    </g>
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
.bm-body {
  transform-box: view-box;
  transform-origin: 32px 32px;
  animation: bmFloat 5.6s var(--ease-soft, ease-in-out) infinite;
}
.bm-core {
  transform-box: view-box;
  transform-origin: 32px 43.5px;
  animation: bmCorePulse 4.2s var(--ease-soft, ease-in-out) infinite;
}
.bm-eyes {
  transform-box: view-box;
  transform-origin: 32px 29.5px;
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

@keyframes bmFloat {
  0%,
  100% {
    transform: translateY(0);
  }
  50% {
    transform: translateY(-1.2px);
  }
}
@keyframes bmCorePulse {
  0%,
  100% {
    opacity: 1;
    transform: scale(1);
  }
  50% {
    opacity: 0.62;
    transform: scale(0.86);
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
  .bm-body,
  .bm-core,
  .bm-eyes,
  .bm-s1,
  .bm-s2 {
    animation: none;
  }
}
</style>
