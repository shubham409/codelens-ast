<script setup>
import { ref, watch } from 'vue'
import { X, FileCode2 } from 'lucide-vue-next'
import { api } from '../api'

const props = defineProps({
  open: Boolean,
  repoId: Number,
  filePath: String,
  startLine: { type: Number, default: 1 },
  endLine: { type: Number, default: 40 },
})
const emit = defineEmits(['close'])

const loading = ref(false)
const error = ref('')
const data = ref(null)

watch(
  () => [props.open, props.repoId, props.filePath, props.startLine, props.endLine],
  async ([isOpen]) => {
    if (!isOpen || !props.repoId || !props.filePath) return
    loading.value = true
    error.value = ''
    try {
      const viewStart = Math.max(1, props.startLine - 8)
      const viewEnd = props.endLine + 12
      data.value = await api.readFile(props.repoId, props.filePath, viewStart, viewEnd)
    } catch (e) {
      error.value = e.message
    } finally {
      loading.value = false
    }
  },
  { immediate: true }
)

function lineNum(idx) {
  return (data.value?.start_line || 1) + idx
}
function isHighlighted(idx) {
  const ln = lineNum(idx)
  return ln >= props.startLine && ln <= props.endLine
}
</script>

<template>
  <div v-if="open" class="drawer-backdrop" @click.self="emit('close')">
    <div class="drawer-panel">
      <div class="topbar" style="border-bottom: 1px solid var(--border)">
        <div class="row" style="min-width: 0">
          <FileCode2 :size="17" style="color: var(--cyan); flex-shrink: 0" />
          <div style="min-width: 0">
            <h1 class="mono" style="font-size: 13.5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis">
              {{ filePath }}
            </h1>
            <p>Live repo read · highlighted lines {{ startLine }}–{{ endLine }}</p>
          </div>
        </div>
        <button class="btn btn-sm btn-ghost" @click="emit('close')"><X :size="16" /></button>
      </div>
      <div style="flex: 1; overflow: auto; background: var(--bg); padding: 12px 0">
        <div v-if="loading" class="empty-state">Reading live file lines…</div>
        <div v-else-if="error" class="empty-state" style="color: var(--rose)">{{ error }}</div>
        <template v-else-if="data">
          <div
            v-for="(line, idx) in data.lines"
            :key="idx"
            class="line-row"
            :class="{ highlighted: isHighlighted(idx) }"
          >
            <span class="line-num">{{ lineNum(idx) }}</span>
            <span style="white-space: pre">{{ line }}</span>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>
