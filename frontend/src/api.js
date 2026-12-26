const BASE = (import.meta.env.VITE_API_BASE || '/api').replace(/\/$/, '')

async function req(path, options = {}) {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  })
  if (!res.ok) {
    let detail = `Request failed (${res.status})`
    try {
      const err = await res.json()
      detail = err.detail || detail
    } catch {}
    throw new Error(detail)
  }
  return res.json()
}

export const api = {
  health: () => req('/health'),
  getSettings: () => req('/settings'),
  updateSettings: (payload) => req('/settings', { method: 'PUT', body: JSON.stringify(payload) }),
  listRepos: () => req('/repos'),
  indexRepo: (root_path, name = null, force_full = false) =>
    req('/repos/index', { method: 'POST', body: JSON.stringify({ root_path, name, force_full }) }),
  syncRepo: (repoId, force_full = false) =>
    req(`/repos/${repoId}/sync?force_full=${force_full}`, { method: 'POST' }),
  deleteRepo: (repoId) => req(`/repos/${repoId}`, { method: 'DELETE' }),
  listFiles: (repoId, pattern = '*') =>
    req(`/repos/${repoId}/files?pattern=${encodeURIComponent(pattern)}`),
  readFile: (repoId, path, startLine = 1, endLine = 220) =>
    req(
      `/repos/${repoId}/file?path=${encodeURIComponent(path)}&start_line=${startLine}&end_line=${endLine}`
    ),
  getChunks: (repoId, filePath) =>
    req(`/repos/${repoId}/chunks?file_path=${encodeURIComponent(filePath)}`),
  getGraph: (repoId, focus = '', limit = 100) =>
    req(`/repos/${repoId}/graph?limit=${limit}${focus ? `&focus=${encodeURIComponent(focus)}` : ''}`),
  getSymbol: (repoId, name) =>
    req(`/repos/${repoId}/symbol?name=${encodeURIComponent(name)}`),
  ask: (repo_id, question, top_k = 6, include_graph = true) =>
    req('/ask', { method: 'POST', body: JSON.stringify({ repo_id, question, top_k, include_graph }) }),
  search: (repo_id, query, mode = 'hybrid', top_k = 8) =>
    req('/search', { method: 'POST', body: JSON.stringify({ repo_id, query, mode, top_k }) }),
  reviewDiff: (repo_id, mode = 'unstaged', custom_diff = null, ref = null) =>
    req('/diff/review', {
      method: 'POST',
      body: JSON.stringify({ repo_id, mode, custom_diff, ref }),
    }),
  runBenchmark: (repo_id, top_k = 5) =>
    req('/benchmark', { method: 'POST', body: JSON.stringify({ repo_id, top_k }) }),
  recentQueries: (repoId) => req(`/repos/${repoId}/queries`),
}
