<template>
  <div
    class="resize-handle"
    :class="[{ dragging: active }]"
    role="separator"
    aria-orientation="vertical"
    :aria-label="label"
    :aria-valuenow="Math.round(width)"
    :aria-valuemin="min"
    :aria-valuemax="resolvedMax"
    tabindex="0"
    :title="titleText"
    @pointerdown="onDown"
    @dblclick="onReset"
    @keydown="onKey"
  >
    <span class="resize-grip" aria-hidden="true"></span>
  </div>
</template>

<script setup>
import { computed, ref, onBeforeUnmount } from 'vue'
import { clampWidth } from '../utils/layoutPrefs'

const props = defineProps({
  width: { type: Number, required: true },
  min: { type: Number, default: 160 },
  // 支持数字或函数（动态上限，例如按窗口宽度的百分比）
  max: { type: [Number, Function], default: 480 },
  defaultWidth: { type: Number, default: 0 },
  // left：被调面板在拖柄左侧（向右拖变宽）；right：被调面板在拖柄右侧（向左拖变宽）
  side: { type: String, default: 'left' },
  label: { type: String, default: '调节宽度' }
})
const emit = defineEmits(['update:width', 'dragstart', 'dragend', 'reset'])

const active = ref(false)
const resolvedMax = computed(() => Math.round(typeof props.max === 'function' ? props.max() : props.max))
const titleText = computed(() => {
  const resetTip = props.defaultWidth ? `，双击恢复默认 ${props.defaultWidth}px` : ''
  return `${props.label}：按住拖动调整，方向键微调${resetTip}`
})

let drag = null

function apply(next) {
  emit('update:width', clampWidth(next, props.min, resolvedMax.value))
}

// 统一收尾：释放捕获、清掉全局状态与监听，杜绝「松手后鼠标仍被分隔条接管」
function cleanup() {
  if (!drag) return
  const { pointerId, el } = drag
  drag = null
  active.value = false
  document.body.classList.remove('is-resizing')
  window.removeEventListener('pointermove', onMove, true)
  window.removeEventListener('pointerup', onUp, true)
  window.removeEventListener('pointercancel', onUp, true)
  window.removeEventListener('blur', onUp)
  document.body.removeEventListener('lostpointercapture', onLostCapture)
  try {
    if (el && el.hasPointerCapture && el.hasPointerCapture(pointerId)) {
      el.releasePointerCapture(pointerId)
    }
  } catch (err) {
    /* ignore */
  }
  emit('dragend')
}

function onDown(e) {
  if (e.button !== undefined && e.button !== 0) return
  // 上一段拖动若因窗口失焦等异常没结束，先收尾，避免多段同时抢鼠标
  if (drag) cleanup()
  e.preventDefault()
  active.value = true
  // 捕获在稳定的 body 上：拖柄自身宽度为 0，布局变化时容易丢捕获
  const el = document.body
  drag = {
    pointerId: e.pointerId,
    startX: e.clientX,
    startW: props.width,
    el
  }
  try {
    el.setPointerCapture(e.pointerId)
  } catch (err) {
    /* ignore */
  }
  document.body.classList.add('is-resizing')
  emit('dragstart')
  window.addEventListener('pointermove', onMove, true)
  window.addEventListener('pointerup', onUp, true)
  window.addEventListener('pointercancel', onUp, true)
  window.addEventListener('blur', onUp)
  document.body.addEventListener('lostpointercapture', onLostCapture)
}

function onMove(e) {
  if (!drag || e.pointerId !== drag.pointerId) return
  // 按键已松开但 pointerup 没送达（拖出应用窗口 / 焦点切换）：立即结束，防止抢鼠标
  if (typeof e.buttons === 'number' && e.buttons === 0) {
    cleanup()
    return
  }
  const dx = e.clientX - drag.startX
  apply(drag.startW + (props.side === 'right' ? -dx : dx))
}

function onUp(e) {
  if (!drag) return
  if (e && e.pointerId !== undefined && e.pointerId !== drag.pointerId) return
  cleanup()
}

function onLostCapture(e) {
  if (!drag) return
  if (e && e.pointerId !== undefined && e.pointerId !== drag.pointerId) return
  cleanup()
}

onBeforeUnmount(() => cleanup())

function onKey(e) {
  if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
    e.preventDefault()
    const dir = e.key === 'ArrowRight' ? 1 : -1
    const step = e.shiftKey ? 40 : 12
    apply(props.width + (props.side === 'right' ? -dir : dir) * step)
    emit('dragend')
  } else if (e.key === 'Home' || e.key === 'Enter') {
    e.preventDefault()
    onReset()
  }
}

function onReset() {
  emit('reset')
}
</script>
