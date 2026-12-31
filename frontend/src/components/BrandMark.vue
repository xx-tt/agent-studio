<!--
  应用标识：造型与 desktop/assets/icon.svg、frontend/public/favicon.svg 完全一致
  （暖黑圆角方底 + 金色四角主星 + 右上/左下两颗伴星）。
  尺寸由外部容器控制，svg 铺满容器；主星缓慢呼吸、两颗伴星错峰闪烁。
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
      <radialGradient id="brand-core" cx="0.5" cy="0.5" r="0.5">
        <stop offset="0" stop-color="#fffbe8" stop-opacity="0.75" />
        <stop offset="1" stop-color="#fffbe8" stop-opacity="0" />
      </radialGradient>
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
    <g class="bm-main" filter="url(#brand-glowgold)">
      <path
        d="M32 13 Q30.02 34.78 51.8 32.8 Q33.98 30.82 32 52.6 Q30.02 30.82 12.2 32.8 Q33.98 34.78 32 13 Z"
        fill="url(#brand-gold)"
      />
    </g>
    <circle class="bm-core" cx="32" cy="32.8" r="9" fill="url(#brand-core)" />
    <g class="bm-s1" filter="url(#brand-glowgold)">
      <path
        d="M48.3 11.3 Q47.96 17.24 53.9 16.9 Q48.64 16.56 48.3 22.5 Q47.96 16.56 42.7 16.9 Q48.64 17.24 48.3 11.3 Z"
        fill="url(#brand-gold2)"
      />
    </g>
    <g class="bm-s2">
      <path
        d="M15.9 46.1 Q15.7 49.6 19.2 49.4 Q16.1 49.2 15.9 52.7 Q15.7 49.2 12.6 49.4 Q16.1 49.6 15.9 46.1 Z"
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
  transform-origin: 32px 32.8px;
  animation: bmBreath 5.2s var(--ease-soft, ease-in-out) infinite;
}
.bm-core {
  transform-box: view-box;
  transform-origin: 32px 32.8px;
  animation: bmCorePulse 5.2s var(--ease-soft, ease-in-out) infinite;
}
.bm-s1 {
  transform-box: view-box;
  transform-origin: 48.3px 16.9px;
  animation: bmTwinkle 3.8s var(--ease-soft, ease-in-out) -0.7s infinite;
}
.bm-s2 {
  transform-box: view-box;
  transform-origin: 15.9px 49.4px;
  animation: bmTwinkle 3.8s var(--ease-soft, ease-in-out) -2.3s infinite;
}

@keyframes bmBreath {
  0%,
  100% {
    transform: scale(1);
    opacity: 1;
  }
  50% {
    transform: scale(0.955);
    opacity: 0.9;
  }
}
@keyframes bmCorePulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.62;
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
  .bm-s1,
  .bm-s2 {
    animation: none;
  }
}
</style>
