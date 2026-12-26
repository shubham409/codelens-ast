<script setup>
import { ref, computed, watch } from 'vue'
import { Network, Search, ArrowRight, FileCode2 } from 'lucide-vue-next'
import { api } from '../api'

const props = defineProps({
  repoId: Number,
})
const emit = defineEmits(['open-citation'])

const mode = ref('calls') // calls | imports
const focus = ref('')
const loading = ref(false)
const graphData = ref({ files: [], symbols: [], call_edges: [], import_edges: [] })
const selectedNode = ref(null)

async function loadGraph() {
  if (!props.repoId) return
  loading.value = true
  try {
    graphData.value = await api.getGraph(props.repoId, focus.value.trim(), 90)
    selectedNode.value = null
  } finally {
    loading.value = false
  }
}

watch(() => props.repoId, loadGraph, { immediate: true })

// Group nodes into clean layered columns by file for a crisp readable SVG diagram
const layout = computed(() => {
  const width = 920
  const nodeW = 176
  const nodeH = 38

  if (mode.value === 'imports') {
    const files = graphData.value.files || []
    const cols = Math.max(1, Math.min(3, Math.ceil(Math.sqrt(files.length))))
    const rows = Math.ceil(files.length / cols)
    const height = Math.max(360, rows * 96 + 80)
    const nodes = files.map((f, idx) => {
      const col = idx % cols
      const row = Math.floor(idx / cols)
      const x = 60 + col * ((width - 120 - nodeW) / Math.max(1, cols - 1 || 1))
      const y = 50 + row * 92
      return {
        id: f.path,
        label: f.path.split('/').pop(),
        sub: f.path,
        file_path: f.path,
        start_line: 1,
        end_line: f.line_count,
        kind: f.language,
        x,
        y,
      }
    })
    const pos = Object.fromEntries(nodes.map((n) => [n.id, n]))
    const edges = (graphData.value.import_edges || [])
      .filter((e) => pos[e.source_file] && pos[e.target_file])
      .map((e, i) => ({
        id: i,
        from: e.source_file,
        to: e.target_file,
        x1: pos[e.source_file].x + nodeW / 2,
        y1: pos[e.source_file].y + nodeH / 2,
        x2: pos[e.target_file].x + nodeW / 2,
        y2: pos[e.target_file].y + nodeH / 2,
        label: 'imports',
        confidence: 'exact',
      }))
    return { width, height, nodeW, nodeH, nodes, edges }
  }

  // Calls view: group symbols by file columns (skip giant class wrappers when methods exist)
  const allSyms = (graphData.value.symbols || []).filter((s) => s.symbol_type !== 'module')
  const shown = allSyms.slice(0, 32)
  const byFile = {}
  for (const s of shown) {
    if (!byFile[s.file_path]) byFile[s.file_path] = []
    byFile[s.file_path].push(s)
  }
  const fileKeys = Object.keys(byFile).sort()
  const cols = Math.min(4, Math.max(1, fileKeys.length))
  const colBuckets = Array.from({ length: cols }, () => [])
  fileKeys.forEach((fk, i) => {
    colBuckets[i % cols].push(...byFile[fk])
  })
  const maxColLen = Math.max(1, ...colBuckets.map((b) => b.length))
  const height = Math.max(420, maxColLen * 64 + 80)

  const nodes = []
  colBuckets.forEach((bucket, colIdx) => {
    const x =
      cols === 1
        ? width / 2 - nodeW / 2
        : 36 + colIdx * ((width - 72 - nodeW) / Math.max(1, cols - 1))
    bucket.forEach((s, rowIdx) => {
      nodes.push({
        id: String(s.id),
        rawId: s.id,
        label: s.name,
        sub: s.file_path,
        file_path: s.file_path,
        qualified_name: s.qualified_name,
        signature: s.signature,
        docstring: s.docstring,
        start_line: s.start_line,
        end_line: s.end_line,
        kind: s.symbol_type,
        x,
        y: 42 + rowIdx * 62,
      })
    })
  })
  const pos = Object.fromEntries(nodes.map((n) => [n.id, n]))
  const edges = (graphData.value.call_edges || [])
    .filter((e) => pos[String(e.caller_symbol_id)] && pos[String(e.target_symbol_id)] && e.caller_symbol_id !== e.target_symbol_id)
    .map((e, i) => ({
      id: i,
      from: String(e.caller_symbol_id),
      to: String(e.target_symbol_id),
      x1: pos[String(e.caller_symbol_id)].x + nodeW / 2,
      y1: pos[String(e.caller_symbol_id)].y + nodeH / 2,
      x2: pos[String(e.target_symbol_id)].x + nodeW / 2,
      y2: pos[String(e.target_symbol_id)].y + nodeH / 2,
      label: e.confidence,
      confidence: e.confidence,
      line_number: e.line_number,
    }))
  return { width, height, nodeW, nodeH, nodes, edges }
})

const selectedRelations = computed(() => {
  if (!selectedNode.value) return { incoming: [], outgoing: [] }
  const id = selectedNode.value.id
  const nodeMap = Object.fromEntries(layout.value.nodes.map((n) => [n.id, n]))
  const incoming = layout.value.edges.filter((e) => e.to === id).map((e) => ({ ...e, node: nodeMap[e.from] }))
  const outgoing = layout.value.edges.filter((e) => e.from === id).map((e) => ({ ...e, node: nodeMap[e.to] }))
  return { incoming, outgoing }
})

function isEdgeActive(e) {
  if (!selectedNode.value) return false
  return e.from === selectedNode.value.id || e.to === selectedNode.value.id
}

function edgeColor(e) {
  if (selectedNode.value && !isEdgeActive(e)) return 'rgba(100,116,139,0.16)'
  if (e.confidence === 'inferred') return '#f59e0b'
  return mode.value === 'imports' ? '#38bdf8' : '#6366f1'
}

function nodeFill(n) {
  if (selectedNode.value?.id === n.id) return '#1e2b4a'
  if (n.kind === 'class' || n.kind === 'interface') return '#192238'
  return '#111827'
}

function nodeStroke(n) {
  if (selectedNode.value?.id === n.id) return '#818cf8'
  if (selectedNode.value) {
    const connected = layout.value.edges.some(
      (e) =>
        (e.from === selectedNode.value.id && e.to === n.id) ||
        (e.to === selectedNode.value.id && e.from === n.id)
    )
    if (connected) return '#10b981'
  }
  return '#2a3a54'
}

function edgePath(e) {
  const dx = e.x2 - e.x1
  const mx = (e.x1 + e.x2) / 2
  const my = (e.y1 + e.y2) / 2 - (Math.abs(dx) < 20 ? 36 : 16)
  return `M ${e.x1} ${e.y1} Q ${mx} ${my} ${e.x2} ${e.y2}`
}
</script>

<template>
  <div class="stack">
    <div class="card">
      <div class="space-between" style="flex-wrap: wrap">
        <div class="row">
          <button class="btn btn-sm" :class="{ 'btn-primary': mode === 'calls' }" @click="mode = 'calls'; selectedNode = null">
            Call Graph ({{ graphData.call_edges.length }})
          </button>
          <button class="btn btn-sm" :class="{ 'btn-primary': mode === 'imports' }" @click="mode = 'imports'; selectedNode = null">
            Import Graph ({{ graphData.import_edges.length }})
          </button>
        </div>
        <form @submit.prevent="loadGraph" class="row">
          <input v-model="focus" class="input" placeholder="Filter symbol or file…" style="width: 220px" />
          <button class="btn btn-sm" type="submit"><Search :size="14" /> Filter</button>
          <button v-if="focus" class="btn btn-sm" type="button" @click="focus = ''; loadGraph()">Reset</button>
        </form>
      </div>
      <div class="row-wrap" style="margin-top: 10px; font-size: 11.5px; color: var(--text-muted)">
        <span class="badge badge-indigo">exact call edge</span>
        <span class="badge badge-amber">inferred call edge</span>
        <span class="badge badge-cyan">file import edge</span>
        <span>Click any node to highlight callers &amp; callees.</span>
      </div>
    </div>

    <div class="grid-2" style="grid-template-columns: 1.85fr 1fr; align-items: start">
      <div class="card" style="padding: 10px; overflow: auto">
        <div v-if="loading" class="empty-state">Loading code graph…</div>
        <svg
          v-else-if="layout.nodes.length"
          :viewBox="`0 0 ${layout.width} ${layout.height}`"
          style="width: 100%; height: auto; display: block"
        >
          <defs>
            <marker id="arrow-indigo" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" fill="#6366f1" />
            </marker>
            <marker id="arrow-amber" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" fill="#f59e0b" />
            </marker>
            <marker id="arrow-cyan" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" fill="#38bdf8" />
            </marker>
          </defs>

          <path
            v-for="e in layout.edges"
            :key="e.id"
            :d="edgePath(e)"
            fill="none"
            :stroke="edgeColor(e)"
            :stroke-width="isEdgeActive(e) ? 2.2 : 1.3"
            :stroke-dasharray="e.confidence === 'inferred' ? '4 3' : ''"
            :marker-end="mode === 'imports' ? 'url(#arrow-cyan)' : e.confidence === 'inferred' ? 'url(#arrow-amber)' : 'url(#arrow-indigo)'"
          />

          <g
            v-for="n in layout.nodes"
            :key="n.id"
            style="cursor: pointer"
            @click="selectedNode = n"
          >
            <rect
              :x="n.x"
              :y="n.y"
              :width="layout.nodeW"
              :height="layout.nodeH"
              rx="8"
              :fill="nodeFill(n)"
              :stroke="nodeStroke(n)"
              :stroke-width="selectedNode?.id === n.id ? 2 : 1.2"
            />
            <text
              :x="n.x + 10"
              :y="n.y + 17"
              fill="#e6edf7"
              font-size="11.5"
              font-family="JetBrains Mono, monospace"
              font-weight="600"
            >
              {{ n.label.length > 20 ? n.label.slice(0, 19) + '…' : n.label }}
            </text>
            <text
              :x="n.x + 10"
              :y="n.y + 30"
              fill="#64748b"
              font-size="9.5"
              font-family="Inter, sans-serif"
            >
              {{ n.sub.length > 25 ? '…' + n.sub.slice(-24) : n.sub }}
            </text>
          </g>
        </svg>
        <div v-else class="empty-state">No graph nodes found for this filter.</div>
      </div>

      <!-- Inspector Panel -->
      <div class="card">
        <div class="card-title"><Network :size="15" style="color: var(--accent)" /> Node Inspector</div>
        <template v-if="selectedNode">
          <div style="margin-bottom: 10px">
            <div class="mono" style="font-weight: 600; font-size: 13.5px; color: #f8fafc">
              {{ selectedNode.qualified_name || selectedNode.label }}
            </div>
            <div class="row-wrap" style="margin-top: 6px">
              <span class="badge badge-muted">{{ selectedNode.kind }}</span>
              <button
                class="cite-pill"
                @click="emit('open-citation', { file: selectedNode.file_path, startLine: selectedNode.start_line, endLine: selectedNode.end_line })"
              >
                <FileCode2 :size="11" /> {{ selectedNode.file_path }}:{{ selectedNode.start_line }}-{{ selectedNode.end_line }}
              </button>
            </div>
            <p v-if="selectedNode.docstring" style="font-size: 12px; color: var(--text-muted); margin: 8px 0 0">
              {{ selectedNode.docstring }}
            </p>
          </div>

          <div style="margin-top: 12px">
            <div class="section-label">Incoming ({{ selectedRelations.incoming.length }})</div>
            <div class="stack" style="gap: 5px">
              <div
                v-for="r in selectedRelations.incoming"
                :key="'in-' + r.id"
                class="row"
                style="font-size: 12px; justify-content: space-between; background: var(--bg); padding: 6px 8px; border-radius: 6px; border: 1px solid var(--border)"
              >
                <span class="mono">{{ r.node?.label }}</span>
                <span class="badge" :class="r.confidence === 'inferred' ? 'badge-amber' : 'badge-emerald'">{{ r.confidence }}</span>
              </div>
              <div v-if="!selectedRelations.incoming.length" style="font-size: 12px; color: var(--text-dim)">None in view.</div>
            </div>
          </div>

          <div style="margin-top: 12px">
            <div class="section-label">Outgoing ({{ selectedRelations.outgoing.length }})</div>
            <div class="stack" style="gap: 5px">
              <div
                v-for="r in selectedRelations.outgoing"
                :key="'out-' + r.id"
                class="row"
                style="font-size: 12px; justify-content: space-between; background: var(--bg); padding: 6px 8px; border-radius: 6px; border: 1px solid var(--border)"
              >
                <span class="row" style="gap: 4px"><ArrowRight :size="12" style="color: var(--accent)" /> <span class="mono">{{ r.node?.label }}</span></span>
                <span class="badge" :class="r.confidence === 'inferred' ? 'badge-amber' : 'badge-indigo'">{{ r.confidence }}</span>
              </div>
              <div v-if="!selectedRelations.outgoing.length" style="font-size: 12px; color: var(--text-dim)">None in view.</div>
            </div>
          </div>
        </template>
        <div v-else style="font-size: 12.5px; color: var(--text-muted)">
          Select any node in the graph to inspect its file location, docstring, incoming callers, and outgoing dependencies.
        </div>
      </div>
    </div>
  </div>
</template>
