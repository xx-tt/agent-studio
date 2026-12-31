<template>
  <div ref="rootEl" class="app-select" :class="{ 'is-open': open, 'is-mini': mini, 'is-disabled': disabled }">
    <button
      ref="triggerEl"
      type="button"
      class="app-select-trigger"
      :class="{ mini }"
      :disabled="disabled"
      :aria-expanded="open"
      aria-haspopup="listbox"
      @click="toggle"
      @keydown="onKeydown"
    >
      <span class="app-select-value">{{ selectedLabel || placeholder }}</span>
    </button>

    <Teleport to="body">
      <div
        v-if="open"
        ref="menuEl"
        class="app-select-menu"
        :class="{ mini }"
        role="listbox"
        :style="menuStyle"
        @pointerdown.stop
      >
        <div v-if="normalized.length === 0" class="app-select-empty">{{ emptyText }}</div>
        <button
          v-for="(item, i) in normalized"
          :key="String(item.value)"
          type="button"
          class="app-select-option"
          :class="{ active: isSelected(item.value), 'is-cursor': i === cursor }"
          role="option"
          :aria-selected="isSelected(item.value)"
          @mouseenter="cursor = i"
          @click="choose(item)"
        >
          <span>{{ item.label }}</span>
          <svg v-if="isSelected(item.value)" class="app-select-check" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <path d="M3.5 8.4l3 3 6-6.4" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </button>
      </div>
    </Teleport>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps({
  modelValue: { type: [String, Number, Boolean, null], default: '' },
  options: { type: Array, default: () => [] },
  mini: { type: Boolean, default: false },
  placeholder: { type: String, default: '请选择' },
  emptyText: { type: String, default: '暂无选项' },
  disabled: { type: Boolean, default: false }
})
const emit = defineEmits(['update:modelValue', 'change'])

const rootEl = ref(null)
const triggerEl = ref(null)
const menuEl = ref(null)
const open = ref(false)
const cursor = ref(-1)
const menuStyle = ref({})

const normalized = computed(() =>
  props.options.map((o) =>
    o !== null && typeof o === 'object' && 'value' in o
      ? { label: String(o.label ?? o.value), value: o.value }
      : { label: String(o), value: o }
  )
)

const selectedLabel = computed(() => {
  const hit = normalized.value.find((o) => o.value === props.modelValue)
  return hit ? hit.label : ''
})

function isSelected(value) {
  return value === props.modelValue
}

function positionMenu() {
  const el = triggerEl.value
  if (!el) return
  const r = el.getBoundingClientRect()
  const width = Math.max(r.width, 140)
  const spaceBelow = window.innerHeight - r.bottom
  const spaceAbove = r.top
  const estimated = Math.min(260, normalized.value.length * 38 + 10)
  const dropUp = spaceBelow < estimated + 12 && spaceAbove > spaceBelow
  menuStyle.value = {
    top: `${dropUp ? Math.max(8, r.top - estimated - 5) : r.bottom + 5}px`,
    left: `${Math.min(r.left, Math.max(8, window.innerWidth - width - 8))}px`,
    width: `${width}px`,
    maxHeight: `${Math.max(120, Math.min(260, dropUp ? spaceAbove - 16 : spaceBelow - 16))}px`
  }
}

async function toggle() {
  if (props.disabled) return
  if (open.value) {
    close()
    return
  }
  open.value = true
  cursor.value = normalized.value.findIndex((o) => o.value === props.modelValue)
  positionMenu()
  await nextTick()
  document.addEventListener('pointerdown', onOutside, true)
  window.addEventListener('resize', positionMenu, true)
  window.addEventListener('scroll', positionMenu, true)
}

function close() {
  open.value = false
  document.removeEventListener('pointerdown', onOutside, true)
  window.removeEventListener('resize', positionMenu, true)
  window.removeEventListener('scroll', positionMenu, true)
}

function onOutside(e) {
  if (rootEl.value?.contains(e.target) || menuEl.value?.contains(e.target)) return
  close()
}

function choose(item) {
  emit('update:modelValue', item.value)
  emit('change', item.value)
  close()
  triggerEl.value?.focus()
}

function onKeydown(e) {
  if (props.disabled) return
  if (e.key === 'Escape') {
    if (open.value) {
      e.preventDefault()
      close()
    }
    return
  }
  if (!open.value) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      toggle()
    }
    return
  }
  const len = normalized.value.length
  if (!len) return
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    cursor.value = (cursor.value + 1) % len
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    cursor.value = (cursor.value - 1 + len) % len
  } else if (e.key === 'Home') {
    e.preventDefault()
    cursor.value = 0
  } else if (e.key === 'End') {
    e.preventDefault()
    cursor.value = len - 1
  } else if (e.key === 'Enter' || e.key === ' ') {
    e.preventDefault()
    if (cursor.value >= 0) choose(normalized.value[cursor.value])
  }
}

watch(() => props.options, () => {
  if (open.value) positionMenu()
}, { deep: true })

watch(open, (v) => {
  if (v) nextTick(() => menuEl.value?.querySelector('.app-select-option.is-cursor')?.scrollIntoView({ block: 'nearest' }))
})

onBeforeUnmount(close)
</script>
