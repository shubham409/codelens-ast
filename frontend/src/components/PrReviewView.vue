<script setup>
import { ref } from 'vue'
import { GitPullRequest, AlertTriangle, Play, FileDiff } from 'lucide-vue-next'
import { api } from '../api'
import MarkdownBlock from './MarkdownBlock.vue'

const props = defineProps({
  repoId: Number,
})
const emit = defineEmits(['open-citation'])

const mode = ref('custom')
const customDiff = ref(`diff --git a/billing/tax.py b/billing/tax.py
--- a/billing/tax.py
+++ b/billing/tax.py
@@ -34,6 +34,6 @@
-def calculate_tax(amount: float, country_code: str = "US") -> float:
+def calculate_tax(amount: float, country_code: str, include_surcharge: bool = False) -> float:
     """Calculate regional sales tax or VAT for a discounted order amount."""
     if amount < 0:
         raise ValueError("Taxable amount cannot be negative")
+    # TODO: verify all callers pass country_code explicitly
`)
const loading = ref(false)
const result = ref(null)
const error = ref('')

async function runReview() {
  if (!props.repoId) return
  loading.value = true
  error.value = ''
  try {
    result.value = await api.reviewDiff(
      props.repoId,
      mode.value,
      mode.value === 'custom' ? customDiff.value : null
    )
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

function diffLineClass(line) {
  if (line.startsWith('@@')) return 'diff-line-hunk'
  if (line.startsWith('+') && !line.startsWith('+++')) return 'diff-line-add'
  if (line.startsWith('-') && !line.startsWith('---')) return 'diff-line-del'
  return ''
}

function severityClass(sev) {
  if (sev === 'high') return 'badge-rose'
  if (sev === 'medium') return 'badge-amber'
  return 'badge-muted'
}
</script>

<template>
  <div class="stack">
    <div class="card">
      <div class="space-between" style="flex-wrap: wrap; margin-bottom: 10px">
        <div class="row">
          <GitPullRequest :size="16" style="color: var(--accent)" />
          <span style="font-weight: 600">PR / Diff Blast-Radius Reviewer</span>
        </div>
        <div class="row">
          <select v-model="mode" class="select" style="width: 190px">
            <option value="unstaged">Live git diff (unstaged)</option>
            <option value="staged">Live git diff (staged)</option>
            <option value="last_commit">Last Commit (HEAD)</option>
            <option value="custom">Paste Unified Diff</option>
          </select>
          <button class="btn btn-primary" :disabled="loading || !repoId" @click="runReview">
            <Play :size="14" /> {{ loading ? 'Analyzing…' : 'Analyze Diff' }}
          </button>
        </div>
      </div>

      <textarea
        v-if="mode === 'custom'"
        v-model="customDiff"
        class="textarea"
        rows="8"
        placeholder="Paste a unified git diff here…"
      />
      <div v-else style="font-size: 12px; color: var(--text-muted)">
        Runs <code>git diff</code> directly against the selected indexed repository, maps changed line ranges to AST symbols, and checks downstream callers in the code graph.
      </div>
    </div>

    <div v-if="error" class="card" style="border-color: rgba(244, 63, 94, 0.45); color: var(--rose)">
      {{ error }}
    </div>

    <template v-if="result">
      <div class="grid-3">
        <div class="card">
          <div class="section-label">Files Changed</div>
          <div style="font-size: 24px; font-weight: 700">{{ result.files_changed }}</div>
        </div>
        <div class="card">
          <div class="section-label">Modified AST Symbols</div>
          <div style="font-size: 24px; font-weight: 700; color: var(--cyan)">{{ result.impacted_symbols.length }}</div>
        </div>
        <div class="card">
          <div class="section-label">Blast Radius Callers</div>
          <div style="font-size: 24px; font-weight: 700; color: var(--amber)">{{ result.blast_radius.length }}</div>
        </div>
      </div>

      <div class="grid-2" style="align-items: start">
        <div class="stack">
          <div class="card">
            <div class="space-between" style="margin-bottom: 6px">
              <div class="card-title" style="margin: 0">Review Summary</div>
              <span class="badge badge-indigo">{{ result.llm_mode }}</span>
            </div>
            <MarkdownBlock
              :text="result.review_markdown"
              @open-citation="(c) => emit('open-citation', c)"
            />
          </div>

          <div v-if="result.risks.length" class="card">
            <div class="card-title"><AlertTriangle :size="15" style="color: var(--rose)" /> Risk Findings</div>
            <div class="stack" style="gap: 8px">
              <div
                v-for="(r, idx) in result.risks"
                :key="idx"
                style="background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px"
              >
                <div class="row" style="margin-bottom: 4px">
                  <span class="badge" :class="severityClass(r.severity)">{{ r.severity }}</span>
                  <span class="badge badge-muted">{{ r.category }}</span>
                </div>
                <div style="font-size: 12.5px">{{ r.message }}</div>
              </div>
            </div>
          </div>
        </div>

        <div class="stack">
          <div class="card">
            <div class="card-title">Downstream Callers (Blast Radius)</div>
            <table v-if="result.blast_radius.length" class="table">
              <thead>
                <tr>
                  <th>Caller</th>
                  <th>Hop</th>
                  <th>Depends On</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(b, idx) in result.blast_radius" :key="idx">
                  <td>
                    <button
                      class="cite-pill"
                      @click="emit('open-citation', { file: b.caller_file, startLine: Math.max(1, b.line_number - 3), endLine: b.line_number + 6 })"
                    >
                      {{ b.caller_file }}:{{ b.line_number }}
                    </button>
                    <div class="mono" style="font-size: 11px; color: var(--text-muted); margin-top: 2px">{{ b.caller_name }}</div>
                  </td>
                  <td><span class="badge" :class="b.hop === 1 ? 'badge-rose' : 'badge-amber'">{{ b.hop }}-hop</span></td>
                  <td class="mono" style="font-size: 11.5px">{{ b.changed_symbol }}</td>
                </tr>
              </tbody>
            </table>
            <div v-else style="font-size: 12.5px; color: var(--text-dim)">No downstream callers detected.</div>
          </div>

          <div v-if="result.raw_diff" class="card">
            <div class="card-title"><FileDiff :size="15" style="color: var(--cyan)" /> Raw Diff</div>
            <div style="background: var(--bg); border: 1px solid var(--border); border-radius: 8px; overflow: auto; max-height: 280px">
              <div
                v-for="(ln, i) in result.raw_diff.split('\n')"
                :key="i"
                class="mono"
                :class="diffLineClass(ln)"
                style="font-size: 11.5px; padding: 1px 10px; white-space: pre"
              >{{ ln }}</div>
            </div>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
