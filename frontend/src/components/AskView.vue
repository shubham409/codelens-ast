<script setup>
import { ref } from 'vue'
import { Send, Terminal, Sparkles, FileCode2, ShieldCheck } from 'lucide-vue-next'
import { api } from '../api'
import MarkdownBlock from './MarkdownBlock.vue'

const props = defineProps({
  repoId: Number,
})
const emit = defineEmits(['open-citation'])

const question = ref('')
const includeGraph = ref(true)
const loading = ref(false)
const error = ref('')
const result = ref(null)

const starters = [
  'What breaks if I change calculate_tax()?',
  'How does user signup work end-to-end?',
  'Where is ERR_TOKEN_EXPIRED raised and validated?',
  'How does payment gateway retry logic handle timeouts?',
]

async function runAsk(preset = null) {
  const q = (preset || question.value).trim()
  if (!q || !props.repoId) return
  question.value = q
  loading.value = true
  error.value = ''
  try {
    result.value = await api.ask(props.repoId, q, 6, includeGraph.value)
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

function handleCite(c) {
  emit('open-citation', {
    file: c.file || c.file_path,
    startLine: c.startLine || c.start_line,
    endLine: c.endLine || c.end_line,
  })
}
</script>

<template>
  <div class="stack">
    <div class="card">
      <div class="space-between" style="margin-bottom: 10px">
        <div class="row">
          <Sparkles :size="16" style="color: var(--accent)" />
          <span style="font-weight: 600">Ask the Codebase</span>
        </div>
        <label class="row" style="font-size: 12px; color: var(--text-muted); cursor: pointer">
          <input type="checkbox" v-model="includeGraph" />
          Include Call-Graph Traversal
        </label>
      </div>

      <form @submit.prevent="runAsk()" class="row">
        <input
          v-model="question"
          class="input"
          placeholder="e.g. What breaks if I change calculate_tax()?"
          style="padding: 10px 12px; font-size: 13.5px"
        />
        <button class="btn btn-primary" type="submit" :disabled="loading || !repoId" style="padding: 10px 16px">
          <Send :size="15" />
          {{ loading ? 'Tracing…' : 'Ask' }}
        </button>
      </form>

      <div class="row-wrap" style="margin-top: 10px">
        <span style="font-size: 11px; color: var(--text-dim)">Try:</span>
        <button v-for="s in starters" :key="s" class="btn btn-sm" @click="runAsk(s)">
          {{ s }}
        </button>
      </div>
    </div>

    <div v-if="error" class="card" style="border-color: rgba(244, 63, 94, 0.45); color: var(--rose)">
      {{ error }}
    </div>

    <div v-if="result" class="grid-2" style="grid-template-columns: 1.45fr 1fr; align-items: start">
      <!-- Answer + Citations -->
      <div class="stack">
        <div class="card">
          <div class="space-between" style="margin-bottom: 8px">
            <div class="row-wrap">
              <span class="badge badge-indigo">{{ result.llm_mode }}</span>
              <span class="badge badge-muted">{{ result.latency_ms }} ms</span>
              <span class="badge badge-muted">~{{ result.approx_context_tokens }} ctx tokens</span>
              <span v-if="result.secrets_redacted > 0" class="badge badge-amber">
                <ShieldCheck :size="12" /> {{ result.secrets_redacted }} secret(s) redacted
              </span>
            </div>
          </div>
          <MarkdownBlock :text="result.answer" @open-citation="handleCite" />
        </div>

        <div class="card">
          <div class="card-title"><FileCode2 :size="15" style="color: var(--cyan)" /> Verified Citations (click to inspect live file)</div>
          <div class="row-wrap">
            <button
              v-for="(c, idx) in result.citations"
              :key="idx"
              class="cite-pill"
              @click="handleCite(c)"
            >
              {{ c.citation }} · {{ c.label }}
            </button>
            <span v-if="!result.citations.length" style="color: var(--text-dim); font-size: 12px">No citations returned.</span>
          </div>
        </div>
      </div>

      <!-- Tool Trace + Hybrid Ranking -->
      <div class="stack">
        <div class="card">
          <div class="card-title"><Terminal :size="15" style="color: var(--emerald)" /> Agent Tool Trace ({{ result.tool_trace.length }} steps)</div>
          <div class="stack" style="gap: 8px">
            <div
              v-for="(step, idx) in result.tool_trace"
              :key="idx"
              style="background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px"
            >
              <div class="space-between">
                <code style="font-size: 12px; color: #86efac">{{ step.tool }}()</code>
                <span style="font-size: 11px; color: var(--text-dim)">{{ step.duration_ms }} ms</span>
              </div>
              <div style="font-size: 11.5px; color: var(--text-muted); margin-top: 3px">{{ step.summary }}</div>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-title">Hybrid Retrieval Breakdown (BM25 + Vector + RRF)</div>
          <table class="table">
            <thead>
              <tr>
                <th>Symbol</th>
                <th>BM25</th>
                <th>Vec</th>
                <th>Score</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="m in result.matched_symbols" :key="m.id + '-' + m.qualified_name">
                <td>
                  <button
                    class="cite-pill"
                    style="margin-bottom: 2px"
                    @click="handleCite(m)"
                  >
                    {{ m.qualified_name }}
                  </button>
                  <div style="font-size: 10.5px; color: var(--text-dim)">{{ m.file_path }}:{{ m.start_line }}</div>
                </td>
                <td class="mono" style="font-size: 11.5px">{{ m.bm25_rank ? `#${m.bm25_rank}` : '—' }}</td>
                <td class="mono" style="font-size: 11.5px">{{ m.vector_rank ? `#${m.vector_rank}` : '—' }}</td>
                <td class="mono" style="font-size: 11.5px">{{ Number(m.score).toFixed(4) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <div v-else-if="!loading" class="card empty-state">
      Ask a question above to trace AST symbols, hybrid RRF rankings, call-graph relationships, and live verified line citations.
    </div>
  </div>
</template>
