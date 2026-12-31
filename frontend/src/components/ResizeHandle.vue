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
import { computed, ref } from 'vue'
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

function onDown(e) {
  if (e.button !== undefined && e.button !== 0) return
  e.preventDefault()
  active.value = true
  drag = {
    pointerId: e.pointerId,
    startX: e.clientX,
    startW: props.width,
    el: e.currentTarget
  }
  try {
    e.currentTarget.setPointerCapture(e.pointerId)
  } catch (err) {
    /* ignore */
  }
  document.body.classList.add('is-resizing')
  emit('dragstart')
  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', onUp)
  window.addEventListener('pointercancel', onUp)
}

function onMove(e) {
  if (!drag) return
  const dx = e.clientX - drag.startX
  apply(drag.startW + (props.side === 'right' ? -dx : dx))
}

function onUp() {
  if (!drag) return
  try {
    drag.el.releasePointerCapture(drag.pointerId)
  } catch (err) {
    /* ignore */
  }
  drag = null
  active.value = false
  document.body.classList.remove('is-resizing')
  window.removeEventListener('pointermove', onMove)
  window.removeEventListener('pointerup', onUp)
  window.removeEventListener('pointercancel', onUp)
  emit('dragend')
}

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
