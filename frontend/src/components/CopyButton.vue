<!--
  通用「复制」按钮：图标 + 可选文字，点击后短暂变为「已复制 / 对勾」反馈。
  variant: ghost（无边框轻按钮，默认） / chip（带底与描边的胶囊） / mini（仅图标的小方钮）
-->
<template>
  <button
    type="button"
    class="copy-btn"
    :class="[variant, { done, 'icon-only': !label }]"
    :title="title || (done ? doneLabel : label || '复制')"
    :aria-label="title || label || '复制'"
    @click.stop="onCopy"
  >
    <AppIcon :name="done ? 'check' : 'copy'" :stroke-width="2" />
    <span v-if="label" class="copy-btn-text">{{ done ? doneLabel : label }}</span>
  </button>
</template>

<script setup>
import { ref, onBeforeUnmount } from 'vue'
import AppIcon from './AppIcon.vue'
import { copyText } from '../utils/clipboard'

const props = defineProps({
  text: { type: String, default: '' },
  label: { type: String, default: '复制' },
  doneLabel: { type: String, default: '已复制' },
  title: { type: String, default: '' },
  variant: { type: String, default: 'ghost' }
})
const emit = defineEmits(['copied'])

const done = ref(false)
let timer = null

async function onCopy() {
  const ok = await copyText(props.text)
  if (!ok) return
  done.value = true
  emit('copied')
  clearTimeout(timer)
  timer = setTimeout(() => {
    done.value = false
  }, 1600)
}

onBeforeUnmount(() => clearTimeout(timer))
</script>
