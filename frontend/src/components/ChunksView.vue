<script setup>
import { ref, watch } from 'vue'
import { Layers, Scissors, FileCode2 } from 'lucide-vue-next'
import { api } from '../api'

const props = defineProps({
  repoId: Number,
})

const files = ref([])
const selectedFile = ref('')
const data = ref(null)
const loading = ref(false)

async function loadFiles() {
  if (!props.repoId) return
  const res = await api.listFiles(props.repoId)
  files.value = res.files || []
  if (files.value.length) {
    selectedFile.value = files.value[0].path
  } else {
    selectedFile.value = ''
    data.value = null
  }
}

async function loadChunks() {
  if (!props.repoId || !selectedFile.value) return
  loading.value = true
  try {
    data.value = await api.getChunks(props.repoId, selectedFile.value)
  } finally {
    loading.value = false
  }
}

watch(() => props.repoId, loadFiles, { immediate: true })
watch(selectedFile, loadChunks)
</script>

<template>
  <div class="stack">
    <div class="card">
      <div class="space-between" style="flex-wrap: wrap">
        <div class="row">
          <FileCode2 :size="16" style="color: var(--accent)" />
          <span style="font-weight: 600">Inspect File:</span>
          <select v-model="selectedFile" class="select mono" style="width: 320px">
            <option v-for="f in files" :key="f.path" :value="f.path">{{ f.path }} ({{ f.line_count }} lines)</option>
          </select>
        </div>
        <div v-if="data" class="row">
          <span class="badge badge-emerald">{{ data.ast_symbols.length }} AST chunks</span>
          <span class="badge badge-rose">{{ data.naive_chunks.length }} Naive 500-char chunks</span>
          <span class="badge badge-cyan">{{ data.imports.length }} imports</span>
        </div>
      </div>
    </div>

    <div v-if="loading" class="card empty-state">Loading chunk comparison…</div>

    <div v-else-if="data" class="grid-2" style="align-items: start">
      <!-- AST Chunks -->
      <div class="stack">
        <div class="row" style="font-weight: 600; color: #6ee7b7">
          <Layers :size="16" /> AST / Structure-Aware Chunks (<code>tree-sitter</code>)
        </div>
        <div v-for="s in data.ast_symbols" :key="s.id" class="card" style="padding: 12px; border-color: rgba(16, 185, 129, 0.25)">
          <div class="space-between" style="margin-bottom: 6px">
            <div class="row-wrap">
              <span class="mono" style="font-weight: 600; font-size: 12.5px">{{ s.qualified_name }}</span>
              <span class="badge badge-emerald">{{ s.symbol_type }}</span>
              <span v-if="s.total_parts > 1" class="badge badge-amber">part {{ s.chunk_part + 1 }}/{{ s.total_parts }}</span>
            </div>
            <span class="mono" style="font-size: 11px; color: var(--text-dim)">L{{ s.start_line }}–{{ s.end_line }}</span>
          </div>
          <div v-if="s.docstring" style="font-size: 11.5px; color: var(--text-muted); margin-bottom: 6px">
            Docstring: {{ s.docstring }}
          </div>
          <pre class="code-block" style="max-height: 220px">{{ s.code }}</pre>
        </div>
      </div>

      <!-- Naive Fixed-Size Chunks -->
      <div class="stack">
        <div class="row" style="font-weight: 600; color: #fda4af">
          <Scissors :size="16" /> Naive Fixed-Size Chunks (500 chars, 80 overlap)
        </div>
        <div v-for="nc in data.naive_chunks" :key="nc.id" class="card" style="padding: 12px; border-color: rgba(244, 63, 94, 0.25)">
          <div class="space-between" style="margin-bottom: 6px">
            <span class="badge badge-rose">chunk #{{ nc.chunk_index }} (cuts mid-symbol)</span>
            <span class="mono" style="font-size: 11px; color: var(--text-dim)">L{{ nc.start_line }}–{{ nc.end_line }}</span>
          </div>
          <pre class="code-block" style="max-height: 220px">{{ nc.text }}</pre>
        </div>
      </div>
    </div>
  </div>
</template>
