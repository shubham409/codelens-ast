<script setup>
import { ref } from 'vue'
import { BarChart3, Play, CheckCircle2, XCircle } from 'lucide-vue-next'
import { api } from '../api'

const props = defineProps({
  repoId: Number,
})

const loading = ref(false)
const data = ref(null)
const error = ref('')

async function run() {
  if (!props.repoId) return
  loading.value = true
  error.value = ''
  try {
    data.value = await api.runBenchmark(props.repoId, 5)
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

function barColor(strategy) {
  if (strategy === 'naive') return '#f43f5e'
  if (strategy === 'ast_hybrid') return '#38bdf8'
  return '#10b981'
}
</script>

<template>
  <div class="stack">
    <div class="card">
      <div class="space-between" style="flex-wrap: wrap">
        <div>
          <div class="row" style="font-weight: 600; font-size: 14px">
            <BarChart3 :size="16" style="color: var(--emerald)" />
            RAG Benchmark Lab — Retrieval Evaluation
          </div>
          <p style="margin: 4px 0 0; font-size: 12.5px; color: var(--text-muted)">
            Compares <strong>Naive Fixed-Size (500ch)</strong> vs. <strong>AST Hybrid (BM25 + Vector + RRF)</strong> vs.
            <strong>AST Hybrid + Code Graph</strong> on the same repo queries.
          </p>
        </div>
        <button class="btn btn-primary" :disabled="loading || !repoId" @click="run">
          <Play :size="14" /> {{ loading ? 'Benchmarking…' : 'Run Benchmark' }}
        </button>
      </div>
    </div>

    <div v-if="error" class="card" style="border-color: rgba(244, 63, 94, 0.45); color: var(--rose)">{{ error }}</div>

    <template v-if="data && data.summary">
      <div class="row-wrap">
        <span class="badge badge-indigo">Eval source: {{ data.case_source }}</span>
        <span class="badge badge-muted">{{ data.case_count }} golden queries</span>
        <span class="badge badge-muted">Top-K = {{ data.top_k }}</span>
        <span class="badge badge-cyan">Full-repo prompt baseline ≈ {{ data.full_repo_approx_tokens }} tokens</span>
      </div>

      <div class="grid-3">
        <div v-for="s in data.summary" :key="s.strategy" class="card">
          <div class="section-label">{{ s.label }}</div>
          <div style="font-size: 26px; font-weight: 700; margin-bottom: 6px" :style="{ color: barColor(s.strategy) }">
            {{ s[`symbol_recall_at_${data.top_k}`] }}%
            <span style="font-size: 12px; font-weight: 500; color: var(--text-muted)">Symbol Recall@{{ data.top_k }}</span>
          </div>
          <div class="bar-track" style="margin-bottom: 10px">
            <div class="bar-fill" :style="{ width: s[`symbol_recall_at_${data.top_k}`] + '%', background: barColor(s.strategy) }" />
          </div>
          <div style="font-size: 12px; color: var(--text-muted); display: grid; grid-template-columns: 1fr 1fr; gap: 4px">
            <span>File Recall: <strong>{{ s[`file_recall_at_${data.top_k}`] }}%</strong></span>
            <span>MRR: <strong>{{ s.symbol_mrr }}</strong></span>
            <span>Avg Tokens: <strong>{{ s.avg_tokens }}</strong></span>
            <span>Latency: <strong>{{ s.avg_latency_ms }} ms</strong></span>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-title">Per-Query Drilldown</div>
        <table class="table">
          <thead>
            <tr>
              <th>Question</th>
              <th>Expected Symbol</th>
              <th>Naive (500ch)</th>
              <th>AST Hybrid</th>
              <th>AST + Graph</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(d, idx) in data.details" :key="idx">
              <td style="max-width: 280px">{{ d.question }}</td>
              <td class="mono" style="font-size: 11px; color: var(--cyan)">{{ d.expected }}</td>
              <td>
                <span v-if="d.naive.hit" class="row" style="gap: 4px; color: var(--emerald)">
                  <CheckCircle2 :size="14" /> #{{ d.naive.rank }}
                </span>
                <span v-else class="row" style="gap: 4px; color: var(--rose)">
                  <XCircle :size="14" /> miss
                </span>
                <div style="font-size: 10.5px; color: var(--text-dim)">{{ d.naive.tokens }} tok</div>
              </td>
              <td>
                <span v-if="d.ast_hybrid.hit" class="row" style="gap: 4px; color: var(--emerald)">
                  <CheckCircle2 :size="14" /> #{{ d.ast_hybrid.rank }}
                </span>
                <span v-else class="row" style="gap: 4px; color: var(--rose)">
                  <XCircle :size="14" /> miss
                </span>
                <div style="font-size: 10.5px; color: var(--text-dim)">{{ d.ast_hybrid.tokens }} tok</div>
              </td>
              <td>
                <span v-if="d.ast_graph.hit" class="row" style="gap: 4px; color: var(--emerald)">
                  <CheckCircle2 :size="14" /> #{{ d.ast_graph.rank }}
                </span>
                <span v-else class="row" style="gap: 4px; color: var(--rose)">
                  <XCircle :size="14" /> miss
                </span>
                <div style="font-size: 10.5px; color: var(--text-dim)">{{ d.ast_graph.tokens }} tok</div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>

    <div v-else-if="!loading" class="card empty-state">
      Click <strong>Run Benchmark</strong> to measure Recall@5, MRR, token footprint, and latency side-by-side.
    </div>
  </div>
</template>
