<template>
  <teleport to="body">
    <div v-if="state.open" class="modal-mask" @click.self="settleConfirm(false)">
      <div class="modal-card sm confirm-card" role="alertdialog" aria-modal="true" :aria-label="state.title">
        <div class="modal-head">
          <h3>{{ state.title }}</h3>
          <button class="icon-btn" title="关闭" @click="settleConfirm(false)">
            <AppIcon name="close" :stroke-width="2" />
          </button>
        </div>
        <div class="confirm-body">{{ state.message }}</div>
        <div class="modal-foot">
          <button class="btn" @click="settleConfirm(false)">{{ state.cancelText }}</button>
          <button
            class="btn"
            :class="state.danger ? 'danger-solid' : 'primary'"
            autofocus
            @click="settleConfirm(true)"
          >
            {{ state.confirmText }}
          </button>
        </div>
      </div>
    </div>
  </teleport>
</template>

<script setup>
import { onMounted, onBeforeUnmount } from 'vue'
import AppIcon from './AppIcon.vue'
import { confirmState as state, settleConfirm } from '../utils/confirm'

function onKeydown(e) {
  if (!state.open) return
  if (e.key === 'Escape') {
    e.preventDefault()
    settleConfirm(false)
  }
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>
