<script setup>
import { ref, computed, onMounted } from 'vue'
import {
  MessageSquareCode,
  Network,
  Layers,
  GitPullRequest,
  BarChart3,
  RefreshCw,
  FolderPlus,
  Settings2,
} from 'lucide-vue-next'
import { api } from './api'
import AskView from './components/AskView.vue'
import GraphView from './components/GraphView.vue'
import ChunksView from './components/ChunksView.vue'
import PrReviewView from './components/PrReviewView.vue'
import BenchmarkView from './components/BenchmarkView.vue'
import CodeDrawer from './components/CodeDrawer.vue'
import SettingsModal from './components/SettingsModal.vue'

const tabs = [
  { id: 'ask', label: 'Ask Codebase', subtitle: 'Multi-step AST + call-graph Q&A with live line verification', icon: MessageSquareCode },
  { id: 'graph', label: 'Code Graph', subtitle: 'Interactive call & import relationships with confidence tags', icon: Network },
  { id: 'chunks', label: 'AST vs Naive', subtitle: 'Compare tree-sitter symbol chunks against fixed 500-char splits', icon: Layers },
  { id: 'diff', label: 'PR / Diff Review', subtitle: 'Map unified git diffs to AST symbols & downstream callers', icon: GitPullRequest },
  { id: 'bench', label: 'Benchmark Lab', subtitle: 'Measure Recall@5, MRR, tokens, and latency side-by-side', icon: BarChart3 },
]

const activeTab = ref('ask')
const repos = ref([])
const selectedRepoId = ref(null)
const settingsInfo = ref(null)
const newRepoPath = ref('')
const showAddRepo = ref(false)
const syncing = ref(false)
const indexing = ref(false)
const toast = ref('')
const settingsOpen = ref(false)

const drawer = ref({ open: false, filePath: '', startLine: 1, endLine: 30 })

const currentRepo = computed(() => repos.value.find((r) => r.id === selectedRepoId.value) || null)
const currentTabMeta = computed(() => tabs.find((t) => t.id === activeTab.value) || tabs[0])

function showToast(msg) {
  toast.value = msg
  setTimeout(() => {
    if (toast.value === msg) toast.value = ''
  }, 4000)
}

async function loadInitial() {
  try {
    const [rList, sInfo] = await Promise.all([api.listRepos(), api.getSettings()])
    repos.value = rList
    settingsInfo.value = sInfo
    if (!selectedRepoId.value && rList.length) {
      selectedRepoId.value = rList[0].id
    }
  } catch (e) {
    showToast(`Backend not reachable: ${e.message}`)
  }
}

async function syncCurrentRepo() {
  if (!selectedRepoId.value) return
  syncing.value = true
  try {
    const res = await api.syncRepo(selectedRepoId.value, false)
    await loadInitial()
    showToast(
      `Synced: +${res.sync.added} added, ~${res.sync.modified} modified, ${res.sync.unchanged} unchanged, -${res.sync.deleted} deleted`
    )
  } catch (e) {
    showToast(`Sync failed: ${e.message}`)
  } finally {
    syncing.value = false
  }
}

async function addRepo() {
  if (!newRepoPath.value.trim()) return
  indexing.value = true
  try {
    const res = await api.indexRepo(newRepoPath.value.trim())
    await loadInitial()
    selectedRepoId.value = res.repo_id
    newRepoPath.value = ''
    showAddRepo.value = false
    showToast(`Indexed ${res.name}: ${res.stats.files} files, ${res.stats.ast_symbols} AST symbols`)
  } catch (e) {
    showToast(`Index error: ${e.message}`)
  } finally {
    indexing.value = false
  }
}

function openCitation(c) {
  drawer.value = {
    open: true,
    filePath: c.file || c.file_path,
    startLine: c.startLine || c.start_line || 1,
    endLine: c.endLine || c.end_line || 30,
  }
}

onMounted(loadInitial)
</script>

<template>
  <div class="app-shell">
    <!-- Sidebar -->
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-icon">CL</div>
        <div>
          <div class="brand-title">CodeLens AST</div>
          <div class="brand-sub">tree-sitter · Graph · Hybrid RAG</div>
        </div>
      </div>

      <!-- Repo Manager -->
      <div class="repo-card">
        <div class="space-between">
          <span class="section-label" style="margin: 0">Repository</span>
          <div class="row" style="gap: 4px">
            <button class="btn btn-sm btn-ghost" title="Index local folder" @click="showAddRepo = !showAddRepo">
              <FolderPlus :size="14" />
            </button>
            <button class="btn btn-sm btn-ghost" title="Incremental SHA-256 sync" :disabled="syncing || !selectedRepoId" @click="syncCurrentRepo">
              <RefreshCw :size="13" />
            </button>
          </div>
        </div>

        <select v-model="selectedRepoId" class="select mono" style="font-size: 12px">
          <option v-for="r in repos" :key="r.id" :value="r.id">{{ r.name }}</option>
        </select>

        <div v-if="currentRepo" class="stats-mini">
          <div class="stat-pill">
            <strong>{{ currentRepo.stats.files }}</strong>
            <span>Files</span>
          </div>
          <div class="stat-pill">
            <strong>{{ currentRepo.stats.ast_symbols }}</strong>
            <span>AST</span>
          </div>
          <div class="stat-pill">
            <strong>{{ currentRepo.stats.calls_exact + currentRepo.stats.calls_inferred }}</strong>
            <span>Edges</span>
          </div>
        </div>

        <div v-if="showAddRepo" class="stack" style="gap: 6px; padding-top: 4px; border-top: 1px solid var(--border)">
          <input v-model="newRepoPath" class="input mono" style="font-size: 11px" placeholder="C:\path\to\local\repo" />
          <button class="btn btn-primary btn-sm" :disabled="indexing" @click="addRepo">
            {{ indexing ? 'Indexing…' : 'Index Local Path' }}
          </button>
        </div>
      </div>

      <!-- Navigation -->
      <div>
        <div class="section-label">Workspace</div>
        <nav class="nav-list">
          <button
            v-for="tab in tabs"
            :key="tab.id"
            class="nav-btn"
            :class="{ active: activeTab === tab.id }"
            @click="activeTab = tab.id"
          >
            <component :is="tab.icon" :size="16" />
            <span>{{ tab.label }}</span>
          </button>
        </nav>
      </div>

      <!-- Footer -->
      <div class="sidebar-footer">
        <div class="mode-badge">
          <span>
            <span class="dot" :class="settingsInfo?.active_llm_mode === 'local' ? 'dot-amber' : 'dot-emerald'" />
            LLM: <strong>{{ settingsInfo?.active_llm_mode || 'local' }}</strong>
          </span>
          <span class="mono" style="font-size: 10px">emb:{{ settingsInfo?.active_embedding_mode || 'local' }}</span>
        </div>
        <button class="btn" style="width: 100%" @click="settingsOpen = true">
          <Settings2 :size="14" /> Model Settings
        </button>
      </div>
    </aside>

    <!-- Main Area -->
    <main class="main-area">
      <header class="topbar">
        <div>
          <h1>{{ currentTabMeta.label }}</h1>
          <p>{{ currentTabMeta.subtitle }}</p>
        </div>
        <div v-if="currentRepo" class="row">
          <span class="badge badge-muted mono">{{ currentRepo.last_commit || 'no-git' }}</span>
          <button class="btn btn-sm" :disabled="syncing" @click="syncCurrentRepo">
            <RefreshCw :size="13" /> {{ syncing ? 'Syncing…' : 'Incremental Sync' }}
          </button>
        </div>
      </header>

      <section class="content-scroll">
        <AskView v-if="activeTab === 'ask'" :repo-id="selectedRepoId" @open-citation="openCitation" />
        <GraphView v-else-if="activeTab === 'graph'" :repo-id="selectedRepoId" @open-citation="openCitation" />
        <ChunksView v-else-if="activeTab === 'chunks'" :repo-id="selectedRepoId" />
        <PrReviewView v-else-if="activeTab === 'diff'" :repo-id="selectedRepoId" @open-citation="openCitation" />
        <BenchmarkView v-else-if="activeTab === 'bench'" :repo-id="selectedRepoId" />
      </section>
    </main>

    <CodeDrawer
      :open="drawer.open"
      :repo-id="selectedRepoId"
      :file-path="drawer.filePath"
      :start-line="drawer.startLine"
      :end-line="drawer.endLine"
      @close="drawer.open = false"
    />

    <SettingsModal
      :open="settingsOpen"
      :current="settingsInfo"
      @close="settingsOpen = false"
      @saved="(s) => { settingsInfo = s; showToast(`Active LLM mode: ${s.active_llm_mode}`) }"
    />

    <div v-if="toast" class="toast">{{ toast }}</div>
  </div>
</template>
